# NodeGarden Hub — Install

Use Open Alpha 4 on a trusted local network under supervision. Read the
[testing limits](SECURITY.md#current-scope) first. Keep a backup and use
a spare card. A release is available only when the
[Alpha 4 pre-release](https://github.com/nodegarden-org/NodeGarden/releases/tag/v0.1.0-alpha.4)
is public. If the files or verification materials are missing, stop.

For an existing installation, read [Before an upgrade](#before-an-upgrade)
and [Backup and restore](docs/operations/backup-and-restore.md) first.
Both modes use the same Compose topology and persistent stores. They differ
in the host changes they make.

## Verify the download

Get the file for your platform, `SHA256SUMS` and `SHA256SUMS.sig` from
the same pre-release. Obtain [Release.pem](https://nodegarden.org/channels/Release.pem)
and confirm its SHA-256 independently before trusting it. The fingerprint
for this release is `7dbb8ae061988eb6acd6dddf576ae121c1ea4685369aa4782134a4fad50ab174`.
In a fresh directory with those files, use OpenSSL 3 and GNU coreutils.

```sh
sha256sum Release.pem
openssl pkeyutl -verify -rawin -pubin -inkey Release.pem -in SHA256SUMS -sigfile SHA256SUMS.sig &&
  sha256sum --check --ignore-missing SHA256SUMS
```

Continue only after signature verification succeeds and **each file you intend
to use** appears with `OK`. Keep the original filenames. See the release notes
for the separate signatures on additional sources and notices.

## Raspberry Pi 4B

1. On an x86-64 Debian-based Linux desktop, verify
   `nodegarden-setup-0.4.0-linux-amd64.deb`. Open the package in the system
   installer, install it and launch NodeGarden Setup.
2. Select the Pi 4B image in Setup. For a local copy, verify
   `nodegarden-0.1.0-alpha.4-pi4-arm64.img.xz` and select the compressed
   file. Both paths require internet access to the [signed Alpha catalog](https://nodegarden.org/channels/alpha.json)
   and its [signature](https://nodegarden.org/channels/alpha.json.sig).
   If verification fails, check the clock and connection. Stop if it still fails.
3. Configure Wi-Fi or connect Ethernet. **Writing erases the entire selected
   card.** Check its capacity and identity, then wait for writing and readback
   to finish before removing it.
4. Boot the Pi from the card. On the same network, open
   [nodegarden.local](http://nodegarden.local), wait for **Open NodeGarden**
   and follow [Your first visit](docs/user-guide/getting-started.md).

## Installing on a machine you already use

Verify and extract `nodegarden-0.1.0-alpha.4.tar.gz` on Linux amd64 or arm64.
Open a terminal in the extracted directory containing `install.sh`. Both
Hub and frontend images must be accessible from GHCR. Use a dedicated
absolute `NODEGARDEN_BASE` (default `/opt/nodegarden`) outside the checkout.

```bash
sudo ./install.sh
```

Run this from the verified Existing-Linux bundle. This is `--mode=host`,
the default. Review the plan and any further prompts for missing software
or network choices. Without additional opt-ins it leaves your host identity
and time service alone.

By default the installer leaves the following host settings alone.

- Hostname and mDNS identity
- Existing time service
- Host firewall policy (review Docker port publishing separately)
- Existing Docker installation and Docker group membership

It prints a suggested URL and fallback. Check reachability from the intended
network. An example with a custom port follows.

```
NodeGarden is ready.

Open:
  http://myserver.local:8080

Fallback:
  http://192.168.1.25:8080

Data:
  /opt/nodegarden

Diagnostics:
  /opt/nodegarden/nodegarden-report
```

## Installing on a machine NodeGarden owns

This mode is for a dedicated machine with the prepared appliance payload,
Docker and Compose v2 already present. Appliance automation uses
`./install.sh --mode=appliance` as root. Running it alone does not create
a bootable appliance image. Host changes include the `nodegarden` hostname,
Avahi, Chrony and USB rules by default. Check the chosen ports and mDNS
from the intended network.

Appliance mode runs without a terminal or confirmation. A valid explicit
`HUB_ADDRESS` or a valid saved address bypasses the installer's wait.
Otherwise it waits for an unambiguous usable LAN address and records the
observation in `<base>/.appliance-network`. Ethernet can supply that address.
[Flash-time Wi-Fi provisioning](docs/distribution/APPLIANCE_WIFI_ONBOARDING.md)
is available on supported images. The [Pi installation](#raspberry-pi-4b)
uses Setup. The appliance installer alone does not write an SD card.

On later boots, [convergence](scripts/appliance/firstboot/nodegarden-appliance-converge)
checks LAN availability before Compose and again after health checks before
READY. It can correct a stale automatically managed provisioning seed under
strict conditions. Manual pins and ambiguous addresses need operator review.
The seed in `.env` alone does not establish current reachability.

Appliance mode creates or reuses a dedicated account (default `nodegarden`).
It creates new accounts with a non-login shell and rejects zero runtime IDs.

## Flags

| Flag | Use |
|------|-----|
| `--mode=host` | **Default.** Existing Linux machine. Review the plan and any host opt-ins. |
| `--mode=appliance` | Dedicated machine. NodeGarden owns hostname, mDNS, NTP and udev. |
| `--yes` / `-y` | Approve the printed plan without prompting. Never prompts, never guesses. Implied by `--mode=appliance`. |
| `--with-usb-flashing` | Install USB serial permission rules. Verify board and port separately. `--no-usb-flashing` skips rule setup. |
| `--with-ntp-server` | Let NodeGarden serve NTP to nodes via Chrony. Changes a shared host resource. `--no-ntp-server` skips host opt-in. Appliance time setup follows appliance mode. |
| `--with-docker-group` | Add your user to the `docker` group. This is root-equivalent access. |
| `--install-docker` | Permit Docker installation when absent in host mode. Required for that case with `--yes`. Appliance preflight rejects missing Docker even with this flag. |
| `--dev` | Developer install. See below. |
| `--build` | Build images from a source checkout. Developer only. |

Examples:

```bash
sudo ./install.sh                                   # existing machine, review plan
sudo ./install.sh --with-usb-flashing               # opt into USB permission rules
sudo HTTP_PORT=8088 MQTT_PORT=1884 ./install.sh     # ...on non-default ports
sudo ./install.sh --mode=appliance --yes            # dedicated appliance, unattended
```

### Development flags

`--dev` relaxes version checks independently of host ownership. `--build`
selects source builds separately and requires both Dockerfiles. The parser
does not require the two flags together. A developer installation still
writes to the selected base. With `--build` it tags local images with the
chosen version under the release image names. Use a disposable machine and separate image
store. For checkout work follow the [local workflow](docs/dev/local-stack.md).

## Ports

`HTTP_PORT` (default 80) and `MQTT_PORT` (default 1883) are the **host-side**
ports. Inside the Compose network the services always talk to `mosquitto:1883`
and the hub on 8000, so moving them changes nothing internally.

If a port is taken, the installer detects it during preflight — before it
changes anything — names the process holding it, and stops. It never silently
picks a different port, because the address it hands out to your nodes has to
be the one that actually works. Choose the port yourself:

```bash
sudo HTTP_PORT=8088 MQTT_PORT=1884 ./install.sh
```

The MQTT port you choose is written into each node's factory configuration at
flash time, so nodes dial the port you actually published.

## Time for your nodes

ESP32 nodes have no real-time clock and need a time source.

- **Appliance.** The installer configures Chrony, can disable
  `systemd-timesyncd` and attempts to allow UDP 123 in active ufw.
- **Existing Linux.** The default preserves the time service. Supply an
  existing LAN time source or explicitly opt into Chrony with
  `--with-ntp-server`. Host mode does not itself disable `systemd-timesyncd`
  or configure firewall rules. Review package changes and port conflicts.

A UDP 123 listener is only a local check. Verify synchronization and actual
NTP reachability on the node network separately.

## Hub network selection

`HUB_ADDRESS` is the IPv4 address or hostname an ESP32 on the node WiFi uses
to reach the Hub's MQTT broker. The installer prefers the usable global IPv4
address on the non-VPN default-route interface, excluding loopback,
link-local, Docker/container, Tailscale, WireGuard and tunnel interfaces. If
equal routes or several offline-LAN candidates remain, an interactive install
lists them and asks. It does not silently choose between ambiguous LANs.

`HUB_BASE_URL` is the HTTP origin placed into Hub-generated node commands,
derived as `http://<HUB_ADDRESS>:<HTTP_PORT>` unless supplied or preserved.
`HUB_WIFI_SSID` pre-fills the flash form; leaving it blank is supported.

In host mode `--yes` stops if it needs an address and detection is
inconclusive. An explicit address takes precedence over a valid saved
value. Explicitly changing the address or HTTP port causes the installer
to derive a new URL unless you also supply `HUB_BASE_URL`. Check both
settings and ensure the advertised host stays reachable during OTA.

## Version

[The installer](install.sh) selects the first applicable source in this order.

1. Explicit `NODEGARDEN_VERSION` in the installer environment. An explicitly
   empty value fails.
2. A nonempty `NODEGARDEN_VERSION` in the selected base's `.env`.
3. `VERSION` beside the installer in the bundle or repository.

It writes the result to `.env`. Outside `--dev`, empty values and `latest`,
`main`, `master`, `edge`, `nightly` and `dev` are rejected. A permitted
string alone proves neither release identity nor availability. The Hub's
`/api/health` version can reflect the configured value.

A bundle lacks source build contexts and the developer override.
Existing-Linux installs normally pull the required images. A complete set
of matching local tags can be used after a failed pull. Appliance mode
skips the pull when all required images are already present. Verify actual
image identities in either case.

## Before an upgrade

1. Obtain the approved target installer, configuration and compatible Hub
   and frontend images together. Check the source and target schema,
   migration notes, available storage and the exact previous software.
   Stop if compatibility or image identity is uncertain.
2. Reconcile active jobs and capture a matched
   [backup and isolated restore rehearsal](docs/operations/backup-and-restore.md).
   Test a fresh install and a populated upgrade separately. Keep the old
   software and pre-migration data together.
3. For an authorized Existing-Linux change, use the matching bundle with
   the same mode, base and reviewed host options. Supply the intended
   `NODEGARDEN_VERSION` explicitly if changing the saved pin. Check the
   plan before proceeding. A newer bundle alone can leave the old pin
   in effect. Keep appliance changes within their qualified image process.
4. Verify init, actual images, services, history and pending operations.
   Reload existing browser tabs. Review differences before reconnecting
   devices. A generic `pull` and `up` cannot perform these checks.

On failure, stop further changes and isolate the affected installation.
Record the failed gate, actual images and last committed migration.
A later failure can leave earlier changes applied. Preserve new data and
reconcile any intervening device actions. Rehearse recovery on a copy
using the matching prior software and data. Reverting code or lowering
a tag cannot undo a migration. There is no automatic rollback.

## What it sets up

Always, in both modes:

- `<base>/data` and `<base>/config` with the seven [bind directories](docs/DOCKER_COMPOSE.md#directory-structure)
- `.env` with detected PUID/PGID, timezone, dialout GID, pinned version,
  ports and node-reachable Hub network values
- `docker-compose.yml` and `mosquitto.conf`
- `install.log`, `.uninstall-state` and `nodegarden-report`
- The Compose stack, verified healthy before the install is called done

Host-level services (hostname/Avahi, Chrony, udev, firewall) are governed by
the mode and the opt-ins — see [`docs/HOST_SERVICES.md`](docs/HOST_SERVICES.md).

Host mode uses `SUDO_USER` and warns but falls back to `0:0` when run
directly as root. Review the runtime identity before approving. With a
non-root runtime user the installer recursively assigns existing data and
config trees to that UID and GID. Check actual permissions and ownership
after file placement. Missing `dialout` produces a warning and a fallback
GID of 20. Verify device permissions and the physical board independently.
Browser USB requires separate browser permissions and qualification.

## Success means healthy

The installer does not finish when `docker compose up` returns. It verifies
that `nodegarden-init` exited 0, that InfluxDB, Mosquitto, FastAPI and Nginx
are healthy, that SQLite and the broker credentials are bootstrapped, that
firmware storage exists, that `/api/health` reports **`healthy`** — not
`degraded` — and that the UI answers on the port it is about to print.

A `degraded` Hub can answer HTTP 200 with MQTT disconnected or InfluxDB
unreachable. The installer rejects this status. It checks file presence and
nonzero size for SQLite and the broker file, and directory existence for
firmware. It only warns on a reported version mismatch. Stop and resolve
such a mismatch even if the other checks pass.

## Re-running the installer

Directory creation preserves existing files, but a rerun can change
ownership, rewrite managed `.env` values, apply migrations and update host
services. Existing custom keys are carried forward. Changed shipped files
keep one previous copy as `.bak`. This cannot recover application data.

`<base>/.uninstall-state` records installation changes. Later runs can
replace earlier values. Record initial hostname, service and firewall
state independently before the first change.

## Diagnostics

```bash
/opt/nodegarden/nodegarden-report
```

Use the actual base if customized. The report includes selected environment
fields, versions, host details, service status, health, port listeners, the
change record and bounded log tails. The allow-list for structured fields
does not guarantee that logs are free of personal data or credentials.
Review and redact locally before sharing a minimal excerpt with test support.

## Privileges

The installer needs root in both modes. Review these actions before use.

| Action | Needs root because | Mode |
|---|---|---|
| Create `/opt/nodegarden` | `/opt` is not user-writable | both |
| `chown` data/config to runtime PUID:PGID | Assigning ownership to another user | non-root runtime |
| Install Docker if absent | Shared host software | approved host install only |
| Run Docker | Docker's socket is root-owned unless you are in the `docker` group | both |
| Write `/etc/udev/rules.d/...` | System udev directory | opt-in / appliance |
| Write `/etc/chrony/conf.d/...`, install chrony | System config and package install | opt-in / appliance |
| `hostnamectl set-hostname`, restart Avahi | System identity | appliance only |
| `usermod -aG docker` | Group membership | opt-in only |
| `ufw allow 123/udp` | Firewall state | appliance only |

Review the host changes before starting. Appliance installation also needs
privileges to create its service account when absent.

## Node discovery and a Hub address that changes

`HUB_ADDRESS` is set at installation time and written into each node's factory
NVS image at flash time, so a normal Existing-Linux install has **no** hidden
dependency on the host being called `nodegarden`. That stored address is
always what a node tries first.

If DHCP moves the Hub or the stored address is wrong, MQTT discovery can
help when the appliance name is reachable. After MQTT
has been unreachable for 30 seconds on a *working* Wi-Fi link, the node
resolves `nodegarden.local` over mDNS, reconnects to whatever answers, and
once that address has actually carried a connection it is written back to NVS
for future boots. A lookup that fails changes nothing: the known address is
kept and the existing retry/backoff continues, and lookups are spaced a minute
apart so a Hub that is simply switched off does not become a query loop.

`nodegarden.local` is the recovery path, never the primary one. It works when
something on the LAN publishes that name: an appliance install does, and
verifies it. A host-mode install does not claim the name, so a node flashed
against a host-mode Hub recovers only if that Hub's address is otherwise
stable — which is the reason to give a host-mode Hub a DHCP reservation. mDNS
blocked by the network (enterprise VLANs) has the same effect. In those cases
the node keeps retrying its stored address, as before.

This fallback is for MQTT. OTA downloads still use the advertised HTTP
URL. Check the address, ports and node reachability separately.

NodeGarden does not register an mDNS *service* record in host mode. It would
have to be added to your Avahi setup, and the completion URL already solves
the problem it would solve, so the installer prints the address instead of
touching Avahi at all.

## Requirements & caveats

- **Debian-based only** (Raspberry Pi OS, Ubuntu, Debian) for Alpha. The
  installer uses `apt` and fails preflight with a clear message elsewhere.
- **Docker with Compose v2.** If Docker is installed but Compose v2 is
  missing, the installer stops and tells you to install
  `docker-compose-plugin`. It will not reinstall Docker over your existing
  installation.
- **First start** runs `nodegarden-init` (SQLite migration, MQTT credential
  bootstrap, InfluxDB setup) before the app starts — this is normal.

## Manage

For a verified installed project only, adjust the base as needed. Starting
the stack can run init and change persistent state.

```bash
cd /opt/nodegarden
docker compose ps        # status
docker compose logs -f   # tail logs
docker compose down      # stop (data is preserved)
docker compose up -d     # start
```
