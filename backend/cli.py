"""Command line front end: `uv run main.py <command>`.

With no `--ip`, every command discovers the bulbs on the LAN first and acts on
all of them; `--ip`, `--name` and `--id` narrow that down.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .bulb import COMMON_PROPS, Bulb, YeelightError, listen_many, parse_color
from .discovery import DeviceInfo, discover

ENV_IP = os.environ.get("YEELIGHT_IP")

NO_BULBS = ('No bulbs answered. Check that they are powered and that "LAN Control" '
            "is enabled for each one in the Yeelight app.")


def _add_global_options(parser: argparse.ArgumentParser, suppress: bool) -> None:
    """Options shared by every subcommand.

    They are attached both to the top level and to every subcommand, so
    `--ip X status` and `status --ip X` both work. On the subcommand copies the
    defaults are suppressed, otherwise argparse would overwrite a value given
    before the subcommand with the copy's default.
    """
    def default(value):
        return argparse.SUPPRESS if suppress else value

    parser.add_argument("--ip", default=default(ENV_IP),
                        help="bulb address; skips discovery (env: YEELIGHT_IP)")
    parser.add_argument("--name", default=default(None),
                        help="only bulbs whose stored name matches")
    parser.add_argument("--id", dest="device_id", default=default(None),
                        help="only the bulb with this device id")
    parser.add_argument("--port", type=int, default=default(55443),
                        help="control port (default: 55443)")
    parser.add_argument("--effect", choices=("smooth", "sudden"), default=default("smooth"))
    parser.add_argument("--duration", type=int, default=default(500),
                        help="transition time in ms")
    parser.add_argument("--timeout", type=float, default=default(5.0),
                        help="socket timeout in seconds")
    parser.add_argument("--wait", type=float, default=default(3.0),
                        help="seconds to wait for discovery replies")
    parser.add_argument("--interface", default=default(None),
                        help="local address to search from (default: all)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yeelight",
        description="Control Yeelight WiFi bulbs over the local network. "
                    "Bulbs are discovered automatically unless --ip is given.",
    )
    _add_global_options(parser, suppress=False)

    common = argparse.ArgumentParser(add_help=False)
    _add_global_options(common, suppress=True)

    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        return sub.add_parser(name, help=help_text, parents=[common])

    add("discover", "list the bulbs on the LAN")
    add("status", "show current properties")
    add("on", "turn the bulb on")
    add("off", "turn the bulb off")
    add("toggle", "flip the power state")

    p = add("bright", "set brightness 1..100")
    p.add_argument("value", type=int)

    p = add("color", "set RGB colour (#ff0000, ff0000, red, 16711680)")
    p.add_argument("value")

    p = add("hsv", "set hue 0..359 and saturation 0..100")
    p.add_argument("hue", type=int)
    p.add_argument("sat", type=int)

    p = add("ct", "set colour temperature 1700..6500 K")
    p.add_argument("kelvin", type=int)

    p = add("flow", "run a colour flow")
    p.add_argument("--count", type=int, default=0, help="state changes before stopping (0 = loop)")
    p.add_argument("--action", type=int, default=0, choices=(0, 1, 2),
                   help="on stop: 0 recover, 1 stay, 2 power off")
    p.add_argument("--expression", default="1000,1,16711680,100,1000,1,65280,100,1000,1,255,100",
                   help="flow tuples: duration,mode,value,brightness,...")

    add("stop-flow", "stop a running colour flow")

    p = add("timer", "power off after N minutes (0 cancels)")
    p.add_argument("minutes", type=int)

    add("save", "store the current state as the power-on default")

    p = add("name", "store a name on the device")
    p.add_argument("value")

    add("listen", "print state changes until interrupted")

    p = add("raw", "send any method from the spec")
    p.add_argument("method")
    p.add_argument("params", nargs="*", help="JSON values, e.g. '\"on\"' '\"smooth\"' 500")

    return parser


# -- target selection ---------------------------------------------------------


def find_devices(args) -> list[DeviceInfo]:
    """The bulbs this invocation should act on."""
    if args.ip:
        return [DeviceInfo(ip=args.ip, port=args.port)]

    devices = discover(timeout=args.wait, interface=args.interface)
    if args.device_id:
        wanted = args.device_id.lower()
        devices = [d for d in devices if d.device_id.lower() == wanted]
    if args.name:
        wanted = args.name.lower()
        devices = [d for d in devices if d.name.lower() == wanted]
    return sorted(devices, key=lambda d: tuple(int(part) for part in d.ip.split(".")))


def label(device: DeviceInfo) -> str:
    return f"{device.name} ({device.ip})" if device.name else device.ip


def make_bulb(device: DeviceInfo, args) -> Bulb:
    return Bulb(
        device.ip,
        device.port,
        effect=args.effect,
        duration=args.duration,
        timeout=args.timeout,
    )


# -- commands -----------------------------------------------------------------


def cmd_discover(devices: list[DeviceInfo]) -> int:
    for device in devices:
        print(f"{device.ip}:{device.port}  id={device.device_id}  model={device.model} "
              f"fw={device.fw_ver}  name={device.name or '-'}")
        state = ", ".join(f"{k}={v}" for k, v in device.properties.items())
        if state:
            print(f"    {state}")
        if device.support:
            print(f"    supports: {' '.join(device.support)}")
    return 0


def cmd_status(bulb: Bulb) -> None:
    props = bulb.get_prop(*COMMON_PROPS)
    color_modes = {"1": "rgb", "2": "colour temperature", "3": "hsv"}
    width = max(len(k) for k in props)
    for key, value in props.items():
        display = value
        if key == "color_mode":
            display = f"{value} ({color_modes.get(value, 'unknown')})"
        elif key == "rgb" and value.isdigit():
            display = f"{value} (#{int(value):06x})"
        print(f"  {key:<{width}}  {display}")


def cmd_listen(bulbs: list[Bulb], names: dict[str, str]) -> int:
    print(f"Watching {', '.join(names[b.ip] for b in bulbs)} for state changes "
          "(Ctrl+C to stop)...")
    try:
        for bulb, params in listen_many(bulbs):
            changes = ", ".join(f"{k}={v}" for k, v in params.items())
            print(f"  {names[bulb.ip]}: {changes}")
    except KeyboardInterrupt:
        pass
    return 0


def run_command(bulb: Bulb, args):
    """Execute one non-listen subcommand and return its RESULT value."""
    if args.command == "status":
        cmd_status(bulb)
        return None
    if args.command == "raw":
        params = []
        for raw in args.params:
            try:
                params.append(json.loads(raw))
            except json.JSONDecodeError:
                params.append(raw)  # bare strings are convenient on the command line
        return bulb.send(args.method, params)

    if args.command == "on":
        return bulb.turn_on()
    if args.command == "off":
        return bulb.turn_off()
    if args.command == "toggle":
        return bulb.toggle()
    if args.command == "bright":
        return bulb.set_bright(args.value)
    if args.command == "color":
        return bulb.set_rgb(parse_color(args.value))
    if args.command == "hsv":
        return bulb.set_hsv(args.hue, args.sat)
    if args.command == "ct":
        return bulb.set_ct(args.kelvin)
    if args.command == "flow":
        return bulb.start_flow(args.count, args.action, args.expression)
    if args.command == "stop-flow":
        return bulb.stop_flow()
    if args.command == "timer":
        return bulb.cron_del() if args.minutes <= 0 else bulb.cron_add(args.minutes)
    if args.command == "save":
        return bulb.set_default()
    if args.command == "name":
        return bulb.set_name(args.value)
    raise SystemExit(f"unhandled command: {args.command}")  # pragma: no cover


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    devices = find_devices(args)
    if not devices:
        if args.name or args.device_id:
            print("No discovered bulb matched that --name/--id.", file=sys.stderr)
        else:
            print(NO_BULBS, file=sys.stderr)
        return 1

    if args.command == "discover":
        return cmd_discover(devices)

    names = {device.ip: label(device) for device in devices}
    bulbs = [make_bulb(device, args) for device in devices]
    show_labels = len(bulbs) > 1

    try:
        if args.command == "listen":
            try:
                return cmd_listen(bulbs, names)
            except OSError as exc:
                print(f"connection lost: {exc}", file=sys.stderr)
                return 1

        indent = "  " if show_labels else ""
        failures = 0
        for bulb in bulbs:
            if show_labels:
                print(f"{names[bulb.ip]}:")
            try:
                result = run_command(bulb, args)
            except ValueError as exc:  # bad argument: same for every bulb
                print(f"error: {exc}", file=sys.stderr)
                return 2
            except YeelightError as exc:
                print(f"{indent}bulb error: {exc}", file=sys.stderr)
                failures += 1
                continue
            except OSError as exc:
                print(f"{indent}cannot reach {bulb.ip}:{bulb.port}: {exc}", file=sys.stderr)
                failures += 1
                continue
            if result is not None:
                print(f"{indent}{json.dumps(result)}")
        return 1 if failures else 0
    finally:
        for bulb in bulbs:
            bulb.close()
