import pytest

from triage import sessions
from triage.api import SAMPLE_KEY, load_settings

KEY = "test-key-" + "x" * 32


def test_settings_defaults():
    s = load_settings({"API_KEYS": KEY})
    assert (s.max_upload_bytes, s.max_alerts, s.data_dir) == (5 * 1024 * 1024, 10000, "/data")
    assert s.key_digests == (sessions.digest(KEY),) and not s.sample_key_active


def test_settings_read_limits_and_trim_keys():
    s = load_settings({"API_KEYS": f" {KEY} , {SAMPLE_KEY}", "MAX_UPLOAD_BYTES": "100", "MAX_ALERTS": "7", "DATA_DIR": "d"})
    assert (s.max_upload_bytes, s.max_alerts, s.data_dir) == (100, 7, "d")
    assert s.key_digests == (sessions.digest(KEY), sessions.digest(SAMPLE_KEY)) and s.sample_key_active


@pytest.mark.parametrize("keys", [None, "", "   ", f"{KEY},", f",{KEY}", f"{KEY}, ,{KEY}", "short", f"{KEY},{'y' * 31}"])
def test_settings_refuse_missing_empty_or_short_keys(keys):
    env = {} if keys is None else {"API_KEYS": keys}
    with pytest.raises(ValueError) as e:
        load_settings(env)
    assert KEY not in str(e.value) and "short" not in str(e.value)


@pytest.mark.parametrize("name", ["MAX_UPLOAD_BYTES", "MAX_ALERTS"])
@pytest.mark.parametrize("value", ["0", "-1", "abc"])
def test_settings_refuse_bad_limits(name, value):
    with pytest.raises(ValueError):
        load_settings({"API_KEYS": KEY, name: value})


def test_sample_key_is_long_enough():
    assert len(SAMPLE_KEY) >= 32
