from tests.conftest import alert
from triage.engine import build_incidents, is_closure
from triage.ingest import load_alerts

FO = dict(service="rds-orders-prod", host="db1", check="db_failover")
PAY = dict(service="payments-api", host="p1", check="db_pool_timeout")


def failover_with_closure():
    return [alert(0, severity="critical", message="Failover initiated", **FO),
            alert(1, severity="critical", message="timeout", **PAY),
            alert(5, severity="info", message="Failover completed, new primary up", **FO)]


def test_is_closure_by_severity_and_message():
    assert is_closure(alert(severity="ok")) and is_closure(alert(severity="resolved"))
    assert is_closure(alert(severity="info", message="Probe RECOVERED"))
    assert not is_closure(alert(severity="info", message="disk at 80%"))
    assert not is_closure(alert(severity="critical", message="completed with errors"))  # message no confiable


def test_failover_closure_resolves_and_stays_sev1():
    inc = build_incidents(failover_with_closure())
    assert len(inc) == 1 and inc[0].status == "resolved" and inc[0].severity == "SEV1"


def test_closure_then_critical_payments_stays_open():
    inc = build_incidents(failover_with_closure() + [alert(6, severity="critical", message="timeout again", **PAY)])
    assert inc[0].status == "open"


def test_recovered_alone_opens_own_incident_open_sev4():
    inc = build_incidents([alert(0, severity="info", message="Job recovered")])
    assert len(inc) == 1 and inc[0].status == "open" and inc[0].severity == "SEV4"


def test_recovered_without_open_tuple_does_not_close_other_incident():
    inc = build_incidents([alert(0, "a", "h1", "c1", "critical"), alert(2, "b", "h9", "c9", "info", "all recovered")])
    assert len(inc) == 2 and all(i.status == "open" for i in inc)


def test_new_alert_within_60_min_reopens():
    inc = build_incidents(failover_with_closure() + [alert(40, severity="critical", message="Failover initiated", **FO)])
    assert len(inc) == 1 and inc[0].status == "open"


def test_new_alert_after_60_min_opens_new_incident():
    inc = build_incidents(failover_with_closure() + [alert(70, severity="critical", message="Failover initiated", **FO)])
    assert len(inc) == 2


def test_stale_after_60_min_without_alerts():
    inc = build_incidents([alert(0, "a", "h1", "c1", "high"), alert(200, "b", "h2", "c2", "high")])
    assert [i.status for i in inc] == ["stale", "open"]


def test_auth_12_events_flapping_min_sev3():
    inc = next(i for i in build_incidents(load_alerts("alerts.jsonl")) if i.services == ["auth-svc"])
    assert inc.alert_count == 12 and inc.flapping and inc.severity in ("SEV1", "SEV2", "SEV3")


def test_flapping_low_severity_raised_to_sev3():
    a = [alert(i * 3, severity="warning" if i % 2 == 0 else "info",
               message="bad" if i % 2 == 0 else "check recovered") for i in range(6)]
    inc = build_incidents(a)[0]
    assert inc.flapping and inc.severity == "SEV3" and "flapping" in inc.severity_reason


def test_one_alert_one_closure_not_flapping():
    inc = build_incidents([alert(0, severity="high"), alert(3, severity="info", message="recovered")])[0]
    assert not inc.flapping


def test_synthetic_timestamp_does_not_make_every_incident_stale():
    from datetime import datetime, timezone
    from triage.ingest import parse_line
    future = datetime(2030, 1, 1, tzinfo=timezone.utc)
    no_ts = parse_line('{"service":"b","host":"h","check":"c","severity":"high","message":"no ts"}', 99, future)
    inc = build_incidents([alert(0, "a", "h1", "c1", "high"), no_ts])
    assert inc[0].services == ["a"] and inc[0].status == "open"


def test_all_synthetic_timestamps_still_computes_status():
    from datetime import datetime, timezone
    from triage.ingest import parse_line
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)
    inc = build_incidents([parse_line("not json", 0, now)])
    assert inc[0].status == "open"


def test_closure_rejects_negations_and_partial_words():
    for msg in ("not recovered", "unresolved", "never completed", "Failover could not be completed", "it isn't resolved"):
        assert not is_closure(alert(severity="info", message=msg)), msg


def test_closure_still_accepts_plain_recovery_text():
    for msg in ("Recovered.", "Failover completed, new primary up", "Replica promoted, lag 0s", "Probe SUCCEEDED"):
        assert is_closure(alert(severity="info", message=msg)), msg


def test_message_closure_only_applies_to_info_alerts():
    for sev in ("warning", "high", "critical"):
        assert not is_closure(alert(severity=sev, message="backup completed with errors")), sev
        assert not is_closure(alert(severity=sev, message="recovered")), sev
    assert is_closure(alert(severity="info", message="recovered"))


def test_info_closure_with_error_words_is_not_a_closure():
    for msg in ("Recovery completed with errors", "failover completed but replica failed", "Resolved: failure persists"):
        assert not is_closure(alert(severity="info", message=msg)), msg
    assert is_closure(alert(severity="info", message="Failover completed, new primary up"))


def test_status_and_flapping_do_not_depend_on_input_line_order_for_equal_timestamps():
    from datetime import datetime, timezone
    from triage.ingest import parse_line
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)
    rows = ['{"timestamp":"2026-12-01T08:00:00Z","service":"rds","host":"db","check":"fo","severity":"critical","message":"Failover initiated"}',
            '{"timestamp":"2026-12-01T08:00:00Z","service":"rds","host":"db","check":"fo","severity":"info","message":"Failover completed"}']

    def state(order):
        incs = build_incidents([parse_line(rows[i], seq, now) for seq, i in enumerate(order)])
        return [(i.status, i.flapping, i.severity) for i in incs]

    assert state([0, 1]) == state([1, 0]) == [("resolved", False, "SEV2")]
