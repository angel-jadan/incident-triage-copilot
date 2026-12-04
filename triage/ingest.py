import json
import unicodedata
from datetime import datetime, timezone

from .models import Alert

SEVERITIES = {"critical", "high", "warning", "info", "ok", "resolved"}
FIELDS = ("timestamp", "service", "host", "check", "severity", "message")
MAX_MESSAGE = 200


def _clean(text: str) -> str:
    text = "".join(c for c in text if unicodedata.category(c) != "Cc")
    return text[:MAX_MESSAGE]


def _parse_time(value) -> datetime | None:
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value, timezone.utc)
        t = datetime.fromisoformat(value)
        return t.astimezone(timezone.utc) if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def parse_line(line: str, seq: int, ingest_time: datetime) -> Alert:
    raw = line.rstrip("\n")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):  # RecursionError: absurdly nested JSON
        data = None
    if not isinstance(data, dict):
        return Alert(ingest_time, "unknown", "unknown", "unknown", "warning", _clean(raw), True, raw, seq, True)

    degraded = set(data) - set(FIELDS) != set()  # extra fields
    text = {}
    for f in FIELDS[1:]:
        v = data.get(f)
        v = _clean(v).strip() if isinstance(v, str) else ""  # control chars never reach list/show/summary
        if v:
            text[f] = v
        else:
            text[f], degraded = "unknown", True
    ts = _parse_time(data.get("timestamp"))
    synthetic = ts is None
    if ts is None or not isinstance(data.get("timestamp"), str):
        degraded = True  # a numeric epoch is converted but stays degraded
        ts = ts or ingest_time
    severity = text["severity"].lower()
    if severity not in SEVERITIES:
        severity, degraded = "warning", True
    return Alert(ts, text["service"].lower(), text["host"].lower(), text["check"].lower(), severity,
                 _clean(text["message"]) if text["message"] != "unknown" else "unknown", degraded, raw, seq, synthetic)


def load_alerts(path: str, ingest_time: datetime | None = None) -> list[Alert]:
    ingest_time = ingest_time or datetime.now(timezone.utc)
    with open(path, encoding="utf-8", errors="replace") as f:  # invalid bytes must not abort the run
        lines = f.readlines()
    while lines and not lines[-1].strip():
        lines.pop()  # trailing blank lines are file padding; blank lines inside the file are kept (SPEC 4.6)
    return [parse_line(l, i, ingest_time) for i, l in enumerate(lines)]
