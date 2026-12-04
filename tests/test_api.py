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


def test_sample_key_logs_a_warning_without_the_key(caplog, tmp_path):
    with caplog.at_level(logging.WARNING):
        create_app(load_settings({"API_KEYS": SAMPLE_KEY, "DATA_DIR": str(tmp_path)}))
    assert "sample" in caplog.text.lower() and SAMPLE_KEY not in caplog.text


def test_real_key_logs_no_warning(caplog, tmp_path):
    with caplog.at_level(logging.WARNING):
        create_app(load_settings({"API_KEYS": KEY, "DATA_DIR": str(tmp_path)}))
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


AUTH = {"X-API-Key": KEY}
BRIEF = {"id", "severity", "status", "services", "hosts", "first_seen", "last_seen", "alert_count", "flapping"}


@pytest.fixture
def loaded(client):
    upload(client, open("alerts.jsonl", "rb").read())
    return client


def cli_ids(capsys, *args):
    from triage.cli import main
    capsys.readouterr()
    assert main(["list", "alerts.jsonl", *args]) == 0
    return [l.split()[0] for l in capsys.readouterr().out.splitlines() if l.startswith("INC-")]


def api_ids(client, query=""):
    r = client.get("/incidents" + query, headers=AUTH)
    assert r.status_code == 200 and r.json()["count"] == len(r.json()["incidents"])
    return [i["id"] for i in r.json()["incidents"]]


def test_list_returns_every_incident_in_cli_order_with_the_brief_fields(loaded, capsys):
    from datetime import datetime
    r = loaded.get("/incidents", headers=AUTH)
    incidents = r.json()["incidents"]
    assert r.json()["count"] == 87 and [i["id"] for i in incidents] == cli_ids(capsys)
    assert all(set(i) == BRIEF for i in incidents)
    first = incidents[0]
    assert (first["id"], first["severity"], first["alert_count"]) == ("INC-030", "SEV1", 54)
    assert first["services"] == ["checkout-web", "orders-api", "payments-api", "rds-orders-prod"]
    assert datetime.fromisoformat(first["first_seen"]).utcoffset().total_seconds() == 0


@pytest.mark.parametrize("query, args", [
    ("?severity=sev1", ["--severity", "sev1"]),
    ("?severity=SEV4", ["--severity", "SEV4"]),
    ("?service=payments-api", ["--service", "payments-api"]),
    ("?service=PAYMENTS-API", ["--service", "payments-api"]),
    ("?status=stale", ["--status", "stale"]),
    ("?status=resolved", ["--status", "resolved"]),
    ("?severity=sev2&status=stale", ["--severity", "sev2", "--status", "stale"]),
    ("?severity=&service=&status=", []),
])
def test_filters_return_the_same_ids_as_the_cli(loaded, capsys, query, args):
    ids = api_ids(loaded, query)
    assert ids == cli_ids(capsys, *args) and (ids or "resolved" in query)


def test_unknown_service_gives_an_empty_list(loaded):
    assert api_ids(loaded, "?service=no-such-service") == []


@pytest.mark.parametrize("query", ["?severity=SEV9", "?status=bogus", "?status=STALE", "?severity=sev1x"])
def test_invalid_filter_is_422_and_does_not_echo_the_value(loaded, query):
    r = loaded.get("/incidents" + query, headers=AUTH)
    value = query.split("=")[1]
    assert is_error(r, 422, "invalid_filter") and value not in r.text


def test_counts_always_have_every_severity_and_status(client, loaded):
    j = loaded.get("/incidents/counts", headers=AUTH).json()
    assert j["total"] == 87 == sum(j["by_severity"].values()) == sum(j["by_status"].values())
    assert j["by_severity"]["SEV1"] == 1 and list(j["by_severity"]) == ["SEV1", "SEV2", "SEV3", "SEV4"]
    upload(client, GOOD)
    j = client.get("/incidents/counts", headers=AUTH).json()
    assert j == {"total": 1, "by_severity": {"SEV1": 0, "SEV2": 0, "SEV3": 1, "SEV4": 0},
                 "by_status": {"open": 1, "resolved": 0, "stale": 0}}


def test_detail_matches_cli_show_and_never_exposes_raw(loaded, capsys):
    from triage.cli import main
    capsys.readouterr()
    main(["show", "alerts.jsonl", "INC-013"])
    shown = capsys.readouterr().out.splitlines()
    j = loaded.get("/incidents/inc-013", headers=AUTH).json()
    assert set(j) == BRIEF | {"severity_reason", "summary", "alerts"}
    assert j["id"] == "INC-013" and j["summary"] == shown[0] and len(j["alerts"]) == 14 == j["alert_count"]
    assert j["severity_reason"] and j["severity_reason"] in j["summary"]
    assert all(set(a) == {"timestamp", "service", "host", "check", "severity", "message", "degraded"} for a in j["alerts"])
    assert [a["timestamp"] for a in j["alerts"]] == sorted(a["timestamp"] for a in j["alerts"])


def test_detail_message_is_sanitized(client):
    upload(client, GOOD.replace(b"boom", b"a\u001b[31mb" + b"x" * 300))
    message = client.get("/incidents/INC-001", headers=AUTH).json()["alerts"][0]["message"]
    assert message.startswith("a[31mb") and len(message) == 200


def test_unknown_incident_is_404(loaded):
    assert is_error(loaded.get("/incidents/INC-999", headers=AUTH), 404, "incident_not_found")
    assert is_error(loaded.get("/incidents/whatever", headers=AUTH), 404, "incident_not_found")


@pytest.mark.parametrize("path", ["/incidents", "/incidents/counts", "/incidents/INC-001"])
def test_queries_without_an_upload_are_404_no_session(client, path):
    assert is_error(client.get(path, headers=AUTH), 404, "no_session")


@pytest.mark.parametrize("path", ["/incidents", "/incidents/counts", "/incidents/INC-001"])
def test_queries_need_a_known_key_and_never_reveal_sessions(loaded, path):
    missing = loaded.get(path)
    unknown = loaded.get(path, headers={"X-API-Key": "wrong-key-" + "x" * 32})
    assert is_error(missing, 401, "unauthorized") and missing.json() == unknown.json()


def test_session_older_than_24_hours_is_no_session(loaded, tmp_path):
    import os
    import time
    p = sessions.path(tmp_path, sessions.digest(KEY))
    for age, status in ((24 * 3600 - 60, 200), (24 * 3600 + 60, 404)):
        os.utime(p, (time.time() - age, time.time() - age))
        r = loaded.get("/incidents/counts", headers=AUTH)
        assert r.status_code == status and (status == 200 or r.json()["error"] == "no_session")


def test_alert_without_timestamp_keeps_the_upload_time_across_queries(client):
    r = upload(client, b'{"service": "svc", "host": "h", "check": "c", "severity": "high", "message": "m"}\n')
    assert r.json()["problems"] == [{"line": 1, "reason": "invalid_timestamp"}]
    first = client.get("/incidents/INC-001", headers=AUTH).json()["first_seen"]
    assert first == client.get("/incidents/INC-001", headers=AUTH).json()["first_seen"]


def test_queries_reflect_only_the_latest_upload(loaded):
    upload(loaded, GOOD)
    assert api_ids(loaded) == ["INC-001"]
    assert loaded.get("/incidents/INC-001", headers=AUTH).json()["services"] == ["svc"]


def test_sessions_are_separate_per_key(tmp_path):
    other = "other-key-" + "y" * 32
    client = make_client(tmp_path, API_KEYS=f"{KEY},{other}")
    upload(client, GOOD)
    assert is_error(client.get("/incidents", headers={"X-API-Key": other}), 404, "no_session")
    assert client.get("/incidents", headers=AUTH).json()["count"] == 1


def test_unexpected_failure_is_500_without_a_traceback(loaded, monkeypatch):
    def boom(*a):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(sessions, "load", boom)
    r = loaded.get("/incidents", headers=AUTH)
    assert is_error(r, 500, "internal_error") and "secret" not in r.text and "Traceback" not in r.text


def test_sample_key_matches_env_example():
    lines = open(".env.example", encoding="utf-8").read().splitlines()
    assert f"API_KEYS={SAMPLE_KEY}" in lines


def test_lone_surrogate_in_an_alert_does_not_break_queries(client):
    body = GOOD.replace(b"boom", b"a\ud800b").replace(b'"svc"', b'"s\udc00vc"')
    assert upload(client, body).status_code == 200
    assert client.get("/incidents", headers=AUTH).json()["incidents"][0]["services"] == ["svc"]
    assert client.get("/incidents/INC-001", headers=AUTH).json()["alerts"][0]["message"] == "ab"


def only_session(tmp_path):
    return [p.name for p in tmp_path.iterdir()] == [sessions.digest(KEY) + ".jsonl"]


def test_file_over_the_alert_limit_is_rejected_before_it_is_parsed_or_written(tmp_path, monkeypatch):
    client = make_client(tmp_path, MAX_ALERTS="3")
    upload(client, GOOD)

    def never(*a):
        raise AssertionError("an over-limit file must not be parsed or stored")
    monkeypatch.setattr(sessions, "read", never)
    monkeypatch.setattr(sessions, "write_temp", never)
    assert is_error(upload(client, b"x\n" * 4), 413, "payload_too_large")
    assert stored(tmp_path) == GOOD and only_session(tmp_path)


@pytest.mark.parametrize("newline", [b"\n", b"\r\n", b"\r"])
def test_alert_limit_counts_lines_like_the_parser(tmp_path, newline):
    client = make_client(tmp_path, MAX_ALERTS="3")
    line = GOOD.rstrip()
    assert upload(client, (line + newline) * 3 + newline * 5 + b" \t").json()["alerts_read"] == 3
    assert upload(client, (line + newline) * 2 + newline + line).status_code == 413


def test_byte_limit_rejection_keeps_the_previous_session(tmp_path):
    client = make_client(tmp_path, MAX_UPLOAD_BYTES=str(len(GOOD)))
    upload(client, GOOD)
    assert upload(client, iter([GOOD, GOOD])).status_code == 413
    assert stored(tmp_path) == GOOD and only_session(tmp_path)


def test_failed_write_leaves_no_temp_file(client, tmp_path, monkeypatch):
    import os
    upload(client, GOOD)

    def boom(*a):
        raise OSError("disk trouble")
    monkeypatch.setattr(os, "utime", boom)
    assert is_error(upload(client, GOOD * 2), 500, "internal_error")
    assert stored(tmp_path) == GOOD and only_session(tmp_path)


def test_app_refuses_to_start_without_keys_in_the_environment(monkeypatch):
    monkeypatch.delenv("API_KEYS", raising=False)
    with pytest.raises(ValueError):
        create_app()


def test_app_refuses_to_start_without_a_writable_data_dir(tmp_path):
    with pytest.raises(ValueError) as e:
        make_client(tmp_path / "missing")
    assert "DATA_DIR" in str(e.value)


@pytest.mark.parametrize("path", ["/incidents/", "/incidents/counts/", "/health/", "/alerts/"])
def test_trailing_slash_is_not_found_and_never_a_redirect(client, path):
    assert is_error(client.get(path, follow_redirects=False), 404, "not_found")


def test_invalid_filter_is_422_even_without_a_session(client):
    assert is_error(client.get("/incidents?severity=SEV9", headers=AUTH), 422, "invalid_filter")


def test_unexpected_failure_logs_the_error_type_but_not_its_message(loaded, monkeypatch, caplog):
    def boom(*a):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(sessions, "load", boom)
    loaded.get("/incidents", headers=AUTH)
    assert "RuntimeError" in caplog.text and "secret detail" not in caplog.text


@pytest.mark.parametrize("value, enabled", [(None, False), ("0", False), ("true", False), ("", False), ("1", True)])
def test_docs_are_enabled_only_by_enable_docs_1(value, enabled):
    env = {"API_KEYS": KEY} | ({} if value is None else {"ENABLE_DOCS": value})
    assert load_settings(env).enable_docs is enabled


def test_enabled_docs_serve_swagger_and_the_schema_but_not_redoc(tmp_path):
    client = make_client(tmp_path, ENABLE_DOCS="1")
    assert client.get("/docs").status_code == 200 and client.get("/openapi.json").status_code == 200
    assert is_error(client.get("/redoc"), 404, "not_found")


def test_schema_declares_the_key_header_and_the_upload_body(tmp_path):
    schema = make_client(tmp_path, ENABLE_DOCS="1").get("/openapi.json").json()
    schemes = schema["components"]["securitySchemes"]
    assert list(schemes.values()) == [{"type": "apiKey", "in": "header", "name": "X-API-Key"}]
    paths = schema["paths"]
    for path, method in (("/alerts", "post"), ("/incidents", "get"), ("/incidents/counts", "get"),
                         ("/incidents/{incident_id}", "get")):
        assert paths[path][method]["security"] == [{name: []} for name in schemes], path
    assert "security" not in paths["/health"]["get"]
    body = paths["/alerts"]["post"]["requestBody"]
    assert body["required"] and set(body["content"]) == {"application/x-ndjson", "text/plain"}


def test_enabled_docs_do_not_open_the_data_endpoints(tmp_path):
    client = make_client(tmp_path, ENABLE_DOCS="1")
    assert is_error(client.get("/incidents"), 401, "unauthorized")
    assert upload(client, GOOD).status_code == 200
