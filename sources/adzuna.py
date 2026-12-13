"""Adzuna source module.

Docs: https://developer.adzuna.com/docs/search
One call per metro using a combined OR-style query built from the keyword
list (Adzuna's `what_or` param when available; falls back to a quoted OR
string in `what` otherwise since `what_or` support varies by account tier).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import requests

from request_errors import describe_error
from store import JobRecord

API_URL = "https://api.adzuna.com/v1/api/jobs/us/search/1"
SOURCE_NAME = "adzuna"


def _fetch_live(
    where: str,
    keywords: list[str],
    app_id: str,
    app_key: str,
    max_days_old: int,
    results_per_page: int,
    category: str,
) -> dict[str, Any]:
    params = {
        "app_id": app_id,
        "app_key": app_key,
        "where": where,
        # what_or takes plain space-separated words (any-of); quoting the
        # phrases makes Adzuna match literal quote chars -> zero results.
        "what_or": " ".join(keywords),
        "max_days_old": str(max_days_old),
        "results_per_page": str(results_per_page),
        "category": category,
        "distance": "80",  # km; wide enough to cover a full metro area around the `where` anchor
        "content-type": "application/json",
    }
    resp = requests.get(API_URL, params=params, timeout=20)
    resp.raise_for_status()
    return resp.json()


def _fetch_fixture(fixtures_dir: Path) -> dict[str, Any]:
    path = fixtures_dir / "adzuna.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _salary_text(job: dict[str, Any]) -> str:
    lo = job.get("salary_min")
    hi = job.get("salary_max")
    if lo and hi:
        return f"${int(lo):,} - ${int(hi):,}"
    if lo:
        return f"${int(lo):,}+"
    return ""


def _parse_response(payload: dict[str, Any], metro_name: str) -> list[JobRecord]:
    results = payload.get("results", [])
    records: list[JobRecord] = []
    for job in results:
        title = job.get("title", "")
        company = (job.get("company") or {}).get("display_name", "")
        location = (job.get("location") or {}).get("display_name", "")
        salary = _salary_text(job)
        posted_at = job.get("created", "")
        url = job.get("redirect_url", "")
        external_id = str(job.get("id", ""))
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


def fetch(config: dict[str, Any], dry_run: bool, fixtures_dir: Path, env: dict[str, str]) -> list[JobRecord]:
    """Fetch Adzuna postings for every configured metro.

    Never raises: on any failure for a given metro, logs to stderr and
    continues with the remaining metros.
    """
    adzuna_cfg = config.get("adzuna", {})
    max_days_old = adzuna_cfg.get("max_days_old", 2)
    results_per_page = adzuna_cfg.get("results_per_page", 50)
    category = adzuna_cfg.get("category", "it-jobs")
    keywords = config.get("keywords", [])

    app_id = env.get("ADZUNA_APP_ID", "")
    app_key = env.get("ADZUNA_APP_KEY", "")

    all_records: list[JobRecord] = []
    for index, metro in enumerate(config.get("metros", []), start=1):
        where = metro.get("adzuna_where", "")
        metro_name = metro.get("name", "")
        try:
            if dry_run:
                payload = _fetch_fixture(fixtures_dir)
            else:
                if not app_id or not app_key:
                    print(
                        f"[adzuna] Missing ADZUNA_APP_ID/ADZUNA_APP_KEY, skipping metro {index}",
                        file=sys.stderr,
                    )
                    continue
                payload = _fetch_live(
                    where, keywords, app_id, app_key, max_days_old, results_per_page, category
                )
            all_records.extend(_parse_response(payload, metro_name))
        except Exception as exc:  # noqa: BLE001 - one source must never kill the run
            print(f"[adzuna] Fetch failed: {describe_error(exc)}", file=sys.stderr)
            continue

    return all_records
