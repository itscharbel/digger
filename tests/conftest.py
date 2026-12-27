import os

import pytest

import digger.config  # noqa: F401 - let any .env load happen before we scrub the environment

_PREFIXES = ("SPOTIPY_", "SLSK", "SC_", "DOWNLOAD_", "LIBRARY_", "MATCH_", "DB_PATH", "DIGGER_")


@pytest.fixture(autouse=True)
def isolated_user_files(tmp_path_factory, monkeypatch):
    """No test reads or writes the real ~/.digger or .env."""
    home = tmp_path_factory.mktemp("home")
    for key in [k for k in os.environ if k.startswith(_PREFIXES)]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(home)
    return home
