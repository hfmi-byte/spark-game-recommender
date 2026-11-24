import json
from io import BytesIO
from pathlib import Path

import pytest

import game_recommender
from game_recommender.config import Settings, load_settings

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_package_import():
    assert game_recommender.__name__ == "game_recommender"


def test_load_project_config(monkeypatch):
    monkeypatch.delenv("GAME_RECOMMENDER_DATA_ROOT", raising=False)
    monkeypatch.delenv("GAME_RECOMMENDER_SPARK_MASTER", raising=False)
    assert load_settings(PROJECT_ROOT / "configs/local.toml") == Settings()


def test_load_in_memory_toml(monkeypatch):
    # Synthetic settings fixture. No filesystem, Java, or game dataset needed.
    monkeypatch.delenv("GAME_RECOMMENDER_DATA_ROOT", raising=False)
    monkeypatch.setenv("GAME_RECOMMENDER_SPARK_MASTER", "local[1]")
    config_path = Path("synthetic.toml")

    def open_fixture(path, mode):
        assert path == config_path
        assert mode == "rb"
        return BytesIO(b'data_root = "hdfs://test-cluster/steam"\nspark_master = "local[4]"\n')

    monkeypatch.setattr(Path, "open", open_fixture)
    assert load_settings(config_path) == Settings("hdfs://test-cluster/steam", "local[1]")


def test_empty_environment_override_is_rejected(monkeypatch):
    monkeypatch.setenv("GAME_RECOMMENDER_DATA_ROOT", "")
    with pytest.raises(ValueError, match="data_root"):
        load_settings()


def test_synthetic_sample_contains_owned_games():
    sample = PROJECT_ROOT / "data/samples/steam_items.jsonl"
    records = [json.loads(line) for line in sample.read_text(encoding="utf-8").splitlines()]
    assert [len(record["items"]) for record in records] == [2, 1]
    assert [item["playtime_forever"] for item in records[0]["items"]] == [120, 0]
