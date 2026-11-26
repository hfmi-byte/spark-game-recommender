"""Build a new read-only serving snapshot from offline display evidence."""

import argparse
import html
import json
import os
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from game_recommender.release import encode


def display_text(value: str) -> str:
    """Decode HTML escaping in presentation text, including double-escaped Steam strings."""
    for _ in range(3):
        decoded = html.unescape(value)
        if decoded == value:
            break
        value = decoded
    return value


def read_names(path: Path) -> dict:
    records = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            game = row["game_id"]
            if not game or game in records or not 0 <= row["positive"] <= row["owners"]:
                raise ValueError(f"invalid or duplicate game: {game}")
            records[game] = row
    return records


def coverage(names, catalog, metadata_ids):
    result = {}
    for population in ("owned_games", "positive_interactions"):
        counts = Counter(name=0, metadata=0, tags=0, denominator=0)
        for game, record in names.items():
            weight = 1 if population == "owned_games" else record["positive"]
            title, _, tags = catalog.get(game, (None, [], []))
            counts["denominator"] += weight
            counts["name"] += weight * bool(title and title.strip())
            counts["metadata"] += weight * (game in metadata_ids)
            counts["tags"] += weight * bool(tags)
        total = counts.pop("denominator")
        result[population] = {
            "denominator": total,
            **counts,
            **{f"{key}_rate": count / total if total else None for key, count in counts.items()},
        }
    return result


def activity_ranges(db):
    """Use every profile, including zero-play users and the longest histories."""
    bounds = (0, 1, 5, 10, 20, 40, 80, 160, 320, 640, 1280)
    counts = Counter()
    for n, users in db.execute(
        "SELECT json_extract(payload,'$.played'),count(*) FROM users GROUP BY 1"
    ):
        counts[max(bound for bound in bounds if bound <= n)] += users
    return [
        {
            "label": str(lo) if hi == lo + 1 else f"{lo}–{hi - 1}" if hi else f"{lo}+",
            "count": counts[lo],
        }
        for lo, hi in zip(bounds, (*bounds[1:], None), strict=True)
    ]


def update(source: Path, destination: Path, names_path: Path, cache: Path | None = None) -> dict:
    if cache and not cache.is_dir():
        raise NotADirectoryError(cache)
    if destination.exists():
        raise FileExistsError(destination)
    names = read_names(names_path)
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

            def section(key):
                return json.loads(
                    db.execute("SELECT payload FROM sections WHERE id=?", (key,)).fetchone()[0]
                )

            quality = section("statistics")["quality"]
            if (
                len(names),
                sum(r["owners"] for r in names.values()),
                sum(r["positive"] for r in names.values()),
            ) != (quality["games"], quality["owned_count"], quality["positive_count"]):
                raise ValueError("item-name population does not match release quality counts")
            if cache and section("manifest")["mode"] != "steam":
                raise ValueError("external data requires a Steam release")
            old = {
                gid: (title, json.loads(genres), json.loads(tags))
                for gid, title, genres, tags in db.execute("SELECT id,title,genres,tags FROM games")
            }
            before = coverage(names, old, set(old))
            if before["positive_interactions"]["metadata"] != quality["metadata_matches"]:
                raise ValueError("metadata association count differs from source snapshot")
            previous_store = {}
            previous_layer = db.execute(
                "SELECT payload FROM sections WHERE id='display'"
            ).fetchone()
            if previous_layer:
                before = json.loads(previous_layer[0])["coverage"]["after"]
                previous_store = {
                    gid: json.loads(data)
                    for gid, data in db.execute(
                        "SELECT id,store_record FROM display_games WHERE store_record != 'null'"
                    )
                }
                db.execute("DROP TABLE display_games")
                db.execute("DELETE FROM sections WHERE id='display'")
            db.execute("""CREATE TABLE display_games
                (id TEXT PRIMARY KEY,title TEXT,genres TEXT,tags TEXT,title_source TEXT,
                 genre_source TEXT,aliases TEXT,store_record TEXT)""")
            metadata = set(old)
            display = {}
            genre_counts = Counter()
            for gid in sorted(set(names) | set(old)):
                title, genres, tags = old.get(gid, (None, [], []))
                aliases = names.get(gid, {}).get("aliases") or []
                store = previous_store.get(gid)
                if cache and gid.isascii() and gid.isdecimal():
                    path = cache / f"{gid}.json"
                    if path.exists():
                        entry = json.loads(path.read_text())
                        if entry["appid"] != gid or entry["source"] != "steam_store_appdetails":
                            raise ValueError(f"incompatible cache: {path}")
                        if entry["status"] == "ok":
                            store = entry
                if store:
                    metadata.add(gid)
                title_source = genre_source = None
                if title and title.strip():
                    title_source = "steam_games"
                elif aliases:
                    title, title_source = aliases[0]["name"], "items.item_name"
                elif store and store["name"]:
                    title, title_source = store["name"], "steam_store_appdetails"
                if genres:
                    genre_source = "steam_games"
                elif store and store["genres"]:
                    genres, genre_source = store["genres"], "steam_store_appdetails"
                genres = sorted({display_text(g).strip().lower() for g in genres if g.strip()})
                title = display_text(title).strip() if title else None
                genre_counts.update(genres)
                display[gid] = (title, genres, tags)
                db.execute(
                    "INSERT INTO display_games VALUES (?,?,?,?,?,?,?,?)",
                    (
                        gid,
                        title.strip() if title and title.strip() else None,
                        encode(genres),
                        encode(tags),
                        title_source,
                        genre_source,
                        encode(aliases),
                        encode(store),
                    ),
                )
            report = {
                "source_snapshot": str(source.resolve()),
                "name_index": str(names_path.resolve()),
                "updated_at": datetime.now(UTC).isoformat(),
                "before": before,
                "after": coverage(names, display, metadata),
            }
            db.execute(
                "INSERT INTO sections VALUES (?,?)",
                (
                    "display",
                    encode(
                        {
                            "coverage": report,
                            "games_per_user_ranges": activity_ranges(db),
                            "genres": [
                                {"genre": g, "count": n}
                                for g, n in sorted(
                                    genre_counts.items(), key=lambda pair: (-pair[1], pair[0])
                                )[:30]
                            ],
                        }
                    ),
                ),
            )
        os.link(temp, destination)
        return report
    finally:
        Path(temp).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("source", "out", "names"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            update(args.source, args.out, args.names, args.cache), ensure_ascii=False, indent=2
        )
    )


if __name__ == "__main__":
    main()
