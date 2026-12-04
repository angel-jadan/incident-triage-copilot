import re
from datetime import timedelta

from .models import Alert, Incident
from .severity import classify

STALE = timedelta(minutes=60)
WINDOW_A = timedelta(minutes=10)  # mismo servicio y check, hosts distintos
WINDOW_B = timedelta(minutes=15)  # mismo host, checks distintos
WINDOW_C = timedelta(minutes=10)  # cascada por dependencias
DEPENDENCIES = {
    "rds-orders-prod": ["payments-api", "orders-api"],
    "payments-api": ["checkout-web"],
    "orders-api": ["checkout-web"],
}
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_CLOSURE = re.compile(r"recovered|succeeded|completed|promoted|resolved", re.I)
FLAP_TRANSITIONS, FLAP_WINDOW = 4, timedelta(minutes=30)


def normalize_message(msg: str) -> str:
    return _NUMBER.sub("#", msg)


def is_closure(a: Alert) -> bool:
    if a.severity in ("ok", "resolved"):
        return True
    # message es input no confiable: una alerta high/critical nunca cuenta como cierre por su texto
    return a.severity not in ("high", "critical") and bool(_CLOSURE.search(a.message))


def _order(a: Alert) -> tuple:
    return (a.timestamp, a.seq)


def _root_tuple(inc: Incident) -> tuple:
    """Tupla de la primera alerta del servicio origen del mapa de dependencias (o de la primera alerta)."""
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
        return False  # un cierre solo, sin alerta previa de la causa raíz, no resuelve nada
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
    """Alerta b (ya en un incidente) relacionada con a por las reglas del spec 4.1/4.2; a llega después."""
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
    # Las reglas miden desde la última alerta del incidente (SPEC 4); las relaciones se evalúan contra cada alerta.
    return any(_related(a, b) for b in inc.alerts)


def build_incidents(alerts: list[Alert]) -> list[Incident]:
    incidents: list[Incident] = []
    for a in sorted(alerts, key=lambda a: (a.timestamp, a.seq)):
        if a.degraded and "unknown" in (a.service, a.host):
            incidents.append(Incident(alerts=[a]))  # SPEC 4.6: nunca se deduplica ni agrupa
            continue
        hits = [i for i in incidents if not any(x.degraded and "unknown" in (x.service, x.host) for x in i.alerts[:1])
                and _joins(a, i)]
        if not hits:
            incidents.append(Incident(alerts=[a]))
            continue
        target = min(hits, key=lambda i: i.first_seen)  # fusión: sobrevive el más antiguo
        for other in hits:
            if other is not target:
                target.alerts.extend(other.alerts)
                incidents.remove(other)
        target.alerts.append(a)
    incidents.sort(key=lambda i: i.first_seen)
    now = max((a.timestamp for a in alerts), default=None)
    for n, inc in enumerate(incidents, 1):
        inc.id = f"INC-{n:03d}"
        inc.flapping = _is_flapping(inc)
        inc.status = "resolved" if _is_resolved(inc) else ("stale" if now - inc.last_seen >= STALE else "open")
        inc.severity, inc.severity_reason = classify(inc)
    return incidents
