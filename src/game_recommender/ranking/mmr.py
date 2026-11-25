"""Deterministic Maximal Marginal Relevance with Jaccard tag similarity."""


def similarity(left: set[str], right: set[str], missing_similarity: float = 0.0) -> float:
    """Compute Jaccard similarity, with zero evidence for empty features."""
    return len(left & right) / len(left | right) if left and right else missing_similarity


def mmr(rows: list, k: int, relevance: float, missing_similarity: float = 0.0) -> list:
    """Select a deterministic list using normalized relevance and Jaccard redundancy."""
    if not 0 <= relevance <= 1 or not 0 <= missing_similarity <= 1:
        raise ValueError("relevance must be between zero and one")
    remaining = sorted(rows, key=lambda row: (-row["score"], row["game_id"]))
    if not remaining:
        return []
    high, low = remaining[0]["score"], remaining[-1]["score"]
    features = {row["game_id"]: set(row["features"] or []) for row in remaining}
    selected = [remaining.pop(0)] if k > 0 else []
    while remaining and len(selected) < k:

        def objective(row):
            normalized = (row["score"] - low) / (high - low) if high > low else 1.0
            redundancy = max(
                similarity(features[row["game_id"]], features[other["game_id"]], missing_similarity)
                for other in selected
            )
            return relevance * normalized - (1 - relevance) * redundancy

        winner = max(range(len(remaining)), key=lambda index: objective(remaining[index]))
        selected.append(remaining.pop(winner))
    return selected
