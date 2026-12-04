from .models import Incident


def classify(incident: Incident) -> tuple[str, str]:
    """SEV1-4 por reglas fijas (SPEC 4.3); la primera que cumple gana. Devuelve (severidad, razón)."""
    alerts = incident.alerts
    n_hosts, n_services = len(incident.hosts), len(incident.services)
    critical = [a for a in alerts if a.severity == "critical"]
    high_hosts = {a.host for a in alerts if a.severity == "high"}
    minutes = (incident.last_seen - incident.first_seen).total_seconds() / 60

    if critical and (n_hosts >= 3 or n_services >= 2):
        return "SEV1", f"{len(critical)} critical en {n_hosts} hosts de {n_services} servicios"
    if critical:
        return "SEV2", f"{len(critical)} critical en 1 host de 1 servicio"
    if len(high_hosts) >= 2:
        return "SEV2", f"high en {len(high_hosts)} hosts"
    if high_hosts:
        return "SEV3", "high en 1 host"
    if incident.max_severity == "warning" and minutes > 30 and len(alerts) >= 3:
        return "SEV3", f"warning sostenida {minutes:.0f} min con {len(alerts)} alertas"
    if incident.flapping:
        return "SEV3", "flapping (4 o más transiciones alerta/cierre en 30 min)"
    return "SEV4", f"solo {incident.max_severity} ({len(alerts)} alertas, {minutes:.0f} min)"
