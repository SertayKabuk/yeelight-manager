"""Pooled control connections, shared by every API request.

A bulb accepts only 4 simultaneous TCP connections and 60 commands a minute per
connection, so the server keeps one long-lived connection per device and
serialises requests to it with a lock instead of dialling on every call.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, TypeVar

from .bulb import DEFAULT_PORT, Bulb, YeelightError

T = TypeVar("T")


class BulbManager:
    def __init__(self, timeout: float = 5.0):
        self.timeout = timeout
        self._bulbs: dict[str, tuple[Bulb, threading.Lock]] = {}
        self._guard = threading.Lock()

    def _entry(self, device_id: str, ip: str, port: int) -> tuple[Bulb, threading.Lock]:
        with self._guard:
            entry = self._bulbs.get(device_id)
            if entry is not None and (entry[0].ip, entry[0].port) != (ip, port):
                entry[0].close()  # the bulb moved to another address
                entry = None
            if entry is None:
                entry = (Bulb(ip, port, timeout=self.timeout), threading.Lock())
                self._bulbs[device_id] = entry
            return entry

    def call(
        self,
        device_id: str,
        ip: str,
        action: Callable[[Bulb], T],
        port: int = DEFAULT_PORT,
    ) -> T:
        """Run `action` against the pooled connection for one device.

        Raises whatever the action raises: ValueError for a rejected argument,
        YeelightError for a device-side error, OSError when unreachable.
        """
        bulb, lock = self._entry(device_id, ip, port)
        with lock:
            reusing = bulb.connected
            try:
                return action(bulb)
            except (OSError, YeelightError) as exc:
                bulb.close()
                device_said_no = isinstance(exc, YeelightError) and exc.code is not None
                if not reusing or device_said_no:
                    # A fresh socket failed, or the bulb rejected the command
                    # itself — retrying would not help and could apply it twice.
                    raise
                # The pooled socket had gone stale (bulbs drop idle ones).
                return action(bulb)

    def forget(self, device_id: str) -> None:
        with self._guard:
            entry = self._bulbs.pop(device_id, None)
        if entry is not None:
            entry[0].close()

    def close_all(self) -> None:
        with self._guard:
            entries = list(self._bulbs.values())
            self._bulbs.clear()
        for bulb, _lock in entries:
            bulb.close()

    def stats(self) -> dict[str, Any]:
        with self._guard:
            return {
                "pooled": len(self._bulbs),
                "connected": sum(1 for bulb, _ in self._bulbs.values() if bulb.connected),
            }
