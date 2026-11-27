from dataclasses import dataclass

import pytest

from game_recommender.ranking.mmr import mmr
from game_recommender.release import publish


def test_mmr_changes_redundant_second_choice():
    pool = [
        {"game_id": "a", "features": ["x"], "score": 1.0},
        {"game_id": "b", "features": ["x"], "score": 0.9},
        {"game_id": "c", "features": ["y"], "score": 0.5},
    ]
    assert [row["game_id"] for row in mmr(pool, 2, 1)] == ["a", "b"]
    assert [row["game_id"] for row in mmr(pool, 2, 0)] == ["a", "c"]
    assert mmr([], 2, 0.6) == []


@dataclass
class Frame:
    rows: list

    def toLocalIterator(self):
        return iter(self.rows)


class Row(dict):
    def __getattr__(self, field):
        return self[field]

    def asDict(self, recursive=False):
        return dict(self)


def test_api_reads_release_and_falls_back(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from game_recommender.api.app import create_app

    path = tmp_path / "release.sqlite"
    client = TestClient(create_app(path))
    assert client.get("/api/health").json()["status"] == "awaiting_release"
    assert client.get("/api/statistics").status_code == 503
    publish(
        path,
        Frame([Row(game_id="a", title="Demo", genres=["rpg"], tags=["solo"])]),
        Frame([Row(user_id="u", owned=1)]),
        Frame([Row(game_id="a", score=3)]),
        Frame([]),
        Frame([]),
        {"popularity": Frame([Row(user_id="u", game_id="a", rank=1, score=3)])},
        {"quality": {"users": 1}},
        [],
        {"mode": "synthetic"},
    )
    assert client.get("/api/health").json() == {"status": "ready", "mode": "synthetic"}
    assert client.get("/api/games?q=demo").json()[0]["id"] == "a"
    assert client.get("/api/games/missing").status_code == 404
    assert client.get("/api/users?q=U").json() == ["u"]
    assert client.get("/api/users?q=absent").json() == []
    assert client.get("/api/users?sample=true").json() == ["u"]
    assert client.get("/api/performance").json() == {"schema_version": 1, "runs": []}
    assert client.get("/api/users/u").json()["owned"] == 1
    assert client.get("/api/users/missing").status_code == 404
    assert client.get("/api/recommendations?user_id=u&n=0").status_code == 422
    assert client.get("/api/recommendations?user_id=u").json()["fallback"] == "no_candidates"
    response = client.get("/api/recommendations?user_id=missing&diversify=true").json()
    assert response["fallback"] == "unknown_user"
    assert response["items"][0]["id"] == "a"
    assert client.get("/api/statistics").json()["quality"]["users"] == 1
    assert client.get("/api/experiments").json()["metrics"] == []


def test_missing_tag_policy_does_not_reward_unknown_similarity():
    pool = [
        {"game_id": "a", "features": ["x"], "score": 1.0},
        {"game_id": "b", "features": [], "score": 0.9},
        {"game_id": "c", "features": ["y"], "score": 0.5},
    ]
    assert mmr(pool, 2, 0)[1]["game_id"] == "b"
    assert mmr(pool, 2, 0, missing_similarity=0.5)[1]["game_id"] == "c"


def test_offline_display_snapshot_preserves_experiment(tmp_path):
    import hashlib
    import json
    import sqlite3
    from contextlib import closing

    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from game_recommender.api.app import create_app
    from game_recommender.display import update
    from game_recommender.steam_store import enrich

    src, dst = tmp_path / "base.sqlite", tmp_path / "new.sqlite"
    title = "The Elder Scrolls V: Skyrim"
    quality = {"users": 1, "games": 2, "owned_count": 3, "positive_count": 3, "metadata_matches": 1}
    # Small, mocked historical and store records. No network IO.
    publish(
        src,
        Frame([Row(game_id="1", title="A", genres=["art &amp;amp; design"], tags=["solo"])]),
        Frame([Row(user_id="u", played=3475, history=[{"id": "72850", "title": None}])]),
        Frame([Row(game_id="72850", score=2)]),
        Frame([]),
        Frame([]),
        {"hybrid": Frame([Row(user_id="u", game_id="72850", rank=1, score=0.5)])},
        {"quality": quality},
        [{"recall": 0.5}],
        {"mode": "steam"},
    )
    names = tmp_path / "names.jsonl"
    names.write_text(
        "\n".join(
            map(
                json.dumps,
                [
                    {"game_id": "1", "owners": 1, "positive": 1},
                    {
                        "game_id": "72850",
                        "owners": 2,
                        "positive": 2,
                        "aliases": [{"name": title, "users": 2}],
                    },
                ],
            )
        )
    )
    original_hash = hashlib.sha256(src.read_bytes()).digest()

    def lookup(gid, interval, retries):
        assert gid == "72850"
        return {
            "appid": gid,
            "source": "steam_store_appdetails",
            "status": "ok",
            "name": "Mock current store name",
            "genres": ["Mock RPG"],
            "fetched_at": "2026-01-01",
        }

    cache = tmp_path / "cache"
    assert enrich(src, names, cache, 1, 2, 1, lookup)["queried"] == 1
    assert enrich(src, names, cache, 1, 2, 1, lookup)["cached"] == 1
    report = update(src, dst, names, cache)
    assert hashlib.sha256(src.read_bytes()).digest() == original_hash
    assert report["before"]["positive_interactions"]["metadata_rate"] == pytest.approx(1 / 3)
    assert report["after"]["positive_interactions"]["name_rate"] == 1
    assert report["after"]["positive_interactions"]["metadata_rate"] == 1
    assert report["after"]["positive_interactions"]["tags_rate"] == pytest.approx(1 / 3)
    assert report["before"]["owned_games"]["name_rate"] == 0.5
    with pytest.raises(FileExistsError):
        update(src, dst, names)
    with closing(sqlite3.connect(src)) as a, closing(sqlite3.connect(dst)) as b:
        for table in ("games", "users", "popular", "neighbors", "recs"):
            assert list(a.execute(f"SELECT * FROM {table}")) == list(
                b.execute(f"SELECT * FROM {table}")
            )
    client = TestClient(create_app(dst))
    for path in ("popular", "games?q=Skyrim"):
        assert client.get("/api/" + path).json()[0]["title"] == title
    detail = client.get("/api/games/72850").json()
    assert (detail["title_source"], detail["genre_source"]) == (
        "items.item_name",
        "steam_store_appdetails",
    )
    assert client.get("/api/users/u").json()["history"][0]["title"] == title
    rec = client.get("/api/recommendations?user_id=u&diversify=true").json()["items"][0]
    assert (rec["title"], rec["score"], rec["tags"]) == (title, 0.5, [])
    stats = client.get("/api/statistics").json()
    assert stats["games_per_user_ranges"][-1] == {"label": "1280+", "count": 1}
    assert {"genre": "art & design", "count": 1} in stats["genres"]
    assert stats["quality"] == quality
    assert client.get("/api/experiments").json()["metrics"] == [{"recall": 0.5}]


def test_store_retries_with_rate_limit_and_validates_id():
    import io
    import json
    from urllib.error import HTTPError

    from game_recommender.steam_store import fetch

    delays = []
    calls = []

    def opener(req, timeout):
        calls.append(req.full_url)
        if len(calls) == 1:
            raise HTTPError(req.full_url, 429, "slow down", {"Retry-After": "4"}, None)
        return io.BytesIO(
            json.dumps(
                {
                    "72850": {
                        "success": True,
                        "data": {"steam_appid": 72850, "name": "test", "genres": []},
                    }
                }
            ).encode()
        )

    record = fetch("72850", 2, 2, opener, delays.append)
    assert delays == [2, 4, 2]
    assert record["appid"] == "72850" and record["status"] == "ok"
    assert record["url"] == calls[-1] and record["fetched_at"]
    with pytest.raises(ValueError):
        fetch(
            "72850",
            2,
            0,
            lambda *a, **k: io.BytesIO(
                b'{"72850":{"success":true,"data":{"steam_appid":1,"name":"other"}}}'
            ),
            delays.append,
        )
