# Areas of responsibility (AORs): named areas to receive ships in. Kept free of
# COSMOS imports so it can be unit tested without a running COSMOS.
#
# An AOR is one or more parts, each a BOX of lat1 lon1 lat2 lon2 corners or a
# POLYGON of lat lon vertices, for example:
#   HORMUZ BOX 24.5 54.5 27.5 58.0
#   SPLIT POLYGON 0 170 10 180 0 180 BOX 0 -180 10 -170
# aisstream.io only filters on boxes, so a polygon is subscribed as the box
# around it and positions outside the polygon itself are dropped here. Parts
# can't cross the antimeridian (longitude 180), split them in two.

import functools
import re
from collections.abc import Iterable, Sequence
from typing import TypedDict

import numpy
import shapely
from shapely.validation import explain_validity


# (latitude, longitude)
Point = tuple[float, float]
# BOX or POLYGON and its points
Part = tuple[str, list[Point]]
# Two opposite corners
Box = tuple[Point, Point]


class Aor(TypedDict):
    name: str
    parts: list[Part]
    # The union of the parts, prepared for fast intersection tests
    geometry: shapely.Geometry


# AOR names and their geometries, from make_index
Index = tuple[list[str], numpy.ndarray]

AOR_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,29}$")
PART_TYPES = ("BOX", "POLYGON")

# APPROXIMATE outlines of the US geographic combatant command areas of
# responsibility. They are NOT the Unified Command Plan boundaries, which
# aren't published as coordinates, just rough lines drawn from the public map
# that follow land borders and split the oceans. Neighbors share edges so
# together they cover the world. INDOPACOM, NORTHCOM and EUCOM cross the
# antimeridian so are split there.
CENTCOM = [
    # Mediterranean coast from Libya to Turkey
    (31.7, 25.0), (32.5, 31.5), (34.5, 34.5), (36.0, 35.8), (36.8, 36.6),
    # Turkey, Armenia and Azerbaijan borders to the Caspian
    (37.1, 42.3), (37.4, 44.8), (39.4, 44.4), (38.4, 48.9),
    # Middle of the Caspian, then Kazakhstan's borders with Russia and China
    (42.0, 50.5), (46.4, 49.2), (51.0, 50.5), (55.4, 69.0), (49.2, 87.3),
    # China, then Pakistan's border with India to the Arabian Sea
    (42.8, 80.2), (39.5, 73.8), (37.0, 75.0), (36.0, 77.8), (32.5, 75.0), (30.0, 73.9), (23.6, 68.2),
    # Arabian Sea and Gulf of Aden
    (5.0, 68.0), (5.0, 55.0), (11.0, 51.5), (11.5, 45.0), (12.4, 43.5),
    # Red Sea along the African coast, then Egypt's borders with Sudan and Libya
    (15.0, 39.5), (22.0, 36.9), (22.0, 25.0),
]  # fmt: skip
AFRICOM = [
    # Middle of the Mediterranean from Egypt to Gibraltar
    (31.7, 25.0), (34.0, 25.0), (34.5, 15.0), (37.5, 11.0), (37.5, 8.0), (37.0, 0.0), (35.95, -5.6),
    # Atlantic at 36N and 30W, Indian Ocean at 68E
    (36.0, -30.0), (-90.0, -30.0), (-90.0, 68.0), (5.0, 68.0),
    # CENTCOM's edge around the Gulf of Aden and Red Sea
    (5.0, 55.0), (11.0, 51.5), (11.5, 45.0), (12.4, 43.5), (15.0, 39.5), (22.0, 36.9), (22.0, 25.0),
]  # fmt: skip
NORTHCOM = [
    # Pacific off Mexico and the US at 130W to the Aleutians
    (14.5, -92.0), (14.5, -130.0), (50.0, -130.0), (50.0, -180.0), (64.0, -180.0),
    # Bering Strait, then east of Greenland and down the middle of the Atlantic
    (65.7, -168.9), (90.0, -168.9), (90.0, -10.0), (80.0, -10.0), (70.0, -18.0), (66.0, -27.0),
    (60.0, -35.0), (45.0, -40.0), (36.0, -40.0), (36.0, -30.0), (20.0, -30.0),
    # North of the Caribbean, keeping Puerto Rico, the Virgin Islands and the Bahamas
    (20.0, -62.0), (18.3, -63.5), (17.0, -64.0), (17.0, -68.0), (19.0, -68.0), (20.5, -73.0),
    (21.0, -75.0), (22.3, -77.5), (23.8, -80.0), (24.0, -83.0), (21.5, -86.0), (18.5, -88.0), (17.8, -89.0),
]  # fmt: skip
SOUTHCOM = [
    # Mexico's borders, then NORTHCOM's edge across the Caribbean
    (14.5, -92.0), (17.8, -89.0), (18.5, -88.0), (21.5, -86.0), (24.0, -83.0), (23.8, -80.0), (22.3, -77.5),
    (21.0, -75.0),
    (20.5, -73.0), (19.0, -68.0), (17.0, -68.0), (17.0, -64.0), (18.3, -63.5), (20.0, -62.0),
    # Atlantic at 30W and Pacific at 92W
    (20.0, -30.0), (-90.0, -30.0), (-90.0, -92.0),
]  # fmt: skip
INDOPACOM_WEST = [
    # CENTCOM's edge from the Arabian Sea to Kazakhstan
    (23.6, 68.2), (30.0, 73.9), (32.5, 75.0), (36.0, 77.8), (37.0, 75.0), (39.5, 73.8), (42.8, 80.2),
    (49.2, 87.3),
    # Mongolia and China's borders with Russia, then off Russia's Pacific coast
    (50.5, 98.0), (53.5, 123.0), (48.3, 134.7), (42.5, 131.0), (45.5, 141.0), (43.0, 146.0), (50.0, 160.0),
    (50.0, 180.0), (-90.0, 180.0), (-90.0, 68.0), (5.0, 68.0),
]  # fmt: skip
INDOPACOM_EAST = [(50.0, -180.0), (50.0, -130.0), (14.5, -130.0), (14.5, -92.0), (-90.0, -92.0), (-90.0, -180.0)]
EUCOM = [
    # NORTHCOM's edge east of Greenland and down the Atlantic
    (90.0, -10.0), (80.0, -10.0), (70.0, -18.0), (66.0, -27.0), (60.0, -35.0), (45.0, -40.0), (36.0, -40.0),
    # AFRICOM's edge through the Mediterranean
    (36.0, -30.0), (35.95, -5.6), (37.0, 0.0), (37.5, 8.0), (37.5, 11.0), (34.5, 15.0), (34.0, 25.0),
    # CENTCOM's edge to Kazakhstan, then INDOPACOM's around Russia's Pacific coast
    (31.7, 25.0), (32.5, 31.5), (34.5, 34.5), (36.0, 35.8), (36.8, 36.6), (37.1, 42.3), (37.4, 44.8),
    (39.4, 44.4), (38.4, 48.9), (42.0, 50.5), (46.4, 49.2), (51.0, 50.5), (55.4, 69.0), (49.2, 87.3),
    (50.5, 98.0), (53.5, 123.0), (48.3, 134.7), (42.5, 131.0), (45.5, 141.0), (43.0, 146.0), (50.0, 160.0),
    # Around NORTHCOM's western Aleutians
    (50.0, 170.0), (56.0, 170.0), (56.0, 180.0), (90.0, 180.0),
]  # fmt: skip
# Russia's Chukotka east of the antimeridian
EUCOM_EAST = [(64.0, -180.0), (90.0, -180.0), (90.0, -168.9), (65.7, -168.9)]
# The DoD combatant command presets, which together cover the world once
DOD_AORS = ("CENTCOM", "AFRICOM", "EUCOM", "INDOPACOM", "NORTHCOM", "SOUTHCOM")
# Built in AORs that can be made active without defining them. An AOR defined
# with the same name replaces one of these.
PRESETS = {
    # Every ship aisstream.io receives, hundreds of messages a second
    "WORLD": [("BOX", [(-90.0, -180.0), (90.0, 180.0)])],
    "CENTCOM": [("POLYGON", CENTCOM)],
    "AFRICOM": [("POLYGON", AFRICOM)],
    "EUCOM": [("POLYGON", EUCOM), ("POLYGON", EUCOM_EAST)],
    "INDOPACOM": [("POLYGON", INDOPACOM_WEST), ("POLYGON", INDOPACOM_EAST)],
    # The western Aleutians are west of the antimeridian
    "NORTHCOM": [("POLYGON", NORTHCOM), ("BOX", [(50.0, 170.0), (56.0, 180.0)])],
    "SOUTHCOM": [("POLYGON", SOUTHCOM)],
}


def parse_aor(name: object, values: Iterable[str | float]) -> Aor:
    """Returns an AOR from its name and parts, each BOX or POLYGON followed by latitude longitude values."""
    name = str(name).upper()
    if not AOR_NAME.match(name):
        raise ValueError(f"AOR name must be letters, digits and _ starting with a letter (30 max), got '{name}'")
    raw_parts: list[tuple[str, list[float]]] = []
    for value in values:
        if isinstance(value, str) and value.upper() in PART_TYPES:
            raw_parts.append((value.upper(), []))
        elif not raw_parts:
            raise ValueError(f"AOR {name} must start with BOX or POLYGON, got '{value}'")
        else:
            raw_parts[-1][1].append(float(value))
    if not raw_parts:
        raise ValueError(f"AOR {name} needs a BOX or POLYGON")
    parts = [_parse_part(name, part_type, numbers) for part_type, numbers in raw_parts]
    # One geometry for all the parts, prepared since it's tested against every position
    geometry = shapely.union_all([_geometry(name, part_type, points) for part_type, points in parts])
    shapely.prepare(geometry)
    return {"name": name, "parts": parts, "geometry": geometry}


def _geometry(name: str, part_type: str, points: list[Point]) -> shapely.Geometry:
    # shapely is x, y so longitude, latitude
    if part_type == "BOX":
        (lat1, lon1), (lat2, lon2) = points
        return shapely.box(min(lon1, lon2), min(lat1, lat2), max(lon1, lon2), max(lat1, lat2))
    polygon = shapely.Polygon([(longitude, latitude) for latitude, longitude in points])
    if not polygon.is_valid:
        raise ValueError(f"AOR {name} POLYGON is invalid, {explain_validity(polygon)}")
    return polygon


def _parse_part(name: str, part_type: str, numbers: list[float]) -> Part:
    if len(numbers) % 2 != 0:
        raise ValueError(f"AOR {name} {part_type} needs latitude longitude pairs, got {len(numbers)} values")
    points = list(zip(numbers[0::2], numbers[1::2], strict=True))
    for latitude, longitude in points:
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            raise ValueError(f"AOR {name} point ({latitude}, {longitude}) is not a valid latitude longitude")
    if part_type == "BOX":
        if len(points) != 2:
            raise ValueError(f"AOR {name} BOX needs lat1 lon1 lat2 lon2")
    elif len(points) < 3:
        raise ValueError(f"AOR {name} POLYGON needs at least 3 points")
    return (part_type, points)


def to_values(aor: Aor) -> list[str | float]:
    """Returns the parts as the flat values parse_aor takes, for storing an AOR."""
    values: list[str | float] = []
    for part_type, points in aor["parts"]:
        values.append(part_type)
        values.extend(value for point in points for value in point)
    return values


def preset(name: object) -> Aor | None:
    """Returns the built in AOR with this name, or None."""
    return _preset(str(name).upper())


# Building and preparing the geometry is the slow part, so each preset is only built once
@functools.cache
def _preset(name: str) -> Aor | None:
    parts = PRESETS.get(name)
    if parts is None:
        return None
    values: list[str | float] = []
    for part_type, points in parts:
        values.append(part_type)
        values.extend(value for point in points for value in point)
    return parse_aor(name, values)


def dod_aors() -> list[Aor]:
    """Returns the DoD combatant command presets."""
    return [aor for aor in map(preset, DOD_AORS) if aor is not None]


def subscription_boxes(aor: Aor) -> list[Box]:
    """Returns the boxes to subscribe aisstream.io to for an AOR."""
    boxes = []
    for _, points in aor["parts"]:
        latitudes = [latitude for latitude, _ in points]
        longitudes = [longitude for _, longitude in points]
        boxes.append(((min(latitudes), min(longitudes)), (max(latitudes), max(longitudes))))
    return boxes


def contains(aor: Aor, latitude: float, longitude: float) -> bool:
    """Returns whether a position is inside an AOR, including on its edge."""
    return bool(shapely.intersects_xy(aor["geometry"], longitude, latitude))


def make_index(aors: Sequence[Aor]) -> Index:
    """Returns the AORs as find_aor takes them, built once since find_aor runs for every position."""
    return ([aor["name"] for aor in aors], numpy.array([aor["geometry"] for aor in aors], dtype=object))


def find_aor(index: Index, latitude: float, longitude: float) -> str | None:
    """Returns the name of the first AOR in a make_index containing a position, or None.

    One shapely call tests every AOR, several times faster than a call per AOR.
    """
    names, geometries = index
    if not names:
        return None
    hits = shapely.intersects_xy(geometries, longitude, latitude)
    first = hits.argmax()
    return names[first] if hits[first] else None
