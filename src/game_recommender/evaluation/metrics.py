"""Aggregate ranked-list metrics on a shared evaluation cohort."""

from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F


def evaluate(
    recommendations: DataFrame,
    holdout: DataFrame,
    catalog: DataFrame,
    games: DataFrame,
    k: int,
) -> dict:
    """Return macro Recall, binary NDCG, coverage and tag-based ILD at K."""
    truth = holdout.select("user_id", "game_id").distinct()
    counts = truth.groupBy("user_id").agg(F.count("*").alias("relevant"))
    ideal = Window.partitionBy("user_id").orderBy("game_id")
    idcg = (
        truth.withColumn("position", F.row_number().over(ideal))
        .where(
            F.col("position") <= k,
        )
        .groupBy("user_id")
        .agg(F.sum(1 / F.log2(F.col("position") + 1)).alias("idcg"))
    )
    recs = recommendations.where(F.col("rank") <= k).join(counts.select("user_id"), "user_id")
    hits = recs.join(truth.withColumn("match", F.lit(True)), ["user_id", "game_id"], "left")
    observed = hits.groupBy("user_id").agg(
        F.count_if("match").alias("hits"),
        F.sum(F.when(F.col("match"), 1 / F.log2(F.col("rank") + 1)).otherwise(0)).alias("dcg"),
        F.count("*").alias("returned"),
    )
    result = (
        counts.join(idcg, "user_id")
        .join(observed, "user_id", "left")
        .fillna(
            0,
            ["hits", "dcg", "returned"],
        )
        .agg(
            F.count("*").alias("users"),
            F.avg(F.col("hits") / F.col("relevant")).alias("recall"),
            F.avg(F.col("dcg") / F.col("idcg")).alias("ndcg"),
            F.avg((F.col("returned") < k).cast("double")).alias("short_list_rate"),
        )
        .first()
        .asDict()
    )
    denominator = catalog.select("game_id").distinct().count()
    result["coverage"] = (
        recs.select("game_id").distinct().count() / denominator if denominator else None
    )
    annotated = recs.join(
        games.select("game_id", "tags", F.lit(True).alias("metadata")), "game_id", "left"
    )
    tagged = F.coalesce(F.size("tags") > 0, F.lit(False))
    per_list = (
        annotated.groupBy("user_id")
        .agg(
            F.count("*").alias("n"),
            F.count_if(tagged).alias("t"),
            F.count("metadata").alias("m"),
        )
        .withColumn("all_pairs", F.col("n") * (F.col("n") - 1) / 2)
    )
    observed_tags = annotated.where(tagged)
    pairs = (
        observed_tags.alias("a")
        .join(observed_tags.alias("b"), "user_id")
        .where(F.col("a.rank") < F.col("b.rank"))
    )
    distance = 1 - F.size(F.array_intersect("a.tags", "b.tags")) / F.size(
        F.array_union("a.tags", "b.tags")
    )
    lists = per_list.join(
        pairs.groupBy("user_id").agg(
            F.avg(distance).alias("user_ild"),
            F.count("*").alias("pairs"),
        ),
        "user_id",
        "left",
    ).fillna(0, ["pairs"])
    result.update(
        lists.agg(
            F.avg("user_ild").alias("ild"),
            F.count("user_ild").alias("ild_users"),
            F.coalesce(F.sum("pairs"), F.lit(0)).alias("ild_pairs"),
            F.try_divide(F.sum("m"), F.sum("n")).alias("metadata_rate"),
            F.try_divide(F.sum("t"), F.sum("n")).alias("tag_rate"),
            F.try_divide(F.sum("pairs"), F.sum("all_pairs")).alias("valid_pair_rate"),
            F.avg(F.when(F.col("t") == F.col("n"), F.col("user_ild"))).alias("ild_complete_lists"),
            F.avg(F.when(F.col("t") < F.col("n"), F.col("user_ild"))).alias("ild_partial_lists"),
            F.avg(
                F.when(
                    F.col("all_pairs") > 0,
                    F.coalesce("user_ild", F.lit(0)) * F.col("pairs") / F.col("all_pairs"),
                )
            ).alias("ild_lower_bound"),
        )
        .first()
        .asDict()
    )
    result["unreachable_relevant"] = truth.join(
        catalog.select("game_id"), "game_id", "left_anti"
    ).count()
    return result
