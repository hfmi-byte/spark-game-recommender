"""Normalize and audit external catalog evidence with Spark SQL."""

from pathlib import Path

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from game_recommender.release import encode
from game_recommender.wikidata import FIELDS, MAX_GAMES, SOURCE, STATUSES, write_text

SCHEMA = """appid STRING, source STRING, status STRING, qids ARRAY<STRING>, title STRING,
genres ARRAY<STRING>, release_dates ARRAY<STRING>, developers ARRAY<STRING>"""


def normalize(raw: DataFrame) -> DataFrame:
    """Normalize fields and resolve duplicates without selecting an ambiguous entity."""
    empty = F.array().cast("array<string>")

    def clean_text(col):
        return F.trim(F.regexp_replace(col, r"(?U)\s+", " "))

    def clean_array(items, transform):
        return F.array_distinct(
            F.filter(F.transform(F.coalesce(items, empty), transform), lambda item: item != "")
        )

    appid = F.trim("appid")
    qids = clean_array(F.col("qids"), lambda qid: F.trim(qid))
    rows = raw.withColumns({"appid": appid, "qids": qids})
    status = F.col("status")
    qid_count = F.size("qids")
    valid = (
        appid.rlike(r"^[1-9][0-9]{0,9}$")
        & (F.expr("try_cast(appid as bigint)") <= 4294967295)
        & (F.col("source") == SOURCE)
        & status.isin(*STATUSES)
        & F.forall("qids", lambda qid: qid.rlike(r"^Q[1-9][0-9]*$"))
        & F.when(status == "matched", qid_count == 1)
        .when(status == "ambiguous", qid_count > 1)
        .otherwise(qid_count == 0)
    )
    if not rows.where(~F.coalesce(valid, F.lit(False))).limit(1).isEmpty():
        raise ValueError("invalid Wikidata AppID, status or QID in collected JSONL")

    fields = {
        "genres": clean_array(F.col("genres"), lambda value: F.lower(clean_text(value))),
        "developers": clean_array(F.col("developers"), clean_text),
        "release_dates": F.sort_array(
            F.array_distinct(
                F.expr("""
                filter(transform(release_dates, value ->
                    if(trim(value) rlike '^[0-9]{4}-[0-9]{2}-[0-9]{2}(T00:00:00Z)?$',
                       cast(try_cast(substr(trim(value), 1, 10) as date) as string), null)),
                       value -> value is not null)
            """)
            )
        ),
    }

    def union_array(name):
        return F.sort_array(F.array_distinct(F.flatten(F.collect_list(name)))).alias(name)

    grouped = (
        rows.select(
            "appid",
            "qids",
            F.when(status == "matched", F.nullif(clean_text(F.col("title")), F.lit(""))).alias(
                "title"
            ),
            *[
                F.when(status == "matched", F.coalesce(value, empty)).otherwise(empty).alias(name)
                for name, value in fields.items()
            ],
            F.when(status == "no_match", 2)
            .when(status == "failed", 1)
            .otherwise(0)
            .alias("fallback"),
        )
        .groupBy("appid")
        .agg(
            union_array("qids"),
            F.min("title").alias("title"),
            *map(union_array, FIELDS),
            F.max("fallback").alias("fallback"),
        )
    )
    return grouped.select(
        "appid",
        F.when(F.size("qids") > 1, "ambiguous")
        .when(F.size("qids") == 1, "matched")
        .when(F.col("fallback") == 2, "no_match")
        .when(F.col("fallback") == 1, "failed")
        .otherwise("pending")
        .alias("status"),
        "qids",
        F.lit(SOURCE).alias("source"),
        F.when(F.size("qids") == 1, F.col("title")).alias("title"),
        *[F.when(F.size("qids") == 1, F.col(name)).otherwise(empty).alias(name) for name in FIELDS],
    )


def preprocess(
    spark: SparkSession, records: str, processed: str, output: str, report: Path
) -> None:
    """Save enriched candidates to new Parquet and write audits for publication."""
    location = spark._jvm.org.apache.hadoop.fs.Path(output)
    fs = location.getFileSystem(spark._jsc.hadoopConfiguration())
    if fs.exists(location):
        raise FileExistsError(output)
    if report.exists():
        raise FileExistsError(report)
    raw = spark.read.schema(SCHEMA).option("mode", "FAILFAST").json(records)
    clean = normalize(raw)
    history = (
        spark.read.parquet(f"{processed}/games")
        .select(F.col("game_id").alias("appid"))
        .distinct()
        .withColumn("historical_metadata", F.lit(True))
    )
    population = (
        spark.read.parquet(f"{processed}/owned")
        .groupBy(F.col("game_id").alias("appid"))
        .agg(
            F.count("*").alias("owners"),
            F.count_if(F.col("playtime_minutes") > 0).alias("positive"),
        )
        .join(F.broadcast(history), "appid", "left")
        .fillna(False, subset=["historical_metadata"])
        .persist()
    )
    try:
        totals = (
            population.agg(
                F.count("*").alias("games"),
                F.coalesce(F.sum("owners"), F.lit(0)).alias("owned_count"),
                F.coalesce(F.sum("positive"), F.lit(0)).alias("positive_count"),
                F.coalesce(
                    F.sum(F.when(F.col("historical_metadata"), F.col("positive"))), F.lit(0)
                ).alias("metadata_matches"),
            )
            .first()
            .asDict()
        )
        joined = clean.join(population, "appid", "left")
        candidates = joined.limit(MAX_GAMES + 1).collect()
        if len(candidates) > MAX_GAMES:
            raise ValueError(f"expected at most {MAX_GAMES} campaign AppIDs")
        if any(row.owners is None or row.historical_metadata for row in candidates):
            raise ValueError(
                "campaign includes a game outside the missing Steam metadata population"
            )
        counts = {status: 0 for status in STATUSES}
        for row in candidates:
            counts[row.status] += 1
        audit = {
            **totals,
            "input_rows": raw.count(),
            "candidate_rows": len(candidates),
            "statuses": counts,
        }
        report.mkdir(parents=True, exist_ok=False)
        # The network campaign bounds this export to the first 100 AppIDs.
        joined.write.parquet(f"{output}/candidates")
        spark.createDataFrame([(encode(audit),)], ["value"]).write.text(f"{output}/audit")
        write_text(report / "audit.json", encode(audit) + "\n")
        write_text(
            report / "candidates.jsonl",
            "".join(
                encode(row.asDict()) + "\n"
                for row in sorted(candidates, key=lambda row: int(row.appid))
            ),
        )
    finally:
        population.unpersist()
