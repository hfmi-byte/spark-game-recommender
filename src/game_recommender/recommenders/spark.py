"""Distributed batch recommenders using a shared candidate schema."""

from collections.abc import Iterator

from pyspark.ml.feature import StringIndexer
from pyspark.ml.recommendation import ALS, ALSModel
from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F

KEYS = ["user_id", "game_id"]


def top_k(frame: DataFrame, group: str, tie: str, k: int) -> DataFrame:
    order = Window.partitionBy(group).orderBy(F.desc("score"), tie)
    return frame.withColumn("rank", F.row_number().over(order)).where(F.col("rank") <= k)


def candidates(scores: DataFrame, train: DataFrame, source: str, k: int) -> DataFrame:
    unseen = scores.join(train.select(*KEYS), KEYS, "left_anti")
    return top_k(unseen, "user_id", "game_id", k).select(
        *KEYS,
        F.col("score").cast("double"),
        "rank",
        F.lit(source).alias("source"),
    )


def popularity_scores(train: DataFrame) -> DataFrame:
    return train.groupBy("game_id").agg(F.count("*").alias("score"))


def history_buckets(train: DataFrame, users: DataFrame) -> Iterator[tuple[DataFrame, int]]:
    """Yield distributed subsets with their actual maximum training history."""
    counts = train.groupBy("user_id").count()
    sizes = users.join(counts, "user_id", "left").fillna(0, ["count"])
    bucket = F.lit(4)
    for index, limit in reversed(list(enumerate((32, 128, 512, 2048)))):
        bucket = F.when(F.col("count") <= limit, index).otherwise(bucket)
    assigned = sizes.withColumn("_bucket", bucket)
    # Exactly five possible summaries, independent of user cardinality.
    maxima = assigned.groupBy("_bucket").agg(F.max("count").alias("maximum")).take(5)
    for row in maxima:
        yield (
            assigned.where(F.col("_bucket") == row["_bucket"]).drop("_bucket", "count"),
            row.maximum,
        )


def popularity(train: DataFrame, users: DataFrame, k: int) -> DataFrame:
    """Cross join a sufficient ordered catalog prefix per history bucket."""
    ordered = popularity_scores(train).orderBy(F.desc("score"), "game_id")
    scores = users.limit(0).crossJoin(ordered.limit(0))
    for subset, maximum in history_buckets(train, users):
        prefix = ordered.limit(k + maximum)
        scores = scores.unionByName(subset.crossJoin(F.broadcast(prefix)))
    return candidates(scores, train, "popularity", k)


def itemcf_neighbors(train: DataFrame, max_history: int, neighbors: int) -> DataFrame:
    """Compute cosine-normalized co-occurrence on bounded user histories."""
    history = top_k(
        train.withColumn("score", F.col("playtime_minutes")),
        "user_id",
        "game_id",
        max_history,
    ).select(*KEYS)
    support = history.groupBy("game_id").agg(F.count("*").alias("frequency"))
    pairs = (
        history.withColumnRenamed("game_id", "seed_game")
        .join(history, "user_id")
        .where(
            F.col("seed_game") < F.col("game_id"),
        )
        .groupBy("seed_game", "game_id")
        .agg(F.count("*").alias("common"))
    )
    # Expand both directions after aggregation, without duplicating the join plan.
    pairs = pairs.select(
        "common",
        F.explode(
            F.array(
                F.struct("seed_game", "game_id"),
                F.struct(F.col("game_id").alias("seed_game"), F.col("seed_game").alias("game_id")),
            )
        ).alias("edge"),
    ).select("common", "edge.*")
    scores = (
        pairs.join(support, "game_id")
        .join(
            support.select(
                F.col("game_id").alias("seed_game"),
                F.col("frequency").alias("seed_frequency"),
            ),
            "seed_game",
        )
        .select(
            "seed_game",
            "game_id",
            (F.col("common") / F.sqrt(F.col("frequency") * F.col("seed_frequency"))).alias("score"),
        )
    )
    return top_k(scores, "seed_game", "game_id", neighbors)


def neighbor_candidates(
    neighbors: DataFrame,
    train: DataFrame,
    users: DataFrame,
    source: str,
    k: int,
) -> DataFrame:
    history = train.join(users, "user_id").select("user_id", F.col("game_id").alias("seed_game"))
    scores = history.join(neighbors, "seed_game").groupBy(*KEYS).agg(F.sum("score").alias("score"))
    return candidates(scores, train, source, k)


def content_neighbors(
    games: DataFrame,
    train: DataFrame,
    term_cap: int,
    neighbors: int,
) -> DataFrame:
    """Compute cosine TF-IDF using bounded inverted lists instead of all game pairs."""
    catalog = games.join(train.select("game_id").distinct(), "game_id")
    terms = catalog.select(
        "game_id",
        F.explode(
            F.concat(
                F.transform("genres", lambda term: F.concat(F.lit("genre:"), term)),
                F.transform("tags", lambda term: F.concat(F.lit("tag:"), term)),
            )
        ).alias("term"),
    )
    size = catalog.count()
    frequency = terms.groupBy("term").count().where(F.col("count") <= term_cap)
    weights = terms.join(frequency, "term").select(
        "game_id",
        "term",
        (F.log(F.lit(size + 1) / (F.col("count") + 1)) + 1).alias("weight"),
    )
    norms = weights.groupBy("game_id").agg(F.sqrt(F.sum(F.col("weight") ** 2)).alias("norm"))
    vectors = weights.join(norms, "game_id").select(
        "game_id",
        "term",
        (F.col("weight") / F.col("norm")).alias("weight"),
    )
    seeds = vectors.select(
        F.col("game_id").alias("seed_game"),
        "term",
        F.col("weight").alias("seed_weight"),
    )
    scores = (
        seeds.join(vectors, "term")
        .where(F.col("seed_game") != F.col("game_id"))
        .groupBy(
            "seed_game",
            "game_id",
        )
        .agg(F.sum(F.col("weight") * F.col("seed_weight")).alias("score"))
    )
    return top_k(scores, "seed_game", "game_id", neighbors)


def fit_als(train: DataFrame, output: str, weighted: bool, options: dict) -> None:
    """Fit and save an implicit ALS model and its two ID maps."""
    indexed = train
    for name in KEYS:
        column = f"{name}_idx"
        indexer = StringIndexer(inputCol=name, outputCol=column, stringOrderType="alphabetAsc")
        mapping = (
            indexer.fit(train.select(name).distinct())
            .transform(
                train.select(name).distinct(),
            )
            .select(name, F.col(column).cast("int"))
        )
        mapping.write.parquet(f"{output}/{name}")
        indexed = indexed.join(mapping, name)
    rating = F.log1p("playtime_minutes") if weighted else F.lit(1.0)
    ALS(
        userCol="user_id_idx",
        itemCol="game_id_idx",
        ratingCol="rating",
        implicitPrefs=True,
        coldStartStrategy="drop",
        **options,
    ).fit(indexed.withColumn("rating", rating)).write().save(f"{output}/model")


def recommend_als(
    train: DataFrame, users: DataFrame, output: str, source: str, k: int
) -> DataFrame:
    model = ALSModel.load(f"{output}/model")
    spark = train.sparkSession
    user_map = spark.read.parquet(f"{output}/user_id")
    game_map = spark.read.parquet(f"{output}/game_id")
    selected = users.join(user_map, "user_id")
    buckets = list(history_buckets(train, selected))
    if not buckets:
        empty = train.select(*KEYS, F.lit(0.0).alias("score")).limit(0)
        return candidates(empty, train, source, k)
    original_depth = k + max(maximum for _, maximum in buckets)
    parts = []
    tied_users = []
    for subset, maximum in buckets:
        depth = k + maximum
        # Probe one extra item when a smaller prefix could split a score tie.
        probe = depth < original_depth
        part = model.recommendForUserSubset(subset.select("user_id_idx"), depth + int(probe))
        if probe:
            ratings = F.col("recommendations.rating")
            boundary_tie = F.coalesce(
                F.get(ratings, depth - 1) == F.get(ratings, depth), F.lit(False)
            )
            tied_users.append(part.where(boundary_tie).select("user_id_idx"))
            part = part.where(~boundary_tie).withColumn(
                "recommendations", F.slice("recommendations", 1, depth)
            )
        parts.append(part)
    if tied_users:
        tied = tied_users[0]
        for subset in tied_users[1:]:
            tied = tied.unionByName(subset)
        parts.append(model.recommendForUserSubset(tied, original_depth))
    hits = parts[0]
    for part in parts[1:]:
        hits = hits.unionByName(part)
    scores = (
        hits.select(
            "user_id_idx",
            F.explode("recommendations").alias("hit"),
        )
        .select(
            "user_id_idx",
            F.col("hit.game_id_idx").alias("game_id_idx"),
            F.col("hit.rating").alias("score"),
        )
        .join(user_map, "user_id_idx")
        .join(game_map, "game_id_idx")
    )
    return candidates(scores, train, source, k)


def content_candidates(
    neighbors: DataFrame,
    train: DataFrame,
    users: DataFrame,
    k: int,
    weighting: str,
    normalize: bool,
) -> DataFrame:
    """Aggregate bounded cosine neighbors, optionally normalizing each seed's vote mass."""
    if weighting not in {"binary", "playtime"}:
        raise ValueError("history weighting must be binary or playtime")
    if normalize:
        neighbors = neighbors.withColumn(
            "score", F.col("score") / F.sum("score").over(Window.partitionBy("seed_game"))
        )
    weight = F.log1p("playtime_minutes") if weighting == "playtime" else F.lit(1.0)
    history = train.join(users, "user_id").select(
        "user_id", F.col("game_id").alias("seed_game"), weight.alias("weight")
    )
    scores = (
        history.join(neighbors, "seed_game")
        .groupBy(*KEYS)
        .agg(F.sum(F.col("weight") * F.col("score")).alias("score"))
    )
    return candidates(scores, train, "content", k)
