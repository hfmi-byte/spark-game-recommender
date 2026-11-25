"""FastAPI endpoints backed by an offline SQLite release."""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query

from game_recommender.ranking.mmr import mmr

Algorithm = Literal["popularity", "itemcf", "als_binary", "als_weighted", "content", "hybrid"]
GAME_COLUMNS = "g.title, g.genres, g.tags"


def item(row: sqlite3.Row) -> dict:
    """Serialize a game or recommendation and retain unknown metadata explicitly."""
    data = dict(row)
    for column in ("genres", "tags"):
        data[column] = json.loads(data[column]) if data.get(column) else []
    return data


def create_app(release: Path | None = None) -> FastAPI:
    app = FastAPI(title="Steam 游戏推荐与行为分析", version="0.1.0")
    path = release or Path(os.getenv("GAME_RECOMMENDER_RELEASE", "artifacts/demo/release.sqlite"))

    @contextmanager
    def database():
        if not path.is_file():
            raise HTTPException(503, "尚未发布离线数据，请先运行 Spark 实验")
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            yield db

    def section(db, name):
        return json.loads(
            db.execute("SELECT payload FROM sections WHERE id = ?", (name,)).fetchone()[0]
        )

    def popular(db, n):
        return [
            item(row)
            for row in db.execute(
                f"""SELECT p.id, p.score, {GAME_COLUMNS} FROM popular p LEFT JOIN games g USING(id)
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
                item(row)
                for row in db.execute(
                    """SELECT id, title, genres, tags FROM games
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
            row = db.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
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
            return {**item(row), "train_players": players}

    @app.get("/api/games/{game_id}/similar")
    def similar(
        game_id: str,
        method: Literal["itemcf", "content"] = "itemcf",
        n: int = Query(10, ge=1, le=100),
    ):
        with database() as db:
            return [
                item(row)
                for row in db.execute(
                    f"""SELECT r.id, r.score, r.rank, {GAME_COLUMNS}
                FROM neighbors r LEFT JOIN games g USING(id)
                WHERE r.method = ? AND r.seed = ? ORDER BY r.rank LIMIT ?""",
                    (method, game_id, n),
                )
            ]

    @app.get("/api/users")
    def users(limit: int = Query(20, ge=1, le=100)):
        with database() as db:
            return [
                row[0] for row in db.execute("SELECT id FROM users ORDER BY id LIMIT ?", (limit,))
            ]

    @app.get("/api/users/{user_id}")
    def profile(user_id: str):
        with database() as db:
            row = db.execute("SELECT payload FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "用户不存在")
            return json.loads(row[0])

    @app.get("/api/recommendations")
    def recommend(
        user_id: str,
        algorithm: Algorithm = "hybrid",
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
                    LEFT JOIN games g USING(id)
                    WHERE r.method = ? AND r.user = ? ORDER BY r.rank""",
                        (method, user_id),
                    )
                ]

            fallback = None
            chosen = algorithm
            if not known:
                rows, chosen, fallback = popular(db, n), "popularity", "unknown_user"
            else:
                rows = ranked(algorithm)
                if not rows and algorithm != "popularity":
                    rows, chosen, fallback = ranked("popularity"), "popularity", "no_candidates"
            if diversify:
                pool = [{**row, "game_id": row["id"], "features": row["tags"]} for row in rows]
                result = mmr(pool, n, relevance)
                rows = [
                    {key: value for key, value in row.items() if key not in ("game_id", "features")}
                    for row in result
                ]
            return {
                "algorithm": chosen,
                "fallback": fallback,
                "items": [{**row, "rank": rank} for rank, row in enumerate(rows[:n], 1)],
            }

    @app.get("/api/popular")
    def popular_games(n: int = Query(10, ge=1, le=100)):
        with database() as db:
            return popular(db, n)

    @app.get("/api/statistics")
    def statistics():
        with database() as db:
            return {"mode": section(db, "manifest")["mode"], **section(db, "statistics")}

    @app.get("/api/experiments")
    def experiments():
        with database() as db:
            return {"manifest": section(db, "manifest"), "metrics": section(db, "metrics")}

    return app


app = create_app()
