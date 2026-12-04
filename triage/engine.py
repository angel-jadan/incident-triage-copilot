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
_NEGATION = re.compile(r"\b(not|no|never|unable|cannot|errors?|fail(?:ed|ure|ures|s)?)\b|n't\b", re.I)  # 'not recovered' is not a closure
FLAP_TRANSITIONS, FLAP_WINDOW = 4, timedelta(minutes=30)


def normalize_message(msg: str) -> str:
    return _NUMBER.sub("#", msg)


def is_closure(a: Alert) -> bool:
    if a.severity in ("ok", "resolved"):
        return True
    # message is untrusted input: only an informational alert can close an incident because of its text
    return a.severity == "info" and bool(_CLOSURE.search(a.message)) and not _NEGATION.search(a.message)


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


_LINKS: dict[str, set[str]] = {}  # services linked by DEPENDENCIES, in either direction
for _origin, _dependents in DEPENDENCIES.items():
    for _dep in _dependents:
        _LINKS.setdefault(_origin, set()).add(_dep)
        _LINKS.setdefault(_dep, set()).add(_origin)


def _bump(d: dict, key, t) -> None:
    if key not in d or t > d[key]:
        d[key] = t


def _within(ts, now, window) -> bool:
    return ts is not None and now - ts < window


class _Open:
    """An incident under construction plus per-key latest timestamps, so every rule is O(1) to test.

    Each rule only needs the most recent matching alert of the incident (SPEC 4: windows run from the
    latest alert), so comparing against all of its alerts is unnecessary.
    """

    def __init__(self, order: int):
        self.inc, self.order, self.dead = Incident(), order, False
        self.first = self.last = None
        self.services: set[str] = set()
        self.tup: dict = {}      # (service, host, check) -> latest timestamp
        self.loud_sc: dict = {}  # (service, check) -> latest high/critical timestamp
        self.loud_s: dict = {}   # service -> latest high/critical timestamp
        self.sh: dict = {}       # (service, host) -> {check: latest timestamp}

    def add(self, a: Alert) -> None:
        t = a.timestamp
        self.first = t if self.first is None or t < self.first else self.first
        self.last = t if self.last is None or t > self.last else self.last
        self.services.add(a.service)
        _bump(self.tup, (a.service, a.host, a.check), t)
        _bump(self.sh.setdefault((a.service, a.host), {}), a.check, t)
        if _loud(a):
            _bump(self.loud_sc, (a.service, a.check), t)
            _bump(self.loud_s, a.service, t)

    def absorb(self, other: "_Open") -> None:
        self.first, self.last = min(self.first, other.first), max(self.last, other.last)
        self.services |= other.services
        for mine, theirs in ((self.tup, other.tup), (self.loud_sc, other.loud_sc), (self.loud_s, other.loud_s)):
            for k, t in theirs.items():
                _bump(mine, k, t)
        for k, checks in other.sh.items():
            for c, t in checks.items():
                _bump(self.sh.setdefault(k, {}), c, t)


def _related(a: Alert, o: _Open) -> bool:
    """Whether alert a (arriving after everything in o) joins incident o by SPEC 4.1/4.2."""
    t = a.timestamp
    if _within(o.tup.get((a.service, a.host, a.check)), t, STALE):
        return True
    if _loud(a):
        if _within(o.loud_sc.get((a.service, a.check)), t, WINDOW_A):  # (a)
            return True
        if any(_within(o.loud_s.get(s), t, WINDOW_C) for s in _LINKS.get(a.service, ())):  # (c)
            return True
    return any(c != a.check and t - ts < WINDOW_B for c, ts in o.sh.get((a.service, a.host), {}).items())  # (b)


def build_incidents(alerts: list[Alert]) -> list[Incident]:
    opens: list[_Open] = []  # every incident ever started, in creation order
    index: dict[str, dict[int, _Open]] = {}  # service -> incidents that contain it and can still grow
    # ties on timestamp are broken by content, so ids never depend on input line order; seq is the last resort
    for a in sorted(alerts, key=lambda a: (a.timestamp, a.service, a.host, a.check, a.severity, a.message, a.seq)):
        if a.degraded and "unknown" in (a.service, a.host):
            lone = _Open(len(opens))  # SPEC 4.6: never deduplicated or grouped, so never indexed
            lone.inc.alerts.append(a)
            opens.append(lone)
            continue
        candidates: dict[int, _Open] = {}
        for svc in {a.service, *_LINKS.get(a.service, ())}:
            bucket = index.get(svc, {})
            for key in [k for k, o in bucket.items() if o.dead or a.timestamp - o.last >= STALE]:
                del bucket[key]  # merged away or too old for any rule: alerts only move forward in time
            candidates.update(bucket)
        hits = sorted((o for o in candidates.values() if _related(a, o)), key=lambda o: o.order)
        if hits:
            target = min(hits, key=lambda o: (o.first, o.order))  # merge: the oldest incident survives
            for other in hits:
                if other is not target:
                    target.inc.alerts.extend(other.inc.alerts)
                    target.absorb(other)
                    other.dead = True
        else:
            target = _Open(len(opens))
            opens.append(target)
        target.inc.alerts.append(a)
        target.add(a)
        for svc in target.services:
            index.setdefault(svc, {})[id(target)] = target
    incidents = [o.inc for o in opens if not o.dead]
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
