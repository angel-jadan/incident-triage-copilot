import argparse
import sys

from .engine import build_incidents
from .ingest import load_alerts
from .summary import summarize


def _load(path):
    try:
        alerts = load_alerts(path)
    except OSError as e:
        print(f"error: no se pudo leer {path}: {e.strerror}", file=sys.stderr)
        return None, None
    return alerts, build_incidents(alerts)


def _row(i):
    return f"{i.id}  {i.severity}  {i.status:<8}  {','.join(i.services)}  ({i.alert_count} alertas){' FLAPPING' if i.flapping else ''}"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="triage", description="Triage de alertas en incidentes")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ingest", help="procesa un .jsonl y reporta conteos").add_argument("file")
    ls = sub.add_parser("list", help="lista incidentes")
    ls.add_argument("file")
    ls.add_argument("--severity", type=str.upper, choices=["SEV1", "SEV2", "SEV3", "SEV4"])
    ls.add_argument("--service")
    ls.add_argument("--status", choices=["open", "resolved", "stale"])
    sh = sub.add_parser("show", help="muestra un incidente con sus alertas")
    sh.add_argument("file")
    sh.add_argument("id")
    args = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # un message raro no debe tumbar la salida

    alerts, incidents = _load(args.file)
    if alerts is None:
        return 2
    if args.cmd == "ingest":
        dup = sum(i.duplicates for i in incidents)
        print(f"{len(alerts)} alertas leídas, {sum(a.degraded for a in alerts)} degradadas, "
              f"{len(incidents)} incidentes ({dup} duplicados colapsados)")
    elif args.cmd == "list":
        shown = [i for i in incidents if (not args.severity or i.severity == args.severity)
                 and (not args.service or args.service.lower() in i.services)
                 and (not args.status or i.status == args.status)]
        for i in sorted(shown, key=lambda i: (i.severity, i.first_seen)):
            print(_row(i))
        print(f"{len(shown)} incidentes")
    else:
        inc = next((i for i in incidents if i.id == args.id.upper()), None)
        if inc is None:
            print(f"error: no existe el incidente {args.id}", file=sys.stderr)
            return 2
        print(summarize(inc))
        print(f"Razón: {inc.severity_reason}")
        for a in sorted(inc.alerts, key=lambda a: (a.timestamp, a.seq)):
            print(f"  {a.timestamp:%Y-%m-%d %H:%M:%S} {a.severity:<8} {a.service} {a.host} {a.check}: {a.message}")
    return 0
