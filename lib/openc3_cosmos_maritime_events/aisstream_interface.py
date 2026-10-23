# Receives ship AIS data from the aisstream.io WebSocket API.
# See https://aisstream.io/documentation
#
# Get a free API key at https://aisstream.io (sign in with GitHub) and store it
# in Admin Console -> Secrets as AISSTREAM_API_KEY. plugin.txt passes it to this
# interface as the API_KEY option.
#
# aisstream.io allows 3 subscribed connections per account and 3 open
# connections per IP, so don't install this plugin more times than that with
# the same key.

import json
import os
import random
import threading
import time

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from openc3.interfaces.interface import Interface
from openc3.utilities.logger import Logger
from openc3.utilities.store import Store
from openc3_cosmos_maritime_events.ais_messages import build_subscription, normalize, ship_category, validate_mmsi


class AisstreamInterface(Interface):
    # aisstream.io closes the connection if the subscription isn't sent within
    # 3 seconds and sends nothing back for an invalid one, so give up waiting
    # for the SubscriptionConfirmation after this many seconds
    CONFIRMATION_TIMEOUT = 10.0
    # aisstream.io closes connections that update their subscription more often than this
    MIN_SUBSCRIPTION_INTERVAL = 1.0

    # @param url [String] aisstream.io WebSocket URL
    def __init__(self, url="wss://stream.aisstream.io/v0/stream"):
        super().__init__()
        self.url = url
        self.api_key = None
        self.bounding_boxes = []
        self.mmsi_filter = []
        self.max_reconnect_delay = 300.0
        self.websocket = None
        self.compression_enabled = None
        self.pending = []
        self.subscription_mutex = threading.Lock()
        self.last_subscription_time = 0.0
        self.base_reconnect_delay = None
        self.reconnect_attempts = 0
        # MMSI to AIS ship type from STATIC messages, so POSITION packets can carry the ship type.
        # Kept in Redis as well since a ship only sends static data every 6 minutes.
        self.ship_types = {}
        self.ship_types_loaded = False

    def connection_string(self):
        return self.url

    def connect(self):
        if not self.api_key:
            raise RuntimeError("AisstreamInterface requires the API_KEY option (see the AISSTREAM_API_KEY secret)")
        if not self.bounding_boxes:
            raise RuntimeError("AisstreamInterface requires at least one BOUNDING_BOX option")

        # aisstream.io asks clients to reconnect with exponential backoff and
        # jitter. The interface microservice sleeps for reconnect_delay after
        # every disconnect, so set the delay to use if this attempt fails.
        # It is reset once data arrives.
        if self.base_reconnect_delay is None:
            self.base_reconnect_delay = self.reconnect_delay
        self.reconnect_attempts += 1
        self.reconnect_delay = self._backoff_delay(self.reconnect_attempts)

        self.pending = []
        if not self.ship_types_loaded:
            for mmsi, ship_type in Store.hgetall(self._ship_types_key()).items():
                self.ship_types[int(mmsi)] = int(ship_type)
            self.ship_types_loaded = True
        # permessage-deflate avoids the bandwidth limits aisstream.io applies to uncompressed connections
        self.websocket = connect(self.url, open_timeout=self.CONFIRMATION_TIMEOUT, compression="deflate")
        self._send_subscription(self.websocket)
        self._wait_for_confirmation(self.websocket)
        super().connect()

    def _ship_types_key(self):
        # The interface microservice is named SCOPE__INTERFACE__NAME
        microservice_name = os.environ.get("OPENC3_MICROSERVICE_NAME")
        scope = microservice_name.split("__")[0] if microservice_name else os.environ.get("OPENC3_SCOPE", "DEFAULT")
        return f"{scope}__{self.name}__ship_types"

    def _add_ship_type(self, normalized):
        mmsi = normalized["mmsi"]
        if normalized["msg_type"] == "STATIC":
            ship_type = normalized["ship_type"]
            # 0 is not available, keep the type the ship reported before
            if ship_type and self.ship_types.get(mmsi) != ship_type:
                self.ship_types[mmsi] = ship_type
                Store.hset(self._ship_types_key(), str(mmsi), str(ship_type))
        else:
            ship_type = self.ship_types.get(mmsi, 0)
            normalized["ship_type"] = ship_type
            normalized["ship_category"] = ship_category(ship_type)

    def _backoff_delay(self, attempts):
        delay = min(self.max_reconnect_delay, self.base_reconnect_delay * (2 ** (attempts - 1)))
        # Equal jitter: somewhere between half and all of the backoff delay
        return delay / 2 + random.uniform(0, delay / 2)

    def _send_subscription(self, websocket):
        with self.subscription_mutex:
            wait = self.MIN_SUBSCRIPTION_INTERVAL - (time.monotonic() - self.last_subscription_time)
            if wait > 0:
                time.sleep(wait)
            # A str is sent as a single, unfragmented text frame
            websocket.send(build_subscription(self.api_key, self.bounding_boxes, self.mmsi_filter))
            self.last_subscription_time = time.monotonic()

    def _wait_for_confirmation(self, websocket):
        deadline = time.monotonic() + self.CONFIRMATION_TIMEOUT
        while True:
            remaining = deadline - time.monotonic()
            try:
                if remaining <= 0:
                    raise TimeoutError
                message = self._decode(websocket.recv(timeout=remaining))
            except TimeoutError:
                raise RuntimeError(
                    "timeout waiting for aisstream.io SubscriptionConfirmation, check the API key and BOUNDING_BOX"
                ) from None
            except ConnectionClosed as error:
                # aisstream.io closes the connection for an invalid key or too many connections
                raise RuntimeError(
                    f"aisstream.io closed the connection before confirming the subscription ({error}), "
                    "check the API key and that no more than 3 connections use it"
                ) from error
            if message is None:
                continue
            if message.get("MessageType") == "SubscriptionConfirmation":
                self.compression_enabled = message.get("Message", {}).get("CompressionEnabled")
                if not self.compression_enabled:
                    Logger.warn(f"{self.name}: aisstream.io compression is disabled, messages may be dropped")
                return
            # Keep anything that arrives before the confirmation, normalize raises on an error message
            normalized = normalize(message)
            if normalized is not None:
                self.pending.append(normalized)

    def _decode(self, frame):
        # aisstream.io sends binary frames containing UTF-8 JSON
        if isinstance(frame, bytes):
            frame = frame.decode("utf-8")
        try:
            return json.loads(frame)
        except json.JSONDecodeError:
            Logger.warn(f"{self.name}: dropping invalid JSON from aisstream.io")
            return None

    def connected(self):
        return self.websocket is not None

    def disconnect(self):
        if self.websocket:
            self.websocket.close()
            self.websocket = None
        super().disconnect()

    def read_interface(self):
        while True:
            if self.pending:
                normalized = self.pending.pop(0)
            else:
                websocket = self.websocket
                if websocket is None:
                    return (None, None)
                try:
                    message = self._decode(websocket.recv())
                except ConnectionClosed as error:
                    Logger.warn(f"{self.name}: aisstream.io connection closed: {error}")
                    return (None, None)
                if message is None or message.get("MessageType") == "SubscriptionConfirmation":
                    continue
                normalized = normalize(message)
                if normalized is None:
                    continue
            if self.reconnect_attempts:
                self.reconnect_attempts = 0
                self.reconnect_delay = self._backoff_delay(1)
            self._add_ship_type(normalized)
            data = json.dumps(normalized).encode()
            self.read_interface_base(data, None)
            return (data, None)

    def write_interface(self, data, extra=None):
        raise RuntimeError("AisstreamInterface does not support commands")

    # Supported Options
    # API_KEY - aisstream.io API key, normally set through SECRET
    # BOUNDING_BOX - lat1 lon1 lat2 lon2 corners of an area to receive, may be given multiple times
    # MMSI - one or more nine digit MMSI to receive (200 max), may be given multiple times
    # MAX_RECONNECT_DELAY - longest delay in seconds between reconnect attempts (default 300)
    # (see Interface#set_option)
    def set_option(self, option_name, option_values):
        super().set_option(option_name, option_values)
        match option_name.upper():
            case "API_KEY":
                self.api_key = option_values[0]
            case "BOUNDING_BOX":
                self.bounding_boxes.extend(self._parse_bounding_boxes(option_values[0:4]))
            case "MMSI":
                self.mmsi_filter = validate_mmsi(self.mmsi_filter + list(option_values))
            case "MAX_RECONNECT_DELAY":
                self.max_reconnect_delay = float(option_values[0])

    @staticmethod
    def _parse_bounding_boxes(values):
        if len(values) == 0 or len(values) % 4 != 0:
            raise ValueError(f"BOUNDING_BOX requires lat1 lon1 lat2 lon2 for each box, got {values}")
        values = [float(value) for value in values]
        return [((values[i], values[i + 1]), (values[i + 2], values[i + 3])) for i in range(0, len(values), 4)]

    # Replaces the active subscription while connected, for example from a script:
    #   interface_cmd("AIS_INT", "BOUNDING_BOX", 33.4, -118.6, 34.0, -117.9)
    #   interface_cmd("AIS_INT", "MMSI", "367000001", "538000001")
    #   interface_cmd("AIS_INT", "MMSI")  # Clear the MMSI filter
    # BOUNDING_BOX takes four values per box and replaces every box.
    # Changes are lost when the plugin is reinstalled, edit the plugin variables for that.
    def interface_cmd(self, cmd_name, *cmd_args):
        super().interface_cmd(cmd_name, *cmd_args)
        match cmd_name.upper():
            case "BOUNDING_BOX":
                self.bounding_boxes = self._parse_bounding_boxes(cmd_args)
            case "MMSI":
                self.mmsi_filter = validate_mmsi(list(cmd_args))
            case _:
                return
        websocket = self.websocket
        if websocket:
            self._send_subscription(websocket)

    def details(self):
        result = super().details()
        result["url"] = self.url
        result["api_key"] = "Set" if self.api_key else "Not Set"
        result["bounding_boxes"] = self.bounding_boxes
        result["mmsi_filter"] = self.mmsi_filter
        result["compression_enabled"] = self.compression_enabled
        result["max_reconnect_delay"] = self.max_reconnect_delay
        if "API_KEY" in result["options"]:
            del result["options"]["API_KEY"]
        return result
