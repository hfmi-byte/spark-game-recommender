"""Publish a local indexed SQLite snapshot from offline Spark frames."""

import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def publish(
    path: Path,
    games,
    profiles,
    popularity,
    itemcf,
    content,
    recommendations: dict,
    statistics: dict,
    metrics: list,
    manifest: dict,
) -> None:
    """Stream Spark rows into a snapshot and atomically replace the published file."""
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".release-", suffix=".sqlite")
    os.close(fd)
    try:
        with closing(sqlite3.connect(temporary)) as db, db:
            db.executescript("""
                CREATE TABLE games (id TEXT PRIMARY KEY, title TEXT, genres TEXT, tags TEXT);
                CREATE TABLE users (id TEXT PRIMARY KEY, payload TEXT);
                CREATE TABLE popular (id TEXT PRIMARY KEY, score INTEGER);
                CREATE INDEX popular_order ON popular(score DESC, id);
                CREATE TABLE neighbors (
                    method TEXT, seed TEXT, rank INTEGER, id TEXT, score REAL,
                    PRIMARY KEY(method, seed, rank)
                );
                CREATE TABLE recs (
                    method TEXT, user TEXT, rank INTEGER, id TEXT, score REAL,
                    PRIMARY KEY(method, user, rank)
                );
                CREATE TABLE sections (id TEXT PRIMARY KEY, payload TEXT);
            """)
            db.executemany(
                "INSERT INTO games VALUES (?,?,?,?)",
                (
                    (row.game_id, row.title, encode(row.genres), encode(row.tags))
                    for row in games.toLocalIterator()
                ),
            )
            db.executemany(
                "INSERT INTO users VALUES (?,?)",
                (
                    (row.user_id, encode(row.asDict(recursive=True)))
                    for row in profiles.toLocalIterator()
                ),
            )
            db.executemany(
                "INSERT INTO popular VALUES (?,?)",
                ((row.game_id, row.score) for row in popularity.toLocalIterator()),
            )
            for method, frame in (("itemcf", itemcf), ("content", content)):
                db.executemany(
                    "INSERT INTO neighbors VALUES (?,?,?,?,?)",
                    (
                        (method, row.seed_game, row.rank, row.game_id, row.score)
                        for row in frame.toLocalIterator()
                    ),
                )
            for method, frame in recommendations.items():
                db.executemany(
                    "INSERT INTO recs VALUES (?,?,?,?,?)",
                    (
                        (method, row.user_id, row.rank, row.game_id, row.score)
                        for row in frame.toLocalIterator()
                    ),
                )
            db.executemany(
                "INSERT INTO sections VALUES (?,?)",
                (
                    (name, encode(payload))
                    for name, payload in (
                        ("manifest", manifest),
                        ("statistics", statistics),
                        ("metrics", metrics),
                    )
                ),
            )
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
