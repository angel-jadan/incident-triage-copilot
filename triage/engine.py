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


def normalize_message(msg: str) -> str:
    return _NUMBER.sub("#", msg)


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
    for n, inc in enumerate(incidents, 1):
        inc.id = f"INC-{n:03d}"
        inc.severity, inc.severity_reason = classify(inc)
    return incidents
