# Builds the SUMMARY and WATCH packets described by targets/AIS/cmd_tlm/ais_tlm.txt.
#
# POSITION is one packet every ship overwrites, so a screen bound to it only
# shows the last ship received. Fleet keeps the latest state of every ship seen
# recently and counts them, and Watchlist keeps a fixed slot per ship of
# interest, so screens have packets whose items mean the same thing every time.
#
# Kept free of COSMOS imports so it can be unit tested without a running COSMOS.

from collections.abc import Iterable, Mapping
from typing import Any

from openc3_cosmos_maritime_events.ais_messages import (
    BEARING_NOT_AVAILABLE,
    MIN_UNDERWAY_SOG,
    NAV_STATUS_UNDEFINED,
    SHIP_CATEGORY_RANGES,
    SOG_NOT_AVAILABLE,
    Normalized,
    ship_category,
    validate_mmsi,
)
from openc3_cosmos_maritime_events.aors import DOD_AORS, dod_aors, find_aor, make_index


SHIP_CATEGORIES = list(dict.fromkeys(category for _, _, category in SHIP_CATEGORY_RANGES)) + ["OTHER", "UNKNOWN"]
NAV_STATUS_AT_ANCHOR = 1
NAV_STATUS_MOORED = 5

WATCH_SLOTS = 8
# COMPASS for a ship with no BEARING, after the 16 compass points 0 (N) to 15 (NNW)
COMPASS_NOT_AVAILABLE = 16
# AGE of a slot with no position received since the ship was watched
AGE_NOT_SEEN = -1


def compass(bearing: int) -> int:
    """Returns the nearest of the 16 compass points to a bearing, 0 for north, clockwise."""
    if bearing == BEARING_NOT_AVAILABLE:
        return COMPASS_NOT_AVAILABLE
    return round(bearing / 22.5) % 16


def is_under_way(sog: float) -> bool:
    return MIN_UNDERWAY_SOG <= sog < SOG_NOT_AVAILABLE


class Fleet:
    """The latest state of every ship with a POSITION in the last timeout seconds."""

    def __init__(self, timeout: float = 900.0) -> None:
        self.timeout = timeout
        # MMSI to the fields counted in the summary, and the time.monotonic() it was last seen
        self.ships: dict[int, dict[str, Any]] = {}
        self.messages = 0
        self.dod_index = make_index(dod_aors())

    def update(self, normalized: Normalized, now: float) -> None:
        """Records a POSITION or STATIC received in the active AORs."""
        self.messages += 1
        if normalized["msg_type"] != "POSITION":
            return
        self.ships[normalized["mmsi"]] = {
            "ais_class": normalized["ais_class"],
            "ship_category": normalized["ship_category"],
            "nav_status": normalized["nav_status"],
            "under_way": is_under_way(normalized["sog"]),
            # The DoD AOR rather than the AOR tag, so the counts mean the same whatever AORs are active
            "dod_aor": find_aor(self.dod_index, normalized["latitude"], normalized["longitude"]),
            "seen": now,
        }

    def summary(self, now: float, elapsed: float, time: float) -> dict[str, Any]:
        """Returns the SUMMARY packet and forgets ships not seen within the timeout.

        elapsed is the seconds since the last summary, for the message rate. time is UNIX seconds.
        """
        self.ships = {mmsi: ship for mmsi, ship in self.ships.items() if now - ship["seen"] <= self.timeout}
        ships = list(self.ships.values())
        result = {
            "msg_type": "SUMMARY",
            "time": time,
            "ships": len(ships),
            "class_a": sum(ship["ais_class"] == "A" for ship in ships),
            "class_b": sum(ship["ais_class"] == "B" for ship in ships),
            "under_way": sum(ship["under_way"] for ship in ships),
            "stopped": sum(not ship["under_way"] for ship in ships),
            "at_anchor": sum(ship["nav_status"] == NAV_STATUS_AT_ANCHOR for ship in ships),
            "moored": sum(ship["nav_status"] == NAV_STATUS_MOORED for ship in ships),
            "message_rate": self.messages / elapsed if elapsed > 0 else 0.0,
        }
        for category in SHIP_CATEGORIES:
            result[category.lower()] = sum(ship["ship_category"] == category for ship in ships)
        for name in DOD_AORS:
            result[name.lower()] = sum(ship["dod_aor"] == name for ship in ships)
        self.messages = 0
        return result


def empty_slot(mmsi: int = 0) -> dict[str, Any]:
    return {
        "mmsi": mmsi,
        "ship_name": "",
        "ship_category": "UNKNOWN",
        "latitude": 0.0,
        "longitude": 0.0,
        "sog": 0.0,
        "bearing": BEARING_NOT_AVAILABLE,
        "compass": COMPASS_NOT_AVAILABLE,
        "nav_status": NAV_STATUS_UNDEFINED,
        "aor": "",
        "destination": "",
        "eta": "",
        "seen": None,
    }


class Watchlist:
    """Up to WATCH_SLOTS ships, each always reported in the same slot of the WATCH packet."""

    def __init__(self) -> None:
        self.slots: list[dict[str, Any]] = []

    @property
    def mmsi(self) -> list[str]:
        return [str(slot["mmsi"]) for slot in self.slots]

    def set(self, mmsi_list: Iterable[object], known_ships: Mapping[int, Mapping[str, Any]]) -> None:
        """Watches these ships in this order, filling in what's known from their last STATIC.

        Ships already watched keep their last position.
        """
        mmsi_list = validate_mmsi(mmsi_list)
        if len(mmsi_list) > WATCH_SLOTS:
            raise ValueError(f"at most {WATCH_SLOTS} ships can be watched, got {len(mmsi_list)}")
        current = {slot["mmsi"]: slot for slot in self.slots}
        self.slots = []
        for mmsi in map(int, mmsi_list):
            slot = current.get(mmsi)
            if slot is None:
                slot = empty_slot(mmsi)
                known = known_ships.get(mmsi)
                if known:
                    slot["ship_category"] = ship_category(known["ship_type"])
                    slot["destination"] = known["destination"]
                    slot["eta"] = known["eta"]
            self.slots.append(slot)

    def update(self, normalized: Normalized, now: float) -> bool:
        """Records a message from a watched ship, returns whether the ship is watched."""
        updated = False
        for slot in self.slots:
            if slot["mmsi"] != normalized["mmsi"]:
                continue
            updated = True
            if normalized["ship_name"]:
                slot["ship_name"] = normalized["ship_name"]
            slot["ship_category"] = normalized["ship_category"]
            slot["destination"] = normalized["destination"]
            slot["eta"] = normalized["eta"]
            if normalized["msg_type"] == "POSITION":
                for key in ("latitude", "longitude", "sog", "bearing", "nav_status", "aor"):
                    slot[key] = normalized[key]
                slot["compass"] = compass(normalized["bearing"])
                slot["seen"] = now
        return updated

    def packet(self, now: float, time: float) -> dict[str, Any]:
        """Returns the WATCH packet, AGE counted from now in time.monotonic() seconds."""
        result: dict[str, Any] = {"msg_type": "WATCH", "time": time}
        for number in range(1, WATCH_SLOTS + 1):
            slot = self.slots[number - 1] if number <= len(self.slots) else empty_slot()
            for key, value in slot.items():
                if key != "seen":
                    result[f"watch_{number}_{key}"] = value
            seen = slot["seen"]
            result[f"watch_{number}_age"] = AGE_NOT_SEEN if seen is None else int(now - seen)
        return result
