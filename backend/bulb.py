"""Control protocol client (spec section 4).

Messages are JSON objects on a TCP connection, each terminated by "\\r\\n".
The bulb answers every COMMAND with a RESULT carrying the same "id", and may
interleave unsolicited NOTIFICATION messages ({"method": "props", ...}).
"""

from __future__ import annotations

import json
import select
import socket
import time
from collections import deque
from typing import Any, Callable, Iterator, TypeAlias

DEFAULT_PORT = 55443

# A RESULT message carries either an array ("ok", property values) or an
# object (cron_get), per spec section 4.2.
Result: TypeAlias = list[Any] | dict[str, Any]

# Properties from table 4-2 that every model reports.
COMMON_PROPS = [
    "power",
    "bright",
    "ct",
    "rgb",
    "hue",
    "sat",
    "color_mode",
    "flowing",
    "delayoff",
    "music_on",
    "name",
]


class YeelightError(Exception):
    """The bulb replied with an "error" object, or the exchange failed."""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message if code is None else f"[{code}] {message}")
        self.code = code
        self.message = message


class Bulb:
    """A TCP control connection to one Yeelight device.

    The bulb accepts at most 4 simultaneous connections and, outside music
    mode, 60 commands per minute per connection.
    """

    def __init__(
        self,
        ip: str,
        port: int = DEFAULT_PORT,
        *,
        effect: str = "smooth",
        duration: int = 500,
        timeout: float = 5.0,
    ):
        self.ip = ip
        self.port = port
        self.effect = effect
        self.duration = duration
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._buffer = b""
        self._next_id = 1
        # Notifications that arrived while waiting for a command result.
        self.notifications: deque[dict[str, Any]] = deque(maxlen=100)

    # -- connection management ------------------------------------------------

    @property
    def connected(self) -> bool:
        return self._sock is not None

    def connect(self) -> "Bulb":
        if self._sock is None:
            self._sock = socket.create_connection((self.ip, self.port), self.timeout)
            self._sock.settimeout(self.timeout)
        return self

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None
                self._buffer = b""

    def __enter__(self) -> "Bulb":
        # Connecting is left to the first command, so argument errors surface
        # before a socket is opened. __exit__ still guarantees the close.
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # -- raw message plumbing -------------------------------------------------

    def _read_message(self, deadline: float | None) -> dict[str, Any]:
        """Read one "\\r\\n"-terminated JSON message.

        `deadline` is a time.monotonic() value, or None to block indefinitely.
        """
        assert self._sock is not None
        while b"\r\n" not in self._buffer:
            if deadline is None:
                self._sock.settimeout(None)
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise YeelightError(f"timed out waiting for a reply from {self.ip}")
                self._sock.settimeout(remaining)
            try:
                chunk = self._sock.recv(4096)
            except socket.timeout:
                raise YeelightError(f"timed out waiting for a reply from {self.ip}") from None
            if not chunk:
                raise YeelightError(f"{self.ip} closed the connection")
            self._buffer += chunk

        line, _, self._buffer = self._buffer.partition(b"\r\n")
        try:
            return json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise YeelightError(f"malformed message from {self.ip}: {line!r}") from exc

    def send(self, method: str, params: list[Any] | None = None) -> Result:
        """Send a COMMAND and return the value of its "result" pair."""
        self.connect()
        assert self._sock is not None

        message_id = self._next_id
        self._next_id += 1
        payload = json.dumps({"id": message_id, "method": method, "params": params or []})
        self._sock.sendall(payload.encode("utf-8") + b"\r\n")

        deadline = time.monotonic() + self.timeout
        while True:
            message = self._read_message(deadline)
            if message.get("id") != message_id:
                # A notification, or the result of an earlier command.
                if message.get("method") == "props":
                    self.notifications.append(message)
                continue
            if "error" in message:
                error = message["error"] or {}
                raise YeelightError(error.get("message", "unknown error"), error.get("code"))
            return message.get("result", [])

    def listen(self, on_props: Callable[[dict[str, str]], None] | None = None) -> Iterator[dict[str, str]]:
        """Yield property changes the bulb pushes, until the connection drops."""
        self.connect()
        while True:
            while self.notifications:
                params = self.notifications.popleft().get("params", {})
                if on_props is not None:
                    on_props(params)
                yield params
            message = self._read_message(None)
            if message.get("method") == "props":
                self.notifications.append(message)

    # -- commands (spec table 4-1) -------------------------------------------

    def _fx(self, effect: str | None, duration: int | None) -> Result:
        effect = self.effect if effect is None else effect
        duration = self.duration if duration is None else duration
        if effect not in ("smooth", "sudden"):
            raise ValueError('effect must be "smooth" or "sudden"')
        return [effect, max(30, int(duration))]

    def get_prop(self, *names: str) -> dict[str, str]:
        """Read properties; unknown names come back as empty strings."""
        wanted = list(names) or COMMON_PROPS
        values = self.send("get_prop", wanted)
        return dict(zip(wanted, values))

    def set_power(
        self,
        power: bool | str,
        *,
        effect: str | None = None,
        duration: int | None = None,
        mode: int | None = None,
    ) -> Result:
        state = power if isinstance(power, str) else ("on" if power else "off")
        if state not in ("on", "off"):
            raise ValueError('power must be "on" or "off"')
        params: list[Any] = [state, *self._fx(effect, duration)]
        if mode is not None:
            params.append(int(mode))
        return self.send("set_power", params)

    def turn_on(self, **kwargs) -> Result:
        return self.set_power(True, **kwargs)

    def turn_off(self, **kwargs) -> Result:
        return self.set_power(False, **kwargs)

    def toggle(self) -> Result:
        return self.send("toggle", [])

    def set_bright(self, brightness: int, *, effect: str | None = None, duration: int | None = None):
        if not 1 <= brightness <= 100:
            raise ValueError("brightness must be 1..100")
        return self.send("set_bright", [int(brightness), *self._fx(effect, duration)])

    def set_rgb(self, rgb: int, *, effect: str | None = None, duration: int | None = None):
        if not 0 <= rgb <= 0xFFFFFF:
            raise ValueError("rgb must be 0..16777215")
        return self.send("set_rgb", [int(rgb), *self._fx(effect, duration)])

    def set_hsv(self, hue: int, sat: int, *, effect: str | None = None, duration: int | None = None):
        if not 0 <= hue <= 359:
            raise ValueError("hue must be 0..359")
        if not 0 <= sat <= 100:
            raise ValueError("saturation must be 0..100")
        return self.send("set_hsv", [int(hue), int(sat), *self._fx(effect, duration)])

    def set_ct(self, kelvin: int, *, effect: str | None = None, duration: int | None = None):
        if not 1700 <= kelvin <= 6500:
            raise ValueError("colour temperature must be 1700..6500 K")
        return self.send("set_ct_abx", [int(kelvin), *self._fx(effect, duration)])

    def set_default(self) -> Result:
        """Persist the current state as the power-on state."""
        return self.send("set_default", [])

    def set_name(self, name: str) -> Result:
        return self.send("set_name", [name])

    def start_flow(self, count: int, action: int, expression: str) -> Result:
        """Start a colour flow. `expression` is "duration,mode,value,brightness,..."."""
        return self.send("start_cf", [int(count), int(action), expression])

    def stop_flow(self) -> Result:
        return self.send("stop_cf", [])

    def set_scene(self, scene_class: str, *values: Any) -> Result:
        return self.send("set_scene", [scene_class, *values])

    def cron_add(self, minutes: int, cron_type: int = 0) -> Result:
        """Sleep timer: power off after `minutes`."""
        return self.send("cron_add", [int(cron_type), int(minutes)])

    def cron_get(self, cron_type: int = 0) -> Result:
        return self.send("cron_get", [int(cron_type)])

    def cron_del(self, cron_type: int = 0) -> Result:
        return self.send("cron_del", [int(cron_type)])

    def set_adjust(self, action: str, prop: str) -> Result:
        if action not in ("increase", "decrease", "circle"):
            raise ValueError('action must be "increase", "decrease" or "circle"')
        if prop not in ("bright", "ct", "color"):
            raise ValueError('prop must be "bright", "ct" or "color"')
        if prop == "color" and action != "circle":
            raise ValueError('prop "color" only accepts action "circle"')
        return self.send("set_adjust", [action, prop])

    def adjust_bright(self, percentage: int, duration: int | None = None):
        return self.send("adjust_bright", [int(percentage), self._fx(None, duration)[1]])

    def adjust_ct(self, percentage: int, duration: int | None = None):
        return self.send("adjust_ct", [int(percentage), self._fx(None, duration)[1]])

    def adjust_color(self, percentage: int = 0, duration: int | None = None):
        return self.send("adjust_color", [int(percentage), self._fx(None, duration)[1]])

    def __repr__(self) -> str:
        return f"Bulb({self.ip}:{self.port})"


def listen_many(bulbs: list[Bulb]) -> Iterator[tuple[Bulb, dict[str, str]]]:
    """Yield (bulb, changed properties) across several bulbs at once."""
    for bulb in bulbs:
        bulb.connect()
    while True:
        for bulb in bulbs:
            while bulb.notifications:
                yield bulb, bulb.notifications.popleft().get("params", {})
        sockets = [b._sock for b in bulbs if b._sock is not None]
        if not sockets:
            return
        readable, _, _ = select.select(sockets, [], [])
        for bulb in bulbs:
            if bulb._sock in readable:
                message = bulb._read_message(None)
                if message.get("method") == "props":
                    bulb.notifications.append(message)


# -- helpers ------------------------------------------------------------------

NAMED_COLORS = {
    "red": 0xFF0000,
    "orange": 0xFF7F00,
    "yellow": 0xFFFF00,
    "green": 0x00FF00,
    "cyan": 0x00FFFF,
    "blue": 0x0000FF,
    "purple": 0x8000FF,
    "magenta": 0xFF00FF,
    "pink": 0xFF69B4,
    "white": 0xFFFFFF,
    "warm": 0xFFD8A0,
}


def parse_color(value: str) -> int:
    """Accept "#ff0000", "ff0000", "red" or a decimal integer."""
    text = value.strip().lower()
    if text in NAMED_COLORS:
        return NAMED_COLORS[text]
    if text.startswith("#"):
        return int(text[1:], 16)
    if text.startswith("0x"):
        return int(text, 16)
    if text.isdigit():
        return int(text)
    return int(text, 16)  # bare hex such as "ff0000"
