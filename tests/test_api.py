import logging

import pytest
from fastapi.testclient import TestClient

from triage import sessions
from triage.api import SAMPLE_KEY, create_app, load_settings

KEY = "test-key-" + "x" * 32


def test_settings_defaults():
    s = load_settings({"API_KEYS": KEY})
    assert (s.max_upload_bytes, s.max_alerts, s.data_dir) == (5 * 1024 * 1024, 10000, "/data")
    assert s.key_digests == (sessions.digest(KEY),) and not s.sample_key_active


def test_settings_read_limits_and_trim_keys():
    s = load_settings({"API_KEYS": f" {KEY} , {SAMPLE_KEY}", "MAX_UPLOAD_BYTES": "100", "MAX_ALERTS": "7", "DATA_DIR": "d"})
    assert (s.max_upload_bytes, s.max_alerts, s.data_dir) == (100, 7, "d")
    assert s.key_digests == (sessions.digest(KEY), sessions.digest(SAMPLE_KEY)) and s.sample_key_active


@pytest.mark.parametrize("keys", [None, "", "   ", f"{KEY},", f",{KEY}", f"{KEY}, ,{KEY}", "short", f"{KEY},{'y' * 31}"])
def test_settings_refuse_missing_empty_or_short_keys(keys):
    env = {} if keys is None else {"API_KEYS": keys}
    with pytest.raises(ValueError) as e:
        load_settings(env)
    assert KEY not in str(e.value) and "short" not in str(e.value)


@pytest.mark.parametrize("name", ["MAX_UPLOAD_BYTES", "MAX_ALERTS"])
@pytest.mark.parametrize("value", ["0", "-1", "abc"])
def test_settings_refuse_bad_limits(name, value):
    with pytest.raises(ValueError):
        load_settings({"API_KEYS": KEY, name: value})


def test_sample_key_is_long_enough():
    assert len(SAMPLE_KEY) >= 32


def make_client(tmp_path, **env):
    settings = load_settings({"API_KEYS": KEY, "DATA_DIR": str(tmp_path), **env})
    return TestClient(create_app(settings), raise_server_exceptions=False)


@pytest.fixture
def client(tmp_path):
    return make_client(tmp_path)


def test_health_needs_no_key(client):
    r = client.get("/health")
    assert (r.status_code, r.json()) == (200, {"status": "ok"})


def test_unknown_route_and_wrong_method_use_the_common_error_format_without_a_key(client):
    r = client.get("/nope")
    assert r.status_code == 404 and r.json()["error"] == "not_found" and set(r.json()) == {"error", "detail"}
    r = client.delete("/health")
    assert r.status_code == 405 and r.json()["error"] == "method_not_allowed" and set(r.json()) == {"error", "detail"}


def test_api_docs_are_not_exposed(client):
    assert client.get("/docs").status_code == 404 and client.get("/openapi.json").status_code == 404


def test_sample_key_logs_a_warning_without_the_key(caplog):
    with caplog.at_level(logging.WARNING):
        create_app(load_settings({"API_KEYS": SAMPLE_KEY}))
    assert "sample" in caplog.text.lower() and SAMPLE_KEY not in caplog.text


def test_real_key_logs_no_warning(caplog):
    with caplog.at_level(logging.WARNING):
        create_app(load_settings({"API_KEYS": KEY}))
    assert caplog.text == ""


HEADERS = {"X-API-Key": KEY, "Content-Type": "application/x-ndjson"}
GOOD = b'{"timestamp": "2026-12-01T09:00:00Z", "service": "svc", "host": "h", "check": "c", "severity": "high", "message": "boom"}\n'
CSV = b"id,name\n1,alpha\n2,beta\n"


def upload(client, body, **headers):
    return client.post("/alerts", content=body, headers={**HEADERS, **headers})


def stored(tmp_path):
    p = sessions.path(tmp_path, sessions.digest(KEY))
    return p.read_bytes() if p.exists() else None


def is_error(r, status, code):
    return r.status_code == status and set(r.json()) == {"error", "detail"} and r.json()["error"] == code


def test_upload_of_the_dataset_reports_the_cli_figures(client, tmp_path):
    body = open("alerts.jsonl", "rb").read()
    r = upload(client, body)
    assert r.status_code == 200
    assert r.json() == {"alerts_read": 350, "degraded": 0, "incidents": 87, "duplicates_collapsed": 241,
                        "problems_total": 0, "problems": []}
    assert stored(tmp_path) == body


def test_upload_of_the_malformed_file_is_accepted_and_lists_problems(client):
    r = upload(client, open("alerts_malformed.jsonl", "rb").read())
    j = r.json()
    assert r.status_code == 200 and (j["alerts_read"], j["degraded"], j["incidents"]) == (13, 13, 13)
    assert j["problems_total"] == len(j["problems"]) >= 13
    assert all(set(p) == {"line", "reason"} and 1 <= p["line"] <= 13 for p in j["problems"])
    assert [p["line"] for p in j["problems"]] == sorted(p["line"] for p in j["problems"])
    assert {p["line"] for p in j["problems"]} == set(range(1, 14))


def test_problems_are_capped_at_the_first_50_by_line(client):
    r = upload(client, GOOD + b"not json\n" * 60)
    j = r.json()
    assert r.status_code == 200 and j["problems_total"] == 60 and j["degraded"] == 60
    assert j["problems"] == [{"line": n, "reason": "invalid_json"} for n in range(2, 52)]


def test_text_plain_with_charset_is_accepted(client):
    assert upload(client, GOOD, **{"Content-Type": "text/plain; charset=utf-8"}).status_code == 200


def test_new_upload_replaces_the_session(client, tmp_path):
    upload(client, GOOD)
    other = GOOD.replace(b"svc", b"other")
    assert upload(client, other).status_code == 200 and stored(tmp_path) == other


@pytest.mark.parametrize("key", [None, "", "wrong-key-" + "x" * 32, KEY[:-1]])
def test_missing_or_unknown_key_is_401_before_anything_else(client, tmp_path, key):
    headers = {"Content-Type": "application/json"} | ({} if key is None else {"X-API-Key": key})
    r = client.post("/alerts", content=GOOD, headers=headers)
    assert is_error(r, 401, "unauthorized") and stored(tmp_path) is None
    assert r.json() == client.post("/alerts", content=GOOD).json()


@pytest.mark.parametrize("headers", [{"Content-Type": "application/json"}, {"Content-Type": ""},
                                     {"Content-Encoding": "gzip"}])
def test_other_media_types_and_encoded_bodies_are_415(client, headers):
    assert is_error(upload(client, GOOD, **headers), 415, "unsupported_media_type")


@pytest.mark.parametrize("body", [b"", b"  \n\n\t\n"])
def test_empty_or_whitespace_body_is_400(client, body):
    assert is_error(upload(client, body), 400, "empty_body")


@pytest.mark.parametrize("body", [CSV, b"<html><body>hi</body></html>\n", b"plain text\n", b"[1, 2]\n\"s\"\n",
                                  GOOD + b"\x00"])
def test_files_that_are_not_jsonl_are_422_and_keep_the_previous_session(client, tmp_path, body):
    upload(client, GOOD)
    r = upload(client, body)
    assert is_error(r, 422, "not_jsonl") and stored(tmp_path) == GOOD
    assert [p.name for p in tmp_path.iterdir()] == [sessions.digest(KEY) + ".jsonl"]
    assert "alpha" not in r.text and "html" not in r.text


def test_body_over_the_byte_limit_is_413_also_when_chunked(tmp_path):
    client = make_client(tmp_path, MAX_UPLOAD_BYTES=str(len(GOOD) * 2))
    upload(client, GOOD)
    assert is_error(upload(client, GOOD * 3), 413, "payload_too_large")
    assert is_error(upload(client, iter([GOOD, GOOD, GOOD])), 413, "payload_too_large")
    assert upload(client, GOOD * 2).status_code == 200


def test_more_alerts_than_the_limit_is_413_and_keeps_the_previous_session(tmp_path):
    client = make_client(tmp_path, MAX_ALERTS="3")
    upload(client, GOOD)
    assert is_error(upload(client, GOOD * 4), 413, "payload_too_large") and stored(tmp_path) == GOOD
    assert upload(client, GOOD * 3 + b"\n\n").status_code == 200
