# Multi-arch (linux/amd64 & linux/arm64) Keeper Desk Headless Core Server
# Defaults to ZERO external ports (relay-only mode via outbound Cloudflare E2EE tunnel).
# Build from repository root:
#   docker build -f deploy/linux-server/Dockerfile -t keeper-desk-server:latest .

FROM node:22-bookworm-slim AS frontend-builder
WORKDIR /src/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    KEEPER_DESK_RELAY_ONLY=1 \
    KEEPER_DESK_DATA_DIR=/data

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY backend /app/backend
COPY --from=frontend-builder /src/frontend/dist /app/frontend/dist

VOLUME ["/data"]
# No port exposed by default (zero inbound surface).
# For optional LAN Web UI, pass KEEPER_DESK_HOST=0.0.0.0 KEEPER_DESK_PORT=8765 and publish -p 8765:8765.

# Note: Mount or install the official `agy` CLI and its login state directory (e.g. ~/.gemini / ~/.config)
# into the container, or set AGY_BINARY if mounted at a custom path.
ENTRYPOINT ["python", "/app/backend/sidecar_entry.py"]
