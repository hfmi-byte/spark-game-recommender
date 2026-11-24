"""Generate a deterministic synthetic Steam-style input set."""

import argparse
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    genres = ("strategy", "adventure", "simulation", "action")
    with (args.directory / "games.jsonl").open("w", encoding="utf-8") as handle:
        for index in range(28):
            group = index % len(genres)
            game = {
                "id": str(1000 + index),
                "title": f"演示游戏 {index + 1:02}",
                "genres": [genres[group], "indie"],
                "tags": [genres[group], "solo" if index < 14 else "co-op"],
            }
            print(json.dumps(game, ensure_ascii=False), file=handle)
    with (args.directory / "items.jsonl").open("w", encoding="utf-8") as handle:
        for user in range(32):
            items = [
                {
                    "item_id": str(1000 + ((user % 4) + (item + user // 4) * 4) % 28),
                    "playtime_forever": (10 + user) * (item + 1),
                }
                for item in range(6)
            ]
            items.append(
                {
                    "item_id": str(1000 + ((user + 1) % 4 + user // 4 * 4) % 28),
                    "playtime_forever": 75,
                }
            )
            items.extend(
                [
                    items[0],
                    {"item_id": "9999", "playtime_forever": 5},
                    {"item_id": "9998", "playtime_forever": 0},
                ]
            )
            print(json.dumps({"user_id": f"demo-{user + 1:02}", "items": items}), file=handle)


if __name__ == "__main__":
    main()
