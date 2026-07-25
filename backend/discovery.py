"""SSDP-like local discovery (spec section 3).

Search requests are multi-cast to 239.255.255.250:1982 over UDP; every bulb
that understands ST: wifi_bulb uni-casts an HTTP-ish response back to the
sender's address and port.
"""

from __future__ import annotations

import select
import socket
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

MULTICAST_ADDR = "239.255.255.250"
MULTICAST_PORT = 1982

SEARCH_REQUEST = (
    "M-SEARCH * HTTP/1.1\r\n"
    f"HOST: {MULTICAST_ADDR}:{MULTICAST_PORT}\r\n"
    'MAN: "ssdp:discover"\r\n'
    "ST: wifi_bulb\r\n"
).encode()


@dataclass
class DeviceInfo:
    """One bulb, as described by a search response or an advertisement."""

    ip: str
    port: int
    device_id: str = ""
    model: str = ""
    fw_ver: str = ""
    name: str = ""
    support: list[str] = field(default_factory=list)
    properties: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_message(cls, message: str) -> "DeviceInfo | None":
        """Parse a search response or a NOTIFY advertisement.

        Returns None if the message is not a valid Yeelight announcement.
        """
        lines = message.splitlines()
        if not lines:
            return None
        start_line = lines[0].strip()
        if not (start_line.startswith("HTTP/1.1 200 OK") or start_line.startswith("NOTIFY")):
            return None

        headers: dict[str, str] = {}
        for line in lines[1:]:
            key, sep, value = line.partition(":")
            if not sep:
                continue
            headers[key.strip().lower()] = value.strip()

        location = headers.get("location", "")
        if not location:
            return None
        url = urlparse(location)  # yeelight://192.168.1.239:55443
        if not url.hostname:
            return None

        known = {"cache-control", "date", "ext", "server", "location", "host", "nts", "id",
                 "model", "fw_ver", "support", "name"}
        return cls(
            ip=url.hostname,
            port=url.port or 55443,
            device_id=headers.get("id", ""),
            model=headers.get("model", ""),
            fw_ver=headers.get("fw_ver", ""),
            name=headers.get("name", ""),
            support=headers.get("support", "").split(),
            properties={k: v for k, v in headers.items() if k not in known},
        )


def local_ipv4_addresses() -> list[str]:
    """Usable IPv4 addresses of this host, most likely default route first.

    Machines with VPN, Hyper-V or WSL adapters have several; a multi-cast sent
    on the wrong one never reaches the bulbs, so discovery probes them all.
    """
    addresses: list[str] = []

    # The address the OS would use to reach the LAN — no traffic is sent.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("8.8.8.8", 80))
            addresses.append(probe.getsockname()[0])
        except OSError:
            pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addresses.append(str(info[4][0]))
    except socket.gaierror:
        pass

    seen: set[str] = set()
    usable = []
    for address in addresses:
        # Skip loopback and link-local (169.254.x.x) adapters: no bulbs there.
        if address in seen or address.startswith(("127.", "169.254.")):
            continue
        seen.add(address)
        usable.append(address)
    return usable


def discover(
    timeout: float = 3.0,
    interface: str | None = None,
    settle: float = 0.5,
) -> list[DeviceInfo]:
    """Multi-cast a search request and collect the responses.

    With no `interface`, the request goes out on every usable local address.
    Waits at most `timeout` seconds, but returns as soon as `settle` seconds
    pass with no further reply — bulbs answer within milliseconds, so this
    keeps discovery off the critical path of every command.
    """
    interfaces = [interface] if interface else local_ipv4_addresses() or ["0.0.0.0"]
    devices: dict[str, DeviceInfo] = {}
    sockets: list[socket.socket] = []

    try:
        for address in interfaces:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
                sock.bind((address, 0))
                if address != "0.0.0.0":
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                                    socket.inet_aton(address))
                sock.sendto(SEARCH_REQUEST, (MULTICAST_ADDR, MULTICAST_PORT))
            except OSError:
                sock.close()  # adapter is down or refuses multi-cast; try the rest
                continue
            sockets.append(sock)

        deadline = time.monotonic() + timeout
        quiet_deadline: float | None = None
        while sockets:
            now = time.monotonic()
            wait_until = deadline if quiet_deadline is None else min(deadline, quiet_deadline)
            if wait_until <= now:
                break
            readable, _, _ = select.select(sockets, [], [], wait_until - now)
            if not readable:
                break
            for sock in readable:
                try:
                    data, _addr = sock.recvfrom(2048)
                except OSError:
                    continue
                quiet_deadline = time.monotonic() + settle
                device = DeviceInfo.from_message(data.decode("utf-8", "replace"))
                if device is not None:
                    # A bulb may answer more than once; keep one entry per device.
                    devices[device.device_id or f"{device.ip}:{device.port}"] = device
    finally:
        for sock in sockets:
            sock.close()

    return list(devices.values())


def listen_advertisements(timeout: float | None = None, interface: str | None = None):
    """Yield bulbs as they announce themselves on the multi-cast group.

    Runs until `timeout` seconds have passed, or forever when timeout is None.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", MULTICAST_PORT))
        # Join the group on every candidate adapter, for the same reason
        # discover() sends on all of them.
        for address in [interface] if interface else local_ipv4_addresses() or ["0.0.0.0"]:
            membership = socket.inet_aton(MULTICAST_ADDR) + socket.inet_aton(address)
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
            except OSError:
                continue

        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                sock.settimeout(remaining)
            try:
                data, _addr = sock.recvfrom(2048)
            except socket.timeout:
                return
            device = DeviceInfo.from_message(data.decode("utf-8", "replace"))
            if device is not None:
                yield device
