# --- UI ----------------------------------------------------------------------
# The bundle is architecture independent, so build it natively even when the
# target platform is emulated.
FROM --platform=$BUILDPLATFORM node:22-alpine AS ui
WORKDIR /app/frontend

RUN corepack enable

COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

COPY frontend/ ./
RUN pnpm build

# --- Python dependencies -----------------------------------------------------
FROM python:3.14-slim AS deps
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# --- Runtime -----------------------------------------------------------------
FROM python:3.14-slim

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    YEELIGHT_DB=/data/yeelight.db

COPY --from=deps /app/.venv /app/.venv
COPY main.py pyproject.toml README.md ./
COPY backend/ ./backend/
COPY --from=ui /app/frontend/dist ./frontend/dist

# Discovery and control need the LAN, so run the container with --network host;
# the volume keeps known bulbs, scenes and activity across restarts.
RUN mkdir -p /data
VOLUME ["/data"]

EXPOSE 8000

CMD ["uvicorn", "backend.api:app", "--host", "0.0.0.0", "--port", "8000"]
