# Converts aisstream.io messages into the flat JSON documents described by
# targets/AIS/cmd_tlm/ais_tlm.txt. Kept free of COSMOS imports so it can be
# unit tested without a running COSMOS.
#
# aisstream.io message format: https://aisstream.io/documentation

import json
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

from openc3_cosmos_maritime_events.aors import Box


# A message as the flat dict of a POSITION or STATIC packet, see normalize
Normalized = dict[str, Any]


# aisstream.io message types published as the POSITION packet, with the AIS class they come from
POSITION_TYPES = {
    "PositionReport": "A",
    "StandardClassBPositionReport": "B",
    "ExtendedClassBPositionReport": "B",
}
# aisstream.io message types published as the STATIC packet
STATIC_TYPES = ("ShipStaticData",)
MESSAGE_TYPES = list(POSITION_TYPES) + list(STATIC_TYPES)

# AIS reserved values meaning "not available"
LATITUDE_NOT_AVAILABLE = 91
LONGITUDE_NOT_AVAILABLE = 181
HEADING_NOT_AVAILABLE = 511
COG_NOT_AVAILABLE = 360
SOG_NOT_AVAILABLE = 102.3
NAV_STATUS_UNDEFINED = 15

# Below this speed in knots a ship is treated as stopped, its course over ground is noise
MIN_UNDERWAY_SOG = 0.5
# BEARING uses the same value as HEADING for not available
BEARING_NOT_AVAILABLE = HEADING_NOT_AVAILABLE

# AIS ship and cargo type codes grouped the way AIS viewers usually color them
SHIP_CATEGORY_RANGES = (
    (30, 30, "FISHING"),
    (31, 35, "SPECIAL"),  # Towing, dredging, diving, military
    (36, 37, "PLEASURE"),  # Sailing, pleasure craft
    (40, 49, "HIGH_SPEED"),
    (50, 59, "SPECIAL"),  # Pilot, search and rescue, tug, port tender, law enforcement, medical
    (60, 69, "PASSENGER"),
    (70, 79, "CARGO"),
    (80, 89, "TANKER"),
)

# Static and voyage data from STATIC, with the values POSITION has before a ship's first STATIC
VOYAGE_DEFAULTS = {"call_sign": "", "imo": 0, "destination": "", "draught": 0.0, "length": 0, "beam": 0, "eta": ""}

# aisstream.io subscription limit
MAX_MMSI_FILTER = 200


def validate_mmsi(mmsi_filter: Iterable[object]) -> list[str]:
    """Returns the MMSI as the nine character strings aisstream.io requires."""
    result = [str(mmsi) for mmsi in mmsi_filter]
    for mmsi in result:
        if len(mmsi) != 9 or not mmsi.isdigit():
            raise ValueError(f"MMSI must be nine digits, got '{mmsi}'")
    if len(result) > MAX_MMSI_FILTER:
        raise ValueError(f"aisstream.io accepts at most {MAX_MMSI_FILTER} MMSI, got {len(result)}")
    return result


def build_subscription(
    api_key: str,
    bounding_boxes: Iterable[Box],
    mmsi_filter: Sequence[object] | None = None,
    message_types: list[str] | None = None,
) -> str:
    """Builds the subscription message aisstream.io expects within 3 seconds of connecting.

    bounding_boxes is a list of ((lat1, lon1), (lat2, lon2)) corner pairs.
    """
    subscription = {
        "APIKey": api_key,
        "BoundingBoxes": [[[float(lat), float(lon)] for lat, lon in box] for box in bounding_boxes],
        "FilterMessageTypes": message_types or MESSAGE_TYPES,
    }
    if mmsi_filter:
        subscription["FiltersShipMMSI"] = validate_mmsi(mmsi_filter)
    return json.dumps(subscription)


def parse_time_utc(time_utc: str | None) -> float:
    """Parses aisstream.io time such as '2022-12-29 18:22:32.318353 +0000 UTC' to UNIX seconds."""
    if not isinstance(time_utc, str):
        return datetime.now(UTC).timestamp()
    try:
        date, time = time_utc.split(" ")[0:2]
        if "." in time:
            # Go formats nanoseconds, datetime only accepts microseconds
            whole, fraction = time.split(".")
            time = f"{whole}.{fraction[:6]}"
        else:
            time = f"{time}.0"
        return datetime.strptime(f"{date} {time}", "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return datetime.now(UTC).timestamp()


def ship_category(ship_type: int) -> str:
    """Returns the category of an AIS ship type code, UNKNOWN for 0 (not available)."""
    if not ship_type:
        return "UNKNOWN"
    for low, high, category in SHIP_CATEGORY_RANGES:
        if low <= ship_type <= high:
            return category
    return "OTHER"


def bearing(heading: float, cog: float, sog: float) -> int:
    """Returns the direction a moving ship points, or BEARING_NOT_AVAILABLE when stopped or unknown.

    True heading is preferred since it is where the bow points, course over ground is
    used when a ship doesn't report heading.
    """
    if sog < MIN_UNDERWAY_SOG:
        return BEARING_NOT_AVAILABLE
    if 0 <= heading < 360:
        return int(heading)
    # Course over ground means nothing without a speed
    if sog < SOG_NOT_AVAILABLE and 0 <= cog < COG_NOT_AVAILABLE:
        return round(cog) % 360
    return BEARING_NOT_AVAILABLE


def clean_text(value: object) -> str:
    """AIS pads text fields with '@' and spaces."""
    if not isinstance(value, str):
        return ""
    return value.replace("@", " ").strip()


def normalize(message: dict[str, Any]) -> Normalized | None:
    """Returns the flat dict for an aisstream.io message, or None if it should be dropped."""
    if "error" in message:
        raise RuntimeError(f"aisstream.io error: {message['error']}")

    message_type = message.get("MessageType")
    body = message.get("Message", {}).get(message_type)
    if body is None:
        return None
    meta = message.get("MetaData", {})
    mmsi = body.get("UserID", meta.get("MMSI"))
    if mmsi is None:
        return None
    common = {
        "mmsi": int(mmsi),
        "ship_name": clean_text(body.get("Name") or meta.get("ShipName")),
        # time_utc isn't in the documentation, parse_time_utc uses the current time when it's missing
        "time": parse_time_utc(meta.get("time_utc")),
    }

    if message_type in POSITION_TYPES:
        # The documentation shows MetaData with Latitude / Longitude while the
        # stream has sent latitude / longitude, so fall back to either casing
        latitude = body.get("Latitude", meta.get("Latitude", meta.get("latitude")))
        longitude = body.get("Longitude", meta.get("Longitude", meta.get("longitude")))
        if latitude is None or longitude is None:
            return None
        if abs(latitude) >= LATITUDE_NOT_AVAILABLE or abs(longitude) >= LONGITUDE_NOT_AVAILABLE:
            return None
        sog = body.get("Sog", 0.0)
        cog = body.get("Cog", 0.0)
        heading = body.get("TrueHeading", HEADING_NOT_AVAILABLE)
        return {
            "msg_type": "POSITION",
            **common,
            "ais_class": POSITION_TYPES[message_type],
            "latitude": latitude,
            "longitude": longitude,
            "sog": sog,
            "cog": cog,
            "heading": heading,
            "bearing": bearing(heading, cog, sog),
            "nav_status": body.get("NavigationalStatus", NAV_STATUS_UNDEFINED),
            # Only static data has these, AisstreamInterface fills them in from the ship's last STATIC
            "ship_type": 0,
            "ship_category": ship_category(0),
            **VOYAGE_DEFAULTS,
            # AisstreamInterface fills in the AOR the ship is in
            "aor": "",
        }

    if message_type in STATIC_TYPES:
        dimension = body.get("Dimension") or {}
        eta = body.get("Eta") or {}
        return {
            "msg_type": "STATIC",
            **common,
            "call_sign": clean_text(body.get("CallSign")),
            "imo": body.get("ImoNumber", 0),
            "ship_type": body.get("Type", 0),
            "ship_category": ship_category(body.get("Type", 0)),
            "destination": clean_text(body.get("Destination")),
            "draught": body.get("MaximumStaticDraught", 0.0),
            "length": dimension.get("A", 0) + dimension.get("B", 0),
            "beam": dimension.get("C", 0) + dimension.get("D", 0),
            "eta": f"{eta.get('Month', 0):02d}-{eta.get('Day', 0):02d} {eta.get('Hour', 24):02d}:{eta.get('Minute', 60):02d}",
        }

    return None
