# Local Development Stack

Use this workflow to rebuild the [services](../development/architecture.md)
in a disposable development environment. For installation on a Pi or
another host, see [SETUP.md](../../SETUP.md).

## Why this document exists

Compose behaves differently depending on which files are loaded, and the
difference decides whether your frontend source changes actually reach the
browser. Getting this wrong produces a silently stale bundle — you test an
old build and believe it is the new one.

Run every command below **from the repo root**.

## Start with a focused test

You can work on a fresh checkout without starting services. For the Hub,
use an isolated Python 3.12 environment with [Hub dependencies](../../hub/requirements.txt)
and pytest, as in [CI](../../.github/workflows/ci.yml). This example runs
the ingestion tests with temporary SQLite data and a test double for InfluxDB.

```bash
(cd hub && python -m pytest -q tests/test_ingestion_error_payloads.py)
```

For UI work, follow the [frontend checks](../../frontend/README.md) with
Node.js 22. To validate the Compose files without starting the stack, use
Docker with the Compose plugin (v2 or later) and run this from the checkout.

```bash
NODEGARDEN_VERSION="$(cat VERSION)" docker compose config --quiet
```

This checks the model only. A fresh checkout alone does not prepare
the host directories or install the broker configuration.

## Before starting Compose

> [!WARNING]
> Use an isolated development host or VM with disposable data. A second
> checkout or worktree does **not** isolate Compose projects, persistent
> volumes, bind mounts, host ports, MQTT brokers or connected devices.
> Copying [.env.example](../../.env.example) keeps shared defaults.
> Stop if any target overlaps a real installation.

These steps assume an initialized development environment. Check the
resolved Compose project, mount sources, ports and version before starting
services. Keep runtime data and credentials out of Git.

- Check the Docker context and set a distinct `COMPOSE_PROJECT_NAME`.
  The default is `nodegarden`. Even a different project can reuse the
  same host paths and local image tags on the same Docker daemon.
- Set `NODEGARDEN_VERSION` to the intended pinned version. Compare it with
  [VERSION](../../VERSION). Verify `NODEGARDEN_BASE` points to development
  data. The default is `/opt/nodegarden`.
- The [Compose file](../../docker-compose.yml) requires existing mount
  sources. Verify `data/sqlite`, `data/influxdb`, `data/mosquitto`,
  `data/snapshots`, `data/timelapse`, `data/firmware` and `config/mosquitto`
  with its [broker configuration](../../config/mosquitto/mosquitto.conf).
  Check access for `PUID` and `PGID`. The API also mounts `/dev` with serial
  device access. Keep physical boards out of the development environment.
- HTTP and MQTT default to ports 80 and 1883 on all IPv4 interfaces.
  For host-only work, set `HTTP_BIND_ADDR` and `MQTT_BIND_ADDR` to
  `127.0.0.1` and choose free host ports. The examples use `HTTP_PORT=8080`.
  The internal ports stay the same. Check `HUB_ADDRESS` and `HUB_BASE_URL`
  separately. Direct Compose use doesn't derive them from the published
  HTTP port.
- Inspect `docker compose config` locally. Its output can contain sensitive
  settings. Stop if the project, data or network overlaps a live installation.

## Start the stack / apply source changes

```bash
docker compose up -d
```

Compose automatically loads [docker-compose.override.yml](../../docker-compose.override.yml)
alongside `docker-compose.yml`, and that override sets `pull_policy: build`
on the three locally-built services (`nodegarden-init`, `fastapi`, `nginx`).
The first two share one Hub image. Docker can reuse unchanged build layers.

A change under `frontend/src/` invalidates the `COPY frontend/ ./` layer in
[frontend/Dockerfile](../../frontend/Dockerfile). The build stage runs
`npm run build` and copies the resulting assets into the nginx image.

## Rebuild only the frontend

With the dependencies already running and healthy, target nginx alone.

```bash
docker compose up -d --no-deps --build nginx
```

`--no-deps` leaves the other services alone. Use the full stack command
when a change also requires a new Hub image.

## Demo data

For a read-only tour use [Explore NodeGarden](../user-guide/getting-started.md).
It works without a database import.

The [Hub liveness tests](frontend-demo-dataset.md#hub-tests) use synthetic
nodes in a temporary SQLite database. They run without a Compose stack.

## Simulate nodes

The [node simulator](../../tools/nodesim/README.md#install-and-run) is a
real MQTT participant. Use a separate Python environment (3.11 or later)
in the source checkout. Check the scenario, explicitly select the isolated
broker host and published MQTT port, and use test-only access settings.
A broker on localhost can still belong to a live Hub. Simulated nodes
can announce themselves, accept configuration and publish readings
through the same Hub ingestion path as physical nodes.

For an offline check, the [payload tests](../../tools/nodesim/tests/test_phase1.py)
use a fake MQTT client. The live end-to-end test requires its own
disposable stack.

---

## Check which Compose files are active

The [deployment overview](../DOCKER_COMPOSE.md#overview) describes the
base stack. An explicit `-f` list or `COMPOSE_FILE` can omit the local
override.

| Files selected | Frontend behaviour |
| --- | --- |
| Default pair or both files explicitly, base first | Builds the local nginx image from source. |
| `docker-compose.yml` alone | Uses the versioned frontend image. Local edits do not enter it. |

### The build context is the repository root

Both images are built with the repository root as the Docker build context
and an explicit Dockerfile. For the [Hub](../../hub/Dockerfile), run this
from the checkout.

```bash
docker build -f hub/Dockerfile .
```

That is what lets each image carry the one root `LICENSE` instead of the
project maintaining a copy inside `hub/` and another inside `frontend/`.
The root [`.dockerignore`](../../.dockerignore) excludes new top-level
paths by default and admits the files the images need.

The [installer](../../SETUP.md) deploys only the base Compose file.
Its `--build` option uses the source checkout and tags images with the
pinned version. The development override uses local tags. Sharing a
Dockerfile does not establish release identity.

---

## Verify what nginx is actually serving

Compare the entry asset names from the isolated nginx service with a
fresh [local frontend build](../../frontend/README.md#check-a-change)
from the same checkout.

```bash
# what nginx serves
curl -fsS http://127.0.0.1:8080/ | grep -oE '/assets/index-[A-Za-z0-9_-]+\.(js|css)'

# what the current sources build to
grep -oE '/assets/index-[A-Za-z0-9_-]+\.(js|css)' frontend/dist/index.html
```

Check that both commands found assets. Matching names are a quick check
of the entry bundle. If they differ, check the selected Compose files
and build inputs before rebuilding. The host `frontend/dist/` is excluded
from the Docker build context. The image builds its own copy.

---

## Health check

```bash
docker compose ps --all
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/nginx-health
curl -sS http://127.0.0.1:8080/api/health
```

Look for exit code 0 from `nodegarden-init` and healthy `influxdb`,
`mosquitto`, `fastapi` and `nginx` services. Expect 200 from `/` and
204 from `/nginx-health`.

Read `status` and `components` in the [API response](../../hub/nodegarden/api/health.py).
A working stack reports `healthy`. MQTT or InfluxDB failure can yield
`degraded` with HTTP 200. A failed SQLite check yields HTTP 503.

[Architecture](../development/architecture.md) · [Documentation](../README.md)
