# frontend

React + TypeScript + Vite UI for the bulb API in `../backend`.

```sh
pnpm dev      # http://localhost:5173, proxies /api to http://127.0.0.1:8000
pnpm build    # emits dist/, which FastAPI serves at / when present
pnpm lint
```

- `src/api.ts` — typed client for every endpoint
- `src/color.ts` — Kelvin → sRGB approximation and colour helpers
- `src/components/` — `BulbCard`, `ScenePanel`, `ActivityLog`

See the [root README](../README.md) for the API and the protocol behind it.
