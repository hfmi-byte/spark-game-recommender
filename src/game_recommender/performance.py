"""Import a fixed Spark benchmark campaign into a new read-only serving snapshot."""

import argparse
import hashlib
import json
import math
import os
import sqlite3
import tempfile
import tomllib
from contextlib import closing
from pathlib import Path
from statistics import mean, stdev

from game_recommender.release import encode

TIMINGS = ("itemcf_seconds", "als_seconds")
SECTION = "cluster_performance"


def worker_cores(distribution: dict) -> dict[str, int]:
    """Extract per-host assigned cores from a distribution keyed by Worker host."""
    if not isinstance(distribution, dict) or not distribution:
        raise ValueError("distribution must contain assigned cores by host")
    result = {}
    for host, assignment in distribution.items():
        if not host.strip() or type(assignment) is not int or assignment <= 0:
            raise ValueError(f"invalid assigned cores in distribution for {host!r}")
        result[host] = assignment
    return result


def read_runs(paths: list[Path], campaign: dict) -> list[dict]:
    """Validate and retain every record, including extra fields from the recorder."""
    by_resource = {
        (group["nodes"], group["cores"]): name for name, group in campaign["groups"].items()
    }
    seen = set()
    runs = []
    for path in paths:
        try:
            data = path.read_bytes()
            record = json.loads(data)
            if not isinstance(record, dict):
                raise ValueError("expected one JSON object")
            for key in ("run_id", "application_id"):
                value = record[key]
                if not isinstance(value, str) or not value.strip() or (key, value) in seen:
                    raise ValueError(f"invalid or duplicate {key}")
                seen.add((key, value))
            nodes, cores = record["nodes"], record["cores"]
            if (
                type(nodes) is not int
                or type(cores) is not int
                or (nodes, cores) not in by_resource
            ):
                raise ValueError("unknown nodes/cores group")
            group = by_resource[nodes, cores]
            assigned = worker_cores(record["distribution"])
            if (
                len(assigned) != nodes
                or sum(assigned.values()) != cores
                or max(assigned.values()) > campaign["environment"]["worker_cores"]
            ):
                raise ValueError("Worker distribution disagrees with total nodes/cores or capacity")
            for key, expected in campaign["output_counts"].items():
                if type(record[key]) is not int or record[key] != expected:
                    raise ValueError(f"{key} differs from reference output count {expected}")
            for key in TIMINGS:
                value = record[key]
                if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                    raise ValueError(f"{key} must be a finite positive duration")
            encode(record)  # Reject non-JSON numeric constants even in supplemental fields.
        except (ValueError, KeyError, OverflowError) as exc:
            raise ValueError(f"{path}: {exc}") from exc
        runs.append(
            {
                "group": group,
                "worker_cores": assigned,
                "file": path.name,
                "sha256": hashlib.sha256(data).hexdigest(),
                "record": record,
            }
        )
    for name, group in campaign["groups"].items():
        count = sum(run["group"] == name for run in runs)
        if count != group["repeats"]:
            raise ValueError(f"group {name}: expected {group['repeats']} records, found {count}")
    return sorted(runs, key=lambda run: (run["group"], run["record"]["run_id"]))


def build_report(records: Path, campaign: dict) -> dict:
    """Compute all measured summaries from raw records with group A as the baseline."""
    groups = campaign["groups"]
    runs = read_runs(sorted(records.glob("*.json")), campaign)
    baseline = {
        timing: mean(run["record"][timing] for run in runs if run["group"] == "A")
        for timing in TIMINGS
    }
    summaries = []
    for name, group in groups.items():
        workload = {}
        for timing in TIMINGS:
            values = [run["record"][timing] for run in runs if run["group"] == name]
            average = mean(values)
            speedup = baseline[timing] / average
            workload[timing.removesuffix("_seconds")] = {
                "mean_seconds": average,
                "sample_sd_seconds": stdev(values),
                "speedup": speedup,
                "efficiency": speedup / (group["cores"] / groups["A"]["cores"]),
                "time_reduction": 1 - average / baseline[timing],
            }
        layouts = {
            tuple(sorted(run["worker_cores"].values())) for run in runs if run["group"] == name
        }
        summaries.append(
            {
                "group": name,
                **group,
                "core_layouts": [list(layout) for layout in sorted(layouts)],
                "workloads": workload,
            }
        )
    return {
        "schema_version": 2,
        "baseline": "A",
        **{key: campaign[key] for key in ("environment", "itemcf", "als", "output_counts")},
        "groups": summaries,
        "runs": runs,
    }


def publish(source: Path, destination: Path, report: dict) -> None:
    """Copy the entire source SQLite and publish exclusively after commit."""
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        dir=destination.parent, prefix=".performance-", suffix=".sqlite"
    )
    os.close(fd)
    try:
        with (
            closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original,
            closing(sqlite3.connect(temporary)) as db,
            db,
        ):
            original.backup(db)
            if not db.execute("SELECT 1 FROM sections WHERE id='manifest'").fetchone():
                raise ValueError("source is missing the serving snapshot manifest")
            db.execute("INSERT INTO sections VALUES (?,?)", (SECTION, encode(report)))
        os.link(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--records", required=True, type=Path)
    parser.add_argument("--config", type=Path, default=Path("configs/cluster-performance.toml"))
    args = parser.parse_args()
    with args.config.open("rb") as config:
        report = build_report(args.records, tomllib.load(config))
    publish(args.source, args.out, report)
    print(f"Published {len(report['runs'])} benchmark records to {args.out}")


if __name__ == "__main__":
    main()
