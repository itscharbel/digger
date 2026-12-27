import pytest

from digger.config import Settings
from digger.sources import spotify as spc


def _track(**over):
    base = {"type": "track", "name": "T", "artists": [{"name": "A"}], "album": {"name": "Al"},
            "duration_ms": 1000, "uri": "spotify:track:1", "is_local": False}
    return {**base, **over}


@pytest.mark.parametrize("key", ["item", "track"])
def test_track_from_item_accepts_both_shapes(key):
    assert spc._track_from_item({key: _track()}).title == "T"


def test_track_from_item_fills_source_isrc_and_version():
    track = spc._track_from_item({"item": _track(
        name="Strobe - Dimension Remix", external_ids={"isrc": "USUM70900001"})})
    assert (track.source, track.isrc, track.version) == ("spotify", "USUM70900001", "Dimension Remix")
    assert track.title == "Strobe - Dimension Remix"


@pytest.mark.parametrize("entry", [
    {"item": None},
    {"track": None},
    {"item": _track(type="episode")},
    {"item": _track(is_local=True)},
    {"is_local": True, "item": _track()},
    None,
])
def test_track_from_item_skips_non_tracks(entry):
    assert spc._track_from_item(entry) is None


def test_fetch_playlist_uses_playlist_items(monkeypatch):
    class FakeSpotify:
        def playlist_items(self, url):
            return {"items": [{"item": _track()}], "next": "page2"}

        def next(self, results):
            return {"items": [{"item": _track(name="U")}], "next": None}

    monkeypatch.setattr(spc, "_build_sp", lambda s: FakeSpotify())
    assert [t.title for t in spc.fetch_playlist("u", Settings())] == ["T", "U"]


def test_default_redirect_uri_is_loopback_ip(monkeypatch):
    """Spotify rejects `localhost` redirect URIs."""
    monkeypatch.delenv("SPOTIPY_REDIRECT_URI", raising=False)
    assert Settings().redirect_uri == "http://127.0.0.1:8888/callback"
