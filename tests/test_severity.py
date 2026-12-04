from tests.conftest import alert
from triage.engine import build_incidents
from triage.ingest import load_alerts
from triage.severity import classify


def dataset():
    return build_incidents(load_alerts("alerts.jsonl"))


def test_rds_incident_is_sev1_and_reason_cites_4_services():
    inc = next(i for i in dataset() if "rds-orders-prod" in i.services)
    assert inc.severity == "SEV1" and "4 services" in inc.severity_reason


def test_search_memory_critical_single_pod_is_sev2():
    inc = next(i for i in dataset() if i.services == ["search-svc"] and i.max_severity == "critical")
    assert len(inc.hosts) == 1 and inc.severity == "SEV2"


def test_14_warnings_65_min_is_sev3():
    inc = next(i for i in dataset() if i.services == ["cdn-edge"])
    assert inc.alert_count == 14 and inc.severity == "SEV3"


def test_two_warnings_50_min_apart_is_sev4():
    assert classify(build_incidents([alert(0), alert(50)])[0])[0] == "SEV4"


def test_high_two_hosts_is_sev2():
    inc = build_incidents([alert(0, "web", "h1", "5xx", "high"), alert(1, "web", "h2", "5xx", "high")])[0]
    assert classify(inc)[0] == "SEV2"


def test_high_single_host_is_sev3():
    assert classify(build_incidents([alert(0, severity="high")])[0])[0] == "SEV3"


def test_critical_three_hosts_is_sev1():
    inc = build_incidents([alert(i, "web", f"h{i}", "5xx", "critical") for i in range(3)])[0]
    assert classify(inc)[0] == "SEV1"


def test_deterministic_same_input_same_output():
    a = [(i.id, i.severity, i.severity_reason) for i in dataset()]
    assert a == [(i.id, i.severity, i.severity_reason) for i in dataset()]


def test_noise_never_exceeds_sev4():
    noise = [i for i in dataset() if i.max_severity in ("warning", "info")
             and (i.last_seen - i.first_seen).total_seconds() <= 1800]
    assert noise and all(i.severity == "SEV4" for i in noise)


def test_actionable_incidents_under_20():
    assert sum(i.severity != "SEV4" for i in dataset()) < 20


def test_sev2_critical_reason_cites_real_host_and_service_counts():
    inc = build_incidents([alert(0, "s", "h1", "c1", "critical"), alert(1, "s", "h2", "c1", "critical")])[0]
    sev, reason = classify(inc)
    assert sev == "SEV2" and "2 hosts of 1 service" in reason


def test_sev2_critical_single_host_reason_stays_singular():
    sev, reason = classify(build_incidents([alert(0, "s", "h1", "c1", "critical")])[0])
    assert sev == "SEV2" and "1 host of 1 service" in reason


def test_reasons_use_singular_for_one_host_and_one_alert():
    inc = build_incidents([alert(0, "rds-orders-prod", "x", "fo", "critical"), alert(1, "payments-api", "x", "t", "critical")])[0]
    assert classify(inc) == ("SEV1", "2 critical alerts across 1 host and 2 services")
    assert classify(build_incidents([alert(0, "web", "h1", "c", "critical")])[0])[1] == "1 critical alert on 1 host of 1 service"
    assert classify(build_incidents([alert(0, "web", "h1", "c", "warning")])[0])[1] == "only warning alerts (1 alert, 0 min)"
