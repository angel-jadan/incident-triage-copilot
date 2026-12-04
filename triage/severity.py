from .models import Incident


def classify(incident: Incident) -> tuple[str, str]:
    """SEV1-4 from fixed rules (SPEC 4.3); the first match wins. Returns (severity, reason)."""
    alerts = incident.alerts
    n_hosts, n_services = len(incident.hosts), len(incident.services)
    critical = [a for a in alerts if a.severity == "critical"]
    high_hosts = {a.host for a in alerts if a.severity == "high"}
    minutes = (incident.last_seen - incident.first_seen).total_seconds() / 60

    if critical and (n_hosts >= 3 or n_services >= 2):
        return "SEV1", f"{len(critical)} critical alerts across {n_hosts} hosts and {n_services} services"
    if critical:
        return "SEV2", f"{len(critical)} critical alerts on {n_hosts} host{'s' if n_hosts != 1 else ''} of {n_services} service{'s' if n_services != 1 else ''}"
    if len(high_hosts) >= 2:
        return "SEV2", f"high alerts on {len(high_hosts)} hosts"
    if high_hosts:
        return "SEV3", "high alerts on 1 host"
    if incident.max_severity == "warning" and minutes > 30 and len(alerts) >= 3:
        return "SEV3", f"warnings sustained for {minutes:.0f} min across {len(alerts)} alerts"
    if incident.flapping:
        return "SEV3", "flapping: 4 or more alert/closure transitions within 30 min"
    return "SEV4", f"only {incident.max_severity} alerts ({len(alerts)} alerts, {minutes:.0f} min)"
