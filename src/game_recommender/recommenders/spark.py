"""Distributed batch recommenders using a shared candidate schema."""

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


def popularity(train: DataFrame, users: DataFrame, k: int) -> DataFrame:
    """Cross join only a prefix sufficient for each user's unseen top K."""
    largest = (
        train.join(users, "user_id")
        .groupBy("user_id")
        .count()
        .agg(
            F.coalesce(F.max("count"), F.lit(0)).alias("maximum"),
        )
        .first()
        .maximum
    )
    prefix = popularity_scores(train).orderBy(F.desc("score"), "game_id").limit(k + largest)
    return candidates(users.crossJoin(F.broadcast(prefix)), train, "popularity", k)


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
            F.col("seed_game") != F.col("game_id"),
        )
        .groupBy("seed_game", "game_id")
        .agg(F.count("*").alias("common"))
    )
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
    largest = (
        train.join(users, "user_id")
        .groupBy("user_id")
        .count()
        .agg(
            F.coalesce(F.max("count"), F.lit(0)).alias("maximum"),
        )
        .first()
        .maximum
    )
    scores = (
        model.recommendForUserSubset(selected, k + largest)
        .select(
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
