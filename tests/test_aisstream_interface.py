import json

import pytest
from websockets.exceptions import ConnectionClosedOK

import openc3_cosmos_maritime_events.aisstream_interface as aisstream_interface
from openc3_cosmos_maritime_events.aisstream_interface import AisstreamInterface


CONFIRMATION = json.dumps({"MessageType": "SubscriptionConfirmation", "Message": {"CompressionEnabled": True}})
POSITION = json.dumps(
    {
        "MessageType": "PositionReport",
        "MetaData": {"MMSI": 367000001, "ShipName": "TEST", "time_utc": "2024-01-01 00:00:00 +0000 UTC"},
        "Message": {"PositionReport": {"UserID": 367000001, "Latitude": 33.7, "Longitude": -118.2}},
    }
)


class FakeWebSocket:
    def __init__(self, frames):
        # aisstream.io sends binary frames
        self.frames = [frame.encode() if isinstance(frame, str) else frame for frame in frames]
        self.sent = []
        self.closed = False
        self.timeouts = []

    def send(self, message):
        self.sent.append(json.loads(message))

    def recv(self, timeout=None):
        self.timeouts.append(timeout)
        if not self.frames:
            raise ConnectionClosedOK(None, None)
        frame = self.frames.pop(0)
        if isinstance(frame, Exception):
            raise frame
        return frame

    def close(self):
        self.closed = True


STATIC = json.dumps(
    {
        "MessageType": "ShipStaticData",
        "MetaData": {"MMSI": 367000001, "ShipName": "TEST", "time_utc": "2024-01-01 00:00:00 +0000 UTC"},
        "Message": {"ShipStaticData": {"UserID": 367000001, "Type": 70}},
    }
)


class FakeStore:
    def __init__(self):
        self.hashes = {}

    # Redis returns bytes
    def hgetall(self, key):
        return {k.encode(): v.encode() for k, v in self.hashes.get(key, {}).items()}

    def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[field] = value

    def hdel(self, key, field):
        del self.hashes[key][field]

    def get(self, key):
        value = self.hashes.get(key)
        return value.encode() if value is not None else None

    def set(self, key, value):
        self.hashes[key] = value

    def delete(self, key):
        self.hashes.pop(key, None)


@pytest.fixture
def store(monkeypatch):
    store = FakeStore()
    monkeypatch.setattr(aisstream_interface, "Store", store)
    monkeypatch.delenv("OPENC3_MICROSERVICE_NAME", raising=False)
    monkeypatch.delenv("OPENC3_SCOPE", raising=False)
    return store


@pytest.fixture
def interface(monkeypatch, store):
    interface = AisstreamInterface()
    interface.set_option("API_KEY", ["KEY"])
    interface.set_option("AOR", ["DEFAULT", "BOX", "33.4", "-118.6", "34.0", "-117.9"])
    interface.MIN_SUBSCRIPTION_INTERVAL = 0
    return interface


def use_frames(monkeypatch, frames):
    websocket = FakeWebSocket(frames)
    monkeypatch.setattr(aisstream_interface, "connect", lambda *args, **kwargs: websocket)
    return websocket


def test_connect_sends_subscription_and_reads(monkeypatch, interface):
    websocket = use_frames(monkeypatch, [CONFIRMATION, POSITION])
    interface.connect()
    assert websocket.sent == [
        {
            "APIKey": "KEY",
            "BoundingBoxes": [[[33.4, -118.6], [34.0, -117.9]]],
            "FilterMessageTypes": [
                "PositionReport",
                "StandardClassBPositionReport",
                "ExtendedClassBPositionReport",
                "ShipStaticData",
            ],
        }
    ]
    assert interface.compression_enabled is True
    data, _ = interface.read_interface()
    position = json.loads(data)
    assert position["mmsi"] == 367000001
    assert position["aor"] == "DEFAULT"
    # Closed connection reports lost
    assert interface.read_interface() == (None, None)


def test_messages_before_confirmation_are_kept(monkeypatch, interface):
    use_frames(monkeypatch, [POSITION, CONFIRMATION])
    interface.connect()
    data, _ = interface.read_interface()
    assert json.loads(data)["mmsi"] == 367000001


def test_missing_confirmation_times_out(monkeypatch, interface):
    use_frames(monkeypatch, [TimeoutError()])
    with pytest.raises(RuntimeError, match="timeout waiting for aisstream.io SubscriptionConfirmation"):
        interface.connect()


def test_closed_before_confirmation_raises(monkeypatch, interface):
    use_frames(monkeypatch, [])
    with pytest.raises(RuntimeError, match="closed the connection before confirming"):
        interface.connect()


def test_error_message_raises(monkeypatch, interface):
    use_frames(monkeypatch, [json.dumps({"error": "Api Key Is Not Valid"})])
    with pytest.raises(RuntimeError, match="Api Key Is Not Valid"):
        interface.connect()


def test_requires_api_key_and_aor(store):
    interface = AisstreamInterface()
    with pytest.raises(RuntimeError, match="API_KEY"):
        interface.connect()
    interface.set_option("API_KEY", ["KEY"])
    with pytest.raises(RuntimeError, match="at least one AOR"):
        interface.connect()


def test_reconnect_delay_backs_off_and_resets(monkeypatch, interface):
    monkeypatch.setattr(aisstream_interface.random, "uniform", lambda low, high: high)
    delays = []
    for _ in range(4):
        use_frames(monkeypatch, [TimeoutError()])
        with pytest.raises(RuntimeError):
            interface.connect()
        delays.append(interface.reconnect_delay)
    assert delays == [5.0, 10.0, 20.0, 40.0]

    interface.max_reconnect_delay = 30.0
    with pytest.raises(RuntimeError):
        interface.connect()
    assert interface.reconnect_delay == 30.0

    use_frames(monkeypatch, [CONFIRMATION, POSITION])
    interface.connect()
    interface.read_interface()
    assert interface.reconnect_attempts == 0
    assert interface.reconnect_delay == 5.0


def test_interface_cmd_replaces_subscription(monkeypatch, interface):
    websocket = use_frames(monkeypatch, [CONFIRMATION])
    interface.connect()
    interface.interface_cmd("AOR", "DEFAULT", "BOX", 1, 2, 3, 4, "BOX", 5, 6, 7, 8)
    assert websocket.sent[-1]["BoundingBoxes"] == [[[1, 2], [3, 4]], [[5, 6], [7, 8]]]
    interface.interface_cmd("MMSI", "367000001")
    assert websocket.sent[-1]["FiltersShipMMSI"] == ["367000001"]
    interface.interface_cmd("MMSI")
    assert "FiltersShipMMSI" not in websocket.sent[-1]
    with pytest.raises(ValueError, match="nine digits"):
        interface.interface_cmd("MMSI", "123")
    with pytest.raises(ValueError, match="lat1 lon1 lat2 lon2"):
        interface.interface_cmd("AOR", "DEFAULT", "BOX", 1, 2, 3, 4, 5, 6)
    with pytest.raises(ValueError, match="NAME then BOX or POLYGON"):
        interface.interface_cmd("AOR", "DEFAULT")


def test_details_hides_api_key(interface):
    details = interface.details()
    assert details["api_key"] == "Set"
    assert "API_KEY" not in details["options"]


def test_connected_and_disconnect(monkeypatch, interface):
    assert interface.connection_string() == "wss://stream.aisstream.io/v0/stream"
    assert not interface.connected()
    websocket = use_frames(monkeypatch, [CONFIRMATION])
    interface.connect()
    assert interface.connected()
    interface.disconnect()
    assert websocket.closed
    assert not interface.connected()
    # Disconnecting again is harmless
    interface.disconnect()


def test_subscription_updates_are_throttled(monkeypatch, interface):
    sleeps = []
    monkeypatch.setattr(aisstream_interface.time, "sleep", sleeps.append)
    # Monotonic time near 0, as on a host that just booted, must not delay the first subscription
    clock = [5.0]
    monkeypatch.setattr(aisstream_interface.time, "monotonic", lambda: clock[0])
    interface.MIN_SUBSCRIPTION_INTERVAL = 60.0
    use_frames(monkeypatch, [CONFIRMATION])
    interface.connect()
    assert sleeps == []
    clock[0] = 5.5
    interface.interface_cmd("AOR", "DEFAULT", "BOX", 1, 2, 3, 4)
    assert sleeps == [59.5]


def test_confirmation_deadline_already_passed(monkeypatch, interface):
    interface.CONFIRMATION_TIMEOUT = 0
    use_frames(monkeypatch, [CONFIRMATION])
    with pytest.raises(RuntimeError, match="timeout waiting for aisstream.io SubscriptionConfirmation"):
        interface.connect()


def test_confirmation_skips_invalid_and_dropped_messages(monkeypatch, interface):
    unknown = json.dumps({"MessageType": "SafetyBroadcastMessage", "Message": {"SafetyBroadcastMessage": {}}})
    disabled = json.dumps({"MessageType": "SubscriptionConfirmation", "Message": {"CompressionEnabled": False}})
    use_frames(monkeypatch, ["not json", unknown, disabled])
    interface.connect()
    assert interface.compression_enabled is False
    assert interface.pending == []


def test_read_skips_messages_without_data(monkeypatch, interface):
    unknown = json.dumps({"MessageType": "SafetyBroadcastMessage", "Message": {"SafetyBroadcastMessage": {}}})
    websocket = use_frames(monkeypatch, [CONFIRMATION])
    interface.connect()
    # Text frames are accepted as well as binary ones
    websocket.frames = [CONFIRMATION, "not json", unknown, POSITION, POSITION]
    data, _ = interface.read_interface()
    assert json.loads(data)["mmsi"] == 367000001
    assert interface.reconnect_attempts == 0
    delay = interface.reconnect_delay
    data, _ = interface.read_interface()
    assert json.loads(data)["mmsi"] == 367000001
    assert interface.reconnect_delay == delay


def test_read_without_connection(interface):
    assert interface.read_interface() == (None, None)


def test_write_not_supported(interface):
    with pytest.raises(RuntimeError, match="does not support commands"):
        interface.write_interface(b"")


def test_set_option_mmsi_and_max_reconnect_delay(interface):
    interface.set_option("MMSI", ["367000001"])
    interface.set_option("MMSI", ["538000001", "259000420"])
    assert interface.mmsi_filter == ["367000001", "538000001", "259000420"]
    interface.set_option("MAX_RECONNECT_DELAY", ["60"])
    assert interface.max_reconnect_delay == 60.0
    # Options this interface doesn't use are left to Interface
    interface.set_option("OTHER", ["VALUE"])
    assert interface.options["OTHER"] == ["VALUE"]


def test_interface_cmd_while_disconnected(interface):
    interface.interface_cmd("AOR", "DEFAULT", "BOX", 1, 2, 3, 4)
    assert interface._subscription_boxes() == [((1.0, 2.0), (3.0, 4.0))]
    # Unknown commands are ignored
    interface.interface_cmd("UNKNOWN", 1)
    assert interface._subscription_boxes() == [((1.0, 2.0), (3.0, 4.0))]


def test_details_without_api_key():
    assert AisstreamInterface().details()["api_key"] == "Not Set"


def test_position_gets_ship_type_from_static(monkeypatch, interface, store):
    websocket = use_frames(monkeypatch, [CONFIRMATION])
    interface.connect()
    websocket.frames = [POSITION, STATIC, POSITION]
    data, _ = interface.read_interface()
    assert json.loads(data)["ship_category"] == "UNKNOWN"
    data, _ = interface.read_interface()
    assert json.loads(data)["ship_category"] == "CARGO"
    data, _ = interface.read_interface()
    position = json.loads(data)
    assert position["ship_type"] == 70
    assert position["ship_category"] == "CARGO"
    assert json.loads(store.hashes["DEFAULT__AisstreamInterface__ships"]["367000001"]) == {
        "ship_type": 70,
        "call_sign": "",
        "imo": 0,
        "destination": "",
        "draught": 0.0,
        "length": 0,
        "beam": 0,
        "eta": "00-00 24:60",
    }


def test_ships_survive_restart(monkeypatch, interface, store):
    monkeypatch.setenv("OPENC3_MICROSERVICE_NAME", "OTHER__INTERFACE__AIS_INT")
    interface.name = "AIS_INT"
    store.hset("OTHER__AIS_INT__ships", "367000001", json.dumps({"ship_type": 80, "destination": "FUJAIRAH"}))
    use_frames(monkeypatch, [CONFIRMATION, POSITION])
    interface.connect()
    data, _ = interface.read_interface()
    position = json.loads(data)
    assert position["ship_category"] == "TANKER"
    assert position["destination"] == "FUJAIRAH"
    # Fields the stored ship doesn't have use the defaults
    assert position["call_sign"] == ""


def test_redis_key_falls_back_to_scope(monkeypatch, interface):
    monkeypatch.setenv("OPENC3_SCOPE", "OTHER")
    assert interface._redis_key("ships") == "OTHER__AisstreamInterface__ships"


def test_static_without_ship_type_keeps_known_type(monkeypatch, interface, store):
    unknown_type = STATIC.replace('"Type": 70', '"Type": 0')
    websocket = use_frames(monkeypatch, [CONFIRMATION])
    interface.connect()
    websocket.frames = [STATIC, STATIC, unknown_type, POSITION]
    for _ in range(3):
        interface.read_interface()
    store.hashes.clear()
    data, _ = interface.read_interface()
    assert json.loads(data)["ship_type"] == 70
    # Repeated and unknown types aren't written again
    assert store.hashes == {}


def test_position_gets_voyage_data_from_static(monkeypatch, interface, store):
    voyage = json.dumps(
        {
            "MessageType": "ShipStaticData",
            "MetaData": {"MMSI": 367000001, "time_utc": "2024-01-01 00:00:00 +0000 UTC"},
            "Message": {
                "ShipStaticData": {
                    "UserID": 367000001,
                    "Type": 80,
                    "CallSign": "WDA1234",
                    "ImoNumber": 9811000,
                    "Destination": "FUJAIRAH@@@",
                    "MaximumStaticDraught": 12.5,
                    "Dimension": {"A": 200, "B": 50, "C": 20, "D": 20},
                    "Eta": {"Month": 3, "Day": 4, "Hour": 5, "Minute": 6},
                }
            },
        }
    )
    use_frames(monkeypatch, [CONFIRMATION, voyage, POSITION])
    interface.connect()
    interface.read_interface()
    data, _ = interface.read_interface()
    position = json.loads(data)
    assert {key: position[key] for key in ("ship_category", "call_sign", "imo", "destination", "draught")} == {
        "ship_category": "TANKER",
        "call_sign": "WDA1234",
        "imo": 9811000,
        "destination": "FUJAIRAH",
        "draught": 12.5,
    }
    assert (position["length"], position["beam"], position["eta"]) == (250, 40, "03-04 05:06")


# Inside the Persian Gulf, so inside CENTCOM
GULF_POSITION = POSITION.replace('"Latitude": 33.7, "Longitude": -118.2', '"Latitude": 26.5, "Longitude": 56.3')
# Inside the box around CENTCOM but in the Mediterranean off Greece, so outside CENTCOM itself
GREECE_POSITION = POSITION.replace('"Latitude": 33.7, "Longitude": -118.2', '"Latitude": 37.0, "Longitude": 25.0')


def test_polygon_aor_drops_positions_outside_it(monkeypatch, interface, store):
    interface.interface_cmd("ACTIVE_AOR", "CENTCOM")
    websocket = use_frames(monkeypatch, [CONFIRMATION])
    interface.connect()
    # Subscribed to the box around the polygon
    assert len(websocket.sent[0]["BoundingBoxes"]) == 1
    websocket.frames = [GREECE_POSITION, POSITION, GULF_POSITION]
    data, _ = interface.read_interface()
    assert json.loads(data)["aor"] == "CENTCOM"


def test_first_active_aor_is_tagged(monkeypatch, interface, store):
    interface.interface_cmd("AOR", "HORMUZ", "BOX", 24.5, 54.5, 27.5, 58.0)
    interface.interface_cmd("ACTIVE_AOR", "HORMUZ", "CENTCOM")
    use_frames(monkeypatch, [CONFIRMATION, GULF_POSITION, STATIC])
    interface.connect()
    data, _ = interface.read_interface()
    assert json.loads(data)["aor"] == "HORMUZ"
    # STATIC has no position so isn't filtered by AOR
    data, _ = interface.read_interface()
    assert json.loads(data)["msg_type"] == "STATIC"


def test_aors_survive_restart(monkeypatch, interface, store):
    monkeypatch.setenv("OPENC3_MICROSERVICE_NAME", "OTHER__INTERFACE__AIS_INT")
    interface.name = "AIS_INT"
    interface.interface_cmd("AOR", "hormuz", "box", 24.5, 54.5, 27.5, 58.0)
    interface.interface_cmd("ACTIVE_AOR", "HORMUZ", "CENTCOM")
    assert json.loads(store.hashes["OTHER__AIS_INT__aors"]["HORMUZ"]) == ["BOX", 24.5, 54.5, 27.5, 58.0]
    assert json.loads(store.hashes["OTHER__AIS_INT__active_aors"]) == {"names": ["HORMUZ", "CENTCOM"], "option": None}

    restarted = AisstreamInterface()
    restarted.name = "AIS_INT"
    restarted.set_option("API_KEY", ["KEY"])
    restarted.set_option("AOR", ["DEFAULT", "BOX", "33.4", "-118.6", "34.0", "-117.9"])
    use_frames(monkeypatch, [CONFIRMATION])
    restarted.connect()
    assert restarted.details()["active_aors"] == ["HORMUZ", "CENTCOM"]
    assert restarted.details()["aors"] == {
        "DEFAULT": ["BOX", 33.4, -118.6, 34.0, -117.9],
        "HORMUZ": ["BOX", 24.5, 54.5, 27.5, 58.0],
    }


def test_active_aor_defaults_to_every_aor(interface, store):
    interface.interface_cmd("AOR", "HORMUZ", "BOX", 24.5, 54.5, 27.5, 58.0)
    interface.interface_cmd("ACTIVE_AOR", "HORMUZ")
    assert interface.details()["active_aors"] == ["HORMUZ"]
    interface.interface_cmd("ACTIVE_AOR")
    assert interface.details()["active_aors"] == ["DEFAULT", "HORMUZ"]
    # Every AOR is kept too, so it still overrides the ACTIVE_AOR option after a restart
    assert json.loads(store.hashes["DEFAULT__AisstreamInterface__active_aors"]) == {"names": None, "option": None}
    with pytest.raises(ValueError, match="Unknown AOR 'NOWHERE'"):
        interface.interface_cmd("ACTIVE_AOR", "NOWHERE")


def test_delete_aor(interface, store):
    interface.interface_cmd("AOR", "HORMUZ", "BOX", 24.5, 54.5, 27.5, 58.0)
    interface.interface_cmd("ACTIVE_AOR", "HORMUZ", "DEFAULT")
    interface.interface_cmd("DELETE_AOR", "HORMUZ")
    assert store.hashes["DEFAULT__AisstreamInterface__aors"] == {}
    # The deleted AOR stops being active
    assert interface.details()["active_aors"] == ["DEFAULT"]
    with pytest.raises(ValueError, match="AOR option in plugin.txt"):
        interface.interface_cmd("DELETE_AOR", "DEFAULT")
    with pytest.raises(ValueError, match="Unknown AOR ''"):
        interface.interface_cmd("DELETE_AOR")


def test_no_active_aors_warns(monkeypatch, interface, store):
    warnings = []

    class FakeLogger:
        warn = staticmethod(warnings.append)

    monkeypatch.setattr(aisstream_interface, "Logger", FakeLogger)
    interface.interface_cmd("AOR", "HORMUZ", "BOX", 24.5, 54.5, 27.5, 58.0)
    interface.interface_cmd("ACTIVE_AOR", "HORMUZ")
    interface.interface_cmd("DELETE_AOR", "HORMUZ")
    assert warnings == ["AisstreamInterface: no active AORs, aisstream.io won't send any ships"]


def test_changed_active_aor_option_replaces_interface_cmd(monkeypatch, interface, store):
    interface.set_option("ACTIVE_AOR", ["DEFAULT"])
    interface.interface_cmd("ACTIVE_AOR", "CENTCOM")

    # Restarted with the same option keeps CENTCOM
    same = AisstreamInterface()
    same.set_option("AOR", ["DEFAULT", "BOX", "33.4", "-118.6", "34.0", "-117.9"])
    same.set_option("ACTIVE_AOR", ["DEFAULT"])
    same._load_aor_state()
    assert same.details()["active_aors"] == ["CENTCOM"]

    # Reinstalled with active_aors WORLD uses WORLD and forgets CENTCOM
    reinstalled = AisstreamInterface()
    reinstalled.set_option("AOR", ["DEFAULT", "BOX", "33.4", "-118.6", "34.0", "-117.9"])
    reinstalled.set_option("ACTIVE_AOR", ["WORLD"])
    reinstalled._load_aor_state()
    assert reinstalled.details()["active_aors"] == ["WORLD"]
    assert "DEFAULT__AisstreamInterface__active_aors" not in store.hashes


def test_old_active_aors_format_is_dropped(interface, store):
    store.set("DEFAULT__AisstreamInterface__active_aors", json.dumps(["CENTCOM"]))
    interface._load_aor_state()
    assert interface.details()["active_aors"] == ["DEFAULT"]


def test_world_is_tagged_with_the_dod_aor(monkeypatch, interface, store):
    interface.interface_cmd("ACTIVE_AOR", "WORLD")
    use_frames(monkeypatch, [CONFIRMATION, GULF_POSITION, POSITION])
    interface.connect()
    assert [json.loads(interface.read_interface()[0])["aor"] for _ in range(2)] == ["CENTCOM", "NORTHCOM"]


def test_active_aors_are_tagged_before_dod_aors(monkeypatch, interface, store):
    interface.interface_cmd("AOR", "HORMUZ", "BOX", 24.5, 54.5, 27.5, 58.0)
    interface.interface_cmd("ACTIVE_AOR", "HORMUZ", "WORLD")
    use_frames(monkeypatch, [CONFIRMATION, GULF_POSITION, POSITION])
    interface.connect()
    assert [json.loads(interface.read_interface()[0])["aor"] for _ in range(2)] == ["HORMUZ", "NORTHCOM"]


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(aisstream_interface.time, "monotonic", clock)
    return clock


def read_packet(interface):
    data, _ = interface.read_interface()
    return json.loads(data) if data is not None else None


def test_summary_is_sent_every_interval(monkeypatch, interface, clock):
    websocket = use_frames(monkeypatch, [CONFIRMATION])
    interface.connect()
    websocket.frames = [POSITION.encode()]
    assert read_packet(interface)["msg_type"] == "POSITION"
    # recv waits no longer than until the next summary
    assert websocket.timeouts[-1] == 10.0
    clock.now += 10.0
    summary = read_packet(interface)
    assert summary["msg_type"] == "SUMMARY"
    assert summary["ships"] == 1
    assert summary["northcom"] == 1
    assert summary["message_rate"] == 0.1
    assert read_packet(interface)["msg_type"] == "WATCH"
    # Waiting for a message times out when the next summary is due
    recv = websocket.recv

    def recv_until_summary(timeout=None):
        websocket.recv = recv
        clock.now += timeout
        raise TimeoutError

    websocket.recv = recv_until_summary
    assert read_packet(interface)["msg_type"] == "SUMMARY"
    assert read_packet(interface)["msg_type"] == "WATCH"
    assert read_packet(interface) is None


def test_recv_timeout_when_summary_is_overdue(monkeypatch, interface, clock):
    use_frames(monkeypatch, [CONFIRMATION])
    interface.connect()
    clock.now += 60.0
    assert interface._recv_timeout() == 0.0


def test_summary_interval_zero_disables_summary(monkeypatch, interface, clock):
    interface.set_option("SUMMARY_INTERVAL", ["0"])
    interface.set_option("SHIP_TIMEOUT", ["60"])
    assert interface.fleet.timeout == 60.0
    websocket = use_frames(monkeypatch, [CONFIRMATION])
    interface.connect()
    clock.now += 100.0
    websocket.frames = [POSITION.encode()]
    assert read_packet(interface)["msg_type"] == "POSITION"
    assert websocket.timeouts[-1] is None
    assert read_packet(interface) is None
    details = interface.details()
    assert details["summary_interval"] == 0.0
    assert details["ship_timeout"] == 60.0
    assert details["watch"] == []


def test_watched_ship_sends_watch_after_its_position(monkeypatch, interface, store, clock):
    interface.set_option("WATCH", ["367000001"])
    interface.set_option("WATCH", ["538000001"])
    assert interface.watchlist.mmsi == ["367000001", "538000001"]
    websocket = use_frames(monkeypatch, [CONFIRMATION])
    interface.connect()
    websocket.frames = [POSITION.encode()]
    assert read_packet(interface)["msg_type"] == "POSITION"
    watch = read_packet(interface)
    assert watch["msg_type"] == "WATCH"
    assert watch["watch_1_mmsi"] == 367000001
    assert watch["watch_1_ship_name"] == "TEST"
    assert watch["watch_1_age"] == 0
    assert watch["watch_2_mmsi"] == 538000001
    assert watch["watch_2_age"] == -1
    assert interface.details()["watch"] == ["367000001", "538000001"]


def test_bad_watch_option_raises(interface):
    with pytest.raises(ValueError, match="nine digits"):
        interface.set_option("WATCH", ["123"])


def test_interface_cmd_watch_survives_restart(monkeypatch, interface, store, clock):
    interface.set_option("WATCH", ["367000001"])
    interface.interface_cmd("WATCH", "538000001", 259000420)
    # Sent straight away so screens show the new ships
    watch = read_packet(interface)
    assert watch["watch_1_mmsi"] == 538000001
    assert watch["watch_2_mmsi"] == 259000420
    assert interface.watchlist.mmsi == ["538000001", "259000420"]

    restarted = AisstreamInterface()
    restarted.set_option("API_KEY", ["KEY"])
    restarted.set_option("AOR", ["DEFAULT", "BOX", "33.4", "-118.6", "34.0", "-117.9"])
    restarted.set_option("WATCH", ["367000001"])
    use_frames(monkeypatch, [CONFIRMATION])
    restarted.connect()
    assert restarted.watchlist.mmsi == ["538000001", "259000420"]

    interface.interface_cmd("WATCH")
    assert interface.watchlist.mmsi == []


def test_changed_watch_option_replaces_interface_cmd(monkeypatch, interface, store, clock):
    interface.interface_cmd("WATCH", "538000001")
    restarted = AisstreamInterface()
    restarted.set_option("API_KEY", ["KEY"])
    restarted.set_option("AOR", ["DEFAULT", "BOX", "33.4", "-118.6", "34.0", "-117.9"])
    restarted.set_option("WATCH", ["367000001"])
    use_frames(monkeypatch, [CONFIRMATION])
    restarted.connect()
    assert restarted.watchlist.mmsi == ["367000001"]
    assert store.get(restarted._redis_key("watch")) is None


def test_watch_fills_in_known_voyage_data(monkeypatch, interface, store, clock):
    websocket = use_frames(monkeypatch, [CONFIRMATION])
    interface.connect()
    websocket.frames = [STATIC.encode()]
    assert read_packet(interface)["msg_type"] == "STATIC"
    interface.interface_cmd("WATCH", "367000001")
    assert read_packet(interface)["watch_1_ship_category"] == "CARGO"
