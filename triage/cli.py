import argparse
import sys

from .engine import build_incidents
from .ingest import load_alerts
from .summary import summarize
from .text import plural
from .views import SEVERITIES, STATUSES, select


def _load(path):
    try:
        alerts = load_alerts(path)
    except OSError as e:
        print(f"error: could not read {path}: {e.strerror}", file=sys.stderr)
        return None, None
    return alerts, build_incidents(alerts)


def _serve(path) -> int:
    """Run the MCP server over stdio until the client closes it (SPEC 5.5)."""
    try:
        from .mcp_server import build_server  # the only command that needs the mcp package
    except ModuleNotFoundError as e:
        if (e.name or "").split(".")[0] != "mcp":
            raise
        print("error: the MCP server needs the mcp package: python -m pip install -r requirements-mcp.txt", file=sys.stderr)
        return 2
    try:
        server = build_server(path)
    except OSError as e:
        print(f"error: could not read {path}: {e.strerror}", file=sys.stderr)
        return 2
    server.run("stdio")
    return 0


def _row(i):
    return f"{i.id}  {i.severity}  {i.status:<8}  {','.join(i.services)}  ({plural(i.alert_count, 'alert')}){' FLAPPING' if i.flapping else ''}"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="triage", description="Alert triage into incidents")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ingest", help="process a .jsonl file and report counts").add_argument("file")
    ls = sub.add_parser("list", help="list incidents")
    ls.add_argument("file")
    ls.add_argument("--severity", type=str.upper, choices=SEVERITIES)
    ls.add_argument("--service")
    ls.add_argument("--status", choices=STATUSES)
    sh = sub.add_parser("show", help="show one incident with its alerts")
    sh.add_argument("file")
    sh.add_argument("id")
    sub.add_parser("mcp", help="serve the incidents of a file to an MCP client over stdio").add_argument("file")
    args = p.parse_args(argv)
    if args.cmd == "mcp":
        return _serve(args.file)  # before stdout is touched: it belongs to the protocol
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # an odd message must not crash the output

    alerts, incidents = _load(args.file)
    if alerts is None:
        return 2
    if args.cmd == "ingest":
        dup = sum(i.duplicates for i in incidents)
        print(f"{plural(len(alerts), 'alert')} read, {sum(a.degraded for a in alerts)} degraded, "
              f"{plural(len(incidents), 'incident')} ({plural(dup, 'duplicate')} collapsed)")
    elif args.cmd == "list":
        shown = select(incidents, args.severity or "", args.service or "", args.status or "")
        for i in shown:
            print(_row(i))
        print(plural(len(shown), "incident"))
    else:
        inc = next((i for i in incidents if i.id == args.id.upper()), None)
        if inc is None:
            print(f"error: incident {args.id} does not exist", file=sys.stderr)
            return 2
        print(summarize(inc))
        for a in sorted(inc.alerts, key=lambda a: (a.timestamp, a.seq)):
            print(f"  {a.timestamp:%Y-%m-%d %H:%M:%S} {a.severity:<8} {a.service} {a.host} {a.check}: {a.message}")
    return 0
