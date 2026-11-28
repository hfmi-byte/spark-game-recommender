import io
import json
import sqlite3
from contextlib import closing
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from game_recommender.wikidata import collect, parse_bindings, select_targets
from game_recommender.wikidata_release import publish

AGENT = "Youpu-course/0.1 (https://github.com/hfmi-byte/spark-game-recommender)"


@pytest.fixture
def snapshot(tmp_path):
    # Six invented games and counts. Steam mode exercises the serving path without a network.
    counts = {"10": 3, "20": 8, "30": 2, "40": 2, "50": 5, "60": 0}
    quality = {"games": 6, "owned_count": 26, "positive_count": 20, "metadata_matches": 3}
    source = tmp_path / "source.sqlite"
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript("""
            CREATE TABLE sections (id TEXT PRIMARY KEY, payload TEXT);
            CREATE TABLE games (id TEXT PRIMARY KEY, title TEXT, genres TEXT, tags TEXT);
            INSERT INTO games VALUES ('10','Historical','["action"]','["old-tag"]');
            CREATE TABLE display_games (id TEXT PRIMARY KEY,title TEXT,genres TEXT,tags TEXT,
                title_source TEXT,genre_source TEXT,aliases TEXT,store_record TEXT);
            INSERT INTO display_games VALUES ('10','Historical','["action"]','["old-tag"]',
                'steam_games','steam_games','[]','null');
            INSERT INTO display_games VALUES ('20','Owned name','[]','[]',
                'items.item_name',NULL,'[]','null');
            INSERT INTO display_games VALUES ('50','Store name','["rpg"]','[]',
                'steam_store_appdetails','steam_store_appdetails','[]','{"status":"ok"}');
            CREATE TABLE popular (id TEXT PRIMARY KEY, score INTEGER);
            INSERT INTO popular VALUES ('20',4);
            CREATE TABLE recs (method TEXT, user TEXT, rank INTEGER, id TEXT, score REAL);
            INSERT INTO recs VALUES ('mmr','u',1,'20',1.0);
            CREATE TABLE neighbors (method TEXT, seed TEXT, rank INTEGER, id TEXT, score REAL);
            CREATE TABLE users (id TEXT PRIMARY KEY, payload TEXT);
            INSERT INTO users VALUES ('u','{"user_id":"u"}');
        """)
        sections = {
            "manifest": {"mode": "steam"},
            "statistics": {"quality": quality},
            "display": {
                "genres": [{"genre": "action", "count": 1}],
                "games_per_user_ranges": [],
                "coverage": {"before": {}, "after": {}},
            },
            "metrics": [{"algorithm": "legacy"}],
            "stage2": {
                "default": "mmr",
                "version": "synthetic fixture",
                "k": 10,
                "pool": 30,
                "candidates": {"mmr": {"params": {"lambda": 0.6, "missing_similarity": 1}}},
            },
            "stage2_metrics": [{"split": "validation"}] * 54 + [{"split": "test"}] * 3,
            "cluster_performance": {"schema_version": 2, "runs": list(range(15))},
        }
        db.executemany(
            "INSERT INTO sections VALUES (?,?)",
            [(key, json.dumps(value)) for key, value in sections.items()],
        )
    names = tmp_path / "names.jsonl"
    names.write_text(
        "".join(
            json.dumps({"game_id": gid, "owners": count + 1, "positive": count}) + "\n"
            for gid, count in counts.items()
        )
    )
    return source, names, quality


def binding(appid, qid, field="entity", value=None):
    row = {
        "appid": {"value": appid},
        "item": {"value": f"http://www.wikidata.org/entity/{qid}"},
        "field": {"value": field},
    }
    if value is not None:
        row["value"] = {"value": value}
    return row


class Response(io.BytesIO):
    status = 200

    def __init__(self, *rows):
        super().__init__(json.dumps({"results": {"bindings": rows}}).encode())


def test_exact_selection_and_binding_deduplication(snapshot):
    from game_recommender.display import read_names

    source, names, _ = snapshot
    assert select_targets(source, read_names(names), 3) == ["20", "50", "30"]
    title = binding("20", "Q5", "title", "Example")
    rows = parse_bindings(
        ["20", "30", "40", "50"],
        {
            "results": {
                "bindings": [
                    title,
                    title,
                    binding("30", "Q2"),
                    binding("30", "Q3"),
                    binding("50", "Q8"),
                ]
            }
        },
    )
    assert [row["status"] for row in rows] == ["matched", "ambiguous", "no_match", "matched"]
    assert rows[0]["qids"] == ["Q5"]
    assert rows[0]["title"] == "Example"
    assert rows[1]["qids"] == ["Q2", "Q3"] and rows[1]["title"] is None
    assert rows[3]["title"] is None


def test_rate_limit_and_cached_resume(snapshot, tmp_path):
    source, names, _ = snapshot
    calls, sleeps = [], []
    path = tmp_path / "capture"

    def opener(request, *, timeout):
        query = parse_qs(urlsplit(request.full_url).query)["query"][0]
        assert 'VALUES ?appid { "20" "50" }' in query and "wdt:P1733" in query
        assert request.get_header("User-agent") == AGENT and timeout == 30
        calls.append(query)
        if len(calls) == 1:
            raise HTTPError(
                request.full_url,
                429,
                "rate limited",
                {"Retry-After": "45"},
                io.BytesIO(b"rate-limit response"),
            )
        return Response(binding("20", "Q5"), binding("20", "Q5"))

    report = collect(source, names, path, AGENT, limit=2, opener=opener, sleep=sleeps.append)
    assert report["requests"] == 2 and report["statuses"]["matched"] == 1
    assert report["statuses"]["no_match"] == 1
    assert sleeps[0] == pytest.approx(45, abs=1)
    attempt = json.loads((path / "attempts/000001.json").read_text())
    assert attempt["http_status"] == 429 and attempt["body"] == "rate-limit response"
    assert attempt["query"] == calls[0] and attempt["fetched_at"]
    resumed = collect(source, names, path, AGENT, limit=2, opener=opener, sleep=sleeps.append)
    assert len(calls) == 2 and resumed["requests_this_run"] == 0
    assert (path / "collection.csv").is_file()
    with pytest.raises(ValueError, match="selection changed"):
        collect(source, names, path, AGENT, limit=3, opener=opener)


def test_failed_batch_can_resume_without_requerying_completed_ids(snapshot, tmp_path):
    source, names, _ = snapshot
    path = tmp_path / "recover"
    queries = []

    def opener(request, *, timeout):
        query = parse_qs(urlsplit(request.full_url).query)["query"][0]
        queries.append(query)
        if len(queries) == 1:
            return Response()
        if len(queries) <= 3:
            raise URLError("offline")
        return Response()

    options = {"limit": 3, "batch_size": 1, "retries": 1, "opener": opener, "sleep": lambda _: None}
    report = collect(source, names, path, AGENT, **options)
    assert report["statuses"] == {
        "matched": 0,
        "no_match": 1,
        "ambiguous": 0,
        "failed": 1,
        "pending": 1,
    }
    assert report["requests"] == 3
    report = collect(source, names, path, AGENT, **options)
    assert report["statuses"]["no_match"] == 3 and report["requests"] == 5
    assert ['"20"' in query for query in queries] == [True, False, False, False, False]


def test_publish_preserves_frozen_results_and_displays_provenance(snapshot, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from game_recommender.api.app import create_app

    source, names, quality = snapshot
    original_bytes = source.read_bytes()
    capture = tmp_path / "capture"

    def opener(_request, *, timeout):
        return Response(
            binding("20", "Q5", "title", "External name"),
            binding("20", "Q5", "genres", "strategy"),
            binding("20", "Q5", "developers", "Studio"),
            binding("20", "Q5", "release_dates", "2000-05-10"),
            binding("30", "Q6"),
            binding("30", "Q7"),
            binding("50", "Q8", "genres", "puzzle"),
            binding("60", "Q9", "title", "Wikidata-only name"),
        )

    collection = collect(source, names, capture, AGENT, opener=opener)
    spark = tmp_path / "spark"
    spark.mkdir()
    weights = {"20": 8, "30": 2, "40": 2, "50": 5, "60": 0}
    records = []
    for line in (capture / "results.jsonl").read_text().splitlines():
        row = json.loads(line)
        positive = weights[row["appid"]]
        records.append(
            {**row, "positive": positive, "owners": positive + 1, "historical_metadata": False}
        )
    (spark / "candidates.jsonl").write_text("".join(json.dumps(row) + "\n" for row in records))
    (spark / "audit.json").write_text(
        json.dumps({**quality, "statuses": collection["statuses"], "candidate_rows": len(records)})
    )
    dst = tmp_path / "enriched.sqlite"
    report = publish(source, dst, names, capture / "collection.json", spark, tmp_path / "report")
    assert source.read_bytes() == original_bytes
    assert report["new_metadata_games"] == 2
    assert report["new_fields"] == {"title": 1, "genres": 1, "release_dates": 1, "developers": 1}
    assert report["training_catalog"]["positive_interactions"]["metadata"] == 3
    assert report["display"]["before"]["positive_interactions"]["metadata"] == 8
    assert report["display"]["after"]["positive_interactions"]["metadata"] == 16
    assert report["display"]["after"]["owned_games"]["metadata_rate"] == pytest.approx(4 / 6)
    assert (tmp_path / "report/enrichment.csv").is_file()

    old, new = TestClient(create_app(source)), TestClient(create_app(dst))
    for endpoint in ("experiments", "performance"):
        assert new.get(f"/api/{endpoint}").json() == old.get(f"/api/{endpoint}").json()
    assert new.get("/api/recommendations?user_id=u").json()["items"][0]["id"] == "20"
    game = new.get("/api/games/20").json()
    assert game["title"] == "Owned name" and game["title_source"] == "items.item_name"
    assert game["genre_source"] == "wikidata" and game["genres"] == ["strategy"]
    assert game["tags"] == [] and game["wikidata"]["developers"] == ["Studio"]
    assert new.get("/api/games/50").json()["genres"] == ["rpg"]
    assert new.get("/api/games/30").status_code == 404
    assert new.get("/api/games?q=Wikidata-only").json()[0]["id"] == "60"
    assert new.get("/api/statistics").json()["quality"] == quality
    with pytest.raises(FileExistsError):
        publish(source, dst, names, capture / "collection.json", spark, tmp_path / "other-report")
