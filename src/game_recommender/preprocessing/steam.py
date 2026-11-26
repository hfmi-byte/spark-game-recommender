"""Steam JSON Lines ingestion and quality auditing."""

import ast
import json
from html import unescape

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F


def normalize_line(raw: str) -> str | None:
    """Normalize JSON and legacy Python dictionary literals into strict JSON."""
    if len(raw) > 4_000_000:
        return None
    try:
        try:
            record = json.loads(raw)
        except ValueError:
            record = ast.literal_eval(raw)
        return json.dumps(record, allow_nan=False) if isinstance(record, dict) else None
    except (ValueError, SyntaxError, TypeError, OverflowError, RecursionError):
        return None


def read_records(spark: SparkSession, path: str, schema: str) -> DataFrame:
    return spark.read.text(path).select(
        F.from_json(F.udf(normalize_line, "string")("value"), schema).alias("record")
    )


ITEM_SCHEMA = (
    "user_id STRING, items ARRAY<STRUCT<item_id: STRING, item_name: STRING, "
    "playtime_forever: STRING>>"
)


def item_names(records: DataFrame, owned: DataFrame) -> DataFrame:
    """Count distinct historical users per spelling; ties use lexical order."""
    items = records.select(
        F.trim("record.user_id").alias("user_id"), F.explode("record.items").alias("item")
    )
    names = items.select(
        "user_id",
        F.trim("item.item_id").alias("game_id"),
        F.udf(lambda s: " ".join(unescape(s).split()) if s else None, "string")(
            "item.item_name"
        ).alias("name"),
    ).where("length(user_id)>0 and length(game_id)>0 and length(name)>0")
    votes = names.groupBy("game_id", "name").agg(F.countDistinct("user_id").alias("users"))
    variants = (
        votes.groupBy("game_id")
        .agg(
            F.sort_array(
                F.collect_list(F.struct((-F.col("users")).alias("order"), "name", "users"))
            ).alias("sorted_names")
        )
        .select(
            "game_id",
            F.transform(
                "sorted_names",
                lambda x: F.struct(x["name"].alias("name"), x["users"].alias("users")),
            ).alias("aliases"),
        )
    )
    return (
        owned.groupBy("game_id")
        .agg(
            F.count("*").alias("owners"),
            F.count_if(F.col("playtime_minutes") > 0).alias("positive"),
        )
        .join(variants, "game_id", "left")
    )


def export_names(spark: SparkSession, items: str, output: str) -> None:
    records = read_records(spark, items, ITEM_SCHEMA)
    owned, _ = clean_items(records)
    item_names(records, owned).write.json(output)


def clean_items(records: DataFrame) -> tuple[DataFrame, DataFrame]:
    """Return distinct owned games and audit counts before deduplication."""
    raw = records.select(
        F.col("record").isNull().alias("bad_record"),
        F.trim("record.user_id").alias("user_id"),
        F.explode_outer("record.items").alias("item"),
    ).select(
        "bad_record",
        "user_id",
        F.trim("item.item_id").alias("game_id"),
        F.expr("try_cast(item.playtime_forever as bigint)").alias("minutes"),
    )
    valid = (F.length("user_id") > 0) & (F.length("game_id") > 0)
    audit = raw.agg(
        F.count_if("bad_record").alias("parse_errors"),
        F.count_if(F.col("game_id").isNotNull()).alias("rows_with_item_id"),
        F.count_if(~F.coalesce(valid, F.lit(False))).alias("rows_without_valid_ids"),
        F.count_if(valid).alias("valid_rows"),
        F.count_if(valid & (F.col("minutes").isNull() | (F.col("minutes") < 0))).alias(
            "invalid_playtime_rows"
        ),
    )
    owned = (
        raw.where(valid)
        .groupBy("user_id", "game_id")
        .agg(
            F.max(F.when(F.col("minutes") >= 0, F.col("minutes"))).alias("playtime_minutes"),
        )
    )
    return owned, audit


def clean_games(records: DataFrame) -> DataFrame:
    empty = F.array().cast("array<string>")
    fields = records.select(
        F.trim("record.id").alias("game_id"),
        F.coalesce("record.title", "record.app_name").alias("title"),
        *[
            F.array_sort(
                F.array_distinct(
                    F.filter(
                        F.transform(
                            F.coalesce(F.col(f"record.{name}"), empty),
                            lambda value: F.lower(F.trim(value)),
                        ),
                        lambda value: value.isNotNull() & (value != ""),
                    )
                )
            ).alias(name)
            for name in ("genres", "tags")
        ],
    ).where(F.length("game_id") > 0)
    return fields.groupBy("game_id").agg(
        F.min("title").alias("title"),
        *[
            F.sort_array(F.array_distinct(F.flatten(F.collect_list(name)))).alias(name)
            for name in ("genres", "tags")
        ],
    )


def preprocess(spark: SparkSession, items: str, games: str, output: str) -> None:
    """Write owned, positive, games, and quality tables to a new release directory."""
    records = read_records(spark, items, ITEM_SCHEMA)
    owned, audit = clean_items(records)
    metadata = clean_games(
        read_records(
            spark,
            games,
            "id STRING, title STRING, app_name STRING, genres ARRAY<STRING>, tags ARRAY<STRING>",
        )
    )
    for name, frame in (("owned", owned), ("games", metadata)):
        frame.write.parquet(f"{output}/{name}")
    owned = spark.read.parquet(f"{output}/owned")
    metadata = spark.read.parquet(f"{output}/games")
    item_names(records, owned).write.json(f"{output}/item_names")
    positive = owned.where("playtime_minutes > 0")
    positive.write.parquet(f"{output}/positive")
    counts = positive.join(metadata.withColumn("matched", F.lit(True)), "game_id", "left").agg(
        F.count("*").alias("positive_count"),
        F.countDistinct("user_id").alias("positive_users"),
        F.count_if("matched").alias("metadata_matches"),
        F.count_if(F.size("tags") > 0).alias("tagged_interactions"),
    )
    quality = counts.crossJoin(audit).crossJoin(
        owned.agg(
            F.count("*").alias("owned_count"),
            F.countDistinct("user_id").alias("users"),
            F.countDistinct("game_id").alias("games"),
        )
    )
    quality.select(
        "*",
        (F.col("valid_rows") - F.col("owned_count")).alias("duplicates"),
        F.expr("try_divide(metadata_matches, positive_count)").alias("metadata_rate"),
        F.expr("try_divide(tagged_interactions, positive_count)").alias("tag_rate"),
    ).write.parquet(f"{output}/quality")
