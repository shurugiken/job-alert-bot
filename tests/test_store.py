"""Tests for store.py's SQLite storage layer."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from store import JobRecord, Store


def _make_record(external_id: str = "abc123") -> JobRecord:
    return JobRecord(
        source="adzuna",
        external_id=external_id,
        title="Help Desk Technician",
        company="Example Corp",
        location="Austin, TX",
        salary="$45,000 - $55,000",
        url="https://example.com/jobs/abc123",
        posted_at="2026-07-09T14:32:00Z",
        veteran_pref=False,
        description="",
        score=50,
    )


def test_dedup_on_duplicate_id(tmp_path):
    """Inserting the same job id twice must not create a second row, and
    job_exists must report True after the first insert."""
    db_path = str(tmp_path / "test.db")
    store = Store(db_path)
    record = _make_record()
    job_id = record.make_id()

    assert store.job_exists(job_id) is False
    store.insert_job(job_id, record)
    assert store.job_exists(job_id) is True

    # Second insert of the identical id should be a no-op (INSERT OR IGNORE).
    store.insert_job(job_id, record)
    cur = store.conn.execute("SELECT COUNT(*) AS n FROM jobs WHERE id = ?", (job_id,))
    assert cur.fetchone()["n"] == 1

    store.close()


def test_make_id_is_stable_and_source_scoped():
    """Same external_id under different sources must produce different ids
    (dedup is per-source, not global)."""
    rec_a = _make_record()
    rec_a.source = "adzuna"
    rec_b = _make_record()
    rec_b.source = "usajobs"
    assert rec_a.make_id() != rec_b.make_id()
    # Stable: calling twice on the same record gives the same id.
    assert rec_a.make_id() == rec_a.make_id()


def test_budget_increment_and_daily_reset(tmp_path):
    db_path = str(tmp_path / "test.db")
    store = Store(db_path)
    today = "2026-07-12"

    assert store.get_call_count("serpapi", today) == 0
    store.increment_call_count("serpapi", today)
    store.increment_call_count("serpapi", today)
    assert store.get_call_count("serpapi", today) == 2

    store.reset_budget("serpapi")
    assert store.get_call_count("serpapi", today) == 0

    store.close()


def test_budget_is_per_day(tmp_path):
    """Call counts for different dates must not bleed into each other."""
    db_path = str(tmp_path / "test.db")
    store = Store(db_path)
    store.increment_call_count("serpapi", "2026-07-11")
    store.increment_call_count("serpapi", "2026-07-12")
    store.increment_call_count("serpapi", "2026-07-12")

    assert store.get_call_count("serpapi", "2026-07-11") == 1
    assert store.get_call_count("serpapi", "2026-07-12") == 2

    store.close()


def test_last_run_defaults_to_none(tmp_path):
    db_path = str(tmp_path / "test.db")
    store = Store(db_path)
    assert store.get_last_run("adzuna") is None
    store.close()


def test_set_last_run_then_get_round_trips(tmp_path):
    db_path = str(tmp_path / "test.db")
    store = Store(db_path)
    when = datetime(2026, 7, 12, 9, 0, 0, tzinfo=timezone.utc)
    store.set_last_run("adzuna", when)
    got = store.get_last_run("adzuna")
    assert got == when
    store.close()


def test_unnotified_above_threshold_excludes_notified_and_low_scores(tmp_path):
    db_path = str(tmp_path / "test.db")
    store = Store(db_path)

    high = _make_record("high-score")
    high.score = 80
    store.insert_job(high.make_id(), high)

    low = _make_record("low-score")
    low.score = 10
    store.insert_job(low.make_id(), low)

    rows = store.unnotified_above_threshold(40)
    assert len(rows) == 1
    assert rows[0]["id"] == high.make_id()

    store.mark_notified([high.make_id()])
    rows_after = store.unnotified_above_threshold(40)
    assert len(rows_after) == 0

    store.close()


def test_should_run_source_interval_logic(tmp_path):
    """Exercises main.should_run_source: no prior run -> True; run within
    the interval -> False; run past the interval -> True."""
    from main import should_run_source

    db_path = str(tmp_path / "test.db")
    store = Store(db_path)
    config = {"adzuna": {"min_interval_hours": 2}}

    # No prior run recorded -> should run.
    assert should_run_source(store, "adzuna", config, force=False) is True

    # Just ran -> should not run again yet.
    store.set_last_run("adzuna", datetime.now(timezone.utc))
    assert should_run_source(store, "adzuna", config, force=False) is False

    # Ran more than the interval ago -> should run again.
    store.set_last_run("adzuna", datetime.now(timezone.utc) - timedelta(hours=3))
    assert should_run_source(store, "adzuna", config, force=False) is True

    # force=True always runs regardless of interval.
    store.set_last_run("adzuna", datetime.now(timezone.utc))
    assert should_run_source(store, "adzuna", config, force=True) is True

    store.close()
