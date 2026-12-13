#!/usr/bin/env python3
"""job-alert-bot orchestrator.

Polls configured job sources (USAJobs, Adzuna, SerpAPI Google Jobs, ATS
boards), dedups against a SQLite store, scores each posting, and sends new
above-threshold matches to Telegram (or stdout if Telegram isn't wired up).

Usage:
    python main.py --dry-run           # fixtures only, no network, temp db
    python main.py                     # live run, respects per-source intervals
    python main.py --source adzuna     # run a single source
    python main.py --reset-budget      # clear the SerpAPI daily call budget
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from request_errors import describe_error
from score import score_job
from store import JobRecord, Store
import notify
from sources import adzuna, ats_boards, serpapi_jobs, usajobs

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.yaml"
FIXTURES_DIR = BASE_DIR / "fixtures"
ENV_FILE_PATH = BASE_DIR / ".env"

# Sources that take (config, dry_run, fixtures_dir, env) -> list[JobRecord]
SIMPLE_SOURCES = {
    "usajobs": usajobs.fetch,
    "adzuna": adzuna.fetch,
    "ats_boards": ats_boards.fetch,
}

# min_interval_hours lookup key per source, and config section key
SOURCE_INTERVAL_CONFIG = {
    "usajobs": ("usajobs", "min_interval_hours"),
    "adzuna": ("adzuna", "min_interval_hours"),
    "serpapi": ("serpapi", "min_interval_hours"),
    "ats_boards": ("ats_boards", "min_interval_hours"),
}

ALL_SOURCE_NAMES = ["usajobs", "adzuna", "serpapi", "ats_boards"]


def load_dotenv(path: Path) -> dict[str, str]:
    """Tiny hand-rolled .env parser. No python-dotenv dependency.

    Supports `KEY=value` lines, ignores blank lines and lines starting with
    '#'. Strips matching surrounding quotes from the value. Does not
    support multi-line values or export prefixes beyond a simple strip.
    """
    result: dict[str, str] = {}
    if not path.exists():
        return result
    with open(path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            if "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            result[key] = value
    return result


def build_env() -> dict[str, str]:
    """Merge .env file values under real environment variables (env wins)."""
    env: dict[str, str] = {}
    env.update(load_dotenv(ENV_FILE_PATH))
    for key in (
        "USAJOBS_EMAIL",
        "USAJOBS_API_KEY",
        "ADZUNA_APP_ID",
        "ADZUNA_APP_KEY",
        "SERPAPI_KEY",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "JOBBOT_DB",
    ):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def load_config(path: Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def resolve_db_path(env: dict[str, str], dry_run: bool) -> str:
    if dry_run:
        tmp = tempfile.NamedTemporaryFile(prefix="jobbot_dryrun_", suffix=".db", delete=False)
        tmp.close()
        return tmp.name
    return env.get("JOBBOT_DB") or "./seen.db"


def should_run_source(store: Store, source: str, config: dict[str, Any], force: bool) -> bool:
    if force:
        return True
    section_key, interval_key = SOURCE_INTERVAL_CONFIG[source]
    min_interval_hours = config.get(section_key, {}).get(interval_key, 1)
    last_run = store.get_last_run(source)
    if last_run is None:
        return True
    if last_run.tzinfo is None:
        last_run = last_run.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - last_run >= timedelta(hours=min_interval_hours)


def is_posted_within_24h(posted_at: str) -> bool:
    """Best-effort check. Handles ISO-8601 strings and SerpAPI-style relative
    strings like '18 hours ago' / '3 days ago'. Unparseable input -> False.
    """
    if not posted_at:
        return False
    text = posted_at.strip().lower()

    if "hour" in text and "ago" in text:
        return True
    if "minute" in text and "ago" in text:
        return True
    if "day" in text and "ago" in text:
        try:
            n = int(text.split()[0])
            return n < 1
        except (ValueError, IndexError):
            return False

    # Try ISO-8601 (with or without timezone, with or without time component)
    candidate = posted_at.strip()
    for fmt_candidate in (candidate, candidate.replace("Z", "+00:00")):
        try:
            dt = datetime.fromisoformat(fmt_candidate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return datetime.now(timezone.utc) - dt < timedelta(hours=24)
        except ValueError:
            continue
    return False


def find_metro_match(job: JobRecord, metros: list[dict[str, Any]]) -> bool:
    """True if the job's own location text matches a configured metro, or the
    role is remote / location-negotiable. The metro a source was *queried* for
    is deliberately not trusted — aggregators (Google Jobs especially) return
    national results regardless of the location parameter."""
    location = job.location.lower()
    if "remote" in location:
        return True
    for metro in metros:
        for kw in metro.get("match_keywords", []):
            # Word-boundary match: short tokens like "il"/"tx" must only hit
            # the state abbreviation, not substrings ("Franklin", "Milwaukee").
            if re.search(rf"\b{re.escape(kw.lower())}\b", location):
                return True
    return False


def process_records(
    records: list[JobRecord], config: dict[str, Any], store: Store
) -> int:
    """Score, dedup, and store new records. Returns count of newly inserted jobs."""
    metros = config.get("metros", [])
    new_count = 0
    for job in records:
        job_id = job.make_id()
        if store.job_exists(job_id):
            continue

        metro_matched = find_metro_match(job, metros)
        posted_recent = is_posted_within_24h(job.posted_at)
        job.score = score_job(
            title=job.title,
            description=job.description,
            metro_matched=metro_matched,
            veteran_pref=job.veteran_pref,
            posted_within_24h=posted_recent,
            salary_text=job.salary,
        )
        store.insert_job(job_id, job)
        new_count += 1
    return new_count


def run_source(
    source: str,
    config: dict[str, Any],
    dry_run: bool,
    env: dict[str, str],
    store: Store,
) -> list[JobRecord]:
    try:
        if source == "serpapi":
            return serpapi_jobs.fetch(config, dry_run, FIXTURES_DIR, env, store)
        fetch_fn = SIMPLE_SOURCES[source]
        return fetch_fn(config, dry_run, FIXTURES_DIR, env)
    except Exception as exc:  # noqa: BLE001 - one source must never kill the run
        label = source if source in ALL_SOURCE_NAMES else "unknown source"
        print(f"[main] Unhandled error running {label}: {describe_error(exc)}", file=sys.stderr)
        return []


def main() -> int:
    parser = argparse.ArgumentParser(description="job-alert-bot orchestrator")
    parser.add_argument("--dry-run", action="store_true", help="Use fixtures, no network, temp db")
    parser.add_argument("--source", choices=ALL_SOURCE_NAMES, help="Run only this source")
    parser.add_argument("--reset-budget", action="store_true", help="Clear the SerpAPI daily call budget")
    args = parser.parse_args()

    config = load_config(CONFIG_PATH)
    env = build_env()
    db_path = resolve_db_path(env, args.dry_run)
    store = Store(db_path)

    if args.dry_run:
        print(f"[main] --dry-run: using fixtures, temp db at {db_path}")

    if args.reset_budget:
        store.reset_budget()
        print("[main] SerpAPI daily call budget reset.")
        store.close()
        return 0

    sources_to_run = [args.source] if args.source else ALL_SOURCE_NAMES

    all_records: list[JobRecord] = []
    for source in sources_to_run:
        if not should_run_source(store, source, config, force=args.dry_run or bool(args.source)):
            print(f"[main] Skipping {source}: min interval not yet elapsed")
            continue
        print(f"[main] Running source: {source}")
        records = run_source(source, config, args.dry_run, env, store)
        print(f"[main]   -> fetched {len(records)} record(s)")
        all_records.extend(records)
        store.set_last_run(source)

    new_count = process_records(all_records, config, store)
    print(f"[main] {new_count} new job(s) stored")

    threshold = config.get("scoring", {}).get("threshold", 40)
    rows = store.unnotified_above_threshold(threshold)
    print(f"[main] {len(rows)} unnotified job(s) at/above threshold ({threshold})")

    telegram_cfg = config.get("telegram", {})
    delivered = notify.send_digest(
        rows,
        bot_token=env.get("TELEGRAM_BOT_TOKEN"),
        chat_id=env.get("TELEGRAM_CHAT_ID"),
        parse_mode=telegram_cfg.get("parse_mode", "HTML"),
        max_chars=telegram_cfg.get("max_message_chars", 3900),
    )
    if delivered:
        store.mark_notified([row["id"] for row in rows])
    else:
        print("[main] No new matches to notify.")

    store.close()

    if args.dry_run:
        try:
            os.remove(db_path)
        except OSError:
            pass

    return 0


if __name__ == "__main__":
    sys.exit(main())
