"""The Phase 1 table from PLAN.md, one test per row, in the same order."""

from pathlib import Path

import pytest

from digger.domain.track import Track
from digger.library.index import all_tracks, duplicate_tracks, sync
from digger.library.models import LocalTrack
from digger.matcher.engine import match_tracks


def _wanted(title, artist, duration_ms=0):
    return Track(
        title=title, artists=(artist,), album="", duration_ms=duration_ms, uri="uri:1"
    )


def _file(title, artist, name="song.mp3", duration=0.0):
    return LocalTrack(
        path=Path("/m") / name, title=title, artist=artist, album="", mtime=1.0, duration=duration
    )


def _match(wanted, *files):
    [result] = match_tracks([wanted], list(files))
    return result


def test_remix_does_not_match_original_mix():
    result = _match(
        _wanted("Strobe (Dimension Remix)", "deadmau5"),
        _file("Strobe (Original Mix)", "deadmau5"),
    )
    assert result.status == "unmatched"


def test_original_is_still_listed_as_a_candidate_for_a_missing_remix():
    original = _file("Strobe (Original Mix)", "deadmau5")
    result = _match(_wanted("Strobe (Dimension Remix)", "deadmau5"), original)
    assert [(c.local_track, c.reason) for c in result.candidates] == [
        (original, "same title, different remix")
    ]


def test_no_version_matches_original_mix():
    result = _match(
        _wanted("Strobe", "deadmau5"),
        _file("Strobe (Original Mix)", "deadmau5"),
    )
    assert result.status == "matched"


@pytest.mark.parametrize("club_edit_first", [True, False])
def test_picks_the_file_with_the_same_version(club_edit_first):
    plain = _file("Strobe", "deadmau5", "plain.flac")
    club = _file("Strobe (Club Edit)", "deadmau5", "club.mp3")
    files = [club, plain] if club_edit_first else [plain, club]

    result = _match(_wanted("Strobe (Club Edit)", "deadmau5"), *files)

    assert result.status == "matched"
    assert result.local_track == club


def test_accents_do_not_cost_any_score():
    result = _match(_wanted("Halo", "Beyoncé"), _file("Halo", "Beyonce"))
    assert result.status == "matched"
    assert result.score == 100


def test_alef_forms_match():
    result = _match(_wanted("أنا", "فيروز"), _file("انا", "فيروز"))
    assert result.status == "matched"


@pytest.mark.parametrize("file_artist", ["Fairuz", "فيروز"])
def test_transliterated_title_is_offered_as_uncertain(file_artist):
    file = _file("حبيبي يا عيني", file_artist)
    result = _match(_wanted("Habibi Ya Eini", "Fairuz"), file)
    assert result.status == "uncertain"
    assert result.local_track == file


@pytest.mark.parametrize("file_artist", ["Fairuz", "فيروز"])
def test_skeleton_collision_never_matches(file_artist):
    """Nour and نار share the skeleton "nr". Same artist and length must not tip it over."""
    result = _match(
        _wanted("Nour", "Fairuz", duration_ms=200_000),
        _file("نار", file_artist, duration=200.0),
    )
    assert result.status != "matched"


def test_original_and_remix_are_not_duplicates(tmp_path):
    db = tmp_path / "index.db"
    sync(db, iter([
        _file("Strobe (Original Mix)", "deadmau5", "original.flac"),
        _file("Strobe (Dimension Remix)", "deadmau5", "remix.mp3"),
    ]))
    assert duplicate_tracks(db) == []
    assert len(all_tracks(db)) == 2
