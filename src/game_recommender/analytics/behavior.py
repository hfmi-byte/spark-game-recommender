"""Spark aggregations for behavior profiles and catalog analytics."""

from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F


def profiles(owned: DataFrame, games: DataFrame) -> DataFrame:
    """Aggregate ownership, positive play and genre preferences."""
    totals = owned.groupBy("user_id").agg(
        F.count("*").alias("owned"),
        F.count_if(F.col("playtime_minutes") > 0).alias("played"),
        F.sum(F.coalesce("playtime_minutes", F.lit(0))).alias("minutes"),
    )
    preferences = (
        owned.where("playtime_minutes > 0")
        .join(games, "game_id")
        .select(
            "user_id",
            "playtime_minutes",
            F.explode("genres").alias("genre"),
        )
        .groupBy("user_id", "genre")
        .agg(F.sum("playtime_minutes").alias("minutes"))
    )
    order = Window.partitionBy("user_id").orderBy(F.desc("playtime_minutes"), "game_id")
    history = (
        owned.where("playtime_minutes > 0")
        .withColumn("rank", F.row_number().over(order))
        .where("rank <= 20")
        .join(games.select("game_id", "title"), "game_id", "left")
        .groupBy("user_id")
        .agg(
            F.sort_array(
                F.collect_list(
                    F.struct("rank", F.col("game_id").alias("id"), "title", "playtime_minutes")
                )
            ).alias("history")
        )
    )
    return totals.join(history, "user_id", "left").join(
        preferences.groupBy("user_id").agg(
            F.sort_array(F.collect_list(F.struct("minutes", "genre")), asc=False).alias("genres"),
        ),
        "user_id",
        "left",
    )


def distributions(profile: DataFrame, games: DataFrame, positive: DataFrame) -> dict:
    """Build binned distributions and bounded summaries for visualization."""
    counts = positive.groupBy("game_id").count()
    played = profile.withColumn("bucket", (F.floor(F.col("played") / 10) * 10))
    duration = profile.withColumn("bucket", (F.floor(F.col("minutes") / 600) * 600))
    genre_list = games.select("game_id", F.explode("genres").alias("genre"))
    return {
        "games_per_user": played.groupBy("bucket").count().orderBy("bucket").limit(200),
        "minutes_per_user": duration.groupBy("bucket").count().orderBy("bucket").limit(200),
        "players_per_game": counts.withColumn("bucket", F.floor(F.log2("count")))
        .groupBy("bucket")
        .count()
        .orderBy("bucket"),
        "genres": genre_list.groupBy("genre").count().orderBy(F.desc("count"), "genre").limit(30),
        "tags": games.select(F.explode("tags").alias("tag"))
        .groupBy("tag")
        .count()
        .orderBy(F.desc("count"), "tag")
        .limit(30),
        "genre_pairs": genre_list.alias("a")
        .join(genre_list.alias("b"), "game_id")
        .where(F.col("a.genre") < F.col("b.genre"))
        .groupBy(F.col("a.genre").alias("left"), F.col("b.genre").alias("right"))
        .count()
        .orderBy(F.desc("count"), "left", "right")
        .limit(30),
        "activity": profile.agg(F.count_if(F.col("played") >= 100).alias("high_activity_users")),
        "long_tail": counts.agg(
            F.count_if(F.col("count") <= 5).alias("games_with_at_most_5_players")
        ),
    }
