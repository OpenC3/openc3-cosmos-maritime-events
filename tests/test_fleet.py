import pytest

from openc3_cosmos_maritime_events.fleet import (
    AGE_NOT_SEEN,
    COMPASS_NOT_AVAILABLE,
    WATCH_SLOTS,
    Fleet,
    Watchlist,
    compass,
)


def position(mmsi=367000001, **fields):
    return {
        "msg_type": "POSITION",
        "mmsi": mmsi,
        "ship_name": "TEST",
        "time": 1704067200.0,
        "ais_class": "A",
        "latitude": 33.7,
        "longitude": -118.2,
        "sog": 12.0,
        "cog": 90.0,
        "heading": 90,
        "bearing": 90,
        "nav_status": 0,
        "ship_type": 70,
        "ship_category": "CARGO",
        "aor": "DEFAULT",
        "call_sign": "",
        "imo": 0,
        "destination": "USLGB",
        "draught": 0.0,
        "length": 0,
        "beam": 0,
        "eta": "01-02 03:04",
        **fields,
    }


def static(mmsi=367000001, **fields):
    return {
        "msg_type": "STATIC",
        "mmsi": mmsi,
        "ship_name": "RENAMED",
        "time": 1704067200.0,
        "call_sign": "",
        "imo": 0,
        "ship_type": 80,
        "ship_category": "TANKER",
        "destination": "SGSIN",
        "draught": 0.0,
        "length": 0,
        "beam": 0,
        "eta": "05-06 07:08",
        **fields,
    }


@pytest.mark.parametrize(
    "bearing, expected",
    [(0, 0), (11, 0), (12, 1), (90, 4), (180, 8), (345, 15), (354, 0), (511, COMPASS_NOT_AVAILABLE)],
)
def test_compass(bearing, expected):
    assert compass(bearing) == expected


def test_summary_counts_ships():
    fleet = Fleet()
    fleet.update(position(367000001), 0.0)
    # Stopped at anchor in the Strait of Hormuz
    fleet.update(position(367000002, ais_class="B", sog=0.1, nav_status=1, latitude=26.0, longitude=56.0), 0.0)
    fleet.update(position(367000003, sog=102.3, nav_status=5, ship_category="UNKNOWN"), 0.0)
    # A second report from the same ship counts it once, with its latest state
    fleet.update(position(367000001, ship_category="TANKER"), 0.0)
    fleet.update(static(367000004), 0.0)
    summary = fleet.summary(5.0, 5.0, 1704067200.0)
    assert summary["msg_type"] == "SUMMARY"
    assert summary["time"] == 1704067200.0
    assert summary["ships"] == 3
    assert summary["class_a"] == 2
    assert summary["class_b"] == 1
    # 102.3 is speed not available
    assert summary["under_way"] == 1
    assert summary["stopped"] == 2
    assert summary["at_anchor"] == 1
    assert summary["moored"] == 1
    assert summary["message_rate"] == 1.0
    assert summary["tanker"] == 1
    assert summary["cargo"] == 1
    assert summary["unknown"] == 1
    assert summary["pleasure"] == 0
    assert summary["northcom"] == 2
    assert summary["centcom"] == 1
    assert summary["eucom"] == 0


def test_summary_forgets_old_ships_and_resets_rate():
    fleet = Fleet(timeout=60.0)
    fleet.update(position(367000001), 0.0)
    fleet.update(position(367000002), 30.0)
    summary = fleet.summary(70.0, 0.0, 0.0)
    assert summary["ships"] == 1
    # No time since the last summary
    assert summary["message_rate"] == 0.0
    assert fleet.summary(80.0, 10.0, 0.0)["message_rate"] == 0.0


def test_watchlist_reports_ships_in_their_slots():
    watchlist = Watchlist()
    watchlist.set(["367000001", 367000002], {})
    assert watchlist.mmsi == ["367000001", "367000002"]
    assert watchlist.update(position(367000002, bearing=180), 100.0)
    assert not watchlist.update(position(367000009), 100.0)
    packet = watchlist.packet(130.0, 1704067200.0)
    assert packet["msg_type"] == "WATCH"
    assert packet["time"] == 1704067200.0
    assert packet["watch_1_mmsi"] == 367000001
    assert packet["watch_1_age"] == AGE_NOT_SEEN
    assert packet["watch_1_compass"] == COMPASS_NOT_AVAILABLE
    assert packet["watch_2_mmsi"] == 367000002
    assert packet["watch_2_ship_name"] == "TEST"
    assert packet["watch_2_latitude"] == 33.7
    assert packet["watch_2_aor"] == "DEFAULT"
    assert packet["watch_2_compass"] == 8
    assert packet["watch_2_age"] == 30
    assert packet[f"watch_{WATCH_SLOTS}_mmsi"] == 0
    assert "watch_1_seen" not in packet


def test_watchlist_static_updates_voyage_but_not_position():
    watchlist = Watchlist()
    watchlist.set(["367000001"], {})
    watchlist.update(position(), 100.0)
    watchlist.update(static(), 200.0)
    # An empty name doesn't replace a known one
    watchlist.update(static(ship_name=""), 200.0)
    packet = watchlist.packet(200.0, 0.0)
    assert packet["watch_1_ship_name"] == "RENAMED"
    assert packet["watch_1_ship_category"] == "TANKER"
    assert packet["watch_1_destination"] == "SGSIN"
    assert packet["watch_1_eta"] == "05-06 07:08"
    assert packet["watch_1_latitude"] == 33.7
    assert packet["watch_1_age"] == 100


def test_watchlist_set_keeps_positions_and_fills_in_known_voyage():
    watchlist = Watchlist()
    watchlist.set(["367000001"], {})
    watchlist.update(position(), 100.0)
    known = {367000002: {"ship_type": 60, "destination": "USSFO", "eta": "09-10 11:12"}}
    watchlist.set(["367000002", "367000001"], known)
    packet = watchlist.packet(100.0, 0.0)
    assert packet["watch_1_ship_category"] == "PASSENGER"
    assert packet["watch_1_destination"] == "USSFO"
    assert packet["watch_2_latitude"] == 33.7
    watchlist.set([], {})
    assert watchlist.mmsi == []


def test_watchlist_rejects_bad_mmsi_and_too_many():
    watchlist = Watchlist()
    with pytest.raises(ValueError, match="nine digits"):
        watchlist.set(["123"], {})
    with pytest.raises(ValueError, match=f"at most {WATCH_SLOTS}"):
        watchlist.set([str(367000001 + i) for i in range(WATCH_SLOTS + 1)], {})
