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


def test_frozen_publication_replays_signed_ranks_and_preserves_snapshot(spark, tmp_path):
    """Synthetic offline artifacts only. No search, fitting, or candidate generation jobs."""
    import hashlib
    import json
    import sqlite3
    import tomllib
    from argparse import Namespace
    from contextlib import closing
    from pathlib import Path

    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from game_recommender.api.app import create_app
    from game_recommender.display import update
    from game_recommender.ranking.mmr import mmr
    from game_recommender.release import publish
    from game_recommender.stage2_release import publish_frozen
    from game_recommender.study import parquet_signature, study_identity

    def write(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))

    root = tmp_path / "synthetic-study"
    base_run, processed = tmp_path / "base", tmp_path / "processed"
    config = tomllib.loads(Path("configs/experiment-full.toml").read_text())
    manifest = {
        "mode": "synthetic",
        "application_id": "fixture",
        "spark_output": str(base_run),
        "processed": str(processed),
        "config": config,
    }
    run = tmp_path / "run.json"
    write(run, {**manifest, "publish_seconds": 1})
    tags = [["first"], [], *([["other"]] * 10)]
    games = spark.createDataFrame(
        [(str(i), f"Game {i}", ["game"], tag) for i, tag in enumerate(tags)],
        "game_id string,title string,genres array<string>,tags array<string>",
    )
    games.write.parquet(str(processed / "games"))
    owned = spark.createDataFrame(
        [("u", str(i), 5) for i in range(12)], "user_id string,game_id string,playtime_minutes long"
    )
    owned.write.parquet(str(processed / "owned"))
    owned.selectExpr(
        "*",
        "CASE game_id WHEN '1' THEN 'test' WHEN '2' THEN 'validation' ELSE 'train' END as split",
    ).write.parquet(str(base_run / "split"))
    identity = study_identity(spark, json.loads(run.read_text()))
    popularity = games.selectExpr("game_id", "1 as score")
    neighbors = games.limit(0).selectExpr(
        "game_id as seed_game", "game_id", "1 as rank", "1 as score"
    )
    original = tmp_path / "first.sqlite"
    profile = spark.createDataFrame([("u", 12, 12)], "user_id string,owned int,played int")
    base_recs = owned.where("game_id='0'").selectExpr(
        "user_id", "game_id", "1 as rank", "1 as score"
    )
    publish(
        original,
        games,
        profile,
        popularity,
        neighbors,
        neighbors,
        {"itemcf": base_recs, "popularity": base_recs},
        {"quality": {"games": 12, "owned_count": 12, "positive_count": 12, "metadata_matches": 12}},
        [{"split": "validation", "algorithm": "hybrid", "k": 10}],
        manifest,
    )
    names = tmp_path / "names.jsonl"
    names.write_text(
        "\n".join(json.dumps({"game_id": str(i), "owners": 1, "positive": 1}) for i in range(12))
    )
    src, dst = tmp_path / "historical.sqlite", tmp_path / "release.sqlite"
    update(original, src, names)
    original_hash = hashlib.sha256(src.read_bytes()).hexdigest()

    # A smaller study with the same frozen settings, for local integration testing.
    recipe_file = tmp_path / "recipe.toml"
    recipe_file.write_text(
        Path("configs/stage2-release.toml")
        .read_text()
        .replace("validation_trials = 54", "validation_trials = 5")
    )
    recipe = tomllib.loads(recipe_file.read_text())
    paths = {key: root / rel for key, rel in recipe["candidates"].items()}
    pool = [
        {"game_id": str(i), "score": float(12 - i), "features": tag} for i, tag in enumerate(tags)
    ]
    frozen = mmr(pool, 10, 0.6, 1)
    validation = []
    for method, path in paths.items():
        params = dict(recipe["params"][method])
        if method == "mmr":
            params["input"] = str(paths["hybrid"])
        rows = frozen if method == "mmr" else pool
        path_on_spark = str(tmp_path / "parquet" / method / path.stem)
        spark.createDataFrame(
            [
                ("u", r["game_id"], r["score"], i, "mmr_0.6" if method == "mmr" else method)
                for i, r in enumerate(rows, 1)
            ],
            "user_id string,game_id string,score double,rank int,source string",
        ).write.parquet(path_on_spark)
        marker = spark._jvm.org.apache.hadoop.fs.Path(str(Path(path_on_spark).parent / "_STUDY"))
        stream = marker.getFileSystem(spark._jsc.hadoopConfiguration()).create(marker, False)
        try:
            stream.writeUTF(identity)
        finally:
            stream.close()
        write(
            path,
            {
                "identity": identity,
                "source": method,
                "split": "validation",
                "config": config,
                "depth": 10 if method == "mmr" else 30,
                "params": params,
                "path": path_on_spark,
                "signature": parquet_signature(spark, path_on_spark),
                "candidate_overrides": {"als_binary": str(paths["als_binary"])}
                if method == "hybrid"
                else {},
            },
        )
        metric = {
            "algorithm": method,
            "name": path.stem,
            "params": json.dumps(params),
            "identity": identity,
            "k": 10,
            "candidate_rows": len(rows),
            "recall": float("2" in [r["game_id"] for r in rows[:10]]),
            "report": str(path.parent),
            "split": "validation",
        }
        validation.append(metric)
        if method in recipe["tests"]:
            write(
                root / recipe["tests"][method],
                [
                    {
                        **metric,
                        "split": "test",
                        "name": "evaluation",
                        "recall": float("1" in [r["game_id"] for r in rows[:10]]),
                        "candidate_rows": min(10, len(rows)),
                        "params": json.dumps({"input": str(path)}),
                    }
                ],
            )
    write(root / recipe["validation"], validation)
    args = Namespace(source=src, out=dst, base_manifest=run, study_dir=root, recipe=recipe_file)
    publish_frozen(spark, args)
    assert hashlib.sha256(src.read_bytes()).hexdigest() == original_hash
    with closing(sqlite3.connect(src)) as old, closing(sqlite3.connect(dst)) as new:
        for table in ("display_games", "users", "popular", "neighbors", "games"):
            assert list(old.execute(f"SELECT * FROM {table}")) == list(
                new.execute(f"SELECT * FROM {table}")
            )
        assert (
            dict(old.execute("SELECT * FROM sections")).items()
            <= dict(new.execute("SELECT * FROM sections")).items()
        )
    client = TestClient(create_app(dst))

    def rec(**params):
        return client.get("/api/recommendations", params={"user_id": "u", **params}).json()

    assert [r["id"] for r in rec()["items"]] == [r["game_id"] for r in frozen]
    assert rec()["context"] == "offline_holdout"
    assert rec(algorithm="itemcf")["items"][0]["id"] == "0"
    assert rec(diversify=True)["items"] == rec()["items"]
    assert rec(diversify=True)["ranking"] == "frozen_mmr"
    assert rec(algorithm="hybrid", diversify=True)["items"] == rec()["items"]
    adjusted = rec(diversify=True, relevance=0, n=12)
    assert adjusted["algorithm"] == "hybrid" and len(adjusted["items"]) == 12
    assert adjusted["items"][1]["id"] == "2"  # Missing tags on game 1 incur the offline penalty.
    assert rec(user_id="unknown")["fallback"] == "unknown_user"
    reports = client.get("/api/experiments").json()
    assert len([r for r in reports["metrics"] if r["stage"] == 2 and r["split"] == "test"]) == 3
    assert (
        len([r for r in reports["metrics"] if r["stage"] == 2 and r["split"] == "validation"]) == 5
    )
    assert reports["stage2"]["candidates"]["als_binary"]["params"]["rank"] == 32
    with pytest.raises(FileExistsError):
        publish_frozen(spark, args)
    args.out = tmp_path / "rejected.sqlite"
    test_file = root / recipe["tests"]["mmr"]
    report = json.loads(test_file.read_text())
    write(test_file, [{**report[0], "params": json.dumps({"input": str(paths["hybrid"])})}])
    with pytest.raises(ValueError, match="test report"):
        publish_frozen(spark, args)
    write(test_file, report)
    receipt = json.loads(paths["mmr"].read_text())
    write(paths["mmr"], {**receipt, "signature": "stale"})
    with pytest.raises(ValueError, match="incompatible mmr"):
        publish_frozen(spark, args)
    write(paths["mmr"], {**receipt, "params": {**receipt["params"], "missing_similarity": 0}})
    with pytest.raises(ValueError, match="incompatible mmr"):
        publish_frozen(spark, args)
    write(paths["mmr"], receipt)
    # A mismatch discovered after streaming candidates must leave no partial release.
    last_count = validation[-1]["candidate_rows"]
    validation[-1]["candidate_rows"] = last_count + 1
    write(root / recipe["validation"], validation)
    with pytest.raises(ValueError, match="row count"):
        publish_frozen(spark, args)
    validation[-1]["candidate_rows"] = last_count
    write(root / recipe["validation"], validation)
    assert not args.out.exists()
    assert not list(tmp_path.glob(".stage2-*.sqlite"))


def test_wikidata_preprocessing_joins_and_detects_conflicting_entities(spark, tmp_path):
    import json

    from game_recommender.preprocessing.wikidata import preprocess as preprocess_wikidata

    processed = tmp_path / "processed"
    spark.createDataFrame([("10",)], "game_id string").write.parquet(str(processed / "games"))
    spark.createDataFrame(
        [("a", "10", 3), ("a", "20", 2), ("a", "30", 0), ("b", "20", 7)],
        "user_id string,game_id string,playtime_minutes long",
    ).write.parquet(str(processed / "owned"))
    raw = tmp_path / "wikidata.jsonl"
    evidence = {
        "appid": " 20 ",
        "qids": ["Q20", "Q20"],
        "status": "matched",
        "source": "wikidata",
        "title": "  Test  title ",
        "genres": ["Strategy", " strategy ", None],
        "release_dates": ["2020-01-01T00:00:00Z", "2020-02-31", "", None],
        "developers": ["Foo ", ""],
    }
    raw.write_text(
        "".join(
            json.dumps(row) + "\n"
            for row in (
                evidence,
                evidence,
                {**evidence, "appid": "30", "qids": ["Q30"]},
                {**evidence, "appid": "30", "qids": ["Q31"]},
            )
        )
    )
    report = tmp_path / "report"
    destination = tmp_path / "result"
    preprocess_wikidata(spark, str(raw), str(processed), str(destination), report)
    rows = {row.appid: row for row in spark.read.parquet(str(destination / "candidates")).collect()}
    assert (rows["20"].owners, rows["20"].positive) == (2, 2)
    assert rows["20"].title == "Test title" and rows["20"].genres == ["strategy"]
    assert rows["20"].release_dates == ["2020-01-01"] and rows["20"].developers == ["Foo"]
    assert rows["30"].status == "ambiguous" and rows["30"].qids == ["Q30", "Q31"]
    assert rows["30"].title is None and rows["30"].genres == []
    audit = json.loads((report / "audit.json").read_text())
    assert audit["input_rows"] == 4 and audit["candidate_rows"] == 2
    assert audit["metadata_matches"] == 1 and audit["positive_count"] == 3
    assert audit["statuses"]["ambiguous"] == 1
