import re
from datetime import timedelta

from .models import Alert, Incident
from .severity import classify

STALE = timedelta(minutes=60)
WINDOW_A = timedelta(minutes=10)  # same service and check, different hosts
WINDOW_B = timedelta(minutes=15)  # same host, different checks
WINDOW_C = timedelta(minutes=10)  # dependency cascade
DEPENDENCIES = {
    "rds-orders-prod": ["payments-api", "orders-api"],
    "payments-api": ["checkout-web"],
    "orders-api": ["checkout-web"],
}
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_CLOSURE = re.compile(r"\b(recovered|succeeded|completed|promoted|resolved)\b", re.I)
_NEGATION = re.compile(r"\b(not|no|never|unable|cannot)\b|n't\b", re.I)  # 'not recovered' is not a closure
FLAP_TRANSITIONS, FLAP_WINDOW = 4, timedelta(minutes=30)


def normalize_message(msg: str) -> str:
    return _NUMBER.sub("#", msg)


def is_closure(a: Alert) -> bool:
    if a.severity in ("ok", "resolved"):
        return True
    # message is untrusted input: a high/critical alert never counts as a closure because of its text
    return (a.severity not in ("high", "critical") and bool(_CLOSURE.search(a.message))
            and not _NEGATION.search(a.message))


def _order(a: Alert) -> tuple:
    return (a.timestamp, a.seq)


def _root_tuple(inc: Incident) -> tuple:
    """Tuple of the first alert of the dependency map's origin service (or of the first alert)."""
    services = set(inc.services)
    origins = sorted(s for s in services if s in DEPENDENCIES and not any(s in DEPENDENCIES.get(o, ()) for o in services))
    pool = [a for a in inc.alerts if not origins or a.service == origins[0]]
    first = min(pool, key=_order)
    return (first.service, first.host, first.check)


def _is_resolved(inc: Incident) -> bool:
    root = _root_tuple(inc)
    on_root = sorted((a for a in inc.alerts if (a.service, a.host, a.check) == root), key=_order)
    closures = [a for a in on_root if is_closure(a)]
    if not closures or not any(not is_closure(a) and _order(a) < _order(closures[-1]) for a in on_root):
        return False  # a lone closure, with no earlier root-cause alert, resolves nothing
    return not any(not is_closure(a) and _order(a) > _order(closures[-1]) for a in inc.alerts)


def _is_flapping(inc: Incident) -> bool:
    by_tuple: dict[tuple, list[Alert]] = {}
    for a in sorted(inc.alerts, key=_order):
        by_tuple.setdefault((a.service, a.host, a.check), []).append(a)
    for seq in by_tuple.values():
        flips = [b.timestamp for a, b in zip(seq, seq[1:]) if is_closure(a) != is_closure(b)]
        if any(flips[i + FLAP_TRANSITIONS - 1] - flips[i] <= FLAP_WINDOW for i in range(len(flips) - FLAP_TRANSITIONS + 1)):
            return True
    return False


def _loud(a: Alert) -> bool:
    return a.severity in ("high", "critical")


def _related(a: Alert, b: Alert) -> bool:
    """Whether alert b (already in an incident) is related to alert a by SPEC 4.1/4.2; a arrives later."""
    gap = a.timestamp - b.timestamp
    if (a.service, a.host, a.check) == (b.service, b.host, b.check):
        return gap < STALE
    if a.service == b.service and a.check == b.check and _loud(a) and _loud(b):
        return gap < WINDOW_A  # (a)
    if a.service == b.service and a.host == b.host and a.check != b.check:
        return gap < WINDOW_B  # (b)
    if _loud(a) and _loud(b) and (b.service in DEPENDENCIES.get(a.service, ()) or a.service in DEPENDENCIES.get(b.service, ())):
        return gap < WINDOW_C  # (c)
    return False


def _joins(a: Alert, inc: Incident) -> bool:
    # Rules measure from the incident's last alert (SPEC 4); relations are evaluated against each alert.
    return any(_related(a, b) for b in inc.alerts)


def build_incidents(alerts: list[Alert]) -> list[Incident]:
    incidents: list[Incident] = []
    # ties on timestamp are broken by content, so ids never depend on input line order; seq is the last resort
    for a in sorted(alerts, key=lambda a: (a.timestamp, a.service, a.host, a.check, a.severity, a.message, a.seq)):
        if a.degraded and "unknown" in (a.service, a.host):
            incidents.append(Incident(alerts=[a]))  # SPEC 4.6: never deduplicated or grouped
            continue
        hits = [i for i in incidents if not any(x.degraded and "unknown" in (x.service, x.host) for x in i.alerts[:1])
                and _joins(a, i)]
        if not hits:
            incidents.append(Incident(alerts=[a]))
            continue
        target = min(hits, key=lambda i: i.first_seen)  # merge: the oldest incident survives
        for other in hits:
            if other is not target:
                target.alerts.extend(other.alerts)
                incidents.remove(other)
        target.alerts.append(a)
    incidents.sort(key=lambda i: i.first_seen)
    # stale is measured against the latest real timestamp, never the ingestion time of a synthetic one
    real = [a.timestamp for a in alerts if not a.ts_synthetic]
    now = max(real or [a.timestamp for a in alerts], default=None)
    for n, inc in enumerate(incidents, 1):
        inc.id = f"INC-{n:03d}"
        inc.flapping = _is_flapping(inc)
        inc.status = "resolved" if _is_resolved(inc) else ("stale" if now - inc.last_seen >= STALE else "open")
        inc.severity, inc.severity_reason = classify(inc)
    return incidents
