import json
from datetime import datetime, timezone

from triage.ingest import load_alerts, parse_line

NOW = datetime(2026, 12, 2, 0, 0, 0, tzinfo=timezone.utc)
FULL = {"timestamp": "2026-12-01T09:00:00Z", "service": "svc", "host": "h", "check": "c",
        "severity": "high", "message": "boom"}


def line(**over):
    d = {**FULL, **over}
    return json.dumps({k: v for k, v in d.items() if v is not None or k in over and over[k] is None})


def test_malformed_file_yields_13_degraded_alerts_no_exceptions():
    alerts = load_alerts("alerts_malformed.jsonl", NOW)
    assert len(alerts) == 13
    assert all(a.degraded for a in alerts)


def test_valid_file_has_350_non_degraded():
    alerts = load_alerts("alerts.jsonl", NOW)
    assert len(alerts) == 350
    assert not any(a.degraded for a in alerts)


def test_missing_field_becomes_unknown():
    d = dict(FULL)
    del d["host"]
    a = parse_line(json.dumps(d), 0, NOW)
    assert a.host == "unknown" and a.degraded


def test_unknown_severity_maps_to_warning():
    a = parse_line(line(severity="SEV-HIGH"), 0, NOW)
    assert a.severity == "warning" and a.degraded


def test_epoch_converted():
    a = parse_line(line(timestamp=1796115600), 0, NOW)
    assert a.timestamp == datetime(2026, 12, 1, 9, 0, 0, tzinfo=timezone.utc) and a.degraded


def test_offset_timestamp_converted_to_utc():
    a = parse_line(line(timestamp="2026-12-01T09:00:00+02:00"), 0, NOW)
    assert a.timestamp == datetime(2026, 12, 1, 7, 0, 0, tzinfo=timezone.utc) and not a.degraded


def test_missing_timestamp_uses_ingest_time():
    a = parse_line(line(timestamp=None), 0, NOW)
    assert a.timestamp == NOW and a.degraded


def test_invalid_timestamp_uses_ingest_time():
    a = parse_line(line(timestamp="yesterday at three"), 0, NOW)
    assert a.timestamp == NOW and a.degraded


def test_message_truncated_and_control_chars_stripped():
    a = parse_line(line(message="x" * 300 + "\x00"), 0, NOW)
    assert a.message == "x" * 200


def test_non_json_line_keeps_raw_text_as_message():
    a = parse_line("this is not json", 0, NOW)
    assert a.message == "this is not json" and a.degraded and a.service == "unknown"


def test_non_object_json_is_degraded():
    assert parse_line("[]", 0, NOW).degraded


def test_extra_fields_mark_degraded():
    assert parse_line(line(trace_id="abc"), 0, NOW).degraded


def test_names_lowercased_not_degraded():
    a = parse_line(line(service="AUTH-SVC", check="HealthCheck"), 0, NOW)
    assert (a.service, a.check, a.degraded) == ("auth-svc", "healthcheck", False)


def test_ok_and_resolved_severities_are_kept():
    assert parse_line(line(severity="OK"), 0, NOW).severity == "ok"
    assert not parse_line(line(severity="resolved"), 0, NOW).degraded


def test_synthetic_timestamp_flagged_for_missing_invalid_and_non_json():
    assert parse_line(line(timestamp=None), 0, NOW).ts_synthetic
    assert parse_line(line(timestamp="yesterday at three"), 0, NOW).ts_synthetic
    assert parse_line("this is not json", 0, NOW).ts_synthetic


def test_real_timestamp_not_flagged_including_converted_epoch():
    assert not parse_line(line(), 0, NOW).ts_synthetic
    assert not parse_line(line(timestamp=1796115600), 0, NOW).ts_synthetic


def test_blank_lines_inside_file_are_degraded_alerts(tmp_path):
    f = tmp_path / "a.jsonl"
    f.write_text(line() + "\n\n\n" + line(host="h2") + "\n", encoding="utf-8")
    alerts = load_alerts(str(f), NOW)
    assert len(alerts) == 4 and sum(a.degraded for a in alerts) == 2


def test_trailing_blank_lines_are_ignored(tmp_path):
    f = tmp_path / "a.jsonl"
    f.write_text(line() + "\n\n\n", encoding="utf-8")
    assert len(load_alerts(str(f), NOW)) == 1


def test_two_blank_lines_give_two_incidents(tmp_path):
    from triage.engine import build_incidents
    f = tmp_path / "a.jsonl"
    f.write_text("\n\n" + line() + "\n", encoding="utf-8")
    assert len(build_incidents(load_alerts(str(f), NOW))) == 3


def test_deeply_nested_json_is_degraded_not_a_crash():
    a = parse_line("[" * 100000 + "]" * 100000, 0, NOW)
    assert a.degraded and a.service == "unknown"


def test_control_chars_stripped_from_service_host_and_check():
    a = parse_line(line(service="web\x1b[31m", host="h\x001", check="c\x07"), 0, NOW)
    assert (a.service, a.host, a.check) == ("web[31m", "h1", "c") and not a.degraded


def test_field_made_only_of_control_chars_becomes_unknown_and_degraded():
    a = parse_line(line(host="\x00\x07"), 0, NOW)
    assert a.host == "unknown" and a.degraded
