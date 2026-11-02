import json

import pytest

from openc3_cosmos_maritime_events.ais_messages import (
    bearing,
    build_subscription,
    normalize,
    parse_time_utc,
    ship_category,
)


POSITION_REPORT = {
    "MessageType": "PositionReport",
    "MetaData": {
        "MMSI": 259000420,
        "ShipName": "AUGUSTSON           ",
        "latitude": 66.02695,
        "longitude": 12.253821666666665,
        "time_utc": "2022-12-29 18:22:32.318353 +0000 UTC",
    },
    "Message": {
        "PositionReport": {
            "Cog": 308,
            "Latitude": 66.02695,
            "Longitude": 12.253821666666665,
            "NavigationalStatus": 5,
            "Sog": 0,
            "TrueHeading": 235,
            "UserID": 259000420,
        }
    },
}


def test_parse_time_utc():
    assert parse_time_utc("2022-12-29 18:22:32.318353 +0000 UTC") == pytest.approx(1672338152.318353)
    # Nanoseconds are truncated to microseconds
    assert parse_time_utc("2022-12-29 18:22:32.318353999 +0000 UTC") == pytest.approx(1672338152.318353)
    assert parse_time_utc("2022-12-29 18:22:32 +0000 UTC") == pytest.approx(1672338152.0)


def test_parse_time_utc_falls_back_to_now():
    assert parse_time_utc(None) > 1672338152
    assert parse_time_utc("garbage") > 1672338152


def test_position_report():
    result = normalize(POSITION_REPORT)
    assert result == {
        "msg_type": "POSITION",
        "mmsi": 259000420,
        "ship_name": "AUGUSTSON",
        "time": pytest.approx(1672338152.318353),
        "ais_class": "A",
        "latitude": 66.02695,
        "longitude": 12.253821666666665,
        "sog": 0,
        "cog": 308,
        "heading": 235,
        # Below MIN_UNDERWAY_SOG
        "bearing": 511,
        "nav_status": 5,
        "ship_type": 0,
        "ship_category": "UNKNOWN",
        "aor": "",
        "call_sign": "",
        "imo": 0,
        "destination": "",
        "draught": 0.0,
        "length": 0,
        "beam": 0,
        "eta": "",
    }


def test_class_b_position_report_has_undefined_nav_status():
    message = {
        "MessageType": "StandardClassBPositionReport",
        "MetaData": {"MMSI": 367000001, "ShipName": "SEA@@@@", "time_utc": "2024-01-01 00:00:00 +0000 UTC"},
        "Message": {
            "StandardClassBPositionReport": {
                "Cog": 90.5,
                "Latitude": 33.7,
                "Longitude": -118.2,
                "Sog": 4.2,
                "TrueHeading": 511,
                "UserID": 367000001,
            }
        },
    }
    result = normalize(message)
    assert result is not None
    assert result["ais_class"] == "B"
    assert result["ship_name"] == "SEA"
    assert result["heading"] == 511
    # No heading so bearing comes from course over ground
    assert result["bearing"] == 90
    assert result["nav_status"] == 15


def test_position_not_available_is_dropped():
    message = json.loads(json.dumps(POSITION_REPORT))
    message["Message"]["PositionReport"]["Latitude"] = 91
    assert normalize(message) is None
    message["Message"]["PositionReport"]["Latitude"] = 66.0
    message["Message"]["PositionReport"]["Longitude"] = 181
    assert normalize(message) is None


def test_position_missing_is_dropped():
    message = json.loads(json.dumps(POSITION_REPORT))
    del message["Message"]["PositionReport"]["Latitude"]
    del message["MetaData"]["latitude"]
    assert normalize(message) is None


def test_missing_mmsi_is_dropped():
    message = json.loads(json.dumps(POSITION_REPORT))
    del message["Message"]["PositionReport"]["UserID"]
    del message["MetaData"]["MMSI"]
    assert normalize(message) is None


def test_missing_ship_name_is_blank():
    message = json.loads(json.dumps(POSITION_REPORT))
    del message["MetaData"]["ShipName"]
    result = normalize(message)
    assert result is not None
    assert result["ship_name"] == ""


def test_ship_static_data():
    message = {
        "MessageType": "ShipStaticData",
        "MetaData": {"MMSI": 538000001, "ShipName": "EVER GIVEN", "time_utc": "2024-01-01 00:00:00 +0000 UTC"},
        "Message": {
            "ShipStaticData": {
                "CallSign": "H3RC@@@",
                "Destination": "USLGB@@@@@@@@@@@@@@@",
                "Dimension": {"A": 300, "B": 100, "C": 30, "D": 29},
                "Eta": {"Day": 5, "Hour": 14, "Minute": 30, "Month": 2},
                "ImoNumber": 9811000,
                "MaximumStaticDraught": 14.5,
                "Name": "EVER GIVEN          ",
                "Type": 70,
                "UserID": 538000001,
            }
        },
    }
    assert normalize(message) == {
        "msg_type": "STATIC",
        "mmsi": 538000001,
        "ship_name": "EVER GIVEN",
        "time": 1704067200.0,
        "call_sign": "H3RC",
        "imo": 9811000,
        "ship_type": 70,
        "ship_category": "CARGO",
        "destination": "USLGB",
        "draught": 14.5,
        "length": 400,
        "beam": 59,
        "eta": "02-05 14:30",
    }


def test_unknown_message_type_is_dropped():
    assert normalize({"MessageType": "SafetyBroadcastMessage", "Message": {"SafetyBroadcastMessage": {}}}) is None
    assert (
        normalize(
            {"MessageType": "SafetyBroadcastMessage", "Message": {"SafetyBroadcastMessage": {"UserID": 367000001}}}
        )
        is None
    )
    assert normalize({"MessageType": "PositionReport", "Message": {}}) is None


def test_error_raises():
    with pytest.raises(RuntimeError, match="Api Key Is Not Valid"):
        normalize({"error": "Api Key Is Not Valid"})


def test_build_subscription():
    subscription = json.loads(build_subscription("KEY", [((33.4, -118.6), (34.0, -117.9))], ["259000420"]))
    assert subscription == {
        "APIKey": "KEY",
        "BoundingBoxes": [[[33.4, -118.6], [34.0, -117.9]]],
        "FilterMessageTypes": [
            "PositionReport",
            "StandardClassBPositionReport",
            "ExtendedClassBPositionReport",
            "ShipStaticData",
        ],
        "FiltersShipMMSI": ["259000420"],
    }
    assert "FiltersShipMMSI" not in json.loads(build_subscription("KEY", [((0, 0), (1, 1))]))


def test_validate_mmsi():
    from openc3_cosmos_maritime_events.ais_messages import validate_mmsi

    assert validate_mmsi([367000001, "538000001"]) == ["367000001", "538000001"]
    with pytest.raises(ValueError, match="nine digits"):
        validate_mmsi(["36700000A"])
    with pytest.raises(ValueError, match="at most 200"):
        validate_mmsi([str(100000000 + i) for i in range(201)])


@pytest.mark.parametrize(
    "ship_type, category",
    [
        (0, "UNKNOWN"),
        (20, "OTHER"),
        (30, "FISHING"),
        (31, "SPECIAL"),
        (35, "SPECIAL"),
        (36, "PLEASURE"),
        (37, "PLEASURE"),
        (40, "HIGH_SPEED"),
        (52, "SPECIAL"),
        (60, "PASSENGER"),
        (79, "CARGO"),
        (80, "TANKER"),
        (99, "OTHER"),
    ],
)
def test_ship_category(ship_type, category):
    assert ship_category(ship_type) == category


@pytest.mark.parametrize(
    "heading, cog, sog, expected",
    [
        # Stopped ships have no bearing even with a heading
        (90, 90.0, 0.4, 511),
        (90, 180.0, 10.0, 90),
        (511, 359.6, 10.0, 0),
        (511, 360.0, 10.0, 511),
        # Speed not available, course over ground can't be trusted but heading can
        (45, 180.0, 102.3, 45),
        (511, 180.0, 102.3, 511),
    ],
)
def test_bearing(heading, cog, sog, expected):
    assert bearing(heading, cog, sog) == expected
