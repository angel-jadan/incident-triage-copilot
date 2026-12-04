import re
from collections.abc import Callable

from .models import Incident
from .text import plural

_INT = re.compile(r"\d+")
_FORBIDDEN = re.compile(r"https?:|www\.|\]\(|`|<|>", re.I)
MAX_LLM_CHARS = 500


def template_summary(incident: Incident) -> str:
    """Deterministic summary. It never includes `message`: it is untrusted input."""
    minutes = round((incident.last_seen - incident.first_seen).total_seconds() / 60)
    flap = ", flapping" if incident.flapping else ""
    checks = sorted({a.check for a in incident.alerts})
    shown = ", ".join(checks[:5]) + (f" and {len(checks) - 5} more" if len(checks) > 5 else "")
    return (f"{incident.severity} incident {incident.id} ({incident.status}{flap}): {plural(incident.alert_count, 'alert')} on "
            f"{plural(len(incident.hosts), 'host')} in {', '.join(incident.services)} between {incident.first_seen:%H:%M} and "
            f"{incident.last_seen:%H:%M} UTC ({minutes} min). Checks: {shown}. Why {incident.severity}: {incident.severity_reason}.")


def summarize(incident: Incident, llm: Callable[[str], str] | None = None) -> str:
    """Template; with `llm` it only rephrases it, and the result is dropped if it invents figures or adds links/markup."""
    base = template_summary(incident)
    if llm is None:
        return base
    try:
        text = llm(base)
    except Exception:  # any LLM failure falls back to the template
        return base
    allowed = set(_INT.findall(base))
    if (not isinstance(text, str) or len(text) > MAX_LLM_CHARS or _FORBIDDEN.search(text)
            or not set(_INT.findall(text)) <= allowed):
        return base
    return text
