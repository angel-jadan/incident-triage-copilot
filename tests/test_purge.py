import os
import time

from triage import purge

HOUR = 3600


def aged(path, seconds):
    path.write_bytes(b"x")
    t = time.time() - seconds
    os.utime(path, (t, t))
    return path


def test_purge_removes_sessions_older_than_24_hours_and_keeps_newer_ones(tmp_path):
    old = aged(tmp_path / ("a" * 64 + ".jsonl"), 24 * HOUR + 60)
    fresh = aged(tmp_path / ("b" * 64 + ".jsonl"), 24 * HOUR - 60)
    assert purge.purge(tmp_path) == 1
    assert not old.exists() and fresh.exists()


def test_purge_removes_temp_files_older_than_one_hour(tmp_path):
    orphan = aged(tmp_path / ("a" * 64 + ".0011223344556677.tmp"), HOUR + 60)
    in_flight = aged(tmp_path / ("b" * 64 + ".8899aabbccddeeff.tmp"), 60)
    assert purge.purge(tmp_path) == 1
    assert not orphan.exists() and in_flight.exists()


def test_purge_ignores_other_files_and_directories(tmp_path):
    others = [aged(tmp_path / name, 100 * HOUR) for name in
              ("notes.txt", "notes.jsonl", "backup.tmp", "A" * 64 + ".jsonl", "a" * 63 + ".jsonl", "a" * 64 + ".zz.tmp")]
    (tmp_path / ("c" * 64 + ".jsonl")).mkdir()
    assert purge.purge(tmp_path) == 0 and all(p.exists() for p in others)


def test_purge_skips_a_file_it_is_not_allowed_to_delete(tmp_path, monkeypatch):
    from pathlib import Path
    locked = aged(tmp_path / ("a" * 64 + ".jsonl"), 25 * HOUR)

    def denied(self, *a, **k):
        raise PermissionError("in use")
    monkeypatch.setattr(Path, "unlink", denied)
    assert purge.purge(tmp_path) == 0 and locked.exists()


def test_purge_keeps_a_session_refreshed_after_it_was_listed(tmp_path, monkeypatch):
    session = aged(tmp_path / ("a" * 64 + ".jsonl"), 24 * HOUR + 60)
    listed = purge.expired

    def list_then_upload(data_dir, now):
        found = listed(data_dir, now)
        os.utime(session)  # an upload lands between the listing and the delete
        return found

    monkeypatch.setattr(purge, "expired", list_then_upload)
    assert purge.purge(tmp_path) == 0 and session.exists()


def test_purge_survives_a_file_deleted_meanwhile(tmp_path, monkeypatch):
    session = aged(tmp_path / ("a" * 64 + ".jsonl"), 24 * HOUR + 60)
    listed = purge.expired

    def list_then_delete(data_dir, now):
        found = listed(data_dir, now)
        session.unlink()
        return found

    monkeypatch.setattr(purge, "expired", list_then_delete)
    assert purge.purge(tmp_path) == 0


def test_main_purges_data_dir_and_reports(tmp_path, monkeypatch, capsys):
    aged(tmp_path / ("a" * 64 + ".jsonl"), 25 * HOUR)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert purge.main() == 0 and list(tmp_path.iterdir()) == []
    assert capsys.readouterr().out.strip() == "purge: removed 1 expired file"
