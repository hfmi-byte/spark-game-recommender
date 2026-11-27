import json
import sqlite3
import tomllib
from contextlib import closing
from pathlib import Path

import pytest

from game_recommender.performance import build_report, publish


@pytest.fixture
def campaign(tmp_path):
    setup = tomllib.loads(Path("configs/cluster-performance.toml").read_text())
    setup["output_counts"] = {"itemcf_rows": 70, "als_users": 12, "als_items": 8}
    timings = {"A": [10, 12, 14], "B": [5, 6, 7], "C": [4, 5, 6, 7, 8, 9], "D": [3, 4, 5]}
    als_timings = {
        "A": [20, 24, 28],
        "B": [17, 16, 18],
        "C": [16, 20, 17, 21, 19, 18],
        "D": [5, 6, 7],
    }
    for group, profile in setup["groups"].items():
        cores = profile["cores"]
        distribution = (
            {"host-a": cores}
            if profile["nodes"] == 1
            else {"host-a": cores // 2, "host-b": cores - cores // 2}
        )
        for i, seconds in enumerate(timings[group]):
            run = {
                "run_id": f"synthetic-{group}-{i}",
                "application_id": f"mock-app-{group}-{i}",
                "nodes": profile["nodes"],
                "cores": cores,
                "distribution": distribution,
                "itemcf_seconds": seconds,
                "als_seconds": als_timings[group][i],
                **setup["output_counts"],
                "recorder_note": "synthetic",
            }
            (tmp_path / f"{group}-{i}.json").write_text(json.dumps(run))
    return tmp_path, setup


def test_publication_preserves_source_and_recomputes_measured_results(campaign):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from game_recommender.api.app import create_app

    directory, setup = campaign
    source = directory / "source.sqlite"
    target = directory / "release.sqlite"
    report = build_report(directory, setup)
    stages = {"manifest": {"mode": "synthetic"}, "stage2_metrics": list(range(57))}
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("CREATE TABLE sections (id TEXT PRIMARY KEY, payload TEXT)")
        db.execute("CREATE TABLE games (id TEXT PRIMARY KEY, title TEXT)")
        db.execute("INSERT INTO games VALUES ('1','Synthetic')")
        db.executemany(
            "INSERT INTO sections VALUES (?,?)", ((k, json.dumps(v)) for k, v in stages.items())
        )
    original_bytes = source.read_bytes()
    publish(source, target, report)
    assert source.read_bytes() == original_bytes
    with closing(sqlite3.connect(target)) as db:
        assert db.execute("SELECT * FROM games").fetchone() == ("1", "Synthetic")
        for section in stages:
            assert (
                json.loads(
                    db.execute("SELECT payload FROM sections WHERE id=?", (section,)).fetchone()[0]
                )
                == stages[section]
            )
    payload = TestClient(create_app(target)).get("/api/performance").json()
    assert payload == report
    assert len(payload["runs"]) == 15
    assert [group["repeats"] for group in payload["groups"]] == [3, 3, 6, 3]
    assert [group["core_layouts"] for group in payload["groups"]] == [
        [[1]],
        [[3]],
        [[1, 2]],
        [[3, 3]],
    ]
    assert payload["runs"][0]["record"] == json.loads((directory / "A-0.json").read_text())
    assert len(payload["runs"][0]["sha256"]) == 64
    a, b, c, d = [group["workloads"]["itemcf"] for group in payload["groups"]]
    assert a["mean_seconds"] == 12 and a["sample_sd_seconds"] == 2
    assert a["efficiency"] == 1 and a["time_reduction"] == 0
    assert b["speedup"] == 2 and b["efficiency"] == pytest.approx(2 / 3)
    assert c["mean_seconds"] == 6.5 and c["sample_sd_seconds"] == pytest.approx(3.5**0.5)
    assert d["speedup"] == 3 and d["time_reduction"] == pytest.approx(2 / 3)
    als_d = payload["groups"][-1]["workloads"]["als"]
    assert als_d["mean_seconds"] == 6 and als_d["speedup"] == 4
    with pytest.raises(FileExistsError):
        publish(source, target, report)
    assert source.read_bytes() == original_bytes


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"distribution": {"host-a": 3, "host-b": 0}}, "assigned cores"),
        ({"distribution": {"host-a": 3}}, "Worker distribution"),
        ({"application_id": "mock-app-C-1"}, "duplicate application_id"),
        ({"als_items": 999}, "als_items differs"),
        ({"itemcf_seconds": float("inf")}, "positive duration"),
        ({"cores": 5}, "unknown nodes/cores"),
    ],
)
def test_reject_incompatible_run(campaign, changes, message):
    directory, setup = campaign
    path = directory / "C-0.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))
    with pytest.raises(ValueError, match=message):
        build_report(directory, setup)


def test_cannot_publish_a_sampled_campaign(campaign):
    directory, setup = campaign
    (directory / "C-0.json").unlink()
    with pytest.raises(ValueError, match="group C: expected 6 records, found 5"):
        build_report(directory, setup)
