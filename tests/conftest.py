import itertools
from datetime import datetime, timedelta, timezone

from triage.models import Alert

T0 = datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc)
_seq = itertools.count()


def alert(minute=0.0, service="svc", host="h1", check="c", severity="warning", message="m", degraded=False):
    """Alerta de prueba: `minute` son minutos desde T0."""
    return Alert(timestamp=T0 + timedelta(minutes=minute), service=service, host=host, check=check,
                 severity=severity, message=message, degraded=degraded, raw="", seq=next(_seq))
