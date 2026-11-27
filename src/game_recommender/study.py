"""Validation-only experiments over an immutable, previously materialized Spark run."""

import csv
import hashlib
import json
import math
import time
from pathlib import Path

from pyspark.sql import functions as F

from game_recommender.evaluation.metrics import evaluate
from game_recommender.evaluation.split import split_interactions
from game_recommender.ranking.hybrid import fuse, rerank
from game_recommender.recommenders.spark import (
    content_candidates,
    content_neighbors,
    fit_als,
    itemcf_neighbors,
    neighbor_candidates,
    popularity,
    recommend_als,
)

SINGLE = ("popularity", "itemcf", "content", "als_binary", "als_weighted")
TASKS = (
    *SINGLE,
    "content-search",
    "als_binary-search",
    "als_weighted-search",
    "rrf",
    "rrf-search",
    "mmr",
    "evaluate",
    "final",
)


def arguments(parser):
    parser.add_argument("task", choices=TASKS)
    parser.add_argument("--base-manifest", required=True, type=Path)
    parser.add_argument("--base-run", required=True)
    parser.add_argument("--spark-output", required=True)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--input", default="hybrid", help="base artifact name or trial.json")
    parser.add_argument("--candidate", action="append", default=[], metavar="SOURCE=TRIAL.JSON")
    parser.add_argument("--reuse-neighbors", action="append", type=Path, default=[])
    parser.add_argument("--weights", default="itemcf=1,als_binary=1")
    parser.add_argument("--history-weight", choices=["binary", "playtime"], default="binary")
    parser.add_argument("--normalize", action="store_true")
    parser.add_argument(
        "--no-evaluate",
        action="store_true",
        help="materialize a single algorithm, fusion or rerank only",
    )
    parser.add_argument("--lambda", dest="relevance", type=float, default=0.6)
    parser.add_argument("--missing-similarity", type=float, choices=[0, 0.5, 1], default=0)
    parser.add_argument("--term-caps", type=int, nargs="+", default=[250, 500, 1000])


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def parquet_signature(spark, path: str) -> str:
    """Fingerprint the sorted Parquet paths, sizes and modification times used by Study."""
    location = spark._jvm.org.apache.hadoop.fs.Path(path)
    fs = location.getFileSystem(spark._jsc.hadoopConfiguration())
    files = fs.listFiles(location, True)
    stamps = []
    while files.hasNext():
        file = files.next()
        if file.getPath().getName().endswith(".parquet"):
            stamps.append((file.getPath().toString(), file.getLen(), file.getModificationTime()))
    if not stamps:
        raise ValueError(f"no Parquet files in {path}")
    return digest(sorted(stamps))


def study_identity(spark, base: dict) -> str:
    """Identify the original manifest together with its split, catalog and owned data."""
    root, processed = (base[key].rstrip("/") for key in ("spark_output", "processed"))
    paths = (root + "/split", processed + "/games", processed + "/owned")
    return digest([base, *(parquet_signature(spark, path) for path in paths)])


def prepare(spark, args, config):
    """Materialize only a shared split for an independent series of experiments."""
    root = args.spark_output.rstrip("/")
    processed = args.processed.rstrip("/")
    path = spark._jvm.org.apache.hadoop.fs.Path(root)
    fs = path.getFileSystem(spark._jsc.hadoopConfiguration())
    if fs.exists(path):
        raise FileExistsError(root)
    report = Path(args.report)
    report.mkdir(parents=True, exist_ok=False)
    settings = config["experiment"]
    split = split_interactions(
        spark.read.parquet(processed + "/positive"), settings["seed"], settings["min_games"]
    )
    split.write.parquet(root + "/split")
    manifest = {
        "config": config,
        "processed": processed,
        "spark_output": root,
        "mode": args.mode,
        "artifacts": ["split"],
        "spark": spark.version,
        "application_id": spark.sparkContext.applicationId,
    }
    (report / "run.json").write_text(json.dumps(manifest, indent=2))


class Study:
    def __init__(self, spark, args, config):
        self.spark, self.args, self.config = spark, args, config
        self.base = json.loads(args.base_manifest.read_text())
        self.root = args.base_run.rstrip("/")
        self.out = args.spark_output.rstrip("/")
        self.original = self.base["config"]["experiment"]
        self.settings = config["experiment"]
        self.pool, self.k = self.settings["pool"], self.settings["k"]
        if self.root != self.base["spark_output"].rstrip("/"):
            raise ValueError("base run does not match run.json")
        if not 1 <= self.k <= self.pool:
            raise ValueError("expected 1 <= k <= pool")
        for key in ("seed", "min_games"):
            if self.original[key] != self.settings[key]:
                raise ValueError(f"incompatible split configuration: {key}")
        self.processed = self.base["processed"].rstrip("/")
        split = spark.read.parquet(self.root + "/split")
        self.train = split.where("split = 'train'").drop("split")
        if args.no_evaluate and (
            args.task.endswith("-search") or args.task in ("evaluate", "final")
        ):
            raise ValueError("--no-evaluate requires a materialization task")
        self.label = "test" if args.task == "final" else "validation"
        self.truth = split.where(F.col("split") == self.label)
        self.games = spark.read.parquet(self.processed + "/games")
        self.users = spark.read.parquet(self.processed + "/owned").select("user_id").distinct()
        self.catalog = self.train.select("game_id").distinct()
        self.identity = study_identity(spark, self.base)
        self.rows = []
        self.overrides = dict(value.split("=", 1) for value in args.candidate)
        if set(self.overrides) - set(SINGLE):
            raise ValueError("unknown candidate source")
        self.neighbors = {}
        self.external_neighbors = {}
        for file in args.reuse_neighbors:
            receipt = json.loads(file.read_text())
            if (
                receipt["identity"] != self.identity
                or self.signature(receipt["path"]) != receipt["signature"]
            ):
                raise ValueError("incompatible neighbor inputs")
            self.external_neighbors[(receipt["method"], receipt["cap"], receipt["n"])] = receipt[
                "path"
            ]

    def filesystem(self, path):
        location = self.spark._jvm.org.apache.hadoop.fs.Path(path)
        return location.getFileSystem(self.spark._jsc.hadoopConfiguration()), location

    def signature(self, path):
        return parquet_signature(self.spark, path)

    def reserve(self):
        fs, path = self.filesystem(self.out)
        dest = fs.makeQualified(path).toString().rstrip("/")
        for existing in (self.root, self.processed):
            source_fs, source = self.filesystem(existing)
            prefix = source_fs.makeQualified(source).toString().rstrip("/")
            if dest == prefix or dest.startswith(prefix + "/"):
                raise ValueError("choose a new output outside existing inputs")
        if fs.exists(path):
            raise FileExistsError(self.out)
        self.args.report.mkdir(parents=True, exist_ok=False)
        fs.mkdirs(path)
        marker = self.spark._jvm.org.apache.hadoop.fs.Path(path, "_STUDY")
        stream = fs.create(marker, False)
        try:
            stream.writeUTF(self.identity)
        finally:
            stream.close()

    def read_candidate(self, ref, expected=None, depth=None):
        required = self.k if depth is None else depth
        if ref.endswith(".json"):
            receipt = json.loads(Path(ref).read_text())
            if (
                receipt["identity"] != self.identity
                or receipt["depth"] < required
                or receipt["split"] not in ("validation", "unscored")
                or (self.label == "test" and receipt["split"] != "validation")
            ):
                raise ValueError("incompatible trial split, inputs or candidate depth")
            if (
                self.label == "test"
                and receipt.get("validation_k", receipt["config"]["experiment"]["k"]) != self.k
            ):
                raise ValueError("final K differs from validation K")
            if expected and receipt["source"] != expected:
                raise ValueError("candidate source mismatch")
            path = receipt["path"]
            if self.signature(path) != receipt["signature"]:
                raise ValueError("materialized candidates changed")
        else:
            if ref not in (*SINGLE, "hybrid", *[f"mmr_{v:g}" for v in self.original["mmr"]]):
                raise ValueError("unknown base artifact")
            available = self.original["k"] if ref.startswith("mmr_") else self.original["pool"]
            if available < required or (expected and ref != expected):
                raise ValueError("incompatible legacy candidate source or depth")
            path = self.root + "/" + ref
        frame = self.spark.read.parquet(path).where(F.col("rank") <= required)
        if not {"user_id", "game_id", "rank", "source", "score"} <= set(frame.columns):
            raise ValueError("invalid candidate schema")
        actual_source = receipt["source"] if ref.endswith(".json") else ref
        # MMR output source records lambda, while its receipt identifies the algorithm.
        if actual_source == "mmr":
            actual_source = f"mmr_{receipt['params']['lambda']:g}"
        if not frame.where(~F.col("source").eqNullSafe(actual_source)).limit(1).isEmpty():
            raise ValueError("candidate rows do not match recorded source")
        return frame

    def near(self, method, cap):
        key = method, cap
        if key not in self.neighbors:
            n = self.settings["neighbors"]
            old_cap = self.original["term_cap" if method == "content" else "history_cap"]
            if (method, cap, n) in self.external_neighbors:
                path = self.external_neighbors[method, cap, n]
            elif (
                cap == old_cap
                and n <= self.original["neighbors"]
                and (
                    "artifacts" not in self.base or method + "_neighbors" in self.base["artifacts"]
                )
            ):
                path = self.root + "/" + method + "_neighbors"
            else:
                path = f"{self.out}/{method}-neighbors-{cap}-{n}"
                frame = (
                    content_neighbors(self.games, self.train, cap, n)
                    if method == "content"
                    else itemcf_neighbors(self.train, cap, n)
                )
                frame.write.parquet(path)
            receipt = {
                "identity": self.identity,
                "path": path,
                "signature": self.signature(path),
                "method": method,
                "cap": cap,
                "n": n,
            }
            (self.args.report / f"neighbors-{method}-{cap}-{n}.json").write_text(
                json.dumps(receipt)
            )
            self.neighbors[key] = self.spark.read.parquet(path).where(F.col("rank") <= n)
        return self.neighbors[key]

    def build(self, name, source, params):
        if source == "content":
            return content_candidates(
                self.near(source, params["cap"]),
                self.train,
                self.users,
                self.pool,
                params["weight"],
                params["normalize"],
            )
        if source == "itemcf":
            return neighbor_candidates(
                self.near(source, self.settings["history_cap"]),
                self.train,
                self.users,
                source,
                self.pool,
            )
        if source == "popularity":
            return popularity(self.train, self.users, self.pool)
        if source.startswith("als_"):
            model = f"{self.out}/{name}-model"
            fit_als(
                self.train,
                model,
                source == "als_weighted",
                {**params, "seed": self.settings["seed"]},
            )
            return recommend_als(self.train, self.users, model, source, self.pool)
        if source == "hybrid":
            weights = params["weights"]
            if (
                not weights
                or any(
                    key not in SINGLE or not math.isfinite(v) or v < 0 for key, v in weights.items()
                )
                or not any(weights.values())
            ):
                raise ValueError("expected positive weight for at least one known source")
            frames = [
                self.read_candidate(self.overrides.get(key, key), key, self.pool)
                for key, weight in weights.items()
                if weight > 0
            ]
            return fuse(frames, self.pool, self.settings["rrf_offset"], weights)
        return rerank(
            self.read_candidate(params["input"], depth=self.pool),
            self.games,
            self.k,
            params["lambda"],
            params["missing_similarity"],
        )

    def trial(self, name, source, params):
        start = time.perf_counter()
        if source == "evaluate":
            frame = self.read_candidate(params["input"])
            ref = params["input"]
            if ref.endswith(".json"):
                artifact = json.loads(Path(ref).read_text())
            else:
                artifact = {
                    "source": ref,
                    "path": self.root + "/" + ref,
                    "params": {},
                    "config": self.base["config"],
                    "depth": self.original["k"]
                    if ref.startswith("mmr_")
                    else self.original["pool"],
                }
            path = None
        else:
            path = f"{self.out}/{name}"
            self.build(name, source, params).write.parquet(path)
            frame = self.spark.read.parquet(path)
        seconds = time.perf_counter() - start
        row = {
            "name": name,
            "algorithm": artifact["source"] if source == "evaluate" else source,
            "identity": self.identity,
            "params": json.dumps(params, sort_keys=True),
            "split": "unscored" if self.args.no_evaluate else self.label,
            "k": self.k,
            "candidate_rows": frame.count(),
            "compute_seconds": seconds,
        }
        if not self.args.no_evaluate:
            evaluation_start = time.perf_counter()
            row.update(evaluate(frame, self.truth, self.catalog, self.games, self.k))
            row["evaluation_seconds"] = time.perf_counter() - evaluation_start
        self.rows.append(row)
        if path:
            receipt = {
                "identity": self.identity,
                "path": path,
                "signature": self.signature(path),
                "source": source,
                "depth": self.k if source == "mmr" else self.pool,
                "split": "unscored" if self.args.no_evaluate else self.label,
                "params": params,
                "config": self.config,
                "candidate_overrides": self.overrides,
            }
            (self.args.report / f"{name}.json").write_text(json.dumps(receipt, indent=2))
        elif self.label == "validation":
            receipt = {
                **artifact,
                "identity": self.identity,
                "split": "unscored" if self.args.no_evaluate else self.label,
                "depth": artifact["depth"],
                "signature": self.signature(artifact["path"]),
                "validation_k": self.k,
            }
            (self.args.report / "evaluation.json").write_text(json.dumps(receipt, indent=2))
        self.save()
        return row

    def save(self):
        (self.args.report / "metrics.json").write_text(json.dumps(self.rows, indent=2))
        with (self.args.report / "metrics.csv").open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=self.rows[0])
            writer.writeheader()
            writer.writerows(self.rows)

    def run(self):
        self.reserve()
        task = self.args.task
        if task in ("final", "evaluate"):
            if task == "final" and not self.args.input.endswith(".json"):
                raise ValueError("final requires a frozen validation trial receipt")
            self.trial("evaluation", "evaluate", {"input": self.args.input})
        elif task in ("content", "content-search"):
            choices = [(self.settings["term_cap"], self.args.history_weight, self.args.normalize)]
            if task.endswith("-search"):
                choices = [
                    (cap, weight, norm)
                    for cap in dict.fromkeys(self.args.term_caps)
                    for weight in ("binary", "playtime")
                    for norm in (False, True)
                ]
            for cap, weight, norm in choices:
                if cap < 1:
                    raise ValueError("term cap must be positive")
                self.trial(
                    f"content-{cap}-{weight}-{int(norm)}",
                    "content",
                    {"cap": cap, "weight": weight, "normalize": norm},
                )
        elif task.endswith("-search") and task.startswith("als_"):
            source = task.removesuffix("-search")
            params = dict(self.config["als"])
            for key, values in (
                ("rank", [8, 16, 32]),
                ("alpha", [10, 20, 40]),
                ("regParam", [0.01, 0.1]),
                ("maxIter", [5, 10]),
            ):
                rows = [
                    self.trial(f"{source}-{key}-{value}", source, {**params, key: value})
                    for value in values
                ]
                if any(row["ndcg"] is None for row in rows):
                    raise ValueError("validation cohort is empty")
                best = max(rows, key=lambda row: (row["ndcg"], row["recall"]))
                params = json.loads(best["params"])
                (self.args.report / "selected.txt").write_text(best["name"] + ".json\n")
        elif task in ("rrf", "rrf-search"):
            if task == "rrf":
                choices = [
                    dict(
                        (k, float(v))
                        for k, v in (pair.split("=") for pair in self.args.weights.split(","))
                    )
                ]
            else:
                base = {"itemcf": 1, "als_binary": 1}
                choices = [
                    base,
                    {**base, "popularity": 0.7},
                    {**base, "content": 1},
                    *[{**base, "popularity": 0.7, "content": v} for v in (0, 0.25, 0.5, 1)],
                ]
            for i, weights in enumerate(choices):
                self.trial(f"rrf-{i}", "hybrid", {"weights": weights})
        elif task == "mmr":
            self.trial(
                "mmr",
                "mmr",
                {
                    "input": self.args.input,
                    "lambda": self.args.relevance,
                    "missing_similarity": self.args.missing_similarity,
                },
            )
        else:
            self.trial(task, task, self.config["als"] if task.startswith("als_") else {})
