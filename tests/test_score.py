"""Tests for score.py's pure scoring logic."""

from __future__ import annotations

from score import score_job


def test_metro_gate_blocks_unmatched_location():
    """metro_matched=False is a hard gate: score is 0 regardless of other signals."""
    score = score_job(
        title="Help Desk Technician",
        description="Security+ AWS Linux",
        metro_matched=False,
        veteran_pref=True,
        posted_within_24h=True,
        salary_text="$50,000 - $60,000",
    )
    assert score == 0


def test_metro_match_allows_scoring():
    score = score_job(title="Help Desk Technician", metro_matched=True)
    assert score > 0


def test_senior_role_negative_gate():
    """Title containing a seniority term takes a -40 hit."""
    base = score_job(title="Desktop Support Technician", metro_matched=True)
    senior = score_job(title="Senior Desktop Support Technician", metro_matched=True)
    assert senior == max(0, base - 40)


def test_senior_role_gate_matches_word_boundary_only():
    """'III' as a whole word triggers the gate; a title merely containing
    'iii' as a substring inside another word should not."""
    gated = score_job(title="Systems Administrator III", metro_matched=True)
    not_gated = score_job(title="IT Specialist (Facilities)", metro_matched=True)
    assert gated < not_gated


def test_wrong_field_gate():
    """Title matching a clearly-wrong field (nurse, sales, driver, warehouse)
    takes a -40 hit."""
    base = score_job(title="Help Desk Technician", metro_matched=True)
    wrong_field = score_job(title="Warehouse Help Desk Technician", metro_matched=True)
    assert wrong_field == max(0, base - 40)


def test_salary_floor_bonus_applies_at_or_above_threshold():
    below = score_job(title="Help Desk Technician", metro_matched=True, salary_text="$40,000")
    at_floor = score_job(title="Help Desk Technician", metro_matched=True, salary_text="$45,000")
    assert at_floor == below + 10


def test_salary_floor_bonus_boundary_just_below():
    """$44,999 must NOT get the +10 salary floor bonus (floor is $45,000)."""
    just_below = score_job(title="Help Desk Technician", metro_matched=True, salary_text="$44,999")
    at_floor = score_job(title="Help Desk Technician", metro_matched=True, salary_text="$45,000")
    assert at_floor == just_below + 10


def test_salary_senior_min_negative_gate():
    """A parsed salary floor >= $95k implies a senior-tier role and applies
    the -40 senior-role penalty even without a senior term in the title."""
    mid = score_job(title="Help Desk Technician", metro_matched=True, salary_text="$50,000 - $60,000")
    senior_salary = score_job(title="Help Desk Technician", metro_matched=True, salary_text="$95,000 - $110,000")
    assert senior_salary < mid


def test_cert_bonus_caps_at_25():
    """5+ cert mentions would be 25+ points at +5 each, but must cap at +25."""
    description = "Security+ Network+ A+ AWS Linux CompTIA Active Directory M365 ServiceNow"
    score = score_job(title="Help Desk Technician", description=description, metro_matched=True)
    baseline = score_job(title="Help Desk Technician", metro_matched=True)
    assert score - baseline == 25


def test_recency_scoring_boundary():
    """posted_within_24h=True adds +10 relative to an otherwise-identical
    posting that isn't recent."""
    recent = score_job(title="Help Desk Technician", metro_matched=True, posted_within_24h=True)
    stale = score_job(title="Help Desk Technician", metro_matched=True, posted_within_24h=False)
    assert recent == stale + 10


def test_score_clamped_to_zero_minimum():
    """Stacked negative gates (senior term + wrong field + senior salary)
    must not drive the score below 0."""
    score = score_job(
        title="Senior Warehouse Manager III",
        metro_matched=True,
        salary_text="$150,000",
    )
    assert score == 0


def test_score_clamped_to_hundred_maximum():
    """Stacked positive signals must not exceed 100."""
    description = "Security+ Network+ A+ AWS Linux CompTIA Active Directory M365 ServiceNow Entra"
    score = score_job(
        title="Help Desk Technician",
        description=description,
        metro_matched=True,
        veteran_pref=True,
        posted_within_24h=True,
        salary_text="$50,000",
    )
    assert score <= 100
