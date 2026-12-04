import json
import unicodedata
from datetime import datetime, timezone

from .models import Alert

SEVERITIES = {"critical", "high", "warning", "info", "ok", "resolved"}
FIELDS = ("timestamp", "service", "host", "check", "severity", "message")
MAX_MESSAGE = 200


def _clean(text: str) -> str:
    # Cc: control characters. Cs: lone surrogates, which JSON allows but UTF-8 output cannot encode.
    text = "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cs"))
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
    """Never drops a line: anything outside the schema becomes a degraded alert with its reasons (SPEC 5.2)."""
    raw = line.rstrip("\n")
    reason = None
    if not raw.strip():
        reason = "blank_line"
    else:
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                reason = "not_an_object"
        except (ValueError, RecursionError):  # RecursionError: absurdly nested JSON
            reason = "invalid_json"
    if reason:
        return Alert(ingest_time, "unknown", "unknown", "unknown", "warning", _clean(raw), True, raw, seq, True, (reason,))

    reasons = ["extra_fields"] if set(data) - set(FIELDS) else []
    text = {}
    for f in FIELDS[1:]:
        v = data.get(f)
        v = _clean(v).strip() if isinstance(v, str) else ""  # control chars never reach list/show/summary
        if not v:
            reasons.append(f"missing_field:{f}")
        text[f] = v or "unknown"
    ts = _parse_time(data.get("timestamp"))
    synthetic = ts is None
    if synthetic:
        reasons.append("invalid_timestamp")
    elif not isinstance(data["timestamp"], str):
        reasons.append("numeric_timestamp")  # a numeric epoch is converted but stays degraded
    severity = text["severity"].lower()
    if severity not in SEVERITIES:
        if "missing_field:severity" not in reasons:
            reasons.append("unknown_severity")
        severity = "warning"
    return Alert(ts or ingest_time, text["service"].lower(), text["host"].lower(), text["check"].lower(), severity,
                 text["message"], bool(reasons), raw, seq, synthetic, tuple(reasons))


def read_alerts(f, ingest_time: datetime) -> list[Alert]:
    """Parse an open text file, so a caller can take the content and the file's metadata from one handle."""
    lines = f.readlines()
    while lines and not lines[-1].strip():
        lines.pop()  # trailing blank lines are file padding; blank lines inside the file are kept (SPEC 4.6)
    return [parse_line(l, i, ingest_time) for i, l in enumerate(lines)]


def load_alerts(path: str, ingest_time: datetime | None = None) -> list[Alert]:
    with open(path, encoding="utf-8", errors="replace") as f:  # invalid bytes must not abort the run
        return read_alerts(f, ingest_time or datetime.now(timezone.utc))
