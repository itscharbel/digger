import time

import pytest

from digger.matcher.normalizer import normalize, parse_title, skeleton, version_key


@pytest.mark.parametrize("raw, title, version, featured", [
    ("Strobe", "Strobe", "", ()),
    ("Strobe (Dimension Remix)", "Strobe", "Dimension Remix", ()),
    ("Strobe [Club Edit]", "Strobe", "Club Edit", ()),
    ("Strobe - Dimension Remix", "Strobe", "Dimension Remix", ()),
    ("Strobe – Radio Edit", "Strobe", "Radio Edit", ()),
    ("Strobe (Dimension Remix) [Extended]", "Strobe", "Dimension Remix Extended", ()),
    ("Strobe (Remixed by Dimension)", "Strobe", "Remixed by Dimension", ()),
    # Featured artists and remasters are noise, not versions
    ("Alright (feat. Pharrell Williams)", "Alright", "", ("Pharrell Williams",)),
    ("Alright ft. A & B (VIP)", "Alright", "VIP", ("A", "B")),
    ("Song (Dimension Remix feat. X)", "Song", "Dimension Remix", ("X",)),
    ("Heroes - 2017 Remaster", "Heroes", "", ()),
    ("Heroes (Remastered 2011)", "Heroes", "", ()),
    ("Heroes (Live / 2011 Remaster)", "Heroes", "Live", ()),
    ("Heroes [Official Video]", "Heroes", "", ()),
    # Download-site and DJ-pool leftovers
    ("Enta Qamari  www.example-music.com", "Enta Qamari", "", ()),
    ("Variety (Tara Sample Remix) example-dj.com", "Variety", "Tara Sample Remix", ()),
    ("Very Jumpy Fire (Dirty) 2A 111", "Very Jumpy Fire", "", ()),
    ("Keepin' Time (VOLP Edit) 122 - 4A [www.example-promo.org]", "Keepin' Time", "VOLP Edit", ()),
    ("Nassaytak (M4rkab Remix) 127", "Nassaytak", "M4rkab Remix", ()),
    ("Tommy (ABBC EDIT 2.0)", "Tommy", "ABBC EDIT 2.0", ()),
    ("Dabke 2020", "Dabke 2020", "", ()),
    ("motion.steps 60", "motion.steps 60", "", ()),
    # Not versions: the words belong to the title
    ("Oasis - Live Forever", "Oasis - Live Forever", "", ()),
    ("Dub Be Good to Me", "Dub Be Good to Me", "", ()),
    ("Echoes (Part 1)", "Echoes Part 1", "", ()),
    ("(I Can't Get No) Satisfaction", "I Can't Get No Satisfaction", "", ()),
    # Untagged file names keep the real title after the featured artist
    ("deadmau5 feat. Kaskade - I Remember", "deadmau5 - I Remember", "", ("Kaskade",)),
    ("", "", "", ()),
    ("(Remix)", "(Remix)", "", ()),
])
def test_parse_title(raw, title, version, featured):
    assert parse_title(raw) == (title, version, featured)


@pytest.mark.parametrize("a, b", [
    ("", "Original Mix"),
    ("Original", "Original Version"),
    ("", "Orig. Mix"),
    ("Extended", "Extended Mix"),
    ("Dimension Rmx", "DIMENSION Remix"),
])
def test_equivalent_versions(a, b):
    assert version_key(a) == version_key(b)


@pytest.mark.parametrize("a, b", [
    ("", "Dimension Remix"),
    ("", "Live"),
    ("Dimension Remix", "Dimension Dub"),
    ("Club Mix", "Club Edit"),
    ("Dimension Remix", "Michael Woods Remix"),
])
def test_different_versions(a, b):
    assert version_key(a) != version_key(b)


@pytest.mark.parametrize("latin, arabic", [
    ("Habibi Ya Eini", "حبيبي يا عيني"),
    ("7abibi Ya 3eini", "حبيبي يا عيني"),
    ("5aled", "خالد"),
    ("Khaled", "خالد"),
    ("sama2", "سماء"),
    ("Fairuz", "فيروز"),
    ("Shams", "شمس"),
    ("Mohammed", "مُحَمَّد"),
    ("El Qalb", "القلب"),
    ("Fatma", "فاطمة"),
    ("Nour", "نار"),  # a collision: why the skeleton may only suggest
])
def test_skeleton_agrees_across_scripts(latin, arabic):
    assert skeleton(latin) == skeleton(arabic) != ""


def test_skeleton_tells_different_words_apart():
    assert skeleton("Habibi") != skeleton("قلب")


def test_skeleton_keeps_plain_numbers():
    assert skeleton("Part 2") != skeleton("Part 3")


@pytest.mark.parametrize("hostile", [
    "a" + " " * 12_000 + "b",
    "a feat x" + " " * 12_000 + "b",
    "(" * 6_000 + "a" + ")" * 6_000,
    "a." * 6_000,
], ids=["spaces", "feat", "brackets", "unbroken"])
@pytest.mark.parametrize("function", [parse_title, normalize])
def test_hostile_titles_stay_fast(function, hostile):
    """Titles come from the internet: no regex may go quadratic on them."""
    start = time.perf_counter()
    function(hostile)
    assert time.perf_counter() - start < 0.25
