from .models import Incident
from .text import plural


def classify(incident: Incident) -> tuple[str, str]:
    """SEV1-4 from fixed rules (SPEC 4.3); the first match wins. Returns (severity, reason)."""
    alerts = incident.alerts
    n_hosts, n_services = len(incident.hosts), len(incident.services)
    critical = [a for a in alerts if a.severity == "critical"]
    high_hosts = {a.host for a in alerts if a.severity == "high"}
    minutes = (incident.last_seen - incident.first_seen).total_seconds() / 60

    if critical and (n_hosts >= 3 or n_services >= 2):
        return "SEV1", f"{plural(len(critical), 'critical alert')} across {plural(n_hosts, 'host')} and {plural(n_services, 'service')}"
    if critical:
        return "SEV2", f"{plural(len(critical), 'critical alert')} on {plural(n_hosts, 'host')} of {plural(n_services, 'service')}"
    if len(high_hosts) >= 2:
        return "SEV2", f"high alerts on {len(high_hosts)} hosts"
    if high_hosts:
        return "SEV3", "high alerts on 1 host"
    if incident.max_severity == "warning" and minutes > 30 and len(alerts) >= 3:
        return "SEV3", f"warnings sustained for {minutes:.0f} min across {len(alerts)} alerts"
    if incident.flapping:
        return "SEV3", "flapping: 4 or more alert/closure transitions within 30 min"
    return "SEV4", f"only {incident.max_severity} alerts ({plural(len(alerts), 'alert')}, {minutes:.0f} min)"
