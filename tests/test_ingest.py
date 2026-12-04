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


def reasons(text):
    return parse_line(text, 0, NOW).reasons


def test_valid_line_has_no_reasons():
    assert reasons(line()) == ()


def test_blank_line_reason_is_checked_before_parsing():
    assert reasons("") == ("blank_line",)
    assert reasons("   \t") == ("blank_line",)


def test_non_json_and_nested_json_reason_is_invalid_json():
    assert reasons("this is not json") == ("invalid_json",)
    assert reasons("[" * 100000 + "]" * 100000) == ("invalid_json",)


def test_json_that_is_not_an_object_reason():
    assert reasons("[]") == ("not_an_object",)
    assert reasons("null") == ("not_an_object",)


def test_extra_fields_reason():
    assert reasons(line(trace_id="abc")) == ("extra_fields",)


def test_missing_blank_non_string_and_control_only_fields_are_missing_field():
    d = dict(FULL)
    del d["host"]
    assert reasons(json.dumps(d)) == ("missing_field:host",)
    assert reasons(line(service="  ")) == ("missing_field:service",)
    assert reasons(line(check=123)) == ("missing_field:check",)
    assert reasons(line(message="\x00\x07")) == ("missing_field:message",)


def test_missing_severity_is_not_also_unknown_severity():
    d = dict(FULL)
    del d["severity"]
    assert reasons(json.dumps(d)) == ("missing_field:severity",)


def test_unknown_severity_reason_only_for_a_present_string():
    assert reasons(line(severity="SEV-HIGH")) == ("unknown_severity",)
    assert reasons(line(severity="unknown")) == ("unknown_severity",)


def test_timestamp_reasons():
    assert reasons(line(timestamp=1796115600)) == ("numeric_timestamp",)
    assert reasons(line(timestamp=None)) == ("invalid_timestamp",)
    assert reasons(line(timestamp="yesterday at three")) == ("invalid_timestamp",)


def test_several_reasons_come_in_table_order():
    text = json.dumps({"timestamp": 1796115600, "service": "svc", "severity": "bogus", "message": "m", "extra": 1})
    assert reasons(text) == ("extra_fields", "missing_field:host", "missing_field:check",
                             "numeric_timestamp", "unknown_severity")


def test_every_degraded_alert_has_a_reason_and_no_other_has_one():
    for path in ("alerts.jsonl", "alerts_malformed.jsonl"):
        for a in load_alerts(path, NOW):
            assert bool(a.reasons) == a.degraded, (path, a.seq)


def test_read_alerts_parses_an_open_file_like_load_alerts():
    import io
    from triage.ingest import read_alerts
    alerts = read_alerts(io.StringIO(line() + "\n\nnot json\n\n\n"), NOW)
    assert [a.reasons for a in alerts] == [(), ("blank_line",), ("invalid_json",)]


def test_lone_surrogates_are_stripped_so_every_field_can_be_encoded():
    a = parse_line('{"timestamp": "2026-12-01T09:00:00Z", "service": "s\ud800vc", "host": "h", "check": "c", '
                   '"severity": "high", "message": "a\udfffb"}', 0, NOW)
    assert (a.service, a.message) == ("svc", "ab")
    (a.service + a.message).encode("utf-8")
    assert parse_line("not json \udc80", 0, NOW).message == "not json "
