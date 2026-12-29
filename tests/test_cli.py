import json
import subprocess
import sys

import pytest

from triage.cli import main


def write(tmp_path, rows):
    p = tmp_path / "a.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return str(p)


def row(t, service, host, check, severity, message):
    return {"timestamp": f"2026-12-01T08:{t:02d}:00Z", "service": service, "host": host, "check": check,
            "severity": severity, "message": message}


RESOLVED_SEV1 = [row(0, "rds-orders-prod", "db1", "db_failover", "critical", "Failover initiated"),
                 row(1, "payments-api", "p1", "db_pool_timeout", "critical", "timeout"),
                 row(5, "rds-orders-prod", "db1", "db_failover", "info", "Failover completed")]


def test_list_severity_sev1_only_sev1_including_resolved(tmp_path, capsys):
    f = write(tmp_path, RESOLVED_SEV1 + [row(2, "cdn", "e1", "c", "warning", "meh")])
    assert main(["list", f, "--severity", "SEV1"]) == 0
    out = capsys.readouterr().out
    assert "SEV1" in out and "resolved" in out and "SEV4" not in out


def test_list_severity_lowercase_accepted(capsys):
    assert main(["list", "alerts.jsonl", "--severity", "sev1"]) == 0
    assert "SEV1" in capsys.readouterr().out


def test_list_orders_by_severity_first(capsys):
    assert main(["list", "alerts.jsonl"]) == 0
    sevs = [l.split()[1] for l in capsys.readouterr().out.splitlines() if l.startswith("INC-")]
    assert sevs == sorted(sevs) and sevs[0] == "SEV1"


def test_list_filter_by_service(capsys):
    assert main(["list", "alerts.jsonl", "--service", "cdn-edge"]) == 0
    out = capsys.readouterr().out
    assert "cdn-edge" in out and "payments-api" not in out


def test_invalid_severity_exits_2_with_message(capsys):
    with pytest.raises(SystemExit) as e:
        main(["list", "alerts.jsonl", "--severity", "SEV9"])
    assert e.value.code == 2 and "SEV9" in capsys.readouterr().err


def test_missing_file_exits_2_with_message(capsys):
    assert main(["list", "no-such-file.jsonl"]) == 2
    assert "no-such-file.jsonl" in capsys.readouterr().err


def test_empty_file_zero_incidents_exit_0(tmp_path, capsys):
    f = tmp_path / "empty.jsonl"
    f.write_text("", encoding="utf-8")
    assert main(["list", str(f)]) == 0
    assert "0 incidents" in capsys.readouterr().out


def test_show_unknown_id_clear_error_exit_2(capsys):
    assert main(["show", "alerts.jsonl", "INC-999"]) == 2
    assert "INC-999" in capsys.readouterr().err


def test_ingest_reports_counts(capsys):
    assert main(["ingest", "alerts.jsonl"]) == 0
    assert "350 alerts read, 0 degraded" in capsys.readouterr().out
    assert main(["ingest", "alerts_malformed.jsonl"]) == 0
    assert "13 alerts read, 13 degraded" in capsys.readouterr().out


def test_show_rds_includes_alerts_reason_summary(tmp_path, capsys):
    f = write(tmp_path, RESOLVED_SEV1)
    assert main(["show", f, "INC-001"]) == 0
    out = capsys.readouterr().out
    assert "Why SEV1:" in out and "Failover completed" in out and "SEV1 incident INC-001" in out


def test_module_entrypoint_runs():
    r = subprocess.run([sys.executable, "-m", "triage", "ingest", "alerts.jsonl"], capture_output=True, text=True)
    assert r.returncode == 0 and "350 alerts read" in r.stdout


def test_show_does_not_crash_on_unencodable_message(tmp_path):
    f = write(tmp_path, [row(0, "web", "h1", "c", "high", "outage 🔥 total")])
    r = subprocess.run([sys.executable, "-m", "triage", "show", f, "INC-001"], capture_output=True,
                       env={**__import__("os").environ, "PYTHONIOENCODING": "ascii"})
    assert r.returncode == 0, r.stderr.decode()


def test_invalid_utf8_line_is_ingested_as_degraded(tmp_path, capsys):
    f = tmp_path / "bad.jsonl"
    f.write_bytes(json.dumps(row(0, "web", "h1", "c", "high", "ok")).encode() + b"\n\xff\xfe broken\n")
    assert main(["ingest", str(f)]) == 0
    assert "2 alerts read, 1 degraded" in capsys.readouterr().out


def test_counts_use_singular_for_one_and_plural_otherwise(tmp_path, capsys):
    one = write(tmp_path, [row(0, "web", "h1", "c", "high", "boom")])
    assert main(["ingest", one]) == 0
    assert capsys.readouterr().out.strip() == "1 alert read, 0 degraded, 1 incident (0 duplicates collapsed)"
    assert main(["list", one]) == 0
    out = capsys.readouterr().out
    assert "(1 alert)" in out and "1 incident" in out and "1 incidents" not in out
    two = write(tmp_path, [row(0, "web", "h1", "c", "high", "disk 91%"), row(1, "web", "h1", "c", "high", "disk 95%")])
    assert main(["ingest", two]) == 0
    assert capsys.readouterr().out.strip() == "2 alerts read, 0 degraded, 1 incident (1 duplicate collapsed)"


def test_mcp_unreadable_file_exits_2(tmp_path, capsys):
    assert main(["mcp", str(tmp_path / "missing.jsonl")]) == 2
    out, err = capsys.readouterr()
    assert "could not read" in err and out == ""  # stdout belongs to the protocol


def test_mcp_without_the_package_exits_2_and_list_still_works(monkeypatch, capsys):
    # What an environment without the SDK looks like; submodules too, or an earlier test's import would be reused.
    for name in ["mcp", *(m for m in list(sys.modules) if m.startswith("mcp."))]:
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.delitem(sys.modules, "triage.mcp_server", raising=False)
    assert main(["mcp", "alerts.jsonl"]) == 2
    out, err = capsys.readouterr()
    assert "requirements-mcp.txt" in err and out == ""
    assert main(["list", "alerts.jsonl", "--severity", "SEV1"]) == 0
