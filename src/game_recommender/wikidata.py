"""Collect a fixed campaign of exact Steam AppID matches from Wikidata Query Service."""

import argparse
import base64
import csv
import io
import json
import os
import re
import sqlite3
import tempfile
import time
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from game_recommender.display import read_names
from game_recommender.release import encode
from game_recommender.steam_store import retry_delay

ENDPOINT = "https://query.wikidata.org/sparql"
SOURCE = "wikidata"
MAX_GAMES = 100
STATUSES = ("matched", "no_match", "ambiguous", "failed", "pending")
FIELDS = ("genres", "release_dates", "developers")


def valid_appid(value: str) -> bool:
    return bool(re.fullmatch(r"[1-9][0-9]{0,9}", value)) and int(value) <= 4294967295


def select_targets(source: Path, names: dict, limit: int) -> list[str]:
    """Select owned games absent from the historical catalog by full positive counts."""
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        sections = dict(
            db.execute("SELECT id,payload FROM sections WHERE id IN ('manifest','statistics')")
        )
        if json.loads(sections["manifest"])["mode"] != "steam":
            raise ValueError("Wikidata collection requires a Steam release")
        catalog = {row[0] for row in db.execute("SELECT id FROM games")}
    quality = json.loads(sections["statistics"])["quality"]
    counts = (
        len(names),
        sum(row["owners"] for row in names.values()),
        sum(row["positive"] for row in names.values()),
        sum(names[gid]["positive"] for gid in catalog & names.keys()),
    )
    if counts != tuple(
        quality[k] for k in ("games", "owned_count", "positive_count", "metadata_matches")
    ):
        raise ValueError("ownership index does not match the Steam snapshot population")
    return sorted(
        (gid for gid in names.keys() - catalog if valid_appid(gid)),
        key=lambda gid: (-names[gid]["positive"], int(gid)),
    )[:limit]


def query_for(ids: list[str]) -> str:
    if not ids or not all(valid_appid(gid) for gid in ids):
        raise ValueError("invalid AppID in query batch")
    values = " ".join(f'"{gid}"' for gid in ids)
    return f"""SELECT DISTINCT ?appid ?item ?field ?value WHERE {{
  VALUES ?appid {{ {values} }}
  ?item wdt:P1733 ?appid .
  {{
    {{ BIND("entity" AS ?field) }}
    UNION {{ BIND("title" AS ?field) ?item rdfs:label ?value FILTER(LANG(?value) = "en") }}
    UNION {{
      BIND("genres" AS ?field) ?item wdt:P136/rdfs:label ?value FILTER(LANG(?value) = "en")
    }}
    UNION {{
      BIND("release_dates" AS ?field)
      ?item p:P577 ?statement .
      ?statement a wikibase:BestRank ; psv:P577 ?date .
      ?date wikibase:timeValue ?value ; wikibase:timePrecision ?precision .
      FILTER(?precision >= 11)
    }}
    UNION {{
      BIND("developers" AS ?field) ?item wdt:P178/rdfs:label ?value FILTER(LANG(?value) = "en")
    }}
  }}
}}"""


def parse_bindings(ids: list[str], response: dict) -> list[dict]:
    """Collapse repeated bindings by entity. Return details only for a unique QID."""
    entities = {gid: {} for gid in ids}
    bindings = response["results"]["bindings"]
    if not isinstance(bindings, list):
        raise ValueError("invalid SPARQL bindings")
    for binding in bindings:
        gid = binding["appid"]["value"]
        uri = binding["item"]["value"]
        entity = re.fullmatch(r"https?://www\.wikidata\.org/entity/(Q[1-9][0-9]*)", uri)
        field = binding["field"]["value"]
        if gid not in entities or not entity or field not in ("entity", "title", *FIELDS):
            raise ValueError("unexpected AppID, entity or field in SPARQL result")
        details = entities[gid].setdefault(entity[1], {})
        value = binding.get("value", {}).get("value", "").strip()
        if value and field != "entity":
            details.setdefault(field, set()).add(value)
    rows = []
    for gid, matches in entities.items():
        qids = sorted(matches)
        status = "matched" if len(qids) == 1 else "ambiguous" if qids else "no_match"
        details = matches[qids[0]] if status == "matched" else {}
        rows.append(
            {
                "appid": gid,
                "status": status,
                "qids": qids,
                "title": min(details.get("title", ()), default=None),
                **{key: sorted(details.get(key, ())) for key in FIELDS},
            }
        )
    return rows


def write_text(path: Path, content: str) -> None:
    """Replace one generated file atomically within its directory."""
    stream = tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(content)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def write_report(directory: Path, name: str, report: dict) -> None:
    write_text(directory / f"{name}.json", encode(report) + "\n")
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(("metric", "value"))

    def flatten(value, key=""):
        for name, child in value.items():
            column = f"{key}.{name}" if key else name
            if isinstance(child, dict):
                flatten(child, column)
            else:
                writer.writerow((column, encode(child) if isinstance(child, list) else child))

    flatten(report)
    write_text(directory / f"{name}.csv", buffer.getvalue())


def fetch_attempt(ids, user_agent, timeout, opener):
    query = query_for(ids)
    request = Request(
        f"{ENDPOINT}?{urlencode({'query': query, 'format': 'json'})}",
        headers={"User-Agent": user_agent, "Accept": "application/sparql-results+json"},
    )
    start = time.monotonic()
    raw, http_status, retry_after, error, rows = b"", None, None, None, []
    transient = False
    try:
        with opener(request, timeout=timeout) as response:
            http_status = response.status
            raw = response.read()
        rows = parse_bindings(ids, json.loads(raw))
    except HTTPError as exc:
        with exc:
            http_status = exc.code
            retry_after = (exc.headers or {}).get("Retry-After")
            transient = exc.code == 429 or 500 <= exc.code <= 599
            error = str(exc)
            try:
                raw = exc.read()
            except OSError:
                pass
    except (OSError, HTTPException, KeyError, ValueError, TypeError, AttributeError) as exc:
        transient = True
        error = f"{type(exc).__name__}: {exc}"
    try:
        body = raw.decode("utf-8")
        encoding = "utf-8"
    except UnicodeDecodeError:
        body, encoding = base64.b64encode(raw).decode("ascii"), "base64"
    return {
        "source": SOURCE,
        "endpoint": ENDPOINT,
        "query": query,
        "appids": ids,
        "fetched_at": datetime.now(UTC).isoformat(),
        "http_status": http_status,
        "http_seconds": time.monotonic() - start,
        "body": body,
        "body_encoding": encoding,
        "retry_after": retry_after,
        "transient": transient,
        "error": error,
        "rows": rows,
    }


def collect(
    source: Path,
    names_path: Path,
    directory: Path,
    user_agent: str,
    *,
    limit: int = MAX_GAMES,
    batch_size: int = 20,
    interval: float = 5,
    timeout: float = 30,
    retries: int = 2,
    opener=urlopen,
    sleep=time.sleep,
) -> dict:
    """Resume a fixed selection from the attempt journal and export campaign results."""
    if not 1 <= limit <= MAX_GAMES or not 1 <= batch_size <= 20 or not 0 <= retries <= 3:
        raise ValueError("invalid target count, batch size or retry budget")
    if not 1 <= interval <= 3600 or not 1 <= timeout <= 120:
        raise ValueError("invalid request interval or timeout")
    if not re.fullmatch(r"[\x20-\x7e]+", user_agent) or not re.search(
        r"https?://|[^\s]+@[^\s]+", user_agent
    ):
        raise ValueError("User-Agent must include a project URL or contact email")
    names = read_names(names_path)
    ids = select_targets(source, names, limit)
    selection = {
        "source": SOURCE,
        "target_limit": limit,
        "appids": ids,
        "positive": {gid: names[gid]["positive"] for gid in ids},
    }
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / ".lock", timeout=0)) as lock:
        lock.execute("BEGIN EXCLUSIVE")
        manifest = directory / "selection.json"
        if manifest.exists() and json.loads(manifest.read_text()) != selection:
            raise ValueError("campaign selection changed; choose a new output directory")
        write_text(manifest, encode(selection) + "\n")
        journal = directory / "attempts"
        journal.mkdir(exist_ok=True)
        attempts = [json.loads(path.read_text()) for path in sorted(journal.glob("*.json"))]
        rows = {}

        def apply_attempt(attempt, filename):
            for gid in attempt["appids"]:
                rows[gid] = {"appid": gid, "status": "failed", "qids": []}
            for row in attempt["rows"]:
                rows[row["appid"]] = dict(row)
            for gid in attempt["appids"]:
                rows[gid].update(source=SOURCE, fetched_at=attempt["fetched_at"], attempt=filename)

        for index, attempt in enumerate(attempts, 1):
            apply_attempt(attempt, f"{index:06d}.json")
        remaining = [gid for gid in ids if rows.get(gid, {}).get("status") in (None, "failed")]
        initial_count = len(attempts)
        stopped = False
        for offset in range(0, len(remaining), batch_size):
            batch = remaining[offset : offset + batch_size]
            for retry in range(retries + 1):
                if attempts:
                    sleep(max(interval, attempts[-1]["next_request_at"] - time.time()))
                attempt = fetch_attempt(batch, user_agent, timeout, opener)
                cooldown = retry_delay(attempt["retry_after"], max(interval, 2**retry))
                attempt["next_request_at"] = time.time() + cooldown
                filename = f"{len(attempts) + 1:06d}.json"
                write_text(journal / filename, encode(attempt) + "\n")
                attempts.append(attempt)
                apply_attempt(attempt, filename)
                if attempt["error"] is None:
                    break
                if not attempt["transient"] or retry == retries:
                    stopped = True
                    break
            if stopped:
                break
        results = [
            rows.get(gid, {"appid": gid, "status": "pending", "qids": [], "source": SOURCE})
            for gid in ids
        ]
        counts = Counter(row["status"] for row in results)
        report = {
            **selection,
            "target_count": len(ids),
            "requests": len(attempts),
            "requests_this_run": len(attempts) - initial_count,
            "http_seconds": sum(attempt["http_seconds"] for attempt in attempts),
            "statuses": {status: counts[status] for status in STATUSES},
        }
        write_text(directory / "results.jsonl", "".join(encode(row) + "\n" for row in results))
        write_report(directory, "collection", report)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("source", "names", "out"):
        parser.add_argument("--" + flag, required=True, type=Path)
    parser.add_argument("--user-agent", required=True)
    parser.add_argument("--limit", type=int, default=MAX_GAMES)
    parser.add_argument("--batch-size", type=int, default=20)
    parser.add_argument("--interval", type=float, default=5)
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--retries", type=int, default=2)
    args = parser.parse_args()
    report = collect(
        args.source,
        args.names,
        args.out,
        args.user_agent,
        limit=args.limit,
        batch_size=args.batch_size,
        interval=args.interval,
        timeout=args.timeout,
        retries=args.retries,
    )
    print(encode(report))
    if report["statuses"]["failed"] or report["statuses"]["pending"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
