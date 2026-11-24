"""Render experiment metrics to a report-ready PNG."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metrics", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--split", choices=["validation", "test"], default="test")
    args = parser.parse_args()
    rows = [row for row in json.loads(args.metrics.read_text()) if row["split"] == args.split]
    if not rows:
        parser.error("no metric rows for the requested split")
    manifest = json.loads(args.metrics.with_name("run.json").read_text())
    fig, axes = plt.subplots(2, 2, figsize=(11, 7), layout="constrained")
    for axis, key in zip(axes.flat, ("recall", "ndcg", "coverage", "ild"), strict=True):
        eligible = [row for row in rows if row[key] is not None]
        axis.barh(
            [row["algorithm"] for row in eligible], [row[key] for row in eligible], color="#187b71"
        )
        axis.set_xlim(0, 1)
        axis.invert_yaxis()
        axis.set_title(key.upper())
    fig.suptitle(f"{manifest['mode'].upper()} | {args.split} split | K={rows[0]['k']}")
    fig.savefig(args.output, dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    main()
