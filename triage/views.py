"""What the front ends show of incidents: one filter and one set of shapes for the CLI, the API and MCP (SPEC 5)."""
from .models import Incident
from .summary import summarize

SEVERITIES = ("SEV1", "SEV2", "SEV3", "SEV4")
STATUSES = ("open", "resolved", "stale")
MAX_PROBLEMS = 50


def select(incidents: list[Incident], severity: str = "", service: str = "", status: str = "") -> list[Incident]:
    """Incidents that pass every given filter, most severe first and then by first alert. Values are already validated."""
    shown = [i for i in incidents if (not severity or i.severity == severity)
             and (not service or service.lower() in i.services)
             and (not status or i.status == status)]
    return sorted(shown, key=lambda i: (i.severity, i.first_seen))


def brief(i: Incident) -> dict:
    return {"id": i.id, "severity": i.severity, "status": i.status, "services": i.services, "hosts": i.hosts,
            "first_seen": i.first_seen.isoformat(), "last_seen": i.last_seen.isoformat(),
            "alert_count": i.alert_count, "flapping": i.flapping}


def detail(inc: Incident) -> dict:
    alerts = sorted(inc.alerts, key=lambda a: (a.timestamp, a.seq))
    return {
        **brief(inc),
        "severity_reason": inc.severity_reason,
        "summary": summarize(inc),
        # message is already sanitized by ingest; raw is deliberately left out
        "alerts": [{"timestamp": a.timestamp.isoformat(), "service": a.service, "host": a.host, "check": a.check,
                    "severity": a.severity, "message": a.message, "degraded": a.degraded} for a in alerts],
    }


def report(alerts, incidents) -> dict:
    problems = [{"line": a.seq + 1, "reason": r} for a in alerts for r in a.reasons]
    return {
        "alerts_read": len(alerts),
        "degraded": sum(a.degraded for a in alerts),
        "incidents": len(incidents),
        "duplicates_collapsed": sum(i.duplicates for i in incidents),
        "problems_total": len(problems),
        "problems": problems[:MAX_PROBLEMS],
    }
