import random

from tests.conftest import alert
from triage.engine import build_incidents
from triage.ingest import load_alerts


def sig(incidents):
    return sorted(sorted(a.seq for a in i.alerts) for i in incidents)


def test_rds_cascade_single_incident():
    incidents = build_incidents(load_alerts("alerts.jsonl"))
    want = {"rds-orders-prod", "payments-api", "orders-api", "checkout-web"}
    assert any(want <= set(i.services) for i in incidents)


def test_dependent_before_origin_merges():
    inc = build_incidents([alert(0, "payments-api", "p1", "db_pool_timeout", "critical"),
                           alert(2, "rds-orders-prod", "db1", "db_failover", "critical")])
    assert len(inc) == 1


def test_alert_touching_two_incidents_merges_and_keeps_oldest_id():
    inc = build_incidents([alert(0, "payments-api", "p1", "t", "critical"),
                           alert(1, "orders-api", "o1", "t", "critical"),
                           alert(2, "rds-orders-prod", "db1", "db_failover", "critical")])
    assert len(inc) == 1 and inc[0].id == "INC-001" and inc[0].alert_count == 3


def test_node_cpu_warning_two_hosts_separate():
    inc = build_incidents([alert(0, "node", "n1", "cpu_usage"), alert(5, "node", "n2", "cpu_usage")])
    assert len(inc) == 2


def test_high_every_9_min_chain_is_one_incident():
    inc = build_incidents([alert(9 * i, "web", f"h{i}", "5xx", "high") for i in range(5)])
    assert len(inc) == 1


def test_high_gap_over_10_min_different_hosts_splits():
    inc = build_incidents([alert(0, "web", "h1", "5xx", "high"), alert(11, "web", "h2", "5xx", "high")])
    assert len(inc) == 2


def test_same_host_different_checks_within_15_min_group():
    inc = build_incidents([alert(0, "inv", "h1", "latency"), alert(14, "inv", "h1", "packet_loss")])
    assert len(inc) == 1


def test_deploy_crashloop_and_image_pull_same_pod_merge_lb_5xx_apart():
    web = [a for a in load_alerts("alerts.jsonl") if a.service == "web-frontend"]
    inc = build_incidents(web)
    assert len(inc) == 2
    checks = [{a.check for a in i.alerts} for i in inc]
    assert {"crashloop", "image_pull"} in checks and {"http_5xx_rate"} in checks


def test_degraded_unknown_never_grouped():
    unknown = dict(service="unknown", host="unknown", check="unknown", degraded=True)
    inc = build_incidents([alert(0, **unknown), alert(1, **unknown), alert(2, "svc", "h1", "c")])
    assert len(inc) == 3


def test_same_timestamp_order_is_stable():
    a = [alert(0, "web", f"h{i}", "5xx", "high") for i in range(6)]
    first = [[x.seq for x in i.alerts] for i in build_incidents(a)]
    for _ in range(20):
        assert [[x.seq for x in i.alerts] for i in build_incidents(list(reversed(a)))] == first


def test_shuffled_input_same_incidents():
    alerts = load_alerts("alerts.jsonl")
    shuffled = alerts[:]
    random.Random(1).shuffle(shuffled)
    assert sig(build_incidents(shuffled)) == sig(build_incidents(alerts))


def test_no_alert_lost_alert_count_sums_to_350():
    incidents = build_incidents(load_alerts("alerts.jsonl"))
    assert sum(i.alert_count for i in incidents) == 350


def test_ids_do_not_depend_on_input_line_order_for_equal_timestamps():
    from datetime import datetime, timezone
    from triage.ingest import parse_line
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)
    rows = [f'{{"timestamp":"2026-12-01T08:00:00Z","service":"s{i}","host":"h{i}","check":"c","severity":"warning","message":"m"}}'
            for i in range(5)]

    def ids_by_service(order):
        alerts = [parse_line(rows[i], seq, now) for seq, i in enumerate(order)]
        return {i.services[0]: i.id for i in build_incidents(alerts)}

    assert ids_by_service([0, 1, 2, 3, 4]) == ids_by_service([4, 3, 2, 1, 0]) == ids_by_service([2, 0, 4, 1, 3])


def test_grouping_scales_to_tens_of_thousands_of_alerts():
    import time
    n = 20000
    alerts = [alert(i * 0.02, f"svc{i % 40}", f"host{i}", "cpu", "high" if i % 7 == 0 else "warning") for i in range(n)]
    start = time.perf_counter()
    incidents = build_incidents(alerts)
    assert sum(i.alert_count for i in incidents) == n
    assert time.perf_counter() - start < 5


def test_full_result_is_independent_of_line_order_on_random_sets_with_equal_timestamps():
    import random
    from dataclasses import replace
    rng = random.Random(11)
    services = ["rds-orders-prod", "payments-api", "checkout-web", "node"]
    messages = ["boom", "recovered", "Failover completed", "disk 91%"]

    def content_signature(alerts):
        return sorted((i.severity, i.status, i.flapping, tuple(sorted((a.service, a.host, a.check, a.severity, a.message, a.timestamp) for a in i.alerts)))
                      for i in build_incidents(alerts))

    for _ in range(300):
        base = [alert(rng.randint(0, 6), rng.choice(services), f"h{rng.randint(1, 2)}", rng.choice(["c1", "c2"]),
                      rng.choice(["info", "warning", "high", "critical"]), rng.choice(messages)) for _ in range(rng.randint(2, 14))]
        shuffled = base[:]
        rng.shuffle(shuffled)
        reseq = [replace(a, seq=n) for n, a in enumerate(shuffled)]
        assert content_signature(base) == content_signature(reseq)
