import re
from collections.abc import Callable

from .models import Incident

_INT = re.compile(r"\d+")
_FORBIDDEN = re.compile(r"https?:|www\.|\]\(|`|<|>", re.I)
MAX_LLM_CHARS = 500


def template_summary(incident: Incident) -> str:
    """Resumen determinista. No incluye `message`: es input no confiable."""
    minutes = round((incident.last_seen - incident.first_seen).total_seconds() / 60)
    flap = " [FLAPPING]" if incident.flapping else ""
    return (f"[{incident.severity}] {incident.id} ({incident.status}){flap}: {', '.join(incident.services)} | "
            f"{len(incident.hosts)} hosts | {incident.alert_count} alertas | "
            f"{incident.first_seen:%H:%M}-{incident.last_seen:%H:%M} UTC ({minutes} min) | {incident.severity_reason}")


def summarize(incident: Incident, llm: Callable[[str], str] | None = None) -> str:
    """Plantilla; si hay `llm` solo la reformula y se descarta si inventa cifras o mete enlaces/markup."""
    base = template_summary(incident)
    if llm is None:
        return base
    try:
        text = llm(base)
    except Exception:  # cualquier fallo del LLM cae a la plantilla
        return base
    allowed = set(_INT.findall(base))
    if (not isinstance(text, str) or len(text) > MAX_LLM_CHARS or _FORBIDDEN.search(text)
            or not set(_INT.findall(text)) <= allowed):
        return base
    return text
