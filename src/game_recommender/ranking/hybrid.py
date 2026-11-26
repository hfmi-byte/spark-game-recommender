"""Rank fusion and bounded per-user diversity optimization."""

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

from game_recommender.ranking.mmr import mmr
from game_recommender.recommenders.spark import top_k


def fuse(frames: list[DataFrame], k: int, offset: int, weights: dict) -> DataFrame:
    """Aggregate reciprocal ranks across candidate sources."""
    combined = frames[0]
    for frame in frames[1:]:
        combined = combined.unionByName(frame)
    weight_map = (
        F.create_map(
            *[
                value
                for source, weight in sorted(weights.items())
                for value in (F.lit(source), F.lit(weight))
            ]
        )
        if weights
        else None
    )
    weight = F.element_at(weight_map, F.col("source")) if weights else F.lit(1.0)
    scores = (
        combined.where(weight > 0)
        .groupBy("user_id", "game_id")
        .agg(
            F.sum(weight / (F.lit(offset) + F.col("rank"))).alias("score"),
        )
    )
    return top_k(scores, "user_id", "game_id", k).withColumn("source", F.lit("hybrid"))


def rerank(
    fused: DataFrame, games: DataFrame, k: int, relevance: float, missing_similarity: float = 0.0
) -> DataFrame:
    """Apply MMR to an already bounded candidate list for each user."""
    annotated = fused.join(
        games.select("game_id", F.col("tags").alias("features")), "game_id", "left"
    )
    grouped = annotated.groupBy("user_id").agg(
        F.collect_list(F.struct("game_id", "score", "features")).alias("pool"),
    )
    select = F.udf(
        lambda rows: [
            (row["game_id"], row["score"]) for row in mmr(rows, k, relevance, missing_similarity)
        ],
        "array<struct<game_id:string,score:double>>",
    )
    return grouped.select("user_id", F.posexplode(select("pool")).alias("position", "hit")).select(
        "user_id",
        "hit.game_id",
        "hit.score",
        (F.col("position") + 1).alias("rank"),
        F.lit(f"mmr_{relevance:g}").alias("source"),
    )
