"""Command-line entry points for Spark ETL, experiments and serving exports."""

import argparse
import csv
import json
import os
import sys
import time
import tomllib
from pathlib import Path

from pyspark.sql import SparkSession

from game_recommender import stage2_release, study
from game_recommender.analytics.behavior import distributions, profiles
from game_recommender.config import load_settings
from game_recommender.evaluation.metrics import evaluate
from game_recommender.evaluation.split import split_interactions
from game_recommender.preprocessing import wikidata as wikidata_etl
from game_recommender.preprocessing.steam import export_names, preprocess
from game_recommender.ranking.hybrid import fuse, rerank
from game_recommender.recommenders.spark import (
    content_neighbors,
    fit_als,
    itemcf_neighbors,
    neighbor_candidates,
    popularity,
    popularity_scores,
    recommend_als,
)
from game_recommender.release import publish


def experiment(spark: SparkSession, args, config: dict) -> None:
    """Fit and evaluate frozen settings, then publish an offline serving snapshot."""
    settings = config["experiment"]
    pool, k = settings["pool"], settings["k"]
    if not 1 <= k <= pool:
        raise ValueError("expected 1 <= k <= pool")
    spark_path = args.spark_output.rstrip("/")
    output = Path(args.report)
    output.mkdir(parents=True, exist_ok=True)
    if any(
        (output / name).exists()
        for name in ("metrics.json", "metrics.csv", "run.json", "release.sqlite")
    ):
        raise FileExistsError(f"choose a fresh report directory: {output}")
    overall = time.perf_counter()

    def read(name):
        return spark.read.parquet(f"{args.processed.rstrip('/')}/{name}")

    def materialize(frame, name):
        path = f"{spark_path}/{name}"
        frame.write.parquet(path)
        return spark.read.parquet(path)

    owned, games, positive = (read(name) for name in ("owned", "games", "positive"))
    splits = materialize(
        split_interactions(positive, settings["seed"], settings["min_games"]),
        "split",
    )
    train = splits.where("split = 'train'").drop("split")
    validation = splits.where("split = 'validation'")
    test = splits.where("split = 'test'")
    catalog = train.select("game_id").distinct()
    users = owned.select("user_id").distinct()
    if train.isEmpty():
        raise ValueError("no positive training interactions")
    timings = {}

    def timed(name, build):
        start = time.perf_counter()
        print(f"Running {name}", flush=True)
        result = materialize(build(), name)
        timings[name] = time.perf_counter() - start
        return result

    recommendations = {"popularity": timed("popularity", lambda: popularity(train, users, pool))}
    itemcf = timed(
        "itemcf_neighbors",
        lambda: itemcf_neighbors(
            train,
            settings["history_cap"],
            settings["neighbors"],
        ),
    )
    content = timed(
        "content_neighbors",
        lambda: content_neighbors(
            games,
            train,
            settings["term_cap"],
            settings["neighbors"],
        ),
    )
    for name, neighbors in (("itemcf", itemcf), ("content", content)):
        recommendations[name] = timed(
            name,
            lambda: neighbor_candidates(neighbors, train, users, name, pool),
        )

    for name, weighted in (("als_binary", False), ("als_weighted", True)):
        model = f"{spark_path}/{name}_model"
        start = time.perf_counter()
        print(f"Training {name}", flush=True)
        fit_als(train, model, weighted, {**config["als"], "seed": settings["seed"]})
        timings[f"{name}_fit"] = time.perf_counter() - start
        recommendations[name] = timed(
            name,
            lambda: recommend_als(train, users, model, name, pool),
        )

    hybrid = timed(
        "hybrid",
        lambda: fuse(
            [frame for name, frame in recommendations.items() if name != "als_weighted"],
            pool,
            settings["rrf_offset"],
            {
                name: config.get("weights", {}).get(name, 1.0)
                for name in recommendations
                if name != "als_weighted"
            },
        ),
    )
    recommendations["hybrid"] = hybrid
    for weight in settings["mmr"]:
        name = f"mmr_{weight:g}"
        recommendations[name] = timed(name, lambda: rerank(hybrid, games, k, weight))

    rows = []
    for name, recs in recommendations.items():
        for label, holdout in (("validation", validation), ("test", test)):
            start = time.perf_counter()
            print(f"Evaluating {name}/{label}", flush=True)
            metrics = evaluate(recs, holdout, catalog, games, k)
            rows.append(
                {
                    "algorithm": name,
                    "split": label,
                    "k": k,
                    **metrics,
                    "fit_seconds": timings.get(f"{name}_fit"),
                    "recommend_seconds": timings[name],
                    "evaluation_seconds": time.perf_counter() - start,
                }
            )
    with (output / "metrics.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (output / "metrics.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")

    manifest = {
        "mode": args.mode,
        "master": spark.sparkContext.master,
        "spark": spark.version,
        "application_id": spark.sparkContext.applicationId,
        "config": config,
        "processed": args.processed,
        "spark_output": spark_path,
        "timings_seconds": timings,
        "default_parallelism": spark.sparkContext.defaultParallelism,
    }
    if not args.skip_publish:
        profile = materialize(profiles(owned, games), "profiles")
        summaries = {
            name: [row.asDict() for row in frame.collect()]
            for name, frame in distributions(profile, games, positive).items()
        }
        summaries["quality"] = read("quality").first().asDict()
        publish_start = time.perf_counter()
        publish(
            output / "release.sqlite",
            games,
            profile,
            popularity_scores(train),
            itemcf,
            content,
            recommendations,
            summaries,
            rows,
            manifest,
        )
        manifest["publish_seconds"] = time.perf_counter() - publish_start
        manifest["release_bytes"] = (output / "release.sqlite").stat().st_size
    manifest["elapsed_seconds"] = time.perf_counter() - overall
    (output / "run.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master", default=load_settings().spark_master)
    parser.add_argument("--config", default="configs/experiment.toml")
    subparsers = parser.add_subparsers(dest="command", required=True)
    etl = subparsers.add_parser("preprocess")
    for flag in ("items", "games", "output"):
        etl.add_argument(f"--{flag}", required=True)
    names = subparsers.add_parser("item-names")
    names.add_argument("--items", required=True)
    names.add_argument("--output", required=True)
    names.add_argument("--owned", help="cleaned owned Parquet from the same items release")
    wikidata = subparsers.add_parser("preprocess-wikidata")
    for flag in ("records", "processed", "output"):
        wikidata.add_argument("--" + flag, required=True)
    wikidata.add_argument("--report", required=True, type=Path)
    run = subparsers.add_parser("experiment")
    prepare = subparsers.add_parser("prepare-study")
    for command in (prepare, run):
        for flag in ("processed", "spark-output", "report"):
            command.add_argument(f"--{flag}", required=True)
        command.add_argument("--mode", choices=["synthetic", "steam"], required=True)
    run.add_argument("--skip-publish", action="store_true")
    study.arguments(subparsers.add_parser("study"))
    stage2_release.arguments(subparsers.add_parser("publish-stage2"))
    args = parser.parse_args()
    with Path(args.config).open("rb") as handle:
        config = tomllib.load(handle)
    if args.master.startswith("local"):
        os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    spark = (
        SparkSession.builder.appName(f"steam-{args.command}")
        .master(args.master)
        .config("spark.sql.shuffle.partitions", config["experiment"]["shuffle_partitions"])
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")
    try:
        if args.command == "preprocess":
            preprocess(spark, args.items, args.games, args.output)
        elif args.command == "preprocess-wikidata":
            wikidata_etl.preprocess(spark, args.records, args.processed, args.output, args.report)
        elif args.command == "item-names":
            export_names(spark, args.items, args.output, args.owned)
        elif args.command == "publish-stage2":
            stage2_release.publish_frozen(spark, args)
        elif args.command == "prepare-study":
            study.prepare(spark, args, config)
        elif args.command == "study":
            study.Study(spark, args, config).run()
        else:
            experiment(spark, args, config)
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
