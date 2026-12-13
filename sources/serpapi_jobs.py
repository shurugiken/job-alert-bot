"""SerpAPI Google Jobs source module.

Docs: https://serpapi.com/google-jobs-api
Free tier is 250 searches/month. Self-throttled to max_calls_per_day calls
(default 4 = 2 metros x 2 sweeps), tracked in the SQLite `source_calls`
table so the budget survives restarts. When budget is hit for the day, the
call is skipped with a log line instead of hitting the network.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import requests

from request_errors import describe_error
from store import JobRecord, Store

API_URL = "https://serpapi.com/search"
SOURCE_NAME = "serpapi"


def _fetch_live(query: str, location: str, api_key: str) -> dict[str, Any]:
    params = {
        "engine": "google_jobs",
        "q": query,
        "location": location,
        "api_key": api_key,
    }
    resp = requests.get(API_URL, params=params, timeout=20)
    resp.raise_for_status()
    return resp.json()


def _fetch_fixture(fixtures_dir: Path) -> dict[str, Any]:
    path = fixtures_dir / "serpapi_jobs.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _salary_text(job: dict[str, Any]) -> str:
    ext = job.get("detected_extensions", {}) or {}
    return ext.get("salary", "") or ""


def _posted_at_text(job: dict[str, Any]) -> str:
    ext = job.get("detected_extensions", {}) or {}
    return ext.get("posted_at", "") or ""


def _apply_url(job: dict[str, Any]) -> str:
    options = job.get("apply_options") or []
    if options:
        return options[0].get("link", "")
    return ""


def _parse_response(payload: dict[str, Any], metro_name: str) -> list[JobRecord]:
    jobs = payload.get("jobs_results", [])
    records: list[JobRecord] = []
    for job in jobs:
        title = job.get("title", "")
        company = job.get("company_name", "")
        location = job.get("location", "")
        salary = _salary_text(job)
        posted_at = _posted_at_text(job)
        url = _apply_url(job)
        external_id = str(job.get("job_id", "")) or url
        description = job.get("description", "") or ""

        records.append(
            JobRecord(
                source=SOURCE_NAME,
                external_id=external_id,
                title=title,
                company=company,
                location=location,
                salary=salary,
                url=url,
                posted_at=posted_at,
                veteran_pref=False,
                description=description,
                metro=metro_name,
            )
        )
    return records


def fetch(
    config: dict[str, Any],
    dry_run: bool,
    fixtures_dir: Path,
    env: dict[str, str],
    store: Store,
) -> list[JobRecord]:
    """Fetch SerpAPI Google Jobs postings for every configured metro.

    Self-throttles against the daily call budget tracked in `source_calls`.
    Never raises: on any failure for a given metro, logs to stderr and
    continues with the remaining metros.
    """
    serpapi_cfg = config.get("serpapi", {})
    max_calls_per_day = serpapi_cfg.get("max_calls_per_day", 4)
    keywords = config.get("keywords", [])
    query = " OR ".join(f'"{kw}"' for kw in keywords)

    api_key = env.get("SERPAPI_KEY", "")
    today = date.today().isoformat()

    all_records: list[JobRecord] = []
    for index, metro in enumerate(config.get("metros", []), start=1):
        location = metro.get("serpapi_location", "")
        metro_name = metro.get("name", "")
        try:
            if dry_run:
                payload = _fetch_fixture(fixtures_dir)
            else:
                if not api_key:
                    print(
                        f"[serpapi] Missing SERPAPI_KEY, skipping metro {index}",
                        file=sys.stderr,
                    )
                    continue

                current_count = store.get_call_count(SOURCE_NAME, today)
                if current_count >= max_calls_per_day:
                    print(
                        f"[serpapi] Daily budget ({max_calls_per_day}) reached, "
                        f"skipping metro {index}",
                        file=sys.stderr,
                    )
                    continue

                payload = _fetch_live(query, location, api_key)
                store.increment_call_count(SOURCE_NAME, today)

            all_records.extend(_parse_response(payload, metro_name))
        except Exception as exc:  # noqa: BLE001 - one source must never kill the run
            print(f"[serpapi] Fetch failed: {describe_error(exc)}", file=sys.stderr)
            continue

    return all_records
