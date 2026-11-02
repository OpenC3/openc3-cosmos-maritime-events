# Receives ship AIS data from the aisstream.io WebSocket API.
# See https://aisstream.io/documentation
#
# Ships are received in areas of responsibility (AORs), see aors.py.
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
from typing import Any

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import ClientConnection, connect

from openc3.interfaces.interface import Interface
from openc3.utilities.logger import Logger
from openc3.utilities.store import Store
from openc3_cosmos_maritime_events.ais_messages import (
    VOYAGE_DEFAULTS,
    Normalized,
    build_subscription,
    normalize,
    ship_category,
    validate_mmsi,
)
from openc3_cosmos_maritime_events.aors import (
    DOD_AORS,
    Aor,
    Box,
    find_aor,
    make_index,
    parse_aor,
    preset,
    subscription_boxes,
    to_values,
)
from openc3_cosmos_maritime_events.fleet import Fleet, Watchlist


class AisstreamInterface(Interface):
    # aisstream.io closes the connection if the subscription isn't sent within
    # 3 seconds and sends nothing back for an invalid one, so give up waiting
    # for the SubscriptionConfirmation after this many seconds
    CONFIRMATION_TIMEOUT = 10.0
    # aisstream.io closes connections that update their subscription more often than this
    MIN_SUBSCRIPTION_INTERVAL = 1.0

    # @param url [String] aisstream.io WebSocket URL
    def __init__(self, url: str = "wss://stream.aisstream.io/v0/stream") -> None:
        super().__init__()
        self.url = url
        self.api_key: str | None = None
        # AORs from the AOR option, and ones defined at runtime by interface_cmd, which are kept in Redis
        self.aors: dict[str, Aor] = {}
        self.runtime_aors: dict[str, Aor] = {}
        # AOR names to receive, None for every defined AOR. Set by the ACTIVE_AOR option and interface_cmd.
        self.active_aor_names: list[str] | None = None
        # The ACTIVE_AOR option, which interface_cmd only overrides until the option changes
        self.active_aor_option: list[str] | None = None
        self.active_aors: list[Aor] = []
        # find_aor indexes of the active AORs, and the AORs a POSITION is tagged with, see _update_active_aors
        self.active_index = make_index([])
        self.tag_index = make_index([])
        self.aor_state_loaded = False
        self.mmsi_filter: list[str] = []
        self.max_reconnect_delay = 300.0
        self.websocket: ClientConnection | None = None
        self.compression_enabled: bool | None = None
        self.pending: list[Normalized] = []
        self.subscription_mutex = threading.Lock()
        # time.monotonic() of the last subscription, None before the first. Not 0.0, since monotonic
        # time can start near 0 at boot and the first subscription would wait.
        self.last_subscription_time: float | None = None
        self.base_reconnect_delay: float | None = None
        self.reconnect_attempts = 0
        # MMSI to the ship type and voyage data from its last STATIC message, so POSITION packets can
        # carry them. Kept in Redis as well since a ship only sends static data every 6 minutes.
        self.ships: dict[int, dict[str, Any]] = {}
        self.ships_loaded = False
        # Ships seen recently, counted in the SUMMARY packet every summary_interval seconds (0 for never)
        self.fleet = Fleet()
        self.summary_interval = 10.0
        # time.monotonic() of the last and next SUMMARY, set on the first connect
        self.last_summary_time: float | None = None
        self.next_summary_time: float | None = None
        # Ships reported in the WATCH packet. Set by the WATCH option and interface_cmd, kept in Redis.
        self.watchlist = Watchlist()
        # The WATCH option, which interface_cmd only overrides until the option changes
        self.watch_option: list[str] = []
        self.watch_loaded = False
        # SUMMARY and WATCH packets waiting to be returned by read_interface
        self.outgoing: list[dict[str, Any]] = []

    def connection_string(self) -> str:
        return self.url

    def connect(self) -> None:
        if not self.api_key:
            raise RuntimeError("AisstreamInterface requires the API_KEY option (see the AISSTREAM_API_KEY secret)")
        self._load_aor_state()
        if not self.active_aors:
            raise RuntimeError("AisstreamInterface requires at least one AOR option or active AOR")

        # aisstream.io asks clients to reconnect with exponential backoff and
        # jitter. The interface microservice sleeps for reconnect_delay after
        # every disconnect, so set the delay to use if this attempt fails.
        # It is reset once data arrives.
        if self.base_reconnect_delay is None:
            self.base_reconnect_delay = self.reconnect_delay
        self.reconnect_attempts += 1
        self.reconnect_delay = self._backoff_delay(self.reconnect_attempts)

        self.pending = []
        if not self.ships_loaded:
            for mmsi, ship in Store.hgetall(self._redis_key("ships")).items():
                self.ships[int(mmsi)] = json.loads(ship)
            self.ships_loaded = True
        self._load_watch_state()
        if self.last_summary_time is None:
            self.last_summary_time = time.monotonic()
            self.next_summary_time = self.last_summary_time + self.summary_interval
        # permessage-deflate avoids the bandwidth limits aisstream.io applies to uncompressed connections
        self.websocket = connect(self.url, open_timeout=self.CONFIRMATION_TIMEOUT, compression="deflate")
        self._send_subscription(self.websocket)
        self._wait_for_confirmation(self.websocket)
        super().connect()

    def _redis_key(self, suffix: str) -> str:
        # The interface microservice is named SCOPE__INTERFACE__NAME
        microservice_name = os.environ.get("OPENC3_MICROSERVICE_NAME")
        scope = microservice_name.split("__")[0] if microservice_name else os.environ.get("OPENC3_SCOPE", "DEFAULT")
        return f"{scope}__{self.name}__{suffix}"

    def _load_aor_state(self) -> None:
        if self.aor_state_loaded:
            return
        for name, values in Store.hgetall(self._redis_key("aors")).items():
            name = name.decode() if isinstance(name, bytes) else name
            self.runtime_aors[name] = parse_aor(name, json.loads(values))
        active = Store.get(self._redis_key("active_aors"))
        if active is not None:
            active = json.loads(active)
            # A changed ACTIVE_AOR option, such as reinstalling with new active_aors, replaces interface_cmd's
            if isinstance(active, dict) and active.get("option") == self.active_aor_option:
                self.active_aor_names = active["names"]
            else:
                Store.delete(self._redis_key("active_aors"))
        self.aor_state_loaded = True
        self._update_active_aors()

    def _load_watch_state(self) -> None:
        if self.watch_loaded:
            return
        mmsi = self.watch_option
        watch = Store.get(self._redis_key("watch"))
        if watch is not None:
            watch = json.loads(watch)
            # A changed WATCH option, such as reinstalling with new watch_mmsi, replaces interface_cmd's
            if watch["option"] == self.watch_option:
                mmsi = watch["mmsi"]
            else:
                Store.delete(self._redis_key("watch"))
        self.watchlist.set(mmsi, self.ships)
        self.watch_loaded = True

    def _find_aor(self, name: object) -> Aor | None:
        name = str(name).upper()
        return self.runtime_aors.get(name) or self.aors.get(name) or preset(name)

    def _update_active_aors(self) -> None:
        if self.active_aor_names is None:
            names = list(dict.fromkeys(list(self.aors) + list(self.runtime_aors)))
        else:
            names = self.active_aor_names
        # An active AOR deleted since doesn't exist any more
        self.active_aors = [aor for aor in (self._find_aor(name) for name in names) if aor is not None]
        # Tag with the first active AOR, or else the DoD combatant command, so a ship received through
        # WORLD or a large AOR still says where it is. The DoD AORs cover the world so always match.
        active_names = [aor["name"] for aor in self.active_aors]
        tag_aors = [aor for aor in self.active_aors if aor["name"] != "WORLD"] + [
            aor for name in DOD_AORS if name not in active_names and (aor := self._find_aor(name)) is not None
        ]
        self.active_index = make_index(self.active_aors)
        self.tag_index = make_index(tag_aors)

    def _subscription_boxes(self) -> list[Box]:
        return [box for aor in self.active_aors for box in subscription_boxes(aor)]

    def _add_aor(self, normalized: Normalized) -> bool:
        """Tags a POSITION with the AOR it's in, returns False to drop one outside every active AOR."""
        if normalized["msg_type"] != "POSITION":
            return True
        latitude = normalized["latitude"]
        longitude = normalized["longitude"]
        if find_aor(self.active_index, latitude, longitude) is None:
            # aisstream.io sends everything in the box around a POLYGON
            return False
        normalized["aor"] = find_aor(self.tag_index, latitude, longitude)
        return True

    def _add_ship(self, normalized: Normalized) -> None:
        mmsi = normalized["mmsi"]
        known = self.ships.get(mmsi, {})
        if normalized["msg_type"] == "STATIC":
            ship = {key: normalized[key] for key in VOYAGE_DEFAULTS}
            # 0 is not available, keep the type the ship reported before
            ship["ship_type"] = normalized["ship_type"] or known.get("ship_type", 0)
            if ship != known:
                self.ships[mmsi] = ship
                Store.hset(self._redis_key("ships"), str(mmsi), json.dumps(ship))
        else:
            for key, default in VOYAGE_DEFAULTS.items():
                normalized[key] = known.get(key, default)
            normalized["ship_type"] = known.get("ship_type", 0)
            normalized["ship_category"] = ship_category(normalized["ship_type"])

    def _backoff_delay(self, attempts: int) -> float:
        delay = min(self.max_reconnect_delay, self.base_reconnect_delay * (2 ** (attempts - 1)))
        # Equal jitter: somewhere between half and all of the backoff delay
        return delay / 2 + random.uniform(0, delay / 2)

    def _send_subscription(self, websocket: ClientConnection) -> None:
        # Only called with a connection, which connect only opens with an API key
        assert self.api_key is not None
        with self.subscription_mutex:
            if self.last_subscription_time is not None:
                wait = self.MIN_SUBSCRIPTION_INTERVAL - (time.monotonic() - self.last_subscription_time)
                if wait > 0:
                    time.sleep(wait)
            # A str is sent as a single, unfragmented text frame
            websocket.send(build_subscription(self.api_key, self._subscription_boxes(), self.mmsi_filter))
            self.last_subscription_time = time.monotonic()

    def _wait_for_confirmation(self, websocket: ClientConnection) -> None:
        deadline = time.monotonic() + self.CONFIRMATION_TIMEOUT
        while True:
            remaining = deadline - time.monotonic()
            try:
                if remaining <= 0:
                    raise TimeoutError
                message = self._decode(websocket.recv(timeout=remaining))
            except TimeoutError:
                raise RuntimeError(
                    "timeout waiting for aisstream.io SubscriptionConfirmation, check the API key and AORs"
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

    def _decode(self, frame: str | bytes) -> dict[str, Any] | None:
        # aisstream.io sends binary frames containing UTF-8 JSON
        if isinstance(frame, bytes):
            frame = frame.decode("utf-8")
        try:
            return json.loads(frame)
        except json.JSONDecodeError:
            Logger.warn(f"{self.name}: dropping invalid JSON from aisstream.io")
            return None

    def connected(self) -> bool:
        return self.websocket is not None

    def disconnect(self) -> None:
        if self.websocket:
            self.websocket.close()
            self.websocket = None
        super().disconnect()

    def _summary_due(self, now: float) -> bool:
        # Not before the first connect sets next_summary_time
        return self.summary_interval > 0 and self.next_summary_time is not None and now >= self.next_summary_time

    def _queue_summary(self, now: float) -> None:
        # Only called once _summary_due, after the first connect sets last_summary_time
        assert self.last_summary_time is not None
        self.outgoing.append(self.fleet.summary(now, now - self.last_summary_time, time.time()))
        # Sent with every SUMMARY as well, so AGE counts up between reports
        self.outgoing.append(self.watchlist.packet(now, time.time()))
        self.last_summary_time = now
        self.next_summary_time = now + self.summary_interval

    def _recv_timeout(self) -> float | None:
        """Seconds to wait for a message before the next SUMMARY is due, None to wait forever."""
        if self.summary_interval <= 0:
            return None
        # Only called once connected, which sets next_summary_time
        assert self.next_summary_time is not None
        return max(0.0, self.next_summary_time - time.monotonic())

    def _return(self, packet: dict[str, Any]) -> tuple[bytes, None]:
        data = json.dumps(packet).encode()
        self.read_interface_base(data, None)
        return (data, None)

    def read_interface(self) -> tuple[bytes | None, None]:
        while True:
            now = time.monotonic()
            if self._summary_due(now):
                self._queue_summary(now)
            if self.outgoing:
                return self._return(self.outgoing.pop(0))
            if self.pending:
                normalized = self.pending.pop(0)
            else:
                websocket = self.websocket
                if websocket is None:
                    return (None, None)
                try:
                    message = self._decode(websocket.recv(timeout=self._recv_timeout()))
                except TimeoutError:
                    # Time for a SUMMARY
                    continue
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
            if not self._add_aor(normalized):
                continue
            self._add_ship(normalized)
            now = time.monotonic()
            self.fleet.update(normalized, now)
            if self.watchlist.update(normalized, now):
                self.outgoing.append(self.watchlist.packet(now, normalized["time"]))
            return self._return(normalized)

    def write_interface(self, data: bytes, extra: Any = None) -> None:
        raise RuntimeError("AisstreamInterface does not support commands")

    # Supported Options
    # API_KEY - aisstream.io API key, normally set through SECRET
    # AOR - NAME then BOX lat1 lon1 lat2 lon2 or POLYGON lat lon lat lon lat lon ... parts, may be given multiple times
    # ACTIVE_AOR - AOR names to receive, including the built in ones in aors.PRESETS (default every AOR option)
    # MMSI - one or more nine digit MMSI to receive (200 max), may be given multiple times
    # MAX_RECONNECT_DELAY - longest delay in seconds between reconnect attempts (default 300)
    # SUMMARY_INTERVAL - seconds between SUMMARY packets, 0 for none (default 10)
    # SHIP_TIMEOUT - seconds after its last POSITION a ship stops being counted in SUMMARY (default 900)
    # WATCH - up to 8 nine digit MMSI to report in the WATCH packet, may be given multiple times
    # (see Interface#set_option)
    def set_option(self, option_name: str, option_values: list[Any]) -> None:
        super().set_option(option_name, option_values)
        match option_name.upper():
            case "API_KEY":
                self.api_key = option_values[0]
            case "AOR":
                aor = parse_aor(option_values[0], option_values[1:])
                self.aors[aor["name"]] = aor
                self._update_active_aors()
            case "ACTIVE_AOR":
                self.active_aor_option = [str(name).upper() for name in option_values]
                self.active_aor_names = self.active_aor_option
                self._update_active_aors()
            case "MMSI":
                self.mmsi_filter = validate_mmsi(self.mmsi_filter + list(option_values))
            case "MAX_RECONNECT_DELAY":
                self.max_reconnect_delay = float(option_values[0])
            case "SUMMARY_INTERVAL":
                self.summary_interval = float(option_values[0])
            case "SHIP_TIMEOUT":
                self.fleet.timeout = float(option_values[0])
            case "WATCH":
                self.watch_option = self.watch_option + [str(mmsi) for mmsi in option_values]
                # Checked here so a bad option fails the install, not the first connect
                self.watchlist.set(self.watch_option, self.ships)

    # Changes the subscription while running, for example from a script:
    #   interface_cmd("AIS_INT", "AOR", "HORMUZ", "BOX", 24.5, 54.5, 27.5, 58.0)  # Define or replace an AOR
    #   interface_cmd("AIS_INT", "DELETE_AOR", "HORMUZ")
    #   interface_cmd("AIS_INT", "ACTIVE_AOR", "HORMUZ", "CENTCOM")  # Only receive these, in the order AOR is tagged
    #   interface_cmd("AIS_INT", "ACTIVE_AOR")  # Receive every defined AOR
    #   interface_cmd("AIS_INT", "MMSI", "367000001", "538000001")
    #   interface_cmd("AIS_INT", "MMSI")  # Clear the MMSI filter
    #   interface_cmd("AIS_INT", "WATCH", "367000001", "538000001")  # Report these ships in WATCH
    #   interface_cmd("AIS_INT", "WATCH")  # Clear the watchlist
    # AORs and the active AORs are kept in Redis so they survive restarts and reinstalls, though
    # reinstalling with a different ACTIVE_AOR option replaces the active AORs set here. The
    # watchlist is kept the same way.
    # The MMSI filter is lost when the plugin restarts.
    def interface_cmd(self, cmd_name: str, *cmd_args: Any) -> None:
        super().interface_cmd(cmd_name, *cmd_args)
        if cmd_name.upper() == "WATCH":
            self._load_watch_state()
            self.watchlist.set(list(cmd_args), self.ships)
            Store.set(self._redis_key("watch"), json.dumps({"mmsi": self.watchlist.mmsi, "option": self.watch_option}))
            self.outgoing.append(self.watchlist.packet(time.monotonic(), time.time()))
            return
        self._load_aor_state()
        match cmd_name.upper():
            case "AOR":
                if len(cmd_args) < 2:
                    raise ValueError("AOR requires a NAME then BOX or POLYGON parts")
                aor = parse_aor(cmd_args[0], cmd_args[1:])
                self.runtime_aors[aor["name"]] = aor
                Store.hset(self._redis_key("aors"), aor["name"], json.dumps(to_values(aor)))
            case "DELETE_AOR":
                name = str(cmd_args[0]).upper() if cmd_args else ""
                if name in self.runtime_aors:
                    del self.runtime_aors[name]
                    Store.hdel(self._redis_key("aors"), name)
                elif name in self.aors:
                    raise ValueError(f"AOR {name} is an AOR option in plugin.txt, use ACTIVE_AOR to stop receiving it")
                else:
                    raise ValueError(f"Unknown AOR '{name}'")
            case "ACTIVE_AOR":
                names = [str(name).upper() for name in cmd_args]
                for name in names:
                    if self._find_aor(name) is None:
                        raise ValueError(f"Unknown AOR '{name}'")
                self.active_aor_names = names or None
                active = {"names": self.active_aor_names, "option": self.active_aor_option}
                Store.set(self._redis_key("active_aors"), json.dumps(active))
            case "MMSI":
                self.mmsi_filter = validate_mmsi(list(cmd_args))
            case _:
                return
        self._update_active_aors()
        if not self.active_aors:
            Logger.warn(f"{self.name}: no active AORs, aisstream.io won't send any ships")
        websocket = self.websocket
        if websocket:
            self._send_subscription(websocket)

    def details(self) -> dict[str, Any]:
        result = super().details()
        result["url"] = self.url
        result["api_key"] = "Set" if self.api_key else "Not Set"
        result["aors"] = {name: to_values(aor) for name, aor in {**self.aors, **self.runtime_aors}.items()}
        result["active_aors"] = [aor["name"] for aor in self.active_aors]
        result["mmsi_filter"] = self.mmsi_filter
        result["compression_enabled"] = self.compression_enabled
        result["max_reconnect_delay"] = self.max_reconnect_delay
        result["summary_interval"] = self.summary_interval
        result["ship_timeout"] = self.fleet.timeout
        result["watch"] = self.watchlist.mmsi
        if "API_KEY" in result["options"]:
            del result["options"]["API_KEY"]
        return result
