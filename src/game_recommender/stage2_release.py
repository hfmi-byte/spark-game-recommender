"""Publish a frozen validation selection from signed Study receipts and existing Parquet."""

import json
import math
import os
import sqlite3
import tempfile
import tomllib
from contextlib import closing
from pathlib import Path

from game_recommender.release import encode
from game_recommender.study import digest, parquet_signature, study_identity


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def arguments(parser):
    for flag in ("source", "base-manifest", "study-dir", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--recipe", type=Path, default=Path("configs/stage2-release.toml"))


def read_selection(spark, root, recipe, base, identity):
    """Check signed leaf candidates and both links in the binary ALS → RRF → MMR chain."""
    selected = {}
    paths = {key: root / ref for key, ref in recipe["candidates"].items()}
    baseline = base["config"]["experiment"]
    for method, receipt_path in paths.items():
        receipt = read_json(receipt_path)
        config = receipt["config"]["experiment"]
        params = receipt["params"]
        expected_depth = recipe["k" if method == "mmr" else "pool"]
        if (
            receipt["identity"] != identity
            or receipt["source"] != method
            or receipt["split"] != "validation"
            or receipt["depth"] != expected_depth
            or receipt.get("validation_k", config["k"]) != recipe["k"]
            or any(config[key] != baseline[key] for key in ("seed", "min_games"))
            or any(config[key] != recipe[key] for key in ("pool", "k", "rrf_offset"))
            or any(params.get(k) != v for k, v in recipe["params"][method].items())
            or parquet_signature(spark, receipt["path"]) != receipt["signature"]
        ):
            raise ValueError(f"incompatible {method} candidate: {receipt_path}")
        # Study.reserve writes the split identity in the trial directory. HDFS and
        # driver report directories can have different names.
        hadoop_path = spark._jvm.org.apache.hadoop.fs.Path
        artifact = hadoop_path(receipt["path"])
        marker = hadoop_path(artifact.getParent(), "_STUDY")
        fs = marker.getFileSystem(spark._jsc.hadoopConfiguration())
        stream = fs.open(marker)
        try:
            if artifact.getName() != receipt_path.stem or stream.readUTF() != identity:
                raise ValueError(f"{method} Parquet belongs to a different trial")
        finally:
            stream.close()
        selected[method] = receipt
    if len({digest(r["config"]) for r in selected.values()}) != 1:
        raise ValueError("candidates belong to different study configurations")
    overrides = selected["hybrid"]["candidate_overrides"]
    if Path(overrides.get("als_binary", "")).resolve() != paths["als_binary"].resolve():
        raise ValueError("RRF does not reference the selected binary ALS")
    if Path(selected["mmr"]["params"]["input"]).resolve() != paths["hybrid"].resolve():
        raise ValueError("MMR does not reference the selected RRF")
    # The unchanged ItemCF in SQLite comes from the same first-stage run.
    if overrides.get("itemcf", "itemcf") != "itemcf":
        cf = read_json(Path(overrides["itemcf"]))
        if (
            cf["identity"] != identity
            or cf["source"] != "itemcf"
            or cf["path"] != base["spark_output"].rstrip("/") + "/itemcf"
            or cf["signature"] != parquet_signature(spark, cf["path"])
            or cf["depth"] < recipe["pool"]
        ):
            raise ValueError("RRF used a different ItemCF candidate")
    if baseline["pool"] < recipe["pool"]:
        raise ValueError("base ItemCF pool is too small")
    return selected


def read_reports(root, recipe, selected, identity):
    """Bind each metric to its stage, split, trial and parameter set before publication."""
    metrics = []
    validation = {}
    summary = read_json(root / recipe["validation"])
    fingerprints = {recipe["validation"]: digest(summary)}
    if len(summary) != recipe["validation_trials"]:
        raise ValueError("incomplete validation summary")
    for row in summary:
        folder = Path(row["report"]).resolve()
        if (
            not folder.is_relative_to(root.resolve())
            or row["identity"] != identity
            or row["split"] != "validation"
            or row["k"] != recipe["k"]
        ):
            raise ValueError("validation summary belongs to another experiment or split")
        key = folder / (row["name"] + ".json")
        if key in validation:
            raise ValueError(f"duplicate validation trial: {key}")
        validation[key] = row
        metrics.append({**row, "stage": 2, "params": json.loads(row["params"])})
    counts = {}
    for method, receipt in selected.items():
        path = (root / recipe["candidates"][method]).resolve()
        row = validation.get(path)
        if not row or row["algorithm"] != method or json.loads(row["params"]) != receipt["params"]:
            raise ValueError(f"missing or inconsistent validation result for {path}")
        counts[method] = row["candidate_rows"]
    for method, relative in recipe["tests"].items():
        rows = read_json(root / relative)
        fingerprints[relative] = digest(rows)
        if len(rows) != 1:
            raise ValueError(f"expected one frozen test report: {relative}")
        row = rows[0]
        ref = json.loads(row["params"])["input"]
        if (
            row["identity"] != identity
            or row["split"] != "test"
            or row["algorithm"] != method
            or row["k"] != recipe["k"]
            or Path(ref).resolve() != (root / recipe["candidates"][method]).resolve()
        ):
            raise ValueError(f"test report does not evaluate selected candidate: {relative}")
        metrics.append(
            {
                **row,
                "stage": 2,
                "report": str(root / relative),
                "input": ref,
                "params": selected[method]["params"],
            }
        )
    return metrics, counts, fingerprints


def insert_candidates(db, spark, method, receipt, expected_count):
    """Stream signed ranks verbatim into the private copy, validating the exported row shape."""
    source = method if method != "mmr" else f"mmr_{receipt['params']['lambda']:g}"
    frame = spark.read.parquet(receipt["path"]).select(
        "user_id", "game_id", "score", "rank", "source"
    )
    depth = receipt["depth"]

    def records():
        for user, game, score, rank, tag in frame.toLocalIterator():
            if (
                tag != source
                or not user
                or not game
                or score is None
                or not math.isfinite(score)
                or not isinstance(rank, int)
                or not 1 <= rank <= depth
            ):
                raise ValueError(f"invalid {method} candidate row")
            yield method, user, rank, game, score

    cursor = db.executemany(
        "INSERT INTO recs(method,user,rank,id,score) VALUES (?,?,?,?,?)", records()
    )
    if cursor.rowcount != expected_count or expected_count <= 0:
        raise ValueError(f"{method} row count differs from validation report")
    if parquet_signature(spark, receipt["path"]) != receipt["signature"]:
        raise ValueError(f"{method} Parquet changed during publication")


def publish_frozen(spark, args) -> None:
    """Create a new immutable serving snapshot from verified study outputs."""
    if args.out.exists():
        raise FileExistsError(args.out)
    base = read_json(args.base_manifest)
    with args.recipe.open("rb") as f:
        recipe = tomllib.load(f)
    root = args.study_dir.resolve()
    identity = study_identity(spark, base)
    selected = read_selection(spark, root, recipe, base, identity)
    metrics, counts, fingerprints = read_reports(root, recipe, selected, identity)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".stage2-", suffix=".sqlite", dir=args.out.parent)
    os.close(fd)
    try:
        with (
            closing(
                sqlite3.connect(args.source.resolve().as_uri() + "?mode=ro", uri=True)
            ) as original,
            closing(sqlite3.connect(temp)) as db,
            db,
        ):
            original.backup(db)
            sections = dict(db.execute("SELECT id,payload FROM sections"))
            manifest = json.loads(sections["manifest"])
            # experiment() adds these three statistics to run.json after publishing SQLite.
            provenance = {
                k: v
                for k, v in base.items()
                if k not in ("publish_seconds", "release_bytes", "elapsed_seconds")
            }
            if manifest != provenance or "stage2" in sections or "display" not in sections:
                raise ValueError("expected the enhanced first-stage snapshot of this base run")
            coverage = json.loads(sections["display"])["coverage"]["after"]["owned_games"]
            if not coverage["denominator"] or coverage["name"] != coverage["denominator"]:
                raise ValueError("source snapshot lacks complete owned-game name coverage")
            db.execute("DELETE FROM recs WHERE method NOT IN ('itemcf','popularity')")
            for method, receipt in selected.items():
                print(f"Importing {method}: {counts[method]:,} candidate rows", flush=True)
                insert_candidates(db, spark, method, receipt, counts[method])
            release = {
                "version": root.name,
                "identity": identity,
                "default": "mmr",
                "context": "offline_holdout",
                "pool": recipe["pool"],
                "k": recipe["k"],
                "rrf_offset": recipe["rrf_offset"],
                "source_snapshot": str(args.source.resolve()),
                "base_manifest": str(args.base_manifest.resolve()),
                "candidates": {
                    key: {**value, "receipt": str(root / recipe["candidates"][key])}
                    for key, value in selected.items()
                },
                "reports": fingerprints,
            }
            db.executemany(
                "INSERT INTO sections VALUES (?,?)",
                [("stage2", encode(release)), ("stage2_metrics", encode(metrics))],
            )
        os.link(temp, args.out)
        print(f"Published {root.name} to {args.out} ({len(metrics)} study results)", flush=True)
    finally:
        Path(temp).unlink(missing_ok=True)
