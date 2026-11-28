"""Publish audited Wikidata fields in a separate, display-only SQLite snapshot."""

import argparse
import json
import os
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path

from game_recommender.display import coverage, read_names
from game_recommender.release import encode
from game_recommender.wikidata import FIELDS, SOURCE, STATUSES, select_targets, write_report


def verified_candidates(source, names, collection, spark_report):
    selected = select_targets(source, names, collection["target_limit"])
    if (
        collection["appids"] != selected
        or collection["target_count"] != len(selected)
        or collection["positive"] != {gid: names[gid]["positive"] for gid in selected}
    ):
        raise ValueError("collection does not match the target population of the source snapshot")
    audit = json.loads((spark_report / "audit.json").read_text(encoding="utf-8"))
    with (spark_report / "candidates.jsonl").open(encoding="utf-8") as lines:
        rows = [json.loads(line) for line in lines]
    if len(rows) != len(selected) or {row["appid"] for row in rows} != set(selected):
        raise ValueError("Spark output does not match the collection selection")
    counts = Counter(row["status"] for row in rows)
    statuses = {status: counts[status] for status in STATUSES}
    if (
        set(counts) - set(STATUSES)
        or statuses != collection["statuses"]
        or statuses != audit["statuses"]
        or len(rows) != audit["candidate_rows"]
    ):
        raise ValueError("Spark audit and collection statuses disagree")
    for row in rows:
        original = names[row["appid"]]
        if (
            row["source"] != SOURCE
            or row["historical_metadata"] is not False
            or (row["owners"], row["positive"]) != (original["owners"], original["positive"])
            or (row["status"] == "matched" and len(row["qids"]) != 1)
        ):
            raise ValueError(f"incompatible Spark campaign row: {row['appid']}")
    return rows, audit


def add_display_layer(db, names, rows):
    history = {
        gid: (title, json.loads(genres), json.loads(tags))
        for gid, title, genres, tags in db.execute("SELECT id,title,genres,tags FROM games")
    }
    catalog = dict(history)
    metadata = set(history)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='display_games'").fetchone():
        for gid, title, genres, tags, store in db.execute(
            "SELECT id,title,genres,tags,store_record FROM display_games"
        ):
            catalog[gid] = (title, json.loads(genres), json.loads(tags))
            if store and json.loads(store):
                metadata.add(gid)
    before = coverage(names, catalog, metadata)
    original = coverage(names, history, history.keys())
    db.execute("""CREATE TABLE wikidata_games (
        id TEXT PRIMARY KEY, qid TEXT NOT NULL, title TEXT, genres TEXT,
        release_dates TEXT NOT NULL, developers TEXT NOT NULL
    )""")
    added = Counter()
    new_games = 0
    for row in rows:
        if row["status"] != "matched":
            continue
        gid = row["appid"]
        title, genres, tags = catalog.get(gid, (None, [], []))
        new_title = row["title"] if not title or not title.strip() else None
        new_genres = row["genres"] if not genres else []
        fields = {
            "title": new_title,
            "genres": new_genres,
            "release_dates": row["release_dates"],
            "developers": row["developers"],
        }
        added.update(key for key, value in fields.items() if value)
        if any(fields.values()):
            new_games += gid not in metadata
            metadata.add(gid)
        catalog[gid] = (new_title or title, new_genres or genres, tags)
        # A QID is preserved as provenance even when its descriptive fields are empty.
        db.execute(
            "INSERT INTO wikidata_games VALUES (?,?,?,?,?,?)",
            (
                gid,
                row["qids"][0],
                new_title,
                encode(new_genres) if new_genres else None,
                encode(fields["release_dates"]),
                encode(fields["developers"]),
            ),
        )
    genre_counts = Counter(genre for _, genres, _ in catalog.values() for genre in genres)
    quality = {
        "training_catalog": original,
        "display": {"before": before, "after": coverage(names, catalog, metadata)},
        "new_metadata_games": new_games,
        "new_fields_total": sum(added.values()),
        "new_fields": {key: added[key] for key in ("title", *FIELDS)},
    }
    return quality, [
        {"genre": genre, "count": count}
        for genre, count in sorted(genre_counts.items(), key=lambda entry: (-entry[1], entry[0]))[
            :30
        ]
    ]


def publish(
    source: Path,
    destination: Path,
    names_path: Path,
    collection_path: Path,
    spark_report: Path,
    report_dir: Path,
) -> dict:
    """Validate campaign provenance, copy the source, then publish a new file exclusively."""
    if destination.exists():
        raise FileExistsError(destination)
    if report_dir.exists():
        raise FileExistsError(report_dir)
    names = read_names(names_path)
    collection = json.loads(collection_path.read_text(encoding="utf-8"))
    if collection["source"] != SOURCE:
        raise ValueError("expected a Wikidata collection report")
    rows, audit = verified_candidates(source, names, collection, spark_report)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=destination.parent, suffix=".sqlite")
    os.close(fd)
    try:
        with (
            closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original,
            closing(sqlite3.connect(temp)) as db,
            db,
        ):
            original.backup(db)
            statistics = db.execute("SELECT payload FROM sections WHERE id='statistics'").fetchone()
            quality = json.loads(statistics[0])["quality"]
            if any(
                audit[key] != quality[key]
                for key in ("games", "owned_count", "positive_count", "metadata_matches")
            ):
                raise ValueError("Spark inputs differ from the published Steam population")
            result, genres = add_display_layer(db, names, rows)
            report = {**collection, **result, "spark_audit": audit}
            db.execute(
                "INSERT INTO sections VALUES (?,?)",
                ("wikidata", encode({"report": report, "genres": genres})),
            )
        report_dir.mkdir(parents=True, exist_ok=False)
        write_report(report_dir, "enrichment", report)
        os.link(temp, destination)
        return report
    finally:
        Path(temp).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("source", "out", "names", "collection", "spark-report", "report"):
        parser.add_argument("--" + flag, required=True, type=Path)
    args = parser.parse_args()
    report = publish(
        args.source, args.out, args.names, args.collection, args.spark_report, args.report
    )
    print(encode(report))


if __name__ == "__main__":
    main()
