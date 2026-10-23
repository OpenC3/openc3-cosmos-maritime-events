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

    def send(self, message):
        self.sent.append(json.loads(message))

    def recv(self, timeout=None):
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
    interface.set_option("BOUNDING_BOX", ["33.4", "-118.6", "34.0", "-117.9"])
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
    assert json.loads(data)["mmsi"] == 367000001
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


def test_requires_api_key_and_bounding_box():
    interface = AisstreamInterface()
    with pytest.raises(RuntimeError, match="API_KEY"):
        interface.connect()
    interface.set_option("API_KEY", ["KEY"])
    with pytest.raises(RuntimeError, match="BOUNDING_BOX"):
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
    interface.interface_cmd("BOUNDING_BOX", 1, 2, 3, 4, 5, 6, 7, 8)
    assert websocket.sent[-1]["BoundingBoxes"] == [[[1, 2], [3, 4]], [[5, 6], [7, 8]]]
    interface.interface_cmd("MMSI", "367000001")
    assert websocket.sent[-1]["FiltersShipMMSI"] == ["367000001"]
    interface.interface_cmd("MMSI")
    assert "FiltersShipMMSI" not in websocket.sent[-1]
    with pytest.raises(ValueError, match="nine digits"):
        interface.interface_cmd("MMSI", "123")
    with pytest.raises(ValueError, match="lat1 lon1 lat2 lon2"):
        interface.interface_cmd("BOUNDING_BOX", 1, 2, 3)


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
    interface.MIN_SUBSCRIPTION_INTERVAL = 60.0
    use_frames(monkeypatch, [CONFIRMATION])
    interface.connect()
    assert sleeps == []
    interface.interface_cmd("BOUNDING_BOX", 1, 2, 3, 4)
    assert len(sleeps) == 1
    assert 0 < sleeps[0] <= 60.0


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
    interface.interface_cmd("BOUNDING_BOX", 1, 2, 3, 4)
    assert interface.bounding_boxes == [((1.0, 2.0), (3.0, 4.0))]
    # Unknown commands are ignored
    interface.interface_cmd("UNKNOWN", 1)
    assert interface.bounding_boxes == [((1.0, 2.0), (3.0, 4.0))]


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
    assert store.hashes == {"DEFAULT__AisstreamInterface__ship_types": {"367000001": "70"}}


def test_ship_types_survive_restart(monkeypatch, interface, store):
    monkeypatch.setenv("OPENC3_MICROSERVICE_NAME", "OTHER__INTERFACE__AIS_INT")
    interface.name = "AIS_INT"
    store.hset("OTHER__AIS_INT__ship_types", "367000001", "80")
    use_frames(monkeypatch, [CONFIRMATION, POSITION])
    interface.connect()
    data, _ = interface.read_interface()
    assert json.loads(data)["ship_category"] == "TANKER"


def test_ship_types_key_falls_back_to_scope(monkeypatch, interface):
    monkeypatch.setenv("OPENC3_SCOPE", "OTHER")
    assert interface._ship_types_key() == "OTHER__AisstreamInterface__ship_types"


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
