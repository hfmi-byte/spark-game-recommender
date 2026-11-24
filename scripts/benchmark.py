"""Repeat an identical Spark ETL workload and summarize process timings."""

import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--items", required=True)
    parser.add_argument("--games", required=True)
    parser.add_argument("--output-root", required=True)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--config", default="configs/experiment.toml")
    parser.add_argument(
        "--profile",
        action="append",
        required=True,
        help="NAME=MASTER, e.g. baseline=local[1]; repeat to compare configurations",
    )
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--records", required=True, type=int, help="number of input records")
    parser.add_argument("--launcher", help="use Spark submit wrapper in place of python -m")
    args = parser.parse_args()
    if args.repeats < 1 or args.records < 1:
        parser.error("repeats and records must be positive")
    profiles = [profile.partition("=") for profile in args.profile]
    if any(not name or not master for name, _, master in profiles):
        parser.error("each profile must be NAME=MASTER")
    if len({name for name, _, _ in profiles}) != len(profiles):
        parser.error("profile names must be unique")
    launcher = [args.launcher] if args.launcher else [sys.executable, "-m", "game_recommender.cli"]
    results = []
    for name, _, master in profiles:
        durations = []
        for _ in range(args.repeats):
            destination = f"{args.output_root.rstrip('/')}/{uuid4().hex}"
            command = [
                *launcher,
                "--master",
                master,
                "--config",
                args.config,
                "preprocess",
                "--items",
                args.items,
                "--games",
                args.games,
                "--output",
                destination,
            ]
            start = time.perf_counter()
            subprocess.run(command, check=True)
            durations.append(time.perf_counter() - start)
        median = statistics.median(durations)
        baseline = results[0]["median_seconds"] if results else median
        results.append(
            {
                "name": name,
                "master": master,
                "seconds": durations,
                "median_seconds": median,
                "records_per_second": args.records / median,
                "speedup": baseline / median,
            }
        )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(
            {
                "workload": "preprocess including JVM startup and Parquet writes",
                "items": args.items,
                "games": args.games,
                "config": args.config,
                "records": args.records,
                "baseline": results[0]["name"],
                "profiles": results,
            },
            indent=2,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
