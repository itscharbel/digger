"""Settings live in ~/.digger/config.toml; an old ./.env is imported once."""

import stat
from pathlib import Path

import pytest

from digger.config import ConfigError, Settings, config_path, save_values


def test_old_env_file_is_imported_once():
    Path(".env").write_text("SPOTIPY_CLIENT_ID=abc\nSLSK_PASSWORD='p w\"\\'\nUNRELATED=1\n")
    assert Settings().client_id == "abc"
    assert "UNRELATED" not in config_path().read_text()
    assert stat.S_IMODE(config_path().stat().st_mode) == 0o600

    Path(".env").write_text("SPOTIPY_CLIENT_ID=changed\n")
    assert Settings().client_id == "abc"  # the file wins from now on
    assert Path(".env").exists()


def test_env_var_beats_file_beats_default(monkeypatch):
    save_values({"MATCH_THRESHOLD": "70"})
    assert Settings().match_threshold == 70
    monkeypatch.setenv("MATCH_THRESHOLD", "90")
    assert Settings().match_threshold == 90


def test_saving_keeps_other_keys_and_odd_characters():
    save_values({"SLSK_USERNAME": "me"})
    save_values({"SLSK_PASSWORD": 'a"b\\c\nd\x7fé', "LIBRARY_DIRS": "/m/أغاني,/m/b"})
    s = Settings()
    assert (s.slsk_username, s.slsk_password) == ("me", 'a"b\\c\nd\x7fé')
    assert s.library_dirs == [Path("/m/أغاني"), Path("/m/b")]


def test_no_file_is_created_when_there_is_nothing_to_import():
    Settings()
    assert not config_path().exists()


def test_broken_file_gives_a_readable_error():
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text("not = [toml")
    with pytest.raises(ConfigError, match="config.toml"):
        Settings()
