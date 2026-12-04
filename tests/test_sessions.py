import os
import time

from triage import sessions

DIGEST = sessions.digest("k" * 32)
LINE = b'{"timestamp": "2026-12-01T09:00:00Z", "service": "svc", "host": "h", "check": "c", "severity": "high", "message": "boom"}\n'


def store(tmp_path, body=LINE, t=None):
    temp = sessions.write_temp(tmp_path, DIGEST, body, t or time.time())
    sessions.commit(temp, tmp_path, DIGEST)
    return sessions.path(tmp_path, DIGEST)


def test_digest_is_sha256_hex_and_never_the_key():
    assert len(DIGEST) == 64 and set(DIGEST) <= set("0123456789abcdef") and "k" * 32 not in DIGEST


def test_stored_session_is_loaded_back(tmp_path):
    store(tmp_path)
    alerts = sessions.load(tmp_path, DIGEST, time.time())
    assert [a.service for a in alerts] == ["svc"]


def test_missing_session_loads_as_none(tmp_path):
    assert sessions.load(tmp_path, DIGEST, time.time()) is None


def test_new_upload_replaces_the_previous_file(tmp_path):
    store(tmp_path)
    store(tmp_path, LINE.replace(b"svc", b"other"))
    assert [a.service for a in sessions.load(tmp_path, DIGEST, time.time())] == ["other"]
    assert [p.name for p in tmp_path.iterdir()] == [DIGEST + ".jsonl"]


def test_temp_file_is_never_a_session_and_lives_in_the_data_dir(tmp_path):
    temp = sessions.write_temp(tmp_path, DIGEST, LINE, time.time())
    assert temp.parent == tmp_path and temp.name.startswith(DIGEST + ".") and temp.name.endswith(".tmp")
    assert sessions.load(tmp_path, DIGEST, time.time()) is None


def test_session_expires_after_24_hours(tmp_path):
    p = store(tmp_path)
    now = time.time()
    os.utime(p, (now - (24 * 3600 - 60), now - (24 * 3600 - 60)))
    assert sessions.load(tmp_path, DIGEST, now) is not None
    os.utime(p, (now - (24 * 3600 + 60), now - (24 * 3600 + 60)))
    assert sessions.load(tmp_path, DIGEST, now) is None


def test_ingestion_time_is_the_upload_time_and_stable_across_reads(tmp_path):
    t = time.time() - 500
    temp = sessions.write_temp(tmp_path, DIGEST, b'{"service": "svc"}\n', t)
    before = sessions.read(temp)[0].timestamp
    sessions.commit(temp, tmp_path, DIGEST)
    first = sessions.load(tmp_path, DIGEST, time.time())[0].timestamp
    second = sessions.load(tmp_path, DIGEST, time.time() + 30)[0].timestamp
    assert before == first == second and abs(first.timestamp() - t) < 1
