"""Steam JSON Lines ingestion and quality auditing."""

import ast
import json
import math
from collections.abc import Iterator
from functools import partial
from html import unescape

from pyspark.sql import DataFrame, Row, SparkSession
from pyspark.sql import functions as F


def finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("non-finite JSON number")
    return value


def parse_record(raw: str) -> dict | None:
    """Parse one Steam line, including historical Python dictionary literals."""
    if len(raw) > 4_000_000:
        return None
    try:
        try:
            record = json.loads(raw, parse_constant=finite_float, parse_float=finite_float)
        except ValueError:
            record = ast.literal_eval(raw)
            # Reject non-JSON values in legacy literals as in the original reader.
            json.dumps(record, allow_nan=False)
        return record if isinstance(record, dict) else None
    except (ValueError, SyntaxError, TypeError, OverflowError, RecursionError):
        return None


def normalized_records(rows: Iterator[Row]) -> Iterator[tuple]:
    """Stream JSON to the JVM schema reader without a scalar Python UDF queue."""
    for row in rows:
        record = parse_record(row.value)
        try:
            yield (json.dumps(record, allow_nan=False) if record is not None else None,)
        except ValueError:
            yield (None,)


def read_records(spark: SparkSession, path: str, schema: str) -> DataFrame:
    lines = spark.read.text(path).rdd.mapPartitions(normalized_records)
    return spark.createDataFrame(lines, "value string").select(
        F.from_json("value", schema).alias("record")
    )


def string_field(value) -> str | None:
    """Match string fields in the Steam schema, including numeric raw IDs."""
    if value is None or isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def item_rows(rows: Iterator[Row], *, names_only: bool) -> Iterator[tuple]:
    """Expand one input line at a time; never attach the parent array to a child."""
    for row in rows:
        record = parse_record(row.value)
        user = string_field(record.get("user_id")) if record else None
        user = user.strip(" ") if user else user
        items = record.get("items") if record else None
        if not isinstance(items, (list, tuple)) or not items:
            # Preserve explode_outer semantics for the quality audit.
            if not names_only:
                yield user, None, None, None, record is None
            continue
        for item in items:
            if not isinstance(item, dict):
                if not names_only:
                    yield user, None, None, None, False
                continue
            game = string_field(item.get("item_id"))
            game = game.strip(" ") if game else game
            spelling = string_field(item.get("item_name"))
            name = " ".join(unescape(spelling).split()) if spelling else None
            if names_only:
                if user and game and name:
                    yield user, game, name
            else:
                yield user, game, name, string_field(item.get("playtime_forever")), False


def read_item_rows(spark: SparkSession, path: str, *, names_only: bool) -> DataFrame:
    rows = spark.read.text(path).rdd.mapPartitions(partial(item_rows, names_only=names_only))
    schema = "user_id string, game_id string, name string"
    if names_only:
        return spark.createDataFrame(rows, schema)
    return spark.createDataFrame(rows, schema + ", raw_minutes string, bad_record boolean").select(
        "user_id",
        "game_id",
        "name",
        "bad_record",
        F.expr("try_cast(raw_minutes as bigint)").alias("minutes"),
    )


def item_names(rows: DataFrame, owned: DataFrame) -> DataFrame:
    """Count distinct historical users per spelling; ties use lexical order."""
    names = rows.select("user_id", "game_id", "name").where(
        "length(user_id)>0 and length(game_id)>0 and length(name)>0"
    )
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


def export_names(
    spark: SparkSession, items: str, output: str, owned_path: str | None = None
) -> None:
    """Write a new name index, optionally taking its denominators from cleaned Parquet."""
    if owned_path is not None:
        owned = spark.read.parquet(owned_path).select("game_id", "playtime_minutes")
        names = read_item_rows(spark, items, names_only=True)
        item_names(names, owned).write.json(output)
        return

    # Two consumers of the raw input. Cache only flattened columns, never the user document.
    rows = read_item_rows(spark, items, names_only=False).persist()
    try:
        owned, _ = clean_items(rows)
        item_names(rows, owned).write.json(output)
    finally:
        rows.unpersist()


def clean_items(raw: DataFrame) -> tuple[DataFrame, DataFrame]:
    """Return distinct owned games and audit counts before deduplication."""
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
    rows = read_item_rows(spark, items, names_only=False).persist()
    try:
        write_tables(spark, rows, games, output)
    finally:
        rows.unpersist()


def write_tables(spark: SparkSession, rows: DataFrame, games: str, output: str) -> None:
    owned, audit = clean_items(rows)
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
    item_names(rows, owned).write.json(f"{output}/item_names")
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
