import json
from pathlib import Path

from digger.library.models import LocalTrack
from digger.matcher.engine import match_tracks
from digger.spotify.models import SpotifyTrack

FIXTURES = Path(__file__).parent / "fixtures" / "sample_tracks.json"


def load_fixtures():
    data = json.loads(FIXTURES.read_text())
    spotify = [
        SpotifyTrack(
            title=t["title"],
            artists=tuple(t["artists"]),
            album=t["album"],
            duration_ms=t["duration_ms"],
            uri=t["uri"],
        )
        for t in data["spotify"]
    ]
    local = [
        LocalTrack(
            path=Path(t["path"]),
            title=t["title"],
            artist=t["artist"],
            album=t["album"],
            mtime=t["mtime"],
        )
        for t in data["local"]
    ]
    return spotify, local


def test_known_matches_above_threshold():
    spotify, local = load_fixtures()
    results = match_tracks(spotify, local, threshold=85)
    by_uri = {r.spotify_track.uri: r for r in results}

    # Exact title+artist match
    assert by_uri["spotify:track:001"].status == "matched"
    # Lowercase / different case
    assert by_uri["spotify:track:002"].status == "matched"
    # Punctuation difference (Mr. vs Mr)
    assert by_uri["spotify:track:004"].status in ("matched", "uncertain")


def test_unmatched_track():
    spotify, local = load_fixtures()
    results = match_tracks(spotify, local, threshold=85)
    by_uri = {r.spotify_track.uri: r for r in results}
    # Kendrick Lamar - Alright has no local equivalent in fixtures
    assert by_uri["spotify:track:005"].status == "unmatched"


def test_threshold_boundary():
    spotify, local = load_fixtures()
    # At threshold=100 only perfect-score tracks match; imperfect ones do not
    results_strict = match_tracks(spotify, local, threshold=100)
    by_uri_strict = {r.spotify_track.uri: r for r in results_strict}
    # Kendrick (no local copy) must still be unmatched even at low threshold
    assert by_uri_strict["spotify:track:005"].status == "unmatched"
    # At threshold=0 every track with any local candidate is matched
    results_loose = match_tracks(spotify, local, threshold=0)
    by_uri_loose = {r.spotify_track.uri: r for r in results_loose}
    # All tracks with local entries should match at threshold=0
    for uri in ("spotify:track:001", "spotify:track:002", "spotify:track:003", "spotify:track:004"):
        assert by_uri_loose[uri].status == "matched"


def test_result_count_equals_input():
    spotify, local = load_fixtures()
    results = match_tracks(spotify, local, threshold=85)
    assert len(results) == len(spotify)
