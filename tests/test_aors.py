import pytest

from openc3_cosmos_maritime_events.aors import (
    contains,
    dod_aors,
    find_aor,
    make_index,
    parse_aor,
    preset,
    subscription_boxes,
    to_values,
)


def test_parse_box_and_polygon_parts():
    aor = parse_aor("split", ["box", "0", "170", "10", "180", "POLYGON", 0, -180, 10, -180, 0, -170])
    assert {key: aor[key] for key in ("name", "parts")} == {
        "name": "SPLIT",
        "parts": [
            ("BOX", [(0.0, 170.0), (10.0, 180.0)]),
            ("POLYGON", [(0.0, -180.0), (10.0, -180.0), (0.0, -170.0)]),
        ],
    }
    assert to_values(aor) == ["BOX", 0.0, 170.0, 10.0, 180.0, "POLYGON", 0.0, -180.0, 10.0, -180.0, 0.0, -170.0]
    assert parse_aor("SPLIT", to_values(aor))["parts"] == aor["parts"]
    assert subscription_boxes(aor) == [((0.0, 170.0), (10.0, 180.0)), ((0.0, -180.0), (10.0, -170.0))]


@pytest.mark.parametrize(
    "name, values, message",
    [
        ("1BAD", ["BOX", 0, 0, 1, 1], "AOR name must be"),
        ("BAD-NAME", ["BOX", 0, 0, 1, 1], "AOR name must be"),
        ("A", [], "needs a BOX or POLYGON"),
        ("A", [0, 0, 1, 1], "must start with BOX or POLYGON"),
        ("A", ["BOX", 0, 0, 1], "latitude longitude pairs"),
        ("A", ["BOX", 0, 0, 1, 1, 2, 2], "lat1 lon1 lat2 lon2"),
        ("A", ["POLYGON", 0, 0, 1, 1], "at least 3 points"),
        ("A", ["BOX", 91, 0, 1, 1], "not a valid latitude longitude"),
        ("A", ["BOX", 0, -181, 1, 1], "not a valid latitude longitude"),
    ],
)
def test_parse_errors(name, values, message):
    with pytest.raises(ValueError, match=message):
        parse_aor(name, values)


def test_contains_box_corners_in_any_order():
    aor = parse_aor("A", ["BOX", 10, 20, 0, 0])
    assert contains(aor, 5, 5)
    assert contains(aor, 10, 20)
    assert not contains(aor, 11, 5)
    assert not contains(aor, 5, -1)


def test_contains_polygon():
    # An L shape, so its bounding box covers points outside it
    aor = parse_aor("L", ["POLYGON", 0, 0, 10, 0, 10, 5, 5, 5, 5, 10, 0, 10])
    assert contains(aor, 2, 2)
    assert contains(aor, 8, 2)
    assert contains(aor, 2, 8)
    assert not contains(aor, 8, 8)
    assert not contains(aor, -1, 2)


def test_find_aor_returns_first_match():
    small = parse_aor("SMALL", ["BOX", 0, 0, 1, 1])
    large = parse_aor("LARGE", ["BOX", -5, -5, 5, 5])
    assert find_aor(make_index([small, large]), 0.5, 0.5) == "SMALL"
    assert find_aor(make_index([large, small]), 0.5, 0.5) == "LARGE"
    assert find_aor(make_index([small, large]), 3, 3) == "LARGE"
    assert find_aor(make_index([small, large]), 10, 10) is None
    assert find_aor(make_index([]), 0, 0) is None


def test_preset():
    centcom = preset("centcom")
    world = preset("WORLD")
    assert centcom is not None
    assert centcom["name"] == "CENTCOM"
    assert world is not None
    assert contains(world, -90, 180)
    assert preset("NOWHERE") is None


@pytest.mark.parametrize(
    "place, latitude, longitude, command",
    [
        ("Strait of Hormuz", 26.5, 56.3, "CENTCOM"),
        ("Suez Canal", 30.5, 32.3, "CENTCOM"),
        ("Bab-el-Mandeb", 12.6, 43.3, "CENTCOM"),
        ("Djibouti", 11.6, 43.15, "AFRICOM"),
        ("Cape Town", -33.9, 18.4, "AFRICOM"),
        ("Rotterdam", 51.95, 4.1, "EUCOM"),
        ("Cyprus", 35.0, 33.0, "EUCOM"),
        ("Vladivostok", 43.1, 131.9, "EUCOM"),
        ("Chukotka", 66.5, -175.0, "EUCOM"),
        ("Singapore", 1.26, 103.8, "INDOPACOM"),
        ("Honolulu", 21.3, -157.9, "INDOPACOM"),
        ("Mumbai", 19.0, 72.8, "INDOPACOM"),
        ("Los Angeles", 33.7, -118.2, "NORTHCOM"),
        ("San Juan", 18.47, -66.1, "NORTHCOM"),
        ("Attu, west of the antimeridian", 52.9, 173.2, "NORTHCOM"),
        ("Havana", 23.15, -82.35, "SOUTHCOM"),
        ("Panama Canal", 9.1, -79.7, "SOUTHCOM"),
    ],
)
def test_dod_presets(place, latitude, longitude, command):
    aors = dod_aors()
    assert [aor["name"] for aor in aors if contains(aor, latitude, longitude)] == [command], place


def test_dod_presets_cover_the_world_once():
    aors = dod_aors()
    # Off whole degrees, since points on a shared edge are in both
    for latitude in range(-89, 90, 2):
        for longitude in range(-179, 180, 2):
            point = (latitude + 0.25, longitude + 0.25)
            assert sum(contains(aor, *point) for aor in aors) == 1, point


def test_edges_are_inside():
    aor = parse_aor("A", ["BOX", 0, 0, 10, 10])
    assert contains(aor, 10, 5)
    assert contains(aor, 0, 0)


def test_invalid_polygon():
    # A bow tie crosses itself
    with pytest.raises(ValueError, match="POLYGON is invalid, Self-intersection"):
        parse_aor("A", ["POLYGON", 0, 0, 10, 10, 0, 10, 10, 0])
