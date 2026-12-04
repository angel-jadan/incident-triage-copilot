import re
from datetime import timedelta

from .models import Alert, Incident

STALE = timedelta(minutes=60)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def normalize_message(msg: str) -> str:
    return _NUMBER.sub("#", msg)


def build_incidents(alerts: list[Alert]) -> list[Incident]:
    open_by_tuple: dict[tuple, Incident] = {}
    incidents: list[Incident] = []
    for a in sorted(alerts, key=lambda a: (a.timestamp, a.seq)):
        key = (a.service, a.host, a.check)
        inc = open_by_tuple.get(key)
        if inc is None or a.timestamp - inc.last_seen >= STALE:
            inc = Incident()
            incidents.append(inc)
            open_by_tuple[key] = inc
        inc.alerts.append(a)
    incidents.sort(key=lambda i: i.first_seen)
    for n, inc in enumerate(incidents, 1):
        inc.id = f"INC-{n:03d}"
    return incidents
