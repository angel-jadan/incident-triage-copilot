from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Alert:
    timestamp: datetime  # siempre UTC, con tzinfo
    service: str
    host: str
    check: str
    severity: str  # critical | high | warning | info
    message: str
    degraded: bool
    raw: str
    seq: int  # posición de entrada, desempata timestamps iguales
