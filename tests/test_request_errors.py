import json
from unittest.mock import Mock
from urllib.parse import quote

import pytest
import requests

import main
from notify import send_digest
from sources import adzuna, ats_boards, serpapi_jobs, usajobs


KEY = 'test-key-"\\/\u00e9'
EMAIL = "test-contact@example.com"
URL = f"https://example.com/jobs?key={quote(KEY, safe='')}"
VALUES = (KEY, EMAIL, URL)
ECHOES = tuple(
    value
    for secret in VALUES
    for value in (
        secret,
        quote(secret, safe=""),
        json.dumps(secret)[1:-1],
        json.dumps(json.dumps(secret)[1:-1])[1:-1],
    )
)


def http_error():
    response = requests.Response()
    response.status_code = 401
    return requests.HTTPError(" ".join(ECHOES), response=response)


def assert_safe_error(capsys, source, error_class, status=None):
    captured = capsys.readouterr()
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1
    assert f"[{source}]" in captured.err
    assert error_class in captured.err
    assert ("HTTP " in captured.err) == (status is not None)
    if status is not None:
        assert f"HTTP {status}" in captured.err
    for value in ECHOES:
        assert value not in captured.err


def test_telegram_send_failure(monkeypatch, capsys):
    post = Mock(side_effect=http_error())
    monkeypatch.setattr(requests, "post", post)
    rows = [dict(title="Test job", company="Example", location="Remote", salary="",
                 posted_at="", url="https://example.com/job", score=40, veteran_pref=False)]
    assert send_digest(rows, KEY, EMAIL) is False
    post.assert_called_once()
    assert_safe_error(capsys, "notify", "HTTPError", 401)


@pytest.mark.parametrize("module,source", [
    (adzuna, "adzuna"), (serpapi_jobs, "serpapi"),
    (usajobs, "usajobs"), (ats_boards, "ats_boards"),
])
def test_fetch_failure(monkeypatch, capsys, module, source):
    get = Mock(side_effect=http_error())
    monkeypatch.setattr(requests, "get", get)
    config = {
        "metros": [{"name": EMAIL}],
        "ats_boards": {"targets": [{"name": URL, "type": "greenhouse", "token": KEY}]},
    }
    env = {
        "ADZUNA_APP_ID": KEY, "ADZUNA_APP_KEY": KEY, "SERPAPI_KEY": KEY,
        "USAJOBS_EMAIL": EMAIL, "USAJOBS_API_KEY": KEY,
    }
    args = (config, False, main.FIXTURES_DIR, env)
    if module is serpapi_jobs:
        args += (Mock(get_call_count=Mock(return_value=0)),)
    assert module.fetch(*args) == []
    get.assert_called_once()
    assert_safe_error(capsys, source, "HTTPError", 401)


def test_source_wrapper_continues_after_timeout(monkeypatch, capsys):
    healthy_records = [object()]
    monkeypatch.setitem(main.SIMPLE_SOURCES, "usajobs",
                        Mock(side_effect=requests.Timeout(" ".join(ECHOES))))
    monkeypatch.setitem(main.SIMPLE_SOURCES, "adzuna", Mock(return_value=healthy_records))
    assert main.run_source("usajobs", {}, False, {}, None) == []
    assert main.run_source("adzuna", {}, False, {}, None) == healthy_records
    assert_safe_error(capsys, "main", "Timeout")


def test_unknown_board_type_is_readable(capsys):
    config = {"ats_boards": {"targets": [{"name": EMAIL, "type": URL, "token": KEY}]}}
    assert ats_boards.fetch(config, False, main.FIXTURES_DIR, {}) == []
    err = capsys.readouterr().err
    assert "Unknown board type for target 1. Set type to greenhouse or lever." in err
    assert all(value not in err for value in ECHOES)


@pytest.mark.parametrize("module,settings", [
    (adzuna, "ADZUNA_APP_ID/ADZUNA_APP_KEY"),
    (serpapi_jobs, "SERPAPI_KEY"),
    (usajobs, "USAJOBS_EMAIL/USAJOBS_API_KEY"),
])
def test_missing_credentials_warning_omits_config_values(capsys, module, settings):
    args = ({"metros": [{"name": EMAIL}]}, False, main.FIXTURES_DIR, {})
    if module is serpapi_jobs:
        args += (Mock(),)
    assert module.fetch(*args) == []
    err = capsys.readouterr().err
    assert f"Missing {settings}, skipping metro 1" in err
    assert all(value not in err for value in ECHOES)


def test_budget_warning_omits_config_values(capsys):
    config = {"metros": [{"name": URL}], "serpapi": {"max_calls_per_day": 1}}
    store = Mock(get_call_count=Mock(return_value=1))
    assert serpapi_jobs.fetch(config, False, main.FIXTURES_DIR, {"SERPAPI_KEY": KEY}, store) == []
    err = capsys.readouterr().err
    assert "Daily budget (1) reached, skipping metro 1" in err
    assert all(value not in err for value in ECHOES)
