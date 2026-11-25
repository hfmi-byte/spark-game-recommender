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
