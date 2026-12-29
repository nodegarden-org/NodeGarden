# NodeGarden — Docker Compose Architecture

> Layer 2 document. Covers the hub deployment stack.
> Companion to: ARCHITECTURE_HAPPY_PATH.md (Layer 1), sqlite_files.md,
> influxdb_measurement_design.md, api_endpoints.md, HOST_SERVICES.md
>
> Status: **Architecture Freeze**

---

## Overview

The Docker Compose file defines the complete NodeGarden hub stack. Four
long-running containers handle application logic and one init container
prepares persistent state when Compose runs init. Restarting an individual
container does not re-run the bootstrap sequence.

**Avahi, Chrony and the USB rule are host integrations.**
These integrations are standard on the appliance. Host mode supports
Chrony and USB rules by opt-in and leaves hostname and mDNS to the host.
See the architecture split below and [host services](HOST_SERVICES.md).

Target platform: Raspberry Pi 4 (ARM64). All images are multi-arch and
run on x86\_64 for development.

Requires Docker Engine with the Compose v2 plugin. The stack uses
`depends_on` with `service_healthy` and `service_completed_successfully`
conditions, which require Compose v2. The installer checks for Compose v2 during preflight.

### Update Model

Follow [Before an upgrade](../SETUP.md#before-an-upgrade) for the installed
product. First verify authorization, compatible installer and image
identities, and a complete [backup and isolated recovery rehearsal](operations/backup-and-restore.md).
Check fresh installation and a populated upgrade separately.

The base file pins Hub and frontend through `NODEGARDEN_VERSION`. A
`docker compose pull` only fetches images. A subsequent `up` can change
the database and runtime state before a later check fails. Verify init,
health, paired assets and stored data. Never point an older image at a
migrated database as a rollback plan. InfluxDB and Mosquitto are pinned in
Compose itself and require their own compatibility review.

A checkout can auto-load [docker-compose.override.yml](../docker-compose.override.yml),
building local Hub and frontend tags. It still needs an explicit version
and pre-existing mounts. Keep its Docker project, ports, devices and data
isolated. See the [development workflow](dev/local-stack.md).

---

## Architecture Split

### Container requirements

What the stack genuinely needs in order to run:

- **Docker Engine with the Compose v2 plugin**
- The data and config directories under `NODEGARDEN_BASE`, created by the
  install script with the right ownership
- A `.env` supplying at least `NODEGARDEN_BASE`, and a pinned
  `NODEGARDEN_VERSION`
- The host-side ports `HTTP_PORT` and `MQTT_PORT` being free

FastAPI also mounts the host’s `/dev`. Do not expose real devices to a
rehearsal. Host integrations are covered below.

### Host integrations (not container requirements)

Services that require direct access to LAN interfaces or system hardware.
Managed by the install script, never by Docker Compose. Standard on the
Appliance; opt-in when installing onto an existing Linux machine. Full
documentation including install steps, configuration, and edge cases is in
**HOST_SERVICES.md**.

- **Avahi** — mDNS, advertises `nodegarden.local` on the LAN.
  *Appliance only.* Host mode never claims the machine's identity.
- **Chrony** — NTP server for ESP32 nodes. *Appliance standard; host mode
  opt-in (`--with-ntp-server`).* Nodes still need a time source from
  somewhere — an existing LAN NTP server is a perfectly good answer.
- **udev rules** — USB-Serial permissions for ESP32 flashing. *Appliance
  standard; host mode opt-in (`--with-usb-flashing`).* The installer warns and
  uses GID 20 if `dialout` is missing. Check actual device permissions,
  board and port before Hub USB use. Adapter IDs alone cannot identify
  the target. Browser USB has separate requirements.

### Docker Services — Boot Chain

```
influxdb starts (autonomous, no dependencies)
    │
    ▼ service_healthy
nodegarden-init runs (SQLite migration, credentials, password_file, InfluxDB setup)
    │
    ▼ service_completed_successfully
mosquitto starts (reads password_file)
    │
    ▼ service_healthy
fastapi starts (connects to Mosquitto, InfluxDB, reads SQLite)
    │
    ▼ service_healthy
nginx starts (proxies to FastAPI, serves React SPA)
```

---

## Services

### InfluxDB

Time-series database. Stores sensor readings, diagnostics, battery data,
and calibration streams across four measurements defined in
`influxdb_measurement_design.md`.

- **Image:** `influxdb:1.8.10` (pinned in Compose file, multi-arch)
- **Network:** Internal only, no external port
- **Auth:** Disabled. Init and FastAPI use the bridge network. Keep access restricted to trusted services.
- **Tuning:** Cache limited to 128 MB (Pi-friendly), series limit 100K
- **Telemetry:** Disabled (`INFLUXDB_REPORTING_DISABLED`)
- **HTTP access logs:** Disabled (reduces SD card writes)
- **Profiling endpoint:** Disabled (`INFLUXDB_HTTP_PPROF_ENABLED`)
- **Health check:** `influx -execute 'SHOW DATABASES'` (proves query engine is ready, not just HTTP listener)
- **Stop grace:** 60s (WAL flush, TSM compaction on slow SD cards)
- **Setup:** Handled entirely by nodegarden-init via HTTP API. No `INFLUXDB_DB` auto-creation
- **Version rationale:** 1.8 is the last version with native Continuous Queries. 2.x requires Flux tasks — significantly more complex for simple downsampling

### nodegarden-init

One-shot bootstrap service. Same image as FastAPI, different entrypoint
(`python -m nodegarden.init`). Downstream services wait for exit 0.

[Init](../hub/nodegarden/init/__main__.py) runs in this order.

1. Open SQLite in WAL mode, check the database and apply pending
   [migrations](../hub/nodegarden/init/migrate.py). Each migration and
   its `schema_version` row commit together. Earlier commits survive a
   later failure.
2. Synchronize board profiles and seed missing settings.
3. Bootstrap missing broker roles and reconcile legacy plaintext in the
   hash field without rotating the canonical credentials.
4. Generate `password_file` using `mosquitto_passwd` and atomic rename.
5. Bootstrap the `nodegarden` database, retention policies (initially
   `rp_raw` 90 days, `rp_downsampled` 365 days) and continuous queries.
   Database creation includes retry for API readiness.

- **Image:** `ghcr.io/nodegarden-org/hub:${NODEGARDEN_VERSION:?}`
- **Restart:** `"no"` (must not auto-restart; nonzero exit blocks dependent startup)
- **Mounts:** `data/sqlite` (read-write), `config/mosquitto` (read-write, writes password\_file)

### Mosquitto

MQTT broker. Routes messages between ESP32 nodes and FastAPI. Persists
retained messages (critical for `hardware_info` during onboarding) and
client session state.

- **Image:** `eclipse-mosquitto:2.0.20` (pinned in Compose file, multi-arch)
- **External port:** `MQTT_PORT` (default 1883) maps to broker port 1883
- **Auth:** Global (`allow_anonymous false` + `password_file`). Port 1883 is the only listener and requires credentials. `per_listener_settings true` must NOT be reintroduced — see the offline-queue note below
- **Config mount:** Mosquitto reads `mosquitto.conf` and `password_file`. The bind is writable in the shipped model even though init manages the password file
- **Data mount:** Read-write. Retained messages, session persistence
- **Message size limit:** 256 KiB (global, set before listener blocks). Far above normal payloads but prevents accidental oversized publishes. Images and OTA use HTTP, not MQTT
- **Persistence autosave:** 60 seconds. The clean-restart test covers a persistent session and queued backlog. Periodic saves cannot guarantee a loss-free recovery after an abrupt failure.
- **Offline queue:** `max_queued_messages 8000`, `max_queued_bytes 8388608`. Explicit so Mosquitto's 1000-message default does not silently define the reliability contract. On overflow Mosquitto keeps the oldest queued messages and drops newly arriving ones
- **Health check:** anonymous `mosquitto_sub -E` against port 1883 must be *refused* (exit code 5 = not authorised), which proves the broker is listening, speaking MQTT and enforcing auth. A dead broker exits 1. This replaced an anonymous loopback listener that required `per_listener_settings true`
- **Stop grace:** 30s (retained message persistence)
- **Credential changes:** See [MQTT credential system](#mqtt-credential-system). Restarting Mosquitto alone does not regenerate the file
- **Upgrade note:** `password_file` is marked as deprecated in newer Mosquitto versions in favor of plugin-based auth. Not a concern while pinned at 2.0.20, but must be reviewed if upgrading to Mosquitto 3.x

### FastAPI

Hub application service. API, MQTT ingestion, command dispatch,
calibration orchestration, camera snapshot ingestion, OTA delivery,
and USB flashing.

- **Image:** `ghcr.io/nodegarden-org/hub:${NODEGARDEN_VERSION:?}`
- **Network:** Internal only, no external port (Nginx proxies everything)
- **Dependencies:** nodegarden-init (completed), InfluxDB (healthy), Mosquitto (healthy) — all three explicit in Compose
- **MQTT credentials:** Read from SQLite (`hub_secrets`), not from `password_file`
- **USB access:** cgroup rules for USB-Serial device classes (major 188 ttyUSB, major 166 ttyACM) plus the `/dev` mount and a supplementary numeric group. Host permissions and physical target checks still apply.
- **Health check:** Python `urllib` checks HTTP success on `/api/health`
  with a 3s timeout. The [endpoint](../hub/nodegarden/api/health.py)
  returns 503 for SQLite failure. A disconnected MQTT client or failed
  InfluxDB ping can yield `degraded` with HTTP 200. Installation requires
  `healthy` in the response body.
- **Stop grace:** 30s. Dockerfile must set `uvicorn --timeout-graceful-shutdown 25` (under the Compose grace period)
- **Runtime reconnects:** Application-level responsibility, not Compose. If Mosquitto or InfluxDB restart during operation, FastAPI reconnects autonomously (MQTT reconnect loop, InfluxDB retry/backoff, SQLite busy timeout)

### Nginx

Reverse proxy and frontend. Custom image containing the React SPA and
Nginx configuration. No host volumes — everything is baked into the image.

- **Image:** `ghcr.io/nodegarden-org/frontend:${NODEGARDEN_VERSION:?}`
- **Base image:** `nginxinc/nginx-unprivileged:1.27-alpine` or equivalent
- **External port:** `HTTP_PORT` (default 80), mapped from internal 8080 (non-root, no capability needed)
- **No user override:** Nginx writes no NodeGarden data on host mounts. The image manages its own internal user
- **No volumes:** SPA files and Nginx config are release artifacts, not user data. Verify the frontend image together with its Hub release
- **Routing (baked into image):**
  - `/api/*` → FastAPI reverse proxy
  - `/ws/*` → FastAPI WebSocket upgrade (`proxy_http_version 1.1`, upgrade headers, `proxy_read_timeout 3600s`)
  - `/*` → React SPA (`try_files $uri $uri/ /index.html`)
  - `/nginx-health` → `return 204` (dedicated health endpoint, `access_log off`)
- **Health check:** `wget` against `/nginx-health` (Alpine includes wget, not curl)
- **No HTTPS:** Keep published ports on a trusted LAN. Remote access is outside the supervised scope

---

## Directory Structure

```
/opt/nodegarden/
├── docker-compose.yml
├── .env                             ← generated by install script
├── config/
│   └── mosquitto/
│       ├── mosquitto.conf           ← shipped with install, rarely changed
│       └── password_file            ← generated by nodegarden-init
└── data/                            ← coordinate all stores before backup
    ├── sqlite/
    │   └── nodegarden.db            ← SQLite state, may have WAL/SHM companions
    ├── influxdb/
    ├── mosquitto/                   ← retained messages, session state
    ├── snapshots/                   ← node/year/month/day, capture-specific JPEG
    ├── timelapse/                   ← node directory with rendered MP4s
    └── firmware/                    ← immutable artifacts, generations, current.json
```

This example uses the default `NODEGARDEN_BASE`. The installer creates
all seven directories. Bind mounts use `create_host_path: false`. A missing
directory can prevent startup. FastAPI needs `data/firmware` mounted at
`/data/firmware` even when the Hub image contains a bundled release.
The installer also writes host metadata outside these binds. See
[Backup and restore](operations/backup-and-restore.md) for the full set.

---

## Environment Variables

[.env.example](../.env.example) illustrates the keys. The installed `.env`
contains the resolved base, runtime IDs, timezone, port bindings, version
and node-facing values. Keep it private, including preserved custom keys.
`HUB_ADDRESS` is the broker host for nodes. Check `HUB_BASE_URL` separately
for HTTP downloads and `HUB_WIFI_SSID` for the flash form prefill.

The installer uses explicit `NODEGARDEN_VERSION` first, then a nonempty
pin from the selected base's `.env`, then `VERSION` beside the installer.
An empty override fails. See [version selection](../SETUP.md#version).
Compose itself requires a nonempty value and does not read `VERSION` or
enforce the installer's floating-tag restrictions. Check shell overrides
and actual image identities as well as the version reported by the Hub.

`HTTP_PORT` and `MQTT_PORT` are host-side bindings only. Internal traffic
always uses `mosquitto:1883` and the hub on 8000 regardless of what they are
set to. The installer detects a port conflict during preflight, before it
mutates anything, and asks the user to choose rather than auto-incrementing.
The chosen `MQTT_PORT` reaches the fastapi service as `HUB_MQTT_PORT` and is
written into each node's factory NVS image, so nodes dial the published port.

An explicit address or a valid existing one takes priority over detection.
Interactive host installs can prompt. Unattended host installs stop on
ambiguity. Appliance installs wait for a usable unambiguous address when
they need detection. Later appliance boots check current LAN availability
independently of this provisioning seed.

`PUID` and `PGID` control the four services with data or configuration
mounts. Nginx uses its image user. Host and appliance selection differ as
described under [runtime detection](#runtime-detection).

---

## Mosquitto Configuration

Placed by the installer under `<base>/config/mosquitto/mosquitto.conf`
and visible to the broker as `/mosquitto/config/mosquitto.conf`.

Key design decisions:

- **No `per_listener_settings`** — it used to be enabled so a loopback listener could stay anonymous for the health check. With it on, Mosquitto 2.0.20 cannot evaluate the per-listener security context of a *disconnected* session, so QoS1 messages for the hub's offline persistent session are dropped instead of queued: an 18-measurement backlog was lost when the hub restarted more slowly than the node reconnected. Auth is global now and the health check probes the authenticated listener
- **`message_size_limit 262144`** — 256 KiB, set globally before any listener block to avoid ambiguity with per-listener settings. Protects against firmware bugs or malformed clients publishing oversized payloads. All legitimate NodeGarden MQTT messages are small JSON (a few hundred bytes to a few KB). Images and OTA use HTTP
- **`autosave_interval 60`** — intentionally below Mosquitto's default of 1800s. Reduces the risk of losing retained `hardware_info` and the hub's persistent session/backlog after an abrupt failure. Periodic rather than a sync per queued message, so write impact on SD/flash storage stays negligible for NodeGarden's small persistence file
- **`max_queued_messages 8000` / `max_queued_bytes 8388608`** — the hub's offline backlog bound, set explicitly rather than inherited. Capacity assumption (not a supported-node-count promise): a node buffers at most 150 measurements in RAM and a measurement payload is ~450 bytes, so 32 nodes flushing full buffers at once is ~4800 messages (~2.2 MB). The byte cap guards the pathological large-payload case; under normal payloads the message count binds first. Queued messages live in broker memory, so neither bound is set to unlimited
- **`log_dest stdout`** — Docker captures logs via json-file driver with rotation. No log files on disk
- **`log_type error/warning/notice`** — no `information` level (too verbose, logs every PUBLISH/SUBSCRIBE). `connection_messages true` logs connect/disconnect events for debugging

The `password_file` is generated by `nodegarden-init` using
`mosquitto_passwd` so the hash format stays compatible with the
Mosquitto version used by the broker.

---

## MQTT Credential System

Two roles defined in SQLite `broker_credentials`:

- **`node_shared`** — one password shared by all nodes, written to NVS during flashing
- **`hub_internal`** — password used by FastAPI to connect to the broker

SQLite `hub_secrets` holds the active plaintext passwords.
`broker_credentials` holds role metadata and derived hashes. Init
[regenerates the password file](../hub/nodegarden/init/mosquitto.py)
from the active secrets at `/config/mosquitto/password_file`. The broker
reads the same file under `/mosquitto/config`. FastAPI reads SQLite and
does not mount this configuration directory.

Alpha Settings displays status. The [operator rotation API](../hub/nodegarden/settings/api.py)
changes the credential in SQLite. In this topology the new password file
must be generated by init and the broker restarted before it takes effect.
Rotating `node_shared` requires re-flashing the fleet. Stop and plan that
separately with the operator. Never rotate as a restore test.

The [node's captive portal](../firmware/src/net/wifi_manager.cpp) responds
to Wi-Fi connection timeout. Repeated MQTT authentication failures do not
trigger BLE recovery. Check the matching database and broker state before
changing either. SQLite alone cannot recover the Hub.

---

## Logging

All containers use the shared logging configuration:

```yaml
driver: json-file
options:
  max-size: "10m"
  max-file: "3"
```

Maximum ~30 MB log storage per container, ~150 MB total for the stack.
Oldest log files are rotated automatically. Sized for SD card longevity.

InfluxDB HTTP access logs are disabled separately
(`INFLUXDB_HTTP_LOG_ENABLED: false`) to further reduce write traffic.
Mosquitto logs at error/warning/notice level only — no per-message
logging.

---

## Install Script Requirements

The install script handles Compose preparation in both installation modes,
plus whatever host integration the mode and the opt-ins allow. Host
integration details (Avahi, Chrony, udev) and which of them apply in which
mode are documented in **HOST_SERVICES.md**. This section covers only
Compose-relevant preparation, which is identical in both modes.

### Prerequisites Check

Docker presence and Compose v2 presence are separate checks, because a
machine can have one without the other:

```bash
# Docker absent, Compose v2 present, or Compose v2 missing are three
# different situations with three different remedies. A machine with
# distro-managed Docker but no Compose plugin must NOT be "fixed" by
# running get.docker.com over the top of it.
detect_docker_state   # -> absent | compose-missing | daemon-down | ready
```

Installer preflight checks the OS family, architecture, disk space, base,
version, Docker, Compose and host ports before preparing the installation.
An existing publication by this stack can be recognized on a rerun.
A missing Compose plugin stops an install with Docker present. Appliance
preflight also refuses absent Docker. Host mode can install it with
consent, requiring `--install-docker` for an unattended run.

### Directory Creation

The installer uses `mkdir -p` for the [seven binds](#directory-structure)
and recursively assigns the data and configuration trees when the runtime
user is non-root. It does not enforce a uniform set of directory modes.
Check effective access and ownership after shipped files have been placed.

### Runtime Detection

- Host mode uses `SUDO_USER`. When run directly as root it can warn and
  fall back to `0:0`. Review the plan before proceeding.
- Appliance mode creates or reuses a service account and rejects zero IDs.
- `DIALOUT_GID` comes from the host group with a warned fallback to 20.
- Timezone detection uses `/etc/timezone`, then `timedatectl` with UTC
  fallback.

### Config Placement

- Place the base Compose file and `config/mosquitto/mosquitto.conf` under the selected base
- Generate `.env` with detected values and explicit `NODEGARDEN_VERSION`

### Full Checklist

See HOST\_SERVICES.md for the complete install script checklist
combining host-service setup and Compose preparation.

---

## Dockerfile Requirements

**Hub image** (`ghcr.io/nodegarden-org/hub`):

- Contains FastAPI application code and `mosquitto_passwd` tool
- Default entrypoint: `uvicorn nodegarden.main:app --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 25`
- Alternative entrypoint for init: `python -m nodegarden.init`
- Must include `esptool` for Hub-Direct Flashing, pinned in
  `hub/requirements.txt` so two builds of a release flash identically
- Multi-arch build: `linux/amd64` + `linux/arm64` under ONE tag, built by
  `scripts/release/build-images.sh`. No architecture-suffixed image names

**Frontend image** (`ghcr.io/nodegarden-org/frontend`):

- Based on `nginxinc/nginx-unprivileged:1.27-alpine` or equivalent
- Contains built React SPA and Nginx site configuration
- Listens on port 8080 (non-root)
- Nginx config includes:
  - `/api/*` reverse proxy to `fastapi:8000`
  - `/ws/*` WebSocket upgrade proxy with `proxy_read_timeout 3600s`
  - `/*` SPA with `try_files $uri $uri/ /index.html`
  - `/nginx-health` returning 204 with `access_log off`
- Multi-arch build: `linux/amd64` + `linux/arm64` under ONE tag, built by
  `scripts/release/build-images.sh`. No architecture-suffixed image names

---

## Decision Log

| Decision | Outcome | Rationale |
|---|---|---|
| Avahi | Host integration (appliance) | Multicast requires physical LAN interface |
| Chrony | Host integration (appliance standard, host opt-in) | Must be NTP server, not just client |
| USB passthrough | cgroup rules + `/dev` mount | Hot-plug capable, no `privileged: true` |
| Init container | One-shot, same image as FastAPI | Solves credential bootstrap, DB migration, InfluxDB setup |
| secret.key / encryption at rest | Rejected | Security theater on single-SD-card system |
| Firmware storage | Required bind | The Hub image ships target files. The writable store holds uploads, published generations and immutable artifacts. |
| Mosquitto ACL file | Deferred to Phase 2 | Two roles in LAN sufficient for Phase 1 |
| .env as secret store | Rejected | Only technical values; secrets in SQLite |
| Nginx config as host mount | Rejected | Config is release artifact, baked into frontend image |
| Nginx user override | Rejected | Nginx writes no host data; image handles its own user |
| Image pinning | Infrastructure images pinned in Compose; app images pinned in production via explicit `NODEGARDEN_VERSION`. No implicit development fallback | Deterministic appliance updates |
| Volume syntax | Long syntax, `create_host_path: false` | Enforces install script directory creation |
| Docker socket for FastAPI | Rejected | Equivalent to root access; no live SIGHUP in Phase 1 |
| InfluxDB version | 1.8 (not 2.x/3.x) | Native Continuous Queries, simpler query language |
| HTTPS in Phase 1 | No | Trusted LAN only |
| InfluxDB auth | Disabled | Unpublished on host, used by init and FastAPI |
| Mosquitto message size limit | 256 KiB | Protects against firmware bugs; all legitimate payloads far smaller |
| .env vs .env.example | Separated | Repo template vs installer-generated production config |
| NODEGARDEN\_VERSION in production | Required (`:?`), never defaulted | A stack that falls back to a floating tag stops being reproducible. There is no `latest` |

---

## Deliverables

| File | Location | Purpose |
|---|---|---|
| `docker-compose.yml` | `/opt/nodegarden/` | Stack definition |
| `mosquitto.conf` | `/opt/nodegarden/config/mosquitto/` | Broker configuration |
| `.env.example` | Repository root | Documents all variables |
| `.env` | `/opt/nodegarden/` | Generated by install script |
| `HOST_SERVICES.md` | Repository / documentation | Host service setup reference |

---

## Next Steps

| Step | Content | Status |
|---|---|---|
| 1. Directory structure | Paths, volumes, rationale | ✅ Done |
| 2. docker-compose.yml | Services, networks, health checks, dependencies | ✅ Done |
| 3. Config files | `mosquitto.conf`, `.env.example` | ✅ Done |
| 4. Host services documentation | Avahi, Chrony, udev rule — install script foundation | ✅ Done |
| 5. Hub-side failure handling | [Recovery and verification](operations/backup-and-restore.md) | Operational qualification pending |
