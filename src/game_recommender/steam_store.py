"""Offline, resumable Steam Store lookup for a batch of missing catalog entries."""

import argparse
import json
import os
import re
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from game_recommender.display import read_names


def retry_delay(header, default):
    if not header:
        return default
    try:
        delay = int(header)
    except ValueError:
        try:
            delay = parsedate_to_datetime(header).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError):
            return default
    return max(default, delay)


def fetch(appid, interval, retries, opener=urlopen, sleep=time.sleep):
    url = f"https://store.steampowered.com/api/appdetails?appids={appid}&l=english&cc=US"
    for attempt in range(retries + 1):
        sleep(interval)
        delay = 2**attempt
        try:
            with opener(
                Request(url, headers={"User-Agent": "spark-game-recommender/1.0"}), timeout=20
            ) as response:
                entry = json.load(response)[appid]
            if entry["success"] is False:
                name, genres, status = None, [], "unavailable"
            else:
                data = entry["data"]
                if entry["success"] is not True or str(data["steam_appid"]) != appid:
                    raise ValueError("unexpected appdetails response")
                name = data["name"].strip()
                genres = [g["description"] for g in data.get("genres", []) if g.get("description")]
                status = "ok"
            return {
                "appid": appid,
                "name": name,
                "genres": genres,
                "status": status,
                "fetched_at": datetime.now(UTC).isoformat(),
                "source": "steam_store_appdetails",
                "url": url,
            }
        except HTTPError as exc:
            if exc.code != 429 and not 500 <= exc.code <= 599:
                raise
            if attempt == retries:
                raise
            delay = retry_delay((exc.headers or {}).get("Retry-After"), delay)
        except (URLError, TimeoutError, ConnectionError, ValueError, KeyError):
            if attempt == retries:
                raise
        sleep(delay)


def enrich(
    source: Path,
    names_path: Path,
    cache: Path,
    limit: int,
    interval: float,
    retries: int,
    lookup=fetch,
) -> dict:
    if limit < 1 or not 0.5 <= interval <= 3600 or not 0 <= retries <= 8:
        raise ValueError("invalid lookup limits")
    names = read_names(names_path)
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        manifest = json.loads(
            db.execute("SELECT payload FROM sections WHERE id='manifest'").fetchone()[0]
        )
        if manifest["mode"] != "steam":
            raise ValueError("external lookups require a Steam release")
        complete = {
            r[0]
            for r in db.execute(
                "SELECT id FROM games WHERE length(trim(title))>0 AND json_array_length(genres)>0"
            )
        }
    cache.mkdir(parents=True, exist_ok=True)
    result = {"queried": 0, "cached": 0, "ok": 0, "unavailable": 0}
    for gid in sorted(names, key=lambda gid: (-names[gid]["positive"], gid)):
        if gid in complete or not re.fullmatch(r"[1-9][0-9]{0,9}", gid) or int(gid) > 4294967295:
            continue
        target = cache / f"{gid}.json"
        if target.exists():
            result["cached"] += 1
            continue
        if result["queried"] == limit:
            break
        record = lookup(gid, interval, retries)
        with tempfile.NamedTemporaryFile(dir=cache, mode="w", delete=False) as handle:
            tmp = Path(handle.name)
            try:
                json.dump(record, handle, ensure_ascii=False)
                handle.flush()
                try:
                    os.link(tmp, target)
                except FileExistsError:
                    pass
            finally:
                tmp.unlink(missing_ok=True)
        result["queried"] += 1
        result[record["status"]] += 1
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("source", "names", "cache"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--interval", type=float, default=2)
    parser.add_argument("--retries", type=int, default=3)
    args = parser.parse_args()
    print(
        json.dumps(
            enrich(args.source, args.names, args.cache, args.limit, args.interval, args.retries)
        )
    )


if __name__ == "__main__":
    main()
