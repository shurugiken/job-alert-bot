"""ATS job board source module (Greenhouse + Lever).

Docs:
  Greenhouse: https://developers.greenhouse.io/job-board.html
  Lever:      https://github.com/lever/postings-api

Target company tokens come from `ats_boards.targets` in config.yaml. Ships
empty by default (see config.yaml TODO) — this module must no-op gracefully
when there are no targets. Results are filtered client-side by metro
keywords found in the location field, since these APIs don't support a
location query param.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import requests

from request_errors import describe_error
from store import JobRecord

GREENHOUSE_URL_TMPL = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
LEVER_URL_TMPL = "https://api.lever.co/v0/postings/{client}?mode=json"


def _fetch_greenhouse_live(token: str) -> dict[str, Any]:
    resp = requests.get(GREENHOUSE_URL_TMPL.format(token=token), timeout=20)
    resp.raise_for_status()
    return resp.json()


def _fetch_lever_live(client: str) -> list[dict[str, Any]]:
    resp = requests.get(LEVER_URL_TMPL.format(client=client), timeout=20)
    resp.raise_for_status()
    return resp.json()


def _fetch_fixture(fixture_name: str, fixtures_dir: Path) -> Any:
    path = fixtures_dir / fixture_name
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _metro_for_location(location: str, metros: list[dict[str, Any]]) -> str:
    """Return the configured metro name whose match_keywords appear in location."""
    loc_lower = location.lower()
    for metro in metros:
        for kw in metro.get("match_keywords", []):
            if kw.lower() in loc_lower:
                return metro.get("name", "")
    return ""


def _strip_html(text: str) -> str:
    import re

    return re.sub(r"<[^>]+>", " ", text or "")


def _parse_greenhouse(
    payload: dict[str, Any], company_name: str, metros: list[dict[str, Any]]
) -> list[JobRecord]:
    jobs = payload.get("jobs", [])
    records: list[JobRecord] = []
    for job in jobs:
        title = job.get("title", "")
        location = (job.get("location") or {}).get("name", "")
        metro_name = _metro_for_location(location, metros)
        if not metro_name:
            continue  # filter by metro client-side
        url = job.get("absolute_url", "")
        posted_at = job.get("updated_at", "")
        external_id = str(job.get("id", ""))
        description = _strip_html(job.get("content", ""))

        records.append(
            JobRecord(
                source="ats_greenhouse",
                external_id=external_id,
                title=title,
                company=company_name,
                location=location,
                salary="",
                url=url,
                posted_at=posted_at,
                veteran_pref=False,
                description=description,
                metro=metro_name,
            )
        )
    return records


def _parse_lever(
    payload: list[dict[str, Any]], company_name: str, metros: list[dict[str, Any]]
) -> list[JobRecord]:
    records: list[JobRecord] = []
    for job in payload:
        title = job.get("text", "")
        categories = job.get("categories", {}) or {}
        location = categories.get("location", "")
        metro_name = _metro_for_location(location, metros)
        if not metro_name:
            continue  # filter by metro client-side
        url = job.get("hostedUrl", "")
        created_ms = job.get("createdAt")
        posted_at = ""
        if created_ms:
            from datetime import datetime, timezone

            posted_at = datetime.fromtimestamp(
                created_ms / 1000, tz=timezone.utc
            ).isoformat()
        external_id = str(job.get("id", ""))
        description = job.get("descriptionPlain", "") or ""

        records.append(
            JobRecord(
                source="ats_lever",
                external_id=external_id,
                title=title,
                company=company_name,
                location=location,
                salary="",
                url=url,
                posted_at=posted_at,
                veteran_pref=False,
                description=description,
                metro=metro_name,
            )
        )
    return records


def fetch(config: dict[str, Any], dry_run: bool, fixtures_dir: Path, env: dict[str, str]) -> list[JobRecord]:
    """Fetch postings from configured Greenhouse/Lever company boards.

    No-ops gracefully (returns []) when `ats_boards.targets` is empty, which
    is the shipped default. Never raises: on any failure for a given target,
    logs to stderr and continues with the remaining targets.
    """
    ats_cfg = config.get("ats_boards", {})
    targets = ats_cfg.get("targets") or []
    metros = config.get("metros", [])

    if not targets:
        # Expected default state; nothing to do.
        return []

    all_records: list[JobRecord] = []
    for index, target in enumerate(targets, start=1):
        name = target.get("name", "unknown")
        board_type = target.get("type", "")
        token = target.get("token", "")
        try:
            if board_type == "greenhouse":
                if dry_run:
                    payload = _fetch_fixture("greenhouse_example.json", fixtures_dir)
                else:
                    payload = _fetch_greenhouse_live(token)
                all_records.extend(_parse_greenhouse(payload, name, metros))
            elif board_type == "lever":
                if dry_run:
                    payload = _fetch_fixture("lever_example.json", fixtures_dir)
                else:
                    payload = _fetch_lever_live(token)
                all_records.extend(_parse_lever(payload, name, metros))
            else:
                print(
                    f"[ats_boards] Unknown board type for target {index}. Set type to greenhouse or lever.",
                    file=sys.stderr,
                )
        except Exception as exc:  # noqa: BLE001 - one source must never kill the run
            print(f"[ats_boards] Fetch failed: {describe_error(exc)}", file=sys.stderr)
            continue

    return all_records
