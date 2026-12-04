from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Alert:
    timestamp: datetime  # always UTC, with tzinfo
    service: str
    host: str
    check: str
    severity: str  # critical | high | warning | info
    message: str
    degraded: bool
    raw: str
    seq: int  # input position, breaks ties between equal timestamps
    ts_synthetic: bool = False  # timestamp is the ingestion time, not a real one
    reasons: tuple = ()  # why it is degraded (SPEC 5.2 codes); internal, never exposed


SEVERITY_RANK = {"ok": 0, "resolved": 0, "info": 0, "warning": 1, "high": 2, "critical": 3}


@dataclass
class Incident:
    id: str = ""
    alerts: list = field(default_factory=list)
    status: str = "open"  # open | resolved | stale
    severity: str = "SEV4"
    severity_reason: str = ""
    flapping: bool = False
    summary: str = ""

    @property
    def services(self) -> list[str]:
        return sorted({a.service for a in self.alerts})

    @property
    def hosts(self) -> list[str]:
        return sorted({a.host for a in self.alerts})

    @property
    def first_seen(self):
        return min(a.timestamp for a in self.alerts)

    @property
    def last_seen(self):
        return max(a.timestamp for a in self.alerts)

    @property
    def alert_count(self) -> int:
        return len(self.alerts)

    @property
    def max_severity(self) -> str:
        return max((a.severity for a in self.alerts), key=SEVERITY_RANK.__getitem__)

    @property
    def duplicates(self) -> int:
        from .engine import normalize_message
        distinct = {(a.service, a.host, a.check, normalize_message(a.message)) for a in self.alerts}
        return len(self.alerts) - len(distinct)
