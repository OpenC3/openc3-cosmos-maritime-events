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


@pytest.fixture
def interface(monkeypatch):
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
