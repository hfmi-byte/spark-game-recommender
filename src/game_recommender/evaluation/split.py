"""Deterministic user-level random holdout."""

from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F


def split_interactions(positive: DataFrame, seed: int, min_games: int = 5) -> DataFrame:
    """Keep low-activity users in training and label eligible holdouts."""
    if min_games < 3:
        raise ValueError("min_games must be at least 3")
    users = Window.partitionBy("user_id")
    ordered = users.orderBy(F.xxhash64("user_id", "game_id", F.lit(seed)), "game_id")
    return positive.withColumn(
        "split",
        F.when(
            F.count("*").over(users) >= min_games,
            F.when(F.row_number().over(ordered) == 1, "validation")
            .when(F.row_number().over(ordered) == 2, "test")
            .otherwise("train"),
        ).otherwise("train"),
    )
