from datetime import datetime, timezone

from tests.conftest import alert
from triage.engine import build_incidents, normalize_message
from triage.ingest import load_alerts


def test_cdn_edge_14_alerts_one_incident():
    alerts = [a for a in load_alerts("alerts.jsonl") if a.service == "cdn-edge"]
    incidents = build_incidents(alerts)
    assert len(incidents) == 1 and incidents[0].alert_count == 14


def test_same_alert_31_min_apart_is_one_incident_keeps_max_severity():
    inc = build_incidents([alert(0, severity="warning"), alert(31, severity="high")])
    assert len(inc) == 1 and inc[0].alert_count == 2 and inc[0].max_severity == "high"


def test_duplicates_counted_with_normalized_message():
    inc = build_incidents([alert(0, message="Disk at 91%"), alert(5, message="Disk at 95%"), alert(9, message="other")])
    assert inc[0].duplicates == 1


def test_normalize_message():
    assert normalize_message("Disk at 95%") == "Disk at #%"
    assert normalize_message("p99 12.5ms") == "p# #ms"
    assert normalize_message("1234567890" * 500) == "#"


def test_same_alert_61_min_apart_is_two_incidents():
    assert len(build_incidents([alert(0), alert(61)])) == 2
