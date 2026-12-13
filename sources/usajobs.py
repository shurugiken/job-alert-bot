"""USAJobs source module.

Docs: https://developer.usajobs.gov/api-reference/get-search
One GET call per configured metro. Auth via User-Agent (requester email) and
Authorization-Key headers, both from environment variables.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import requests

from request_errors import describe_error
from store import JobRecord

API_URL = "https://data.usajobs.gov/api/search"
SOURCE_NAME = "usajobs"

FIXTURE_MAP = {
    "Chicago, Illinois": "usajobs_chicago.json",
    "Dallas, Texas": "usajobs_dfw.json",
}


def _fetch_live(
    location_name: str,
    occupational_series: str,
    results_per_page: int,
    email: str,
    api_key: str,
) -> dict[str, Any]:
    headers = {
        "User-Agent": email,
        "Authorization-Key": api_key,
        "Host": "data.usajobs.gov",
    }
    # No Keyword param: USAJobs doesn't parse OR-strings, and ANDing a keyword
    # onto the series filter returns zero results. The occupational series
    # (2210 etc.) IS the IT filter; federal titles ("IT SPECIALIST") rarely
    # contain civilian keywords like "help desk" anyway.
    params = {
        "LocationName": location_name,
        "Radius": "50",
        "JobCategoryCode": occupational_series,
        "ResultsPerPage": str(results_per_page),
    }
    resp = requests.get(API_URL, headers=headers, params=params, timeout=20)
    resp.raise_for_status()
    return resp.json()


def _fetch_fixture(location_name: str, fixtures_dir: Path) -> dict[str, Any]:
    fname = FIXTURE_MAP.get(location_name, "usajobs_chicago.json")
    path = fixtures_dir / fname
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _salary_text(remuneration: list[dict[str, Any]]) -> str:
    if not remuneration:
        return ""
    r = remuneration[0]
    lo = r.get("MinimumRange", "")
    hi = r.get("MaximumRange", "")
    interval = r.get("RateIntervalCode", "")
    if lo and hi:
        return f"${lo} - ${hi} {interval}".strip()
    return ""

def _has_veteran_preference(details: dict[str, Any]) -> bool:
    hiring_paths = details.get("HiringPath") or []
    if isinstance(hiring_paths, str):
        hiring_paths = [hiring_paths]
    return any("veteran" in str(p).lower() for p in hiring_paths)


def _parse_response(payload: dict[str, Any], metro_name: str) -> list[JobRecord]:
    items = payload.get("SearchResult", {}).get("SearchResultItems", [])
    records: list[JobRecord] = []
    for item in items:
        desc = item.get("MatchedObjectDescriptor", {})
        title = desc.get("PositionTitle", "")
        company = desc.get("OrganizationName", "")
        # PositionLocationDisplay is often "Multiple Locations" / "Location
        # Negotiable After Selection"; the real duty stations (including the
        # city the search matched on) are in the PositionLocation array —
        # append them so metro matching sees the actual cities.
        location = desc.get("PositionLocationDisplay", "")
        loc_names = [
            pl.get("LocationName", "")
            for pl in desc.get("PositionLocation", [])
            if pl.get("LocationName")
        ]
        if loc_names:
            location = f"{location} ({'; '.join(loc_names[:8])})"
        salary = _salary_text(desc.get("PositionRemuneration", []))
        posted_at = desc.get("PublicationStartDate", "")
        url = desc.get("PositionURI", "") or desc.get("ApplyURI", "")
        external_id = str(item.get("MatchedObjectId", "") or desc.get("PositionID", ""))

        user_area = desc.get("UserArea", {}) or {}
        details = user_area.get("Details", {}) or {}
        description = details.get("JobSummary", "") or ""
        veteran_pref = _has_veteran_preference(details)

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
                veteran_pref=veteran_pref,
                description=description,
                metro=metro_name,
            )
        )
    return records


def fetch(config: dict[str, Any], dry_run: bool, fixtures_dir: Path, env: dict[str, str]) -> list[JobRecord]:
    """Fetch USAJobs postings for every configured metro.

    Never raises: on any failure for a given metro, logs to stderr and
    continues with the remaining metros so one bad call doesn't kill the run.
    """
    usajobs_cfg = config.get("usajobs", {})
    occupational_series = usajobs_cfg.get("occupational_series", "2210,0391,0392")
    results_per_page = usajobs_cfg.get("results_per_page", 500)

    email = env.get("USAJOBS_EMAIL", "")
    api_key = env.get("USAJOBS_API_KEY", "")

    all_records: list[JobRecord] = []
    for index, metro in enumerate(config.get("metros", []), start=1):
        location_name = metro.get("usajobs_location", "")
        metro_name = metro.get("name", "")
        try:
            if dry_run:
                payload = _fetch_fixture(location_name, fixtures_dir)
            else:
                if not email or not api_key:
                    print(
                        f"[usajobs] Missing USAJOBS_EMAIL/USAJOBS_API_KEY, skipping metro {index}",
                        file=sys.stderr,
                    )
                    continue
                payload = _fetch_live(
                    location_name,
                    occupational_series,
                    results_per_page,
                    email,
                    api_key,
                )
            all_records.extend(_parse_response(payload, metro_name))
        except Exception as exc:  # noqa: BLE001 - one source must never kill the run
            print(f"[usajobs] Fetch failed: {describe_error(exc)}", file=sys.stderr)
            continue

    return all_records
