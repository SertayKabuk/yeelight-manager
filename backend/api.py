"""HTTP API over the LAN protocol: `uv run fastapi dev backend/api.py`.

Every endpoint talks to the bulbs through a pooled control connection
(`manager`), while SQLite (`store`) remembers which bulbs exist, the names the
user gave them, saved scenes and recent activity.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Callable, Literal

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import store
from .bulb import COMMON_PROPS, Bulb, YeelightError, parse_color
from .discovery import discover
from .manager import BulbManager

Effect = Literal["smooth", "sudden"]
Brightness = Annotated[int, Field(ge=1, le=100)]
Kelvin = Annotated[int, Field(ge=1700, le=6500)]
Duration = Annotated[int, Field(ge=30, le=60000)]

# Requests wait on a bulb that may be unplugged, so keep the socket timeout
# short enough that the UI stays responsive.
manager = BulbManager(timeout=float(os.environ.get("YEELIGHT_TIMEOUT", "3.0")))

FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"


# -- models -------------------------------------------------------------------


class BulbState(BaseModel):
    """Live properties read from the device (spec table 4-2)."""

    power: bool
    brightness: int
    color_mode: int  # 1 = rgb, 2 = colour temperature, 3 = hsv
    rgb: int
    hex: str
    ct: int
    hue: int
    sat: int
    flowing: bool
    delayoff: int  # minutes left on the sleep timer, 0 = none
    name: str


class BulbOut(BaseModel):
    device_id: str
    ip: str
    port: int
    model: str
    fw_ver: str
    label: str
    support: list[str]
    first_seen: str
    last_seen: str
    online: bool
    error: str | None = None
    state: BulbState | None = None


class TransitionBody(BaseModel):
    effect: Effect | None = None
    duration: Duration | None = None


class PowerBody(TransitionBody):
    power: Literal["on", "off", "toggle"]


class BrightnessBody(TransitionBody):
    brightness: Brightness


class ColorBody(TransitionBody):
    color: str = Field(description='"#ff0000", "ff0000", "red" or a decimal integer')
    brightness: Brightness | None = None


class TemperatureBody(TransitionBody):
    kelvin: Kelvin
    brightness: Brightness | None = None


class HsvBody(TransitionBody):
    hue: Annotated[int, Field(ge=0, le=359)]
    sat: Annotated[int, Field(ge=0, le=100)]
    brightness: Brightness | None = None


class FlowBody(BaseModel):
    count: Annotated[int, Field(ge=0)] = 0  # 0 = until stopped
    action: Literal[0, 1, 2] = 0  # on stop: recover / stay / power off
    expression: str = "1000,1,16711680,100,1000,1,65280,100,1000,1,255,100"


class TimerBody(BaseModel):
    minutes: Annotated[int, Field(ge=0, le=60 * 24)]  # 0 cancels


class BulbPatch(BaseModel):
    label: str | None = Field(None, max_length=64, description="name kept in this app")
    name: str | None = Field(None, max_length=64, description="name stored on the device")


class RawBody(BaseModel):
    method: str
    params: list[Any] = []


class SceneOut(BaseModel):
    id: int
    name: str
    mode: Literal["color", "ct", "hsv"]
    brightness: int
    rgb: int | None = None
    ct: int | None = None
    hue: int | None = None
    sat: int | None = None
    created_at: str


class SceneCreate(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=64)]
    mode: Literal["color", "ct", "hsv"] | None = None
    brightness: Brightness | None = None
    rgb: Annotated[int, Field(ge=0, le=0xFFFFFF)] | None = None
    ct: Kelvin | None = None
    hue: Annotated[int, Field(ge=0, le=359)] | None = None
    sat: Annotated[int, Field(ge=0, le=100)] | None = None
    capture_from: str | None = Field(None, description="device id to copy the current state from")


class SceneApply(BaseModel):
    device_ids: list[str] | None = None  # None = every known bulb
    effect: Effect | None = None
    duration: Duration | None = None


class ApplyResult(BaseModel):
    device_id: str
    ok: bool
    error: str | None = None


class EventOut(BaseModel):
    id: int
    device_id: str
    action: str
    detail: str
    ok: bool
    at: str


# -- helpers ------------------------------------------------------------------


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _state_from_props(props: dict[str, str]) -> BulbState:
    rgb = _int(props.get("rgb"))
    return BulbState(
        power=props.get("power") == "on",
        brightness=_int(props.get("bright"), 100),
        color_mode=_int(props.get("color_mode"), 2),
        rgb=rgb,
        hex=f"#{rgb:06x}",
        ct=_int(props.get("ct"), 4000),
        hue=_int(props.get("hue")),
        sat=_int(props.get("sat")),
        flowing=props.get("flowing") == "1",
        delayoff=_int(props.get("delayoff")),
        name=props.get("name") or "",
    )


def _device(device_id: str) -> dict[str, Any]:
    row = store.get_device(device_id)
    if row is None:
        raise HTTPException(404, f"unknown bulb {device_id!r}; run a discovery first")
    return row


def _call(row: dict[str, Any], action: Callable[[Bulb], Any]) -> Any:
    return manager.call(row["device_id"], row["ip"], action, row["port"])


def _read_state(row: dict[str, Any]) -> tuple[BulbState | None, str | None]:
    try:
        props = _call(row, lambda bulb: bulb.get_prop(*COMMON_PROPS))
    except (OSError, YeelightError) as exc:
        return None, str(exc)
    return _state_from_props(props), None


def _to_out(row: dict[str, Any], state: BulbState | None, error: str | None) -> BulbOut:
    return BulbOut(
        device_id=row["device_id"],
        ip=row["ip"],
        port=row["port"],
        model=row["model"],
        fw_ver=row["fw_ver"],
        label=row["label"] or (state.name if state else "") or row["ip"],
        support=row["support"].split(),
        first_seen=row["first_seen"],
        last_seen=row["last_seen"],
        online=state is not None,
        error=error,
        state=state,
    )


def _with_state(row: dict[str, Any]) -> BulbOut:
    state, error = _read_state(row)
    if state is not None:
        store.mark_seen(row["device_id"])
        row = store.get_device(row["device_id"]) or row
    return _to_out(row, state, error)


def _all_with_state(rows: list[dict[str, Any]]) -> list[BulbOut]:
    """Read every bulb in parallel — one slow bulb should not stall the list."""
    if not rows:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(rows))) as pool:
        results = list(pool.map(_read_state, rows))
    out = []
    for row, (state, error) in zip(rows, results):
        if state is not None:
            store.mark_seen(row["device_id"])
            row = store.get_device(row["device_id"]) or row
        out.append(_to_out(row, state, error))
    return out


def _command(row: dict[str, Any], action_name: str, detail: str,
             action: Callable[[Bulb], Any]) -> BulbOut:
    """Run one command, log it, and answer with the bulb's refreshed state."""
    try:
        _call(row, action)
    except (OSError, YeelightError, ValueError) as exc:
        store.log_event(row["device_id"], action_name, f"{detail} -> {exc}", ok=False)
        raise
    store.log_event(row["device_id"], action_name, detail)
    return _with_state(row)


def _transition(body: TransitionBody) -> dict[str, Any]:
    return {"effect": body.effect, "duration": body.duration}


# -- routes -------------------------------------------------------------------

router = APIRouter(prefix="/api")


@router.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "database": str(store.DB_PATH), "connections": manager.stats()}


@router.get("/bulbs", response_model=list[BulbOut], summary="Known bulbs with live state")
def list_bulbs() -> list[BulbOut]:
    return _all_with_state(store.list_devices())


@router.post("/bulbs/discover", response_model=list[BulbOut],
             summary="Search the LAN and remember what answers")
def discover_bulbs(
    wait: Annotated[float, Query(ge=0.2, le=10)] = 3.0,
    interface: str | None = None,
) -> list[BulbOut]:
    found = discover(timeout=wait, interface=interface)
    for device in found:
        store.upsert_device(device)
    store.log_event("", "discover", f"{len(found)} bulb(s)")
    return _all_with_state(store.list_devices())


@router.get("/bulbs/{device_id}", response_model=BulbOut)
def get_bulb(device_id: str) -> BulbOut:
    return _with_state(_device(device_id))


@router.patch("/bulbs/{device_id}", response_model=BulbOut, summary="Rename a bulb")
def patch_bulb(device_id: str, body: BulbPatch) -> BulbOut:
    row = _device(device_id)
    if body.label is not None:
        store.set_label(device_id, body.label)
        store.log_event(device_id, "label", body.label)
        row = _device(device_id)
    if body.name is not None:
        # Unlike the label, this is written to the device and survives a reset
        # of this app; it is what discovery reports as the bulb's name.
        return _command(row, "set_name", body.name, lambda bulb: bulb.set_name(body.name or ""))
    return _with_state(row)


@router.delete("/bulbs/{device_id}", status_code=204, summary="Forget a bulb")
def delete_bulb(device_id: str) -> None:
    _device(device_id)
    manager.forget(device_id)
    store.delete_device(device_id)
    store.log_event(device_id, "forget")


@router.post("/bulbs/{device_id}/power", response_model=BulbOut)
def set_power(device_id: str, body: PowerBody) -> BulbOut:
    row = _device(device_id)
    if body.power == "toggle":
        return _command(row, "toggle", "", lambda bulb: bulb.toggle())
    return _command(
        row, "power", body.power,
        lambda bulb: bulb.set_power(body.power, **_transition(body)),
    )


@router.post("/bulbs/{device_id}/brightness", response_model=BulbOut)
def set_brightness(device_id: str, body: BrightnessBody) -> BulbOut:
    return _command(
        _device(device_id), "brightness", str(body.brightness),
        lambda bulb: bulb.set_bright(body.brightness, **_transition(body)),
    )


@router.post("/bulbs/{device_id}/color", response_model=BulbOut)
def set_color(device_id: str, body: ColorBody) -> BulbOut:
    try:
        rgb = parse_color(body.color)
    except ValueError:
        raise HTTPException(400, f"cannot read {body.color!r} as a colour") from None

    def action(bulb: Bulb) -> None:
        bulb.set_rgb(rgb, **_transition(body))
        if body.brightness is not None:
            bulb.set_bright(body.brightness, **_transition(body))

    return _command(_device(device_id), "color", f"#{rgb:06x}", action)


@router.post("/bulbs/{device_id}/temperature", response_model=BulbOut)
def set_temperature(device_id: str, body: TemperatureBody) -> BulbOut:
    def action(bulb: Bulb) -> None:
        bulb.set_ct(body.kelvin, **_transition(body))
        if body.brightness is not None:
            bulb.set_bright(body.brightness, **_transition(body))

    return _command(_device(device_id), "temperature", f"{body.kelvin}K", action)


@router.post("/bulbs/{device_id}/hsv", response_model=BulbOut)
def set_hsv(device_id: str, body: HsvBody) -> BulbOut:
    def action(bulb: Bulb) -> None:
        bulb.set_hsv(body.hue, body.sat, **_transition(body))
        if body.brightness is not None:
            bulb.set_bright(body.brightness, **_transition(body))

    return _command(_device(device_id), "hsv", f"{body.hue},{body.sat}", action)


@router.post("/bulbs/{device_id}/flow", response_model=BulbOut, summary="Start a colour flow")
def start_flow(device_id: str, body: FlowBody) -> BulbOut:
    return _command(
        _device(device_id), "flow", body.expression,
        lambda bulb: bulb.start_flow(body.count, body.action, body.expression),
    )


@router.delete("/bulbs/{device_id}/flow", response_model=BulbOut, summary="Stop a colour flow")
def stop_flow(device_id: str) -> BulbOut:
    return _command(_device(device_id), "stop-flow", "", lambda bulb: bulb.stop_flow())


@router.post("/bulbs/{device_id}/timer", response_model=BulbOut,
             summary="Power off after N minutes (0 cancels)")
def set_timer(device_id: str, body: TimerBody) -> BulbOut:
    return _command(
        _device(device_id), "timer", f"{body.minutes} min",
        lambda bulb: bulb.cron_del() if body.minutes == 0 else bulb.cron_add(body.minutes),
    )


@router.post("/bulbs/{device_id}/default", response_model=BulbOut,
             summary="Keep the current state as the power-on state")
def save_default(device_id: str) -> BulbOut:
    return _command(_device(device_id), "save-default", "", lambda bulb: bulb.set_default())


@router.post("/bulbs/{device_id}/raw", summary="Send any method from the spec")
def send_raw(device_id: str, body: RawBody) -> dict[str, Any]:
    row = _device(device_id)
    result = _call(row, lambda bulb: bulb.send(body.method, body.params))
    store.log_event(device_id, "raw", body.method)
    return {"result": result}


# -- scenes -------------------------------------------------------------------


@router.get("/scenes", response_model=list[SceneOut])
def list_scenes() -> list[SceneOut]:
    return [SceneOut(**row) for row in store.list_scenes()]


@router.post("/scenes", response_model=SceneOut, status_code=201,
             summary="Save a scene, or capture one from a bulb")
def create_scene(body: SceneCreate) -> SceneOut:
    mode, brightness = body.mode, body.brightness
    rgb, ct, hue, sat = body.rgb, body.ct, body.hue, body.sat

    if body.capture_from:
        state, error = _read_state(_device(body.capture_from))
        if state is None:
            raise HTTPException(503, f"cannot read {body.capture_from}: {error}")
        mode = mode or {1: "color", 2: "ct", 3: "hsv"}.get(state.color_mode, "ct")
        brightness = brightness or state.brightness
        rgb, ct, hue, sat = state.rgb, state.ct, state.hue, state.sat

    if mode is None:
        raise HTTPException(400, "mode is required unless capture_from is given")
    if mode == "color" and rgb is None:
        raise HTTPException(400, 'mode "color" needs rgb')
    if mode == "ct" and ct is None:
        raise HTTPException(400, 'mode "ct" needs ct')
    if mode == "hsv" and (hue is None or sat is None):
        raise HTTPException(400, 'mode "hsv" needs hue and sat')

    row = store.create_scene(body.name, mode, brightness or 100,
                             rgb=rgb, ct=ct, hue=hue, sat=sat)
    store.log_event("", "scene-save", body.name)
    return SceneOut(**row)


@router.delete("/scenes/{scene_id}", status_code=204)
def delete_scene(scene_id: int) -> None:
    if not store.delete_scene(scene_id):
        raise HTTPException(404, f"unknown scene {scene_id}")


@router.post("/scenes/{scene_id}/apply", response_model=list[ApplyResult],
             summary="Apply a scene to some or all bulbs")
def apply_scene(scene_id: int, body: SceneApply) -> list[ApplyResult]:
    scene = store.get_scene(scene_id)
    if scene is None:
        raise HTTPException(404, f"unknown scene {scene_id}")

    if body.device_ids is None:
        rows = store.list_devices()
    else:
        rows = [_device(device_id) for device_id in body.device_ids]

    transition = {"effect": body.effect, "duration": body.duration}

    def action(bulb: Bulb) -> None:
        # A bulb ignores colour commands while off, so power it up first.
        bulb.turn_on(**transition)
        if scene["mode"] == "color":
            bulb.set_rgb(scene["rgb"], **transition)
        elif scene["mode"] == "ct":
            bulb.set_ct(scene["ct"], **transition)
        else:
            bulb.set_hsv(scene["hue"], scene["sat"], **transition)
        bulb.set_bright(scene["brightness"], **transition)

    results = []
    for row in rows:
        try:
            _call(row, action)
        except (OSError, YeelightError, ValueError) as exc:
            store.log_event(row["device_id"], "scene", f"{scene['name']} -> {exc}", ok=False)
            results.append(ApplyResult(device_id=row["device_id"], ok=False, error=str(exc)))
            continue
        store.log_event(row["device_id"], "scene", scene["name"])
        results.append(ApplyResult(device_id=row["device_id"], ok=True))
    return results


# -- activity -----------------------------------------------------------------


@router.get("/events", response_model=list[EventOut])
def list_events(limit: Annotated[int, Query(ge=1, le=500)] = 50) -> list[EventOut]:
    return [EventOut(**row) for row in store.recent_events(limit)]


# -- application --------------------------------------------------------------


@asynccontextmanager
async def lifespan(_app: FastAPI):
    store.init()
    if os.environ.get("YEELIGHT_DISCOVER_ON_START", "1") != "0":
        try:
            for device in discover(timeout=3.0):
                store.upsert_device(device)
        except OSError:
            pass  # no network yet; the UI can trigger a discovery later
    yield
    manager.close_all()
    store.close()


app = FastAPI(
    title="Yeelight",
    description="Local control of Yeelight WiFi bulbs over the LAN protocol.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(ValueError)
def _bad_argument(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(YeelightError)
def _device_error(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=502, content={"detail": f"bulb error: {exc}"})


@app.exception_handler(OSError)
def _unreachable(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": f"bulb unreachable: {exc}"})


app.include_router(router)

if FRONTEND_DIST.is_dir():  # `pnpm build` output, served alongside the API
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="ui")
