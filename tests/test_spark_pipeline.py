import os
import shutil
import sys

import pytest

pytest.importorskip("numpy")
pytest.importorskip("pyspark")
from pyspark.sql import SparkSession  # noqa: E402

from game_recommender.evaluation.metrics import evaluate  # noqa: E402
from game_recommender.evaluation.split import split_interactions  # noqa: E402
from game_recommender.preprocessing.steam import preprocess  # noqa: E402
from game_recommender.ranking.hybrid import fuse, rerank  # noqa: E402
from game_recommender.recommenders.spark import (  # noqa: E402
    content_neighbors,
    fit_als,
    itemcf_neighbors,
    neighbor_candidates,
    popularity,
    recommend_als,
)

pytestmark = pytest.mark.spark


@pytest.fixture(scope="module")
def spark():
    if not os.getenv("JAVA_HOME") and not shutil.which("java"):
        pytest.skip("Java 17 or 21 is required for Spark")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PYSPARK_PYTHON", sys.executable)
        patch.setenv("SPARK_LOCAL_IP", "127.0.0.1")
        session = (
            SparkSession.builder.master("local[2]")
            .appName("course-tests")
            .config("spark.sql.shuffle.partitions", 2)
            .config("spark.ui.enabled", "false")
            .getOrCreate()
        )
        session.sparkContext.setLogLevel("ERROR")
        try:
            yield session
        finally:
            session.stop()


@pytest.fixture
def train(spark):
    return spark.createDataFrame(
        [("u", "a", 12), ("v", "a", 28), ("v", "b", 10), ("w", "c", 4)],
        ["user_id", "game_id", "playtime_minutes"],
    )


@pytest.fixture
def games(spark):
    return spark.createDataFrame(
        [("a", ["rpg"], ["solo"]), ("b", ["rpg"], ["solo"]), ("c", ["sports"], ["team"])],
        ["game_id", "genres", "tags"],
    )


def test_preprocess_legacy_duplicate_and_missing_metadata(spark, tmp_path):
    items = tmp_path / "items.jsonl"
    items.write_text(
        "{'user_id':' u ', 'items':[{'item_id': 1, 'playtime_forever': 2}, "
        "{'item_id': '1', 'playtime_forever': 3}, {'item_id': '2', 'playtime_forever': 0}, "
        "{'item_id': '3', 'playtime_forever': 9}, {'item_id': '4', 'playtime_forever': -1}]}\n"
        "malformed\n",
        encoding="utf-8",
    )
    metadata = tmp_path / "games.jsonl"
    metadata.write_text('{"id":"1","app_name":"A","tags":[" RPG ","rpg"]}\n', encoding="utf-8")
    output = str(tmp_path / "out")
    preprocess(spark, str(items), str(metadata), output)
    assert {
        row.game_id: row.playtime_minutes for row in spark.read.parquet(output + "/owned").collect()
    } == {
        "1": 3,
        "2": 0,
        "3": 9,
        "4": None,
    }
    quality = spark.read.parquet(output + "/quality").first()
    assert (quality.duplicates, quality.parse_errors, quality.invalid_playtime_rows) == (1, 1, 1)
    assert quality.metadata_rate == quality.tag_rate == 0.5


def test_reproducible_split_and_low_activity(spark, train):
    other = spark.createDataFrame([("z", str(i), i + 1) for i in range(5)], train.schema)
    all_interactions = train.union(other)
    first = split_interactions(all_interactions, 42).collect()
    assert set(first) == set(split_interactions(all_interactions.repartition(2), 42).collect())
    assert all(row.split == "train" for row in first if row.user_id != "z")
    assert sorted(row.split for row in first if row.user_id == "z") == [
        "test",
        "train",
        "train",
        "train",
        "validation",
    ]


def test_itemcf_and_content_filter_seen(spark, train, games):
    users = spark.createDataFrame([("u",)], ["user_id"])
    neighbors = itemcf_neighbors(train, 10, 10)
    assert neighbors.where("seed_game = 'a'").first().score == pytest.approx(1 / 2**0.5)
    for method, frame in (
        ("itemcf", neighbors),
        ("content", content_neighbors(games, train, 10, 10)),
    ):
        assert [
            row.game_id for row in neighbor_candidates(frame, train, users, method, 5).collect()
        ] == ["b"]
    assert [row.game_id for row in popularity(train, users, 2).orderBy("rank").collect()] == [
        "b",
        "c",
    ]


@pytest.mark.parametrize("weighted", [False, True])
def test_als_save_load_and_cold_start(spark, train, tmp_path, weighted):
    model = str(tmp_path / "als")
    fit_als(
        train,
        model,
        weighted,
        {
            "rank": 2,
            "maxIter": 2,
            "seed": 42,
            "numUserBlocks": 2,
            "numItemBlocks": 2,
        },
    )
    users = spark.createDataFrame([("u",), ("unknown",)], ["user_id"])
    rows = recommend_als(train, users, model, "als", 3).collect()
    assert {(row.user_id, row.game_id) for row in rows} == {("u", "b"), ("u", "c")}


def test_fusion_mmr_and_metrics(spark, train, games):
    users = spark.createDataFrame([("u",)], ["user_id"])
    base = popularity(train, users, 3)
    blended = fuse([base], 3, 60, {"popularity": 2.0})
    assert blended.orderBy("rank").first().score == pytest.approx(2 / 61)
    ranked = rerank(blended, games, 2, 0.6)
    truth = spark.createDataFrame([("u", "c"), ("v", "unreachable")], ["user_id", "game_id"])
    result = evaluate(ranked, truth, train.select("game_id").distinct(), games, 2)
    assert result["recall"] == pytest.approx(0.5)
    assert result["ndcg"] == pytest.approx(0.5 / 1.5849625007)
    assert result["coverage"] == pytest.approx(2 / 3)
    assert result["ild"] == 1.0
    assert result["unreachable_relevant"] == 1


def test_history_buckets_match_global_prefix(spark):
    from game_recommender.recommenders.spark import history_buckets

    lengths = {"short": 2, "medium": 34, "long": 130}
    rows = [(user, str(i), 1) for user, length in lengths.items() for i in range(length)]
    training = spark.createDataFrame(rows, ["user_id", "game_id", "playtime_minutes"])
    users = spark.createDataFrame([(u,) for u in [*lengths, "cold"]], ["user_id"])
    assert sorted(maximum for _, maximum in history_buckets(training, users)) == [2, 34, 130]
    from collections import Counter

    scores = Counter(game for _, game, _ in rows)
    ordered = sorted(scores, key=lambda game: (-scores[game], game))
    actual = popularity(training, users, 4).collect()
    for user in [*lengths, "cold"]:
        seen = {game for owner, game, _ in rows if owner == user}
        expected = [game for game in ordered if game not in seen][:4]
        ranked = sorted((r.rank, r.game_id, r.score) for r in actual if r.user_id == user)
        assert ranked == [(i, game, scores[game]) for i, game in enumerate(expected, 1)]


def test_bucketed_als_matches_legacy_depth(spark, tmp_path):
    from pyspark.ml.recommendation import ALSModel

    lengths = {"light": 3, "heavy": 36, "catalog": 45}
    rows = [(u, str(i), 1 + (i * 7) % 13) for u, size in lengths.items() for i in range(size)]
    train = spark.createDataFrame(rows, ["user_id", "game_id", "playtime_minutes"])
    users = spark.createDataFrame([("light",), ("heavy",), ("cold",)], ["user_id"])
    path = str(tmp_path / "bucket-model")
    fit_als(
        train,
        path,
        True,
        {"rank": 2, "maxIter": 2, "seed": 42, "numUserBlocks": 2, "numItemBlocks": 2},
    )
    user_map = spark.read.parquet(path + "/user_id")
    game_map = {r.game_id_idx: r.game_id for r in spark.read.parquet(path + "/game_id").collect()}
    names = {r.user_id_idx: r.user_id for r in user_map.collect()}
    reference = ALSModel.load(path + "/model").recommendForUserSubset(
        users.join(user_map, "user_id"), 40
    )
    expected = []
    for row in reference.collect():
        name = names[row.user_id_idx]
        unseen = [
            (game_map[r.game_id_idx], r.rating)
            for r in row.recommendations
            if int(game_map[r.game_id_idx]) >= lengths[name]
        ]
        for rank, (game, score) in enumerate(sorted(unseen, key=lambda x: (-x[1], x[0]))[:4], 1):
            expected.append((name, rank, game, score))
    result = recommend_als(train, users, path, "als", 4).collect()
    assert sorted((r.user_id, r.rank, r.game_id, r.score) for r in result) == sorted(expected)


def test_diversity_uncertainty_and_zero_weight(spark, games):
    from game_recommender.ranking.hybrid import fuse

    # One missing catalog row, two tagged and disjoint items.
    rows = [
        ("u", "a", 2.0, 1, "itemcf"),
        ("u", "c", 1.5, 2, "itemcf"),
        ("u", "absent", 1.0, 3, "itemcf"),
    ]
    frame = spark.createDataFrame(rows, ["user_id", "game_id", "score", "rank", "source"])
    other = spark.createDataFrame(
        [("u", "x", 4.0, 1, "content"), ("u", "y", 3.0, 1, "popularity")], frame.schema
    )
    result = fuse([frame, other], 5, 60, {"itemcf": 1, "content": 0})
    assert {r.game_id for r in result.collect()} == {"a", "c", "absent"}
    truth = spark.createDataFrame([("u", "a")], ["user_id", "game_id"])
    metrics = evaluate(result, truth, frame.select("game_id"), games, 3)
    assert metrics["metadata_rate"] == metrics["tag_rate"] == pytest.approx(2 / 3)
    assert metrics["valid_pair_rate"] == metrics["ild_lower_bound"] == pytest.approx(1 / 3)
    assert metrics["ild_partial_lists"] == 1
    assert metrics["ild_complete_lists"] is None


def test_study_reuses_validation_and_freezes_final(spark, tmp_path, train, games):
    import argparse
    import json

    from pyspark.sql import functions as F

    from game_recommender.study import Study, arguments

    parser = argparse.ArgumentParser()
    arguments(parser)
    root, processed = tmp_path / "base", tmp_path / "processed"
    train.write.parquet(str(processed / "owned"))
    games.write.parquet(str(processed / "games"))
    split = train.withColumn("split", F.lit("train")).unionByName(
        spark.createDataFrame(
            [("u", "b", 1, "validation"), ("u", "c", 1, "test")],
            ["user_id", "game_id", "playtime_minutes", "split"],
        )
    )
    split.write.parquet(str(root / "split"))
    config = {"experiment": {"seed": 42, "min_games": 3, "pool": 2, "k": 1, "mmr": []}}
    manifest = tmp_path / "run.json"
    manifest.write_text(
        json.dumps({"config": config, "spark_output": str(root), "processed": str(processed)})
    )

    def make(task, name, *extra):
        args = parser.parse_args(
            [
                task,
                "--base-run",
                str(root),
                "--base-manifest",
                str(manifest),
                "--report",
                str(tmp_path / (name + "-report")),
                "--spark-output",
                str(tmp_path / name),
                *extra,
            ]
        )
        return Study(spark, args, config)

    trial = make("popularity", "validation")
    trial.run()
    assert trial.rows[0]["split"] == "validation"
    assert trial.rows[0]["recall"] == 1
    receipt = tmp_path / "validation-report/popularity.json"
    final = make("final", "test", "--input", str(receipt))
    final.run()
    assert final.rows[0]["split"] == "test"
    assert final.rows[0]["recall"] == 0
    with pytest.raises(FileExistsError):
        trial.run()
    bad = json.loads(receipt.read_text())
    bad["identity"] = "different-split"
    receipt.write_text(json.dumps(bad))
    with pytest.raises(ValueError, match="incompatible trial"):
        final.read_candidate(str(receipt))


def test_normalized_history_changes_vote_mass(spark):
    from game_recommender.recommenders.spark import content_candidates

    train = spark.createDataFrame(
        [("u", "a", 120), ("u", "b", 1)], ["user_id", "game_id", "playtime_minutes"]
    )
    users = train.select("user_id").distinct()
    edges = spark.createDataFrame(
        [("a", "x", 0.5), ("a", "y", 0.5), ("b", "z", 0.8)], ["seed_game", "game_id", "score"]
    )
    normalized = content_candidates(edges, train, users, 3, "binary", True)
    assert normalized.orderBy("rank").first().game_id == "z"
    weighted = content_candidates(edges, train, users, 3, "playtime", True)
    assert weighted.orderBy("rank").first().game_id == "x"


def test_item_name_votes_are_per_user_and_ties_are_stable(spark, tmp_path):
    import json

    from game_recommender.preprocessing.steam import export_names

    data = tmp_path / "items.jsonl"

    # Synthetic fixture with duplicate rows, aliases, ties and a titleless owned item.
    def item(name, minutes=5):
        return {"item_id": "72850", "item_name": name, "playtime_forever": minutes}

    records = [
        {"user_id": "u", "items": [item(" B "), item(" B "), item("A &amp; C", 0)]},
        {
            "user_id": "v",
            "items": [item("A & C"), item("B"), {"item_id": "2", "playtime_forever": 0}],
        },
    ]
    data.write_text("\n".join(json.dumps(r) for r in records))
    export_names(spark, str(data), str(tmp_path / "names"))
    rows = {r.game_id: r for r in spark.read.json(str(tmp_path / "names")).collect()}
    assert [(a.name, a.users) for a in rows["72850"].aliases] == [("A & C", 2), ("B", 2)]
    assert rows["72850"].owners == rows["72850"].positive == 2
    assert rows["2"].positive == 0
    assert rows["2"].aliases is None


def test_item_names_deep_histories_with_clean_owned(spark, tmp_path):
    """Exercise a million synthetic ownerships, hot IDs, and a duplicated user across files."""
    import json

    from game_recommender.preprocessing.steam import export_names, item_names, read_item_rows

    users, typical, longest = 1024, 1024, 3475
    raw = tmp_path / "items"
    raw.mkdir()

    def history(size, spelling, *, legacy=False):
        items = [
            {"item_id": idx, "item_name": f"Game {idx}", "playtime_forever": 10}
            for idx in range(size)
        ]
        items[0]["item_name"] = spelling
        items[1]["item_name"] = "  "
        items.append(items[0])  # Duplicate vote within the user.
        return repr(items) if legacy else json.dumps(items, separators=(",", ":"))

    common = [history(typical, "Alias"), history(typical, " Name &amp; One ")]
    heavy = history(longest, "Alias", legacy=True)
    padding = "x" * 16_384
    for part in range(6):
        with (raw / f"part-{part}.jsonl").open("w", encoding="utf-8") as shard:
            ids = list(range(part, users, 6))
            if part == 5:
                ids.append(1)  # Duplicate vote across input files.
            for user in ids:
                nested = heavy if user == 0 else common[user % 2]
                shard.write(f'{{"user_id":"{user}","unused":"{padding}","items":{nested}}}\n')

    # Deliberately give game 0 zero cleaned minutes despite its raw time of 10:
    # the existing Parquet must supply both denominators.
    owned_path = str(tmp_path / "owned")
    spark.range(users).selectExpr(
        "cast(id as string) as user_id",
        f"explode(sequence(0, if(id = 0, {longest - 1}, {typical - 1}))) as idx",
    ).selectExpr(
        "user_id",
        "cast(idx as string) as game_id",
        "cast(if(idx = 0, 0, 10) as bigint) as playtime_minutes",
    ).write.parquet(owned_path)

    names = read_item_rows(spark, str(raw), names_only=True)
    assert names.columns == ["user_id", "game_id", "name"]
    plan = (
        item_names(names, spark.read.parquet(owned_path))
        ._jdf.queryExecution()
        .executedPlan()
        .toString()
    )
    for node in ("BatchEvalPython", "ArrowEvalPython", "Generate explode"):
        assert node not in plan
    assert plan.count("Scan ExistingRDD") == 1
    assert "ReadSchema: struct<game_id:string,playtime_minutes:bigint>" in plan

    out = str(tmp_path / "index")
    export_names(spark, str(raw), out, owned_path)
    result = spark.read.json(out)
    total = typical * (users - 1) + longest
    assert tuple(result.selectExpr("count(*)", "sum(owners)", "sum(positive)").first()) == (
        longest,
        total,
        total - users,
    )
    examples = {
        r.game_id: r for r in result.where(f"game_id IN ('0','1','{longest - 1}')").collect()
    }
    assert [(a.name, a.users) for a in examples["0"].aliases] == [
        ("Alias", users // 2),
        ("Name & One", users // 2),
    ]
    assert examples["1"].owners == users and examples["1"].aliases is None
    assert examples[str(longest - 1)].aliases[0].users == 1
