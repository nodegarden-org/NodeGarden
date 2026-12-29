# ─────────────────────────────────────────────────────────────
# NodeGarden Hub — Dockerfile
#
# Single image, two jobs:
#   Default CMD  → uvicorn (FastAPI application)
#   Alt entrypoint → python -m nodegarden.init (bootstrap)
#
# docker-compose.yml uses this image for both the fastapi
# service and the nodegarden-init one-shot container.
#
# BUILD CONTEXT: the REPOSITORY ROOT, not ./hub.
#
#   docker build -f hub/Dockerfile .
#
# The root is the context so this image can carry the project's one LICENSE
# file. A distributable artifact should state its license, and keeping a
# second copy of 34 KB of AGPL text inside hub/ to satisfy a narrower context
# would mean maintaining two of them. See the root .dockerignore.
#
# Multi-arch: one image built for linux/amd64 and linux/arm64 from this one
# Dockerfile. There is no per-architecture variant and none is needed —
# scripts/release/build-images.sh builds both under a single tag.
# ─────────────────────────────────────────────────────────────

FROM python:3.12-slim AS base

# Release identity, supplied by scripts/release/build-images.sh. The defaults
# are what a developer build honestly is: not a release.
ARG NODEGARDEN_VERSION=0.0.0-dev
ARG NODEGARDEN_REVISION=unknown

LABEL org.opencontainers.image.title="NodeGarden Hub" \
      org.opencontainers.image.description="NodeGarden Hub — API, MQTT ingestion, camera, OTA and node flashing" \
      org.opencontainers.image.version="${NODEGARDEN_VERSION}" \
      org.opencontainers.image.revision="${NODEGARDEN_REVISION}" \
      org.opencontainers.image.source="https://github.com/nodegarden-org/NodeGarden" \
      org.opencontainers.image.url="https://nodegarden.org" \
      org.opencontainers.image.vendor="NodeGarden" \
      org.opencontainers.image.licenses="AGPL-3.0-only"

# ── System packages ────────────────────────────────────────
# mosquitto          → provides mosquitto_passwd (required for
#                      credential bootstrap and password_file gen).
#                      The Mosquitto broker daemon ships in this
#                      package too but is not started in the image.
# mosquitto-clients  → mosquitto_sub/_pub for diagnostics
# ffmpeg             → timelapse rendering (camera module)
# udev               → udevadm for USB device detection (flash)
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        mosquitto \
        mosquitto-clients \
        ffmpeg \
        udev \
    && rm -rf /var/lib/apt/lists/*

# ── Python dependencies ───────────────────────────────────
# Installed before app code for Docker layer caching.
# requirements.txt changes rarely; app code changes often.
#
# Everything, esptool included, is pinned in requirements.txt so that two
# builds of the same NodeGarden release produce the same flashing toolchain.
WORKDIR /app

COPY hub/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# ── Application code ──────────────────────────────────────
COPY hub/nodegarden/ /app/nodegarden/

# ── Released firmware target bundles ──────────────────────
# The static factory-flash artifacts (bootloader, partition table, otadata
# init + flash manifest) for every firmware target, produced by the firmware
# build and committed. The hub flashes from these; it never compiles firmware
# at runtime. Placed beside the package so FirmwareTargetRegistry resolves
# them the same way here as in a source checkout.
COPY hub/firmware_targets/ /app/firmware_targets/

# ── License ───────────────────────────────────────────────
# The NodeGarden Core license, byte-identical to the repository root copy
# because it IS the repository root copy. AGPL-3.0-only is also declared in
# the OCI labels above; this is the readable text those labels refer to.
COPY LICENSE /app/LICENSE

# ── Runtime configuration ─────────────────────────────────
# No data directories created here — they are volume mounts
# managed by docker-compose.yml. The container runs as the
# PUID:PGID specified in .env (default 1000:1000).

# The release version this image reports on /api/health when nothing
# overrides it. docker-compose.yml still passes NODEGARDEN_VERSION from the
# installer's .env — this only means a released image run on its own tells
# the truth about itself instead of saying "unknown".
ENV NODEGARDEN_VERSION=${NODEGARDEN_VERSION}

EXPOSE 8000

# Health check uses stdlib only (no curl/wget needed)
HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).close()"

# ── Default entrypoint: FastAPI ───────────────────────────
# For the init container, docker-compose.yml overrides this
# with: entrypoint: ["python", "-m", "nodegarden.init"]
CMD ["uvicorn", "nodegarden.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--timeout-graceful-shutdown", "25", \
     "--ws-ping-interval", "30", \
     "--ws-ping-timeout", "10"]
