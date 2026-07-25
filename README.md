# yeelight

Local control of Yeelight WiFi bulbs, implementing
[docs/Yeelight_Inter-Operation_Spec.pdf](docs/Yeelight_Inter-Operation_Spec.pdf):
a protocol client and CLI (standard library only), an HTTP API on FastAPI with
SQLite storage, and a React UI.

## Enable LAN Control first

The bulb only opens its control port when *LAN Control* (a.k.a. Developer Mode)
is on:

> Yeelight app → pick the bulb → gear/settings → **LAN Control** → on

Without it the bulb still answers ping but refuses TCP on port 55443 and ignores
discovery requests.

## Running the app

```sh
uv run fastapi dev backend/api.py        # API + docs on http://127.0.0.1:8000
cd frontend && pnpm dev                  # UI on http://localhost:5173
```

The dev server proxies `/api` to port 8000. (`uv run uvicorn backend.api:app
--reload` does the same job if the `fastapi` CLI's output upsets a non-UTF-8
console.)

For a single process, build the UI once — FastAPI then serves it at `/`:

```sh
cd frontend && pnpm build
uv run fastapi run backend/api.py
```

The UI lists every known bulb with its live state and offers power, brightness,
colour swatches and picker, white temperature, colour flow, a sleep timer,
"save as default", renaming, and scenes that can be captured from one bulb and
applied to a selection or to all of them.

### Docker

`.github/workflows/docker-publish.yml` builds the image for `linux/amd64` and
`linux/arm64` on every push to `main` and every `v*` tag and publishes the
multi-architecture manifest to GitHub Container Registry as
`ghcr.io/<owner>/<repo>` (`latest`, the branch name, the version and the commit
sha). Pull requests build the image without pushing.

```sh
docker run -d --network host \
  -v yeelight-data:/data \
  ghcr.io/sertaykabuk/yeelight-manager:latest
```

Discovery is multi-cast and the bulbs answer to the host's LAN address, so
`--network host` is required; on a bridge network the app can only reach bulbs
addressed explicitly by IP. The database lives in `/data` (`YEELIGHT_DB`), so
keep a volume there for the known bulbs, scenes and activity.

### Storage

SQLite (`yeelight.db`, override with `YEELIGHT_DB`) keeps the bulbs that have
been discovered, the names given to them, saved scenes and the last 500 actions.
Everything else — power, colour, brightness — is read live from the bulbs, which
are the only authority on their own state.

| Variable | Default | Meaning |
| --- | --- | --- |
| `YEELIGHT_DB` | `yeelight.db` | database file |
| `YEELIGHT_TIMEOUT` | `3.0` | socket timeout in seconds |
| `YEELIGHT_DISCOVER_ON_START` | `1` | set to `0` to skip discovery at startup |

## HTTP API

Interactive documentation lives at `/docs`. Bulbs are addressed by device id.

| Method | Path | |
| --- | --- | --- |
| `GET` | `/api/bulbs` | known bulbs, each with live state and `online` |
| `POST` | `/api/bulbs/discover` | search the LAN and remember what answers |
| `GET` `PATCH` `DELETE` | `/api/bulbs/{id}` | read, rename (`label`, `name`), forget |
| `POST` | `/api/bulbs/{id}/power` | `{"power": "on" \| "off" \| "toggle"}` |
| `POST` | `/api/bulbs/{id}/brightness` | `{"brightness": 1..100}` |
| `POST` | `/api/bulbs/{id}/color` | `{"color": "#ff0000"}` — also `red`, `ff0000`, decimal |
| `POST` | `/api/bulbs/{id}/temperature` | `{"kelvin": 1700..6500}` |
| `POST` | `/api/bulbs/{id}/hsv` | `{"hue": 0..359, "sat": 0..100}` |
| `POST` `DELETE` | `/api/bulbs/{id}/flow` | start / stop a colour flow |
| `POST` | `/api/bulbs/{id}/timer` | `{"minutes": n}`, 0 cancels |
| `POST` | `/api/bulbs/{id}/default` | keep the current state for the next power on |
| `POST` | `/api/bulbs/{id}/raw` | `{"method": ..., "params": [...]}` from the spec |
| `GET` `POST` | `/api/scenes` | list, save (`capture_from` copies a bulb's state) |
| `POST` | `/api/scenes/{id}/apply` | `{"device_ids": [...]}` or `null` for all |
| `GET` | `/api/events` | recent actions |

Every command answers with the bulb's refreshed state. `400` means a rejected
argument, `404` an unknown bulb, `502` an error from the bulb itself and `503` a
bulb that did not answer.

Transitions accept `effect` (`smooth`/`sudden`) and `duration` in ms, e.g.
`{"brightness": 30, "effect": "smooth", "duration": 1500}`.

## Command line

Every command discovers the bulbs on the LAN and acts on all of them:

```sh
uv run main.py discover              # multi-cast search on 239.255.255.250:1982
uv run main.py status                # current properties of every bulb
uv run main.py on / off / toggle
uv run main.py bright 50             # 1..100
uv run main.py color '#ff0000'       # also: ff0000, red, 16711680
uv run main.py hsv 300 70            # hue 0..359, saturation 0..100
uv run main.py ct 3500               # 1700..6500 K
uv run main.py flow --count 0 --action 0
uv run main.py stop-flow
uv run main.py timer 20              # power off after 20 min (0 cancels)
uv run main.py save                  # persist state as the power-on default
uv run main.py name desk-lamp
uv run main.py listen                # print state-change notifications
uv run main.py raw set_scene '"ct"' 5400 100
```

### Choosing which bulbs

```sh
uv run main.py --id 0x0000000002dfc940 off   # one bulb by device id
uv run main.py --name desk-lamp bright 30    # by the name stored via `name`
uv run main.py --ip 192.168.1.69 toggle      # skip discovery entirely
```

`YEELIGHT_IP` acts as a default for `--ip`. `--effect sudden|smooth` and
`--duration <ms>` apply to every command that transitions. Global flags work on
either side of the subcommand: `main.py --ip X status` and `main.py status --ip
X` are equivalent.

Discovery returns as soon as replies stop arriving (~0.7s for two bulbs) rather
than always waiting `--wait` seconds. On a host with several network adapters
(VPN, Hyper-V, WSL) a multi-cast search can leave via the wrong one, so the
search goes out on every local IPv4 address; `--interface 192.168.1.40` pins it
to one.

## Library

```python
from backend import Bulb, discover, listen_many

devices = discover()
for device in devices:
    print(device.ip, device.model, device.support)

with Bulb(devices[0].ip) as bulb:
    bulb.turn_on()
    bulb.set_rgb(0xFF0000, effect="smooth", duration=1000)
    print(bulb.get_prop("power", "bright", "rgb"))

    for props in bulb.listen():      # blocks, yields pushed state changes
        print(props)

# Or watch several bulbs on one thread:
for bulb, props in listen_many([Bulb(d.ip) for d in devices]):
    print(bulb.ip, props)
```

Colour commands (`set_rgb`, `set_hsv`, `set_ct`, `set_bright`) are only accepted
while the bulb is on; `set_scene` works in either state.

## Layout

- `backend/discovery.py` — SSDP-style search and advertisement parsing (spec §3)
- `backend/bulb.py` — TCP control connection, commands, notifications (spec §4)
- `backend/manager.py` — one pooled connection per bulb, serialised by a lock
- `backend/store.py` — SQLite schema and queries
- `backend/api.py` — FastAPI application
- `backend/cli.py` — command line front end
- `frontend/src` — React UI (`api.ts` client, `components/`)
- `main.py` — CLI entry point

## Limits imposed by the device

Up to 4 simultaneous TCP connections; 60 commands per minute per connection
(144/min in total) — which is why the server pools one connection per bulb and
the sliders in the UI are debounced. Music mode lifts the quota — not
implemented here.
