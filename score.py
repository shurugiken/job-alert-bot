"""Deterministic, rule-based scoring for job postings.

v1 is pure rules (no LLM), but the entry point (`score_job`) is kept as a
single pluggable function so a future scorer (e.g. LLM-assisted) can be
swapped in without touching callers.
"""

from __future__ import annotations

import re
from typing import Iterable

# The keyword/cert/gate lists below are illustrative defaults for an
# entry/mid IT-support job search — edit them to match your own target roles.
TARGET_KEYWORDS = [
    "help desk",
    "service desk",
    "desktop support",
    "it support technician",
    "field tech",
    "junior sysadmin",
    "noc technician",
    "soc analyst tier 1",
    "it specialist",  # federal 2210-series title (USAJobs) and common civilian equivalent
]

CERT_MENTIONS = [
    "security+",
    "network+",
    "a+",
    "aws",
    "linux",
    "comptia",
    "active directory",
    "m365",
    "microsoft 365",
    "entra",
    "azure ad",
    "office 365",
    "servicenow",
    "windows server",
]

# Negative gates: seniority terms. Word-boundary matched against the title.
SENIOR_TERMS = [
    r"\bsenior\b",
    r"\bsr\.?\b",
    r"\blead\b",
    r"\bmanager\b",
    r"\bprincipal\b",
    r"\barchitect\b",
    r"\bdirector\b",
    r"\bsupervisory\b",
    r"\biii\b",
    r"\bengineer\s+ii\b",
]

WRONG_FIELD_TERMS = [
    r"\bnurse\b",
    r"\bsales\b",
    r"\bdriver\b",
    r"\bwarehouse\b",
]

SALARY_FLOOR = 45_000
# A posting whose salary MINIMUM is already this high is a senior-tier role
# (GS-13+ federal, staff/senior civilian), not entry/mid IT support.
SALARY_SENIOR_MIN = 95_000


def _title_contains_keyword(title: str) -> bool:
    t = title.lower()
    return any(kw in t for kw in TARGET_KEYWORDS)


def _count_cert_mentions(text: str) -> int:
    t = text.lower()
    return sum(1 for cert in CERT_MENTIONS if cert in t)


def _matches_any(patterns: Iterable[str], text: str) -> bool:
    t = text.lower()
    return any(re.search(p, t) for p in patterns)


def parse_salary_floor(salary_text: str) -> int | None:
    """Best-effort extraction of the lowest dollar figure in a salary string.

    Handles forms like "$45,000 - $55,000", "$45k-$55k", "$22.00/hr",
    "45000.0-55000.0". Returns an annualized-ish floor value in dollars, or
    None if nothing parseable was found. Hourly figures are left as-is
    (not annualized) since callers only use this as a rough floor check;
    hourly numbers will simply fail the $45k floor bonus, which is fine.
    """
    if not salary_text:
        return None
    text = salary_text.lower().replace(",", "")
    numbers = re.findall(r"\d+(?:\.\d+)?\s*k?", text)
    if not numbers:
        return None
    values = []
    for n in numbers:
        n = n.strip()
        if n.endswith("k"):
            try:
                values.append(float(n[:-1]) * 1000)
            except ValueError:
                continue
        else:
            try:
                values.append(float(n))
            except ValueError:
                continue
    if not values:
        return None
    return int(min(values))


def score_job(
    title: str,
    description: str = "",
    metro_matched: bool = False,
    veteran_pref: bool = False,
    posted_within_24h: bool = False,
    salary_text: str = "",
) -> int:
    """Compute a deterministic 0-100 score for a job posting.

    Hard gate: metro_matched=False (not in a configured metro, not remote,
    not location-negotiable) scores 0 outright.

    Positive signals:
      +25  title contains a target keyword
      +5   per cert mention in title/description (capped at +25)
      +15  metro match
      +20  veteran preference
      +10  posted within last 24h
      +10  parsed salary floor >= $45k

    Negative gates:
      -40  title matches senior/lead/manager/principal/architect/director/III/engineer II
      -40  title matches clearly-wrong fields (nurse, sales, driver, warehouse)

    Result is clamped to [0, 100].
    """
    if not metro_matched:
        return 0

    combined_text = f"{title}\n{description}"
    points = 0

    if _title_contains_keyword(title):
        points += 25

    points += min(25, 5 * _count_cert_mentions(combined_text))

    if metro_matched:
        points += 15

    if veteran_pref:
        points += 20

    if posted_within_24h:
        points += 10

    salary_floor = parse_salary_floor(salary_text)
    if salary_floor is not None and salary_floor >= SALARY_FLOOR:
        points += 10
    if salary_floor is not None and salary_floor >= SALARY_SENIOR_MIN:
        points -= 40

    if _matches_any(SENIOR_TERMS, title):
        points -= 40

    if _matches_any(WRONG_FIELD_TERMS, title):
        points -= 40

    return max(0, min(100, points))
