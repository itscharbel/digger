from pathlib import Path

import pytest

from digger.domain.track import Track
from digger.library.models import LocalTrack
from digger.matcher.engine import match_tracks


def _track(title, artist="deadmau5", **kw):
    return Track(title=title, artists=(artist,), album="", duration_ms=kw.pop("duration_ms", 0),
                 uri="uri:1", **kw)


def _file(name, title, artist="deadmau5", **kw):
    return LocalTrack(path=Path("/m") / name, title=title, artist=artist, album="", mtime=1.0, **kw)


def _match(track, *files, **kw):
    [result] = match_tracks([track], list(files), **kw)
    return result


def test_isrc_beats_a_better_looking_title():
    lookalike = _file("a.mp3", "Strobe")
    same_recording = _file("b.mp3", "strobe final master", "", isrc="US-UM7-09-00001")
    result = _match(_track("Strobe", isrc="USUM70900001"), lookalike, same_recording)
    assert (result.status, result.local_track) == ("matched", same_recording)
    assert result.candidates[0].reason == "same ISRC"


def test_missing_isrc_on_both_sides_is_not_a_match():
    assert _match(_track("Strobe"), _file("a.mp3", "Creep", "Radiohead")).status == "unmatched"


def test_track_version_field_is_used_when_the_title_lacks_it():
    result = _match(_track("Strobe", version="Dimension Remix"), _file("a.mp3", "Strobe"))
    assert result.status == "unmatched"


def test_accepted_file_beats_the_score():
    exact, chosen = _file("a.mp3", "Strobe"), _file("b.mp3", "zzz", "nobody")
    result = _match(_track("Strobe"), exact, chosen, decisions={"uri:1": {"/m/b.mp3": True}})
    assert (result.status, result.local_track) == ("matched", chosen)
    assert result.candidates[0].reason == "confirmed by you"


def test_rejected_file_is_never_offered_again():
    exact = _file("a.mp3", "Strobe")
    result = _match(_track("Strobe"), exact, decisions={"uri:1": {"/m/a.mp3": False}})
    assert result.status == "unmatched"
    assert result.candidates == []


def test_decision_for_another_track_is_ignored():
    exact = _file("a.mp3", "Strobe")
    result = _match(_track("Strobe"), exact, decisions={"uri:2": {"/m/a.mp3": False}})
    assert result.status == "matched"


def test_keeps_only_the_three_best_candidates_best_first():
    files = [_file(f"{i}.mp3", t) for i, t in enumerate(
        ["Strobe (A Remix)", "Strobe (B Remix)", "Strobe (C Remix)", "Strobe (D Remix)", "Strobe"])]
    result = _match(_track("Strobe"), *files)
    assert len(result.candidates) == 3
    assert result.candidates[0].local_track == files[4] == result.local_track


def test_exact_version_is_found_among_many_remixes():
    files = [_file(f"{i}.mp3", f"Strobe (DJ {i} Remix)") for i in range(40)]
    assert _match(_track("Strobe (DJ 33 Remix)"), *files).local_track == files[33]


def test_prefers_the_file_with_the_right_length():
    long, right = _file("a.flac", "Intro", duration=300.0), _file("b.mp3", "Intro", duration=121.0)
    result = _match(_track("Intro", duration_ms=120_000), long, right)
    assert (result.status, result.local_track) == ("matched", right)


@pytest.mark.parametrize("title, file, reason", [
    ("Strobe", _file("a.mp3", "Strobe (Original Mix)"), "same title and artist"),
    ("Strobe", _file("a.mp3", "Strobe (Club Edit)"), "same title, different version"),
    ("Strobe", _file("a.mp3", "Strobe", "Someone Else"), "same title, different artist"),
    ("Strobe", _file("a.mp3", "Strobe", ""), "same title, no artist tag"),
    ("Strobe", _file("a.mp3", "Strobe", duration=900.0), "same title, different length"),
    ("Ghosts n Stuff", _file("a.mp3", "Ghosts 'n' Stuf"), "similar title and artist"),
    ("Habibi", _file("a.mp3", "حبيبي"), "sounds similar in another script"),
])
def test_reasons(title, file, reason):
    result = _match(_track(title, duration_ms=600_000), file)
    assert [c.reason for c in result.candidates] == [reason]


def test_loose_remix_word_in_a_long_title_is_not_a_match():
    """No brackets to parse, but the extra "Remix" must still stop a confident match."""
    result = _match(_track("Everything In Its Right Place", "Radiohead"),
                    _file("a.mp3", "Everything In Its Right Place Remix", "Radiohead"))
    assert result.status == "uncertain"


def test_skeleton_needs_the_artist_to_agree():
    result = _match(_track("Nour", "Radiohead"), _file("a.mp3", "نار", "فيروز"))
    assert result.candidates == []


def test_latin_words_with_equal_consonants_are_not_offered():
    result = _match(_track("Nour"), _file("a.mp3", "Near"))
    assert result.candidates == []


def test_untagged_arabic_file_name_is_offered():
    file = _file("a.mp3", "فيروز - حبيبي يا عيني", "")
    result = _match(_track("Habibi Ya Eini", "Fairuz"), file)
    assert (result.status, result.local_track) == ("uncertain", file)
