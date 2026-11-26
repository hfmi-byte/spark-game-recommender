"""Combine validation reports from the same immutable dataset and evaluation cut-off."""

import argparse
import csv
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, nargs="+", help="study metrics.json files")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = [
        {**row, "report": str(path.parent)}
        for path in args.report
        for row in json.loads(path.read_text())
    ]
    if not rows or len({(r["identity"], r["k"]) for r in rows}) != 1:
        parser.error("expected comparable non-empty study reports")
    if any(r["split"] != "validation" for r in rows):
        parser.error("selection summaries accept validation rows only")
    args.out.mkdir(parents=True, exist_ok=False)
    rows.sort(key=lambda r: (r["ndcg"] is None, -(r["ndcg"] or 0), -(r["recall"] or 0)))
    (args.out / "validation.json").write_text(json.dumps(rows, indent=2))
    with (args.out / "validation.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=list(dict.fromkeys(key for row in rows for key in row))
        )
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
