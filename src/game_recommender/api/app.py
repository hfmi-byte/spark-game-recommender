"""FastAPI endpoints backed by an offline SQLite release."""

import json
import os
import random
import sqlite3
from contextlib import closing, contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query

from game_recommender.display import activity_ranges, display_text
from game_recommender.ranking.mmr import mmr

Algorithm = Literal[
    "popularity", "itemcf", "als_binary", "als_weighted", "content", "hybrid", "mmr"
]
GAME_COLUMNS = "g.title, g.genres, g.tags, g.title_source, g.genre_source, g.store_date"


def item(row: sqlite3.Row) -> dict:
    """Serialize a game or recommendation and retain unknown metadata explicitly."""
    data = dict(row)
    for column in ("genres", "tags"):
        data[column] = json.loads(data[column]) if data.get(column) else []
    return data


def visible(row: dict) -> dict:
    """Decode display strings after ranking so MMR still sees the historical tag vocabulary."""
    return {
        **row,
        "title": display_text(row["title"]) if row.get("title") else None,
        "tags": [display_text(tag) for tag in row.get("tags", [])],
        "genres": [display_text(genre) for genre in row.get("genres", [])],
    }


def create_app(release: Path | None = None) -> FastAPI:
    app = FastAPI(title="Steam 游戏推荐与行为分析", version="0.1.0")
    path = release or Path(os.getenv("GAME_RECOMMENDER_RELEASE", "artifacts/demo/release.sqlite"))

    @contextmanager
    def database():
        if not path.is_file():
            raise HTTPException(503, "尚未发布离线数据，请先运行 Spark 实验")
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            enhanced = db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='display_games'"
            ).fetchone()
            if enhanced:
                projection = """SELECT id,title,genres,tags,title_source,genre_source,
                    json_extract(store_record,'$.fetched_at') AS store_date FROM display_games"""
            else:
                projection = """SELECT *, CASE WHEN length(trim(title))>0 THEN 'steam_games' END
                    AS title_source, 'steam_games' AS genre_source, NULL AS store_date FROM games"""
            external = db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='wikidata_games'"
            ).fetchone()
            if external:
                db.execute("CREATE TEMP VIEW base_catalog AS " + projection)
                projection = """SELECT g.id, coalesce(w.title,g.title) AS title,
                    coalesce(w.genres,g.genres) AS genres, g.tags,
                    CASE WHEN w.title IS NULL THEN g.title_source ELSE 'wikidata' END
                        AS title_source,
                    CASE WHEN w.genres IS NULL THEN g.genre_source ELSE 'wikidata' END
                        AS genre_source,
                    g.store_date FROM base_catalog g LEFT JOIN wikidata_games w USING(id)
                    UNION ALL
                    SELECT id,title,genres,'[]',
                        CASE WHEN title IS NOT NULL THEN 'wikidata' END,
                        CASE WHEN genres IS NOT NULL THEN 'wikidata' END,NULL FROM wikidata_games
                    WHERE NOT EXISTS (SELECT 1 FROM base_catalog g WHERE g.id=wikidata_games.id)
                """
            db.execute("CREATE TEMP VIEW catalog AS " + projection)
            yield db

    @lru_cache(maxsize=1)
    def legacy_ranges(snapshot_version):
        with database() as db:
            return activity_ranges(db)

    def section(db, name):
        return json.loads(
            db.execute("SELECT payload FROM sections WHERE id = ?", (name,)).fetchone()[0]
        )

    def popular(db, n):
        return [
            item(row)
            for row in db.execute(
                f"""SELECT p.id, p.score, {GAME_COLUMNS} FROM popular p
            LEFT JOIN catalog g USING(id)
            ORDER BY p.score DESC, p.id LIMIT ?""",
                (n,),
            )
        ]

    @app.get("/api/health")
    def health():
        if not path.is_file():
            return {"status": "awaiting_release", "mode": None}
        with database() as db:
            return {"status": "ready", "mode": section(db, "manifest")["mode"]}

    @app.get("/api/games")
    def search(q: str = Query("", max_length=100), limit: int = Query(20, ge=1, le=100)):
        with database() as db:
            return [
                visible(item(row))
                for row in db.execute(
                    """SELECT * FROM catalog
                WHERE id = ? OR instr(lower(coalesce(title, '')), lower(?)) > 0
                OR ? = '' ORDER BY id LIMIT ?""",
                    (q, q, q, limit),
                )
            ]

    @app.get("/api/games/{game_id}")
    def game(game_id: str):
        with database() as db:
            popularity = db.execute("SELECT score FROM popular WHERE id = ?", (game_id,)).fetchone()
            players = popularity[0] if popularity else 0
            row = db.execute("SELECT * FROM catalog WHERE id = ?", (game_id,)).fetchone()
            if row is None:
                if popularity is None:
                    raise HTTPException(404, "游戏不存在")
                return {
                    "id": game_id,
                    "title": None,
                    "genres": [],
                    "tags": [],
                    "train_players": players,
                }
            detail = {**visible(item(row)), "train_players": players}
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='wikidata_games'").fetchone():
                evidence = db.execute(
                    "SELECT qid,release_dates,developers FROM wikidata_games WHERE id=?", (game_id,)
                ).fetchone()
                if evidence:
                    detail["wikidata"] = {
                        "qid": evidence["qid"],
                        "release_dates": json.loads(evidence["release_dates"]),
                        "developers": json.loads(evidence["developers"]),
                    }
            return detail

    @app.get("/api/games/{game_id}/similar")
    def similar(
        game_id: str,
        method: Literal["itemcf", "content"] = "itemcf",
        n: int = Query(10, ge=1, le=100),
    ):
        with database() as db:
            return [
                visible(item(row))
                for row in db.execute(
                    f"""SELECT r.id, r.score, r.rank, {GAME_COLUMNS}
                FROM neighbors r LEFT JOIN catalog g USING(id)
                WHERE r.method = ? AND r.seed = ? ORDER BY r.rank LIMIT ?""",
                    (method, game_id, n),
                )
            ]

    @app.get("/api/users")
    def users(
        limit: int = Query(20, ge=1, le=100),
        q: str = Query("", max_length=100),
        sample: bool = False,
    ):
        with database() as db:
            if sample:
                total = db.execute("SELECT count(*) FROM users").fetchone()[0]
                if not total:
                    return []
                return [
                    db.execute(
                        "SELECT id FROM users ORDER BY id LIMIT 1 OFFSET ?",
                        (random.randrange(total),),
                    ).fetchone()[0]
                ]
            return [
                row[0]
                for row in db.execute(
                    "SELECT id FROM users WHERE instr(lower(id),lower(?))>0 ORDER BY id LIMIT ?",
                    (q, limit),
                )
            ]

    @app.get("/api/users/{user_id}")
    def profile(user_id: str):
        with database() as db:
            row = db.execute("SELECT payload FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "用户不存在")
            profile = json.loads(row[0])
            for pref in profile.get("genres") or []:
                pref["genre"] = display_text(pref["genre"])
            history = profile.get("history") or []
            if history:
                slots = ",".join("?" for _ in history)
                names = dict(
                    db.execute(
                        f"SELECT id,title FROM catalog WHERE id IN ({slots})",
                        [game["id"] for game in history],
                    )
                )
                for game in history:
                    title = names.get(game["id"]) or game.get("title")
                    game["title"] = display_text(title) if title else None
            return profile

    @app.get("/api/recommendations")
    def recommend(
        user_id: str,
        algorithm: Algorithm | None = None,
        n: int = Query(10, ge=1, le=100),
        diversify: bool = False,
        relevance: float = Query(0.6, ge=0, le=1),
    ):
        with database() as db:
            known = db.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone()

            def ranked(method):
                return [
                    item(row)
                    for row in db.execute(
                        f"""SELECT r.id, r.score, r.rank, {GAME_COLUMNS} FROM recs r
                    LEFT JOIN catalog g USING(id)
                    WHERE r.method = ? AND r.user = ? ORDER BY r.rank""",
                        (method, user_id),
                    )
                ]

            fallback = None
            entry = db.execute("SELECT payload FROM sections WHERE id='stage2'").fetchone()
            release = json.loads(entry[0]) if entry else None
            requested = algorithm or (release["default"] if release else "hybrid")
            if requested == "mmr" and not release:
                raise HTTPException(422, "此快照没有第二阶段冻结候选")
            frozen = release["candidates"]["mmr"]["params"] if release else {}
            reuse_frozen = (
                requested == "mmr" and relevance == frozen["lambda"] and n <= release["k"]
            )
            adjust = diversify and not reuse_frozen
            chosen = "hybrid" if adjust and requested == "mmr" else requested
            if not known:
                rows, chosen, fallback = popular(db, n), "popularity", "unknown_user"
            else:
                rows = ranked(chosen)
                if not rows and chosen != "popularity":
                    rows, chosen, fallback = ranked("popularity"), "popularity", "no_candidates"
            if adjust:
                pool = [{**row, "game_id": row["id"], "features": row["tags"]} for row in rows]
                missing = frozen.get("missing_similarity", 0)
                result = mmr(pool, n, relevance, missing_similarity=missing)
                rows = [
                    {key: value for key, value in row.items() if key not in ("game_id", "features")}
                    for row in result
                ]
            return {
                "algorithm": chosen,
                "context": "offline_holdout",
                "ranking": "adjusted_mmr"
                if adjust
                else "frozen_mmr"
                if chosen == "mmr"
                else "stored",
                "fallback": fallback,
                "items": [{**visible(row), "rank": rank} for rank, row in enumerate(rows[:n], 1)],
            }

    @app.get("/api/popular")
    def popular_games(n: int = Query(10, ge=1, le=100)):
        with database() as db:
            return [visible(row) for row in popular(db, n)]

    @app.get("/api/statistics")
    def statistics():
        with database() as db:
            stats = section(db, "statistics")
            for group, keys in (
                ("genres", ("genre",)),
                ("tags", ("tag",)),
                ("genre_pairs", ("left", "right")),
            ):
                for row in stats.get(group, []):
                    for key in keys:
                        row[key] = display_text(row[key])
            extra = db.execute("SELECT payload FROM sections WHERE id='display'").fetchone()
            if extra:
                layer = json.loads(extra[0])
                stats.update(
                    genres=layer["genres"],
                    games_per_user_ranges=layer["games_per_user_ranges"],
                    display_coverage=layer["coverage"],
                )
            elif "games_per_user" in stats:
                stat = path.stat()
                stats["games_per_user_ranges"] = legacy_ranges((stat.st_ino, stat.st_mtime_ns))
            external = db.execute("SELECT payload FROM sections WHERE id='wikidata'").fetchone()
            if external:
                layer = json.loads(external[0])
                previous = stats.get("display_coverage", {})
                stats.update(
                    genres=layer["genres"],
                    display_coverage={
                        **previous,
                        "before": previous.get("before", layer["report"]["training_catalog"]),
                        "after": layer["report"]["display"]["after"],
                    },
                )
            return {"mode": section(db, "manifest")["mode"], **stats}

    @app.get("/api/performance")
    def performance():
        """Read separately published multi-node measurements when present in the snapshot."""
        with database() as db:
            row = db.execute(
                "SELECT payload FROM sections WHERE id='cluster_performance'"
            ).fetchone()
            return json.loads(row[0]) if row else {"schema_version": 1, "runs": []}

    @app.get("/api/experiments")
    def experiments():
        with database() as db:
            result = {"manifest": section(db, "manifest"), "metrics": section(db, "metrics")}
            if db.execute("SELECT 1 FROM sections WHERE id='stage2'").fetchone():
                result["stage2"] = section(db, "stage2")
                result["metrics"] = [
                    *({**r, "stage": 1} for r in result["metrics"]),
                    *section(db, "stage2_metrics"),
                ]
            return result

    return app


app = create_app()
