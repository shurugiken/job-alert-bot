"""Telegram digest notifier.

Sends one digest message (or several, split at max_message_chars) listing
new above-threshold job matches. If Telegram env vars are absent, the
digest is printed to stdout instead so --dry-run and pre-wiring runs work
without any credentials.
"""

from __future__ import annotations

import sys
from html import escape
from typing import Optional

import requests

from request_errors import describe_error

TELEGRAM_API_BASE = "https://api.telegram.org"


def _safe_print(text: str) -> None:
    """Print that never crashes on consoles with a narrow codec (e.g. Windows
    cp1252). Falls back to replacing unencodable characters."""
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "ascii"
        print(text.encode(encoding, errors="replace").decode(encoding))


def _age_str(posted_at: str) -> str:
    """Best-effort human age string from an ISO-ish posted_at value."""
    if not posted_at:
        return "unknown"
    return posted_at.split("T")[0]


def format_job_line(row) -> str:
    """Format a single job row (sqlite3.Row or dict-like) as one digest line."""
    star = "⭐ " if row["veteran_pref"] else ""
    title = escape(str(row["title"]))
    company = escape(str(row["company"] or "Unknown"))
    location = escape(str(row["location"] or "Unknown"))
    salary = escape(str(row["salary"] or "n/a"))
    age = escape(_age_str(row["posted_at"]))
    url = escape(str(row["url"] or ""), quote=True)
    return (
        f"{star}{row['score']} · <b>{title}</b> — {company} · "
        f"{location} · {salary} · {age} · "
        f'<a href="{url}">Apply</a>'
    )


def build_digest(rows) -> list[str]:
    """Build digest text (already sorted score desc by caller)."""
    if not rows:
        return []
    header = f"<b>{len(rows)} new job match(es)</b>\n"
    lines = [format_job_line(r) for r in rows]
    return [header] + lines


def split_messages(lines: list[str], max_chars: int) -> list[str]:
    """Pack lines into messages no longer than max_chars, splitting at boundaries."""
    if not lines:
        return []
    messages: list[str] = []
    current = ""
    for line in lines:
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > max_chars and current:
            messages.append(current)
            current = line
        else:
            current = candidate
    if current:
        messages.append(current)
    return messages


def send_digest(
    rows,
    bot_token: Optional[str],
    chat_id: Optional[str],
    parse_mode: str = "HTML",
    max_chars: int = 3900,
) -> bool:
    """Send (or print) the digest for the given job rows.

    Returns True if the digest was delivered (via Telegram or stdout print),
    False if there was nothing to send or the Telegram request failed.
    """
    lines = build_digest(rows)
    if not lines:
        return False

    messages = split_messages(lines, max_chars)

    if not bot_token or not chat_id:
        print("--- Telegram not configured; printing digest to stdout ---")
        for msg in messages:
            _safe_print(msg)
            print("---")
        return True

    url = f"{TELEGRAM_API_BASE}/bot{bot_token}/sendMessage"
    for msg in messages:
        try:
            resp = requests.post(
                url,
                json={
                    "chat_id": chat_id,
                    "text": msg,
                    "parse_mode": parse_mode,
                    "disable_web_page_preview": True,
                },
                timeout=15,
            )
            resp.raise_for_status()
        except requests.RequestException as exc:
            print(f"[notify] Telegram send failed: {describe_error(exc)}", file=sys.stderr)
            return False
    return True
