# NodeGarden — Host Services

> Layer 2 document. Covers host-level services NodeGarden can integrate with.
> Companion to: DOCKER_COMPOSE.md (Compose stack definition)
>
> These services run directly on the host operating system, not in Docker.
> They require direct access to LAN interfaces or system hardware that
> Docker bridge networks cannot provide.
>
> This document is the primary reference for the install script.

---

## Two ownership postures

None of the services in this document are required for the NodeGarden
containers to run. They are *host integrations*, and whether NodeGarden may
install them depends on who owns the machine:

**APPLIANCE STANDARD** — `install.sh --mode=appliance`

The machine is NodeGarden's. It sets the hostname, publishes
`nodegarden.local`, runs Chrony as the NTP server for nodes, disables
`systemd-timesyncd` where it conflicts, installs the ESP32 udev rule, and
opens UDP 123 when `ufw` is active. This is the posture the Appliance image
is built around.

**EXISTING-LINUX OPTIONAL** — `install.sh --mode=host` (the default)

The machine belongs to someone else and NodeGarden is a guest. By default it
installs **none** of these services. It does not rename the host, does not
claim `nodegarden.local`, does not touch the firewall, does not replace or
disable the host's time daemon, and does not modify an existing Docker
installation or `docker` group membership. Everything NodeGarden creates
lives under `NODEGARDEN_BASE` (default `/opt/nodegarden`).

Two integrations can be requested explicitly:

| Integration | Flag | What it changes on the host |
|---|---|---|
| USB flashing | `--with-usb-flashing` | Writes `/etc/udev/rules.d/99-nodegarden-esp32.rules` |
| NTP for nodes | `--with-ntp-server` | Installs/configures Chrony and writes `/etc/chrony/conf.d/nodegarden.conf` |

Declining them does not stop NodeGarden installing. Without USB flashing the
Hub simply cannot flash nodes over USB from this machine; without the NTP
integration the nodes need a time source elsewhere on the LAN.

Whatever NodeGarden does change is recorded in
`$NODEGARDEN_BASE/.uninstall-state` so it can be reversed later.

The sections below describe each service as the **appliance** configures it.
Read them as "what appliance mode does", and as "what the opt-in installs" for
the two integrations that host mode offers.

---

## Target Platform

Closed Alpha targets Debian-based Linux distributions:

- Raspberry Pi OS (primary)
- Ubuntu Server / Desktop
- Debian

The install script uses `apt` for package management and fails preflight with
a clear message on other families. Non-Debian distributions (Fedora, Arch,
etc.) are not qualified for Alpha; the Compose stack itself has no such
restriction — see DOCKER_COMPOSE.md.

---

## 1. Avahi (mDNS)

### Purpose

Advertises `nodegarden.local` on the local network via multicast DNS.
Users type `http://nodegarden.local` in their browser to reach the web UI,
and ESP32 nodes use the name to recover a Hub address that went stale — see
`docs/ARCHITECTURE_HAPPY_PATH.md` for the node side. A node's *primary*
address is the one written into its NVS at flash time; mDNS is how it heals
when that address stops working, not how it normally connects.

Avahi runs on the host because mDNS requires multicast on the physical
LAN interface. Docker bridge networks do not forward multicast traffic.

### Install Steps

**Two packages, not one.** `avahi-daemon` publishes the name;
`avahi-resolve-host-name` — which proves it was published — ships in the
separate `avahi-utils` package. Installing only the daemon leaves every mDNS
check guarded by a `command -v` that is never satisfied, so the checks skip
themselves silently and a required success gate reports success without ever
having run. The appliance installs both, and treats a missing verifier as a
failed install rather than as a reason to skip.

```bash
# ── 1. Install what is missing ────────────────────────────────
#
# avahi-daemon  publishes nodegarden.local
# avahi-utils   provides avahi-resolve-host-name, the verifier

PACKAGES=()
command -v avahi-daemon           >/dev/null 2>&1 || PACKAGES+=(avahi-daemon)
command -v avahi-resolve-host-name >/dev/null 2>&1 || PACKAGES+=(avahi-utils)
[ ${#PACKAGES[@]} -gt 0 ] && apt-get update -qq && apt-get install -y -qq "${PACKAGES[@]}"

# ── 2. Ensure service is enabled and running ──────────────────

systemctl enable --now avahi-daemon

# The verifier must exist. Its absence may not silently downgrade a
# required gate to a pass.
command -v avahi-resolve-host-name >/dev/null 2>&1 || fail

# ── 3. Check for hostname collision ───────────────────────────
#
# If another device on the network already claims
# nodegarden.local, Avahi would append a suffix
# (nodegarden-2.local). This breaks node discovery and
# browser URLs that expect the standard name.
#
# Every lookup is bounded. avahi-resolve-host-name has no timeout of
# its own and never returns for a name that does not exist — which is
# precisely the normal case on a first install.

EXISTING_IP=$(timeout 5 avahi-resolve-host-name -4 nodegarden.local 2>/dev/null \
              | awk 'NF >= 2 {print $2; exit}')
if [ -n "$EXISTING_IP" ]; then
    LOCAL_IPS=$(hostname -I)
    if ! echo "$LOCAL_IPS" | grep -qw "$EXISTING_IP"; then
        echo "WARNING: nodegarden.local already exists on this network ($EXISTING_IP)."
        echo "This may be another NodeGarden hub or a hostname collision."
        echo "If this is a reinstall on the same device, you can safely continue."
    fi
fi

# ── 4. Set hostname ──────────────────────────────────────────

hostnamectl set-hostname nodegarden

# ── 5. Restart Avahi to pick up hostname deterministically ────
#
# hostnamectl propagates via D-Bus, but an explicit restart
# guarantees the new name is advertised immediately on all
# distributions.

systemctl restart avahi-daemon
```

### Configuration

No Avahi configuration changes needed. The default
`/etc/avahi/avahi-daemon.conf` publishes the system hostname as
`<hostname>.local`. Setting the hostname is sufficient.

### Host mode never renames the machine

Everything above is **appliance only**. In `--mode=host` the installer runs
none of it: no Avahi install, no collision check, no `hostnamectl`, no
restart. The machine keeps its own name and its existing Avahi setup is left
exactly as it was.

Instead the installer detects the host's existing identity and prints the URL
that already works, e.g. `http://myserver.local:8080`, with the LAN IP as a
fallback. The user never has to understand hostnames, and never has to rename
a machine to run NodeGarden on it.

`--dev` has nothing to do with this any more. It is orthogonal to `--mode`
and selects developer image behaviour (local tags, `--build` from a source
checkout) only.

### Edge Cases

**Hostname collision:** The check before the rename warns and continues — a
reinstall on the same device legitimately answers to the name already, so it
cannot be fatal there. The decision is made *after* the rename has settled, by
the appliance success gate: it resolves `nodegarden.local` and requires the
answer to be one of this machine's own addresses. If Avahi has renamed this
host to `nodegarden-2.local` because another machine holds the name, the
appliance is not reachable under the name the product promises and node
recovery would point at the wrong machine, so the install fails and says which
address answered. Phase 2+ may support custom hostnames via
`NODEGARDEN_HOSTNAME` in `.env`.

**A name that never resolves:** also a failed appliance install. Avahi running
is not the same as the name being published, and the gate checks the answer
rather than the exit status.

**Avahi already configured:** The install script only sets the
hostname. It does not modify `/etc/avahi/avahi-daemon.conf`. Existing
Avahi services (printer discovery, etc.) continue to work.

**Multiple network interfaces:** Avahi advertises on all active
interfaces by default. On a Pi with both Ethernet and WiFi connected,
`nodegarden.local` resolves on both networks. This is correct behavior
for NodeGarden — nodes may be on either network.

---

## 2. Chrony (NTP Server)

### Purpose

Two jobs. First: syncs the hub's system clock from upstream internet
NTP servers (client). Second: serves NTP time to ESP32 nodes on port
123/UDP (server).

Chrony replaces `systemd-timesyncd`, which is NTP client only and
cannot answer time queries from nodes.

Chrony runs on the host because serving NTP on port 123/UDP requires
binding to the physical network interface and setting the system clock.

**Ownership:** appliance standard; opt-in (`--with-ntp-server`) in host mode.
Host mode never disables `systemd-timesyncd` and never replaces another NTP
daemon, even when the integration is requested — the time stack belongs to
the machine's owner. If the host already answers NTP on UDP 123, NodeGarden
preserves it and points nodes at it. If Chrony then cannot bind the port, the
installer says so and leaves the decision to the user.

### Install Steps

```bash
# ── 1. Disable systemd-timesyncd ──────────────────────────────
#
# Both services bind port 123/UDP. They cannot coexist.
# systemd-timesyncd is client-only; Chrony does both client
# and server.

systemctl disable --now systemd-timesyncd 2>/dev/null || true

# ── 2. Install Chrony ────────────────────────────────────────

if ! command -v chronyd &>/dev/null; then
    apt-get update && apt-get install -y chrony
fi

# ── 3. Check if conf.d is included in main config ─────────────
#
# Debian/Ubuntu/Raspberry Pi OS typically include a confdir or
# include directive for /etc/chrony/conf.d/. The installer must
# verify this rather than assume it.

CHRONY_CONF="/etc/chrony/chrony.conf"
CHRONY_CONFD="/etc/chrony/conf.d"

if ! grep -Eq '^(confdir|include).*/etc/chrony/conf\.d' "$CHRONY_CONF" 2>/dev/null; then
    echo "Adding confdir directive to $CHRONY_CONF"
    mkdir -p "$CHRONY_CONFD"
    echo "" >> "$CHRONY_CONF"
    echo "# Added by NodeGarden installer" >> "$CHRONY_CONF"
    echo "confdir /etc/chrony/conf.d" >> "$CHRONY_CONF"
fi

# ── 4. Write NodeGarden NTP server config ─────────────────────

mkdir -p "$CHRONY_CONFD"

cat > "${CHRONY_CONFD}/nodegarden.conf" << 'EOF'
# NodeGarden NTP server configuration
#
# Makes this host serve NTP time to ESP32 nodes on the local network.
# Nodes query the hub for time synchronization instead of requiring
# their own internet access.

# Serve time to clients on private networks (RFC 1918).
# Covers common home/office subnets regardless of router vendor:
#   192.168.x.x  (most home routers)
#   10.x.x.x     (some enterprise / VPN setups)
#   172.16-31.x.x (less common, but valid)
#
# This is a Phase 1 zero-config tradeoff. The hub is LAN-only with no
# public interface expected. A future installer version can restrict
# these rules to the detected LAN subnet.
allow 192.168.0.0/16
allow 10.0.0.0/8
allow 172.16.0.0/12

# Serve time even when not yet synchronized upstream.
# Without this, Chrony refuses NTP responses until it has synced
# to an internet source. In an offline setup (no internet on the Pi),
# nodes would never get a time reference.
#
# Stratum 10 signals "this clock is not very accurate" but is still
# usable. Once upstream sync succeeds, stratum drops to normal
# values (2-3). For hydroponics monitoring with second-level
# accuracy, stratum 10 is more than sufficient.
local stratum 10
EOF

# ── 5. Enable and start Chrony ────────────────────────────────

systemctl enable --now chrony
systemctl restart chrony
```

### How It Works

```
Internet NTP servers
    │
    ▼ (upstream sync, when internet is available)
Chrony on Hub (port 123/UDP)
    │
    ▼ (serves time to local clients)
ESP32 Nodes query hub IP or nodegarden.local on port 123
```

### Raspberry Pi Without Hardware RTC

Raspberry Pi 4 has no battery-backed real-time clock. After a power
loss, the system clock has no reliable reference until either Chrony
syncs upstream (internet available) or the last known time is
approximated from filesystem timestamps.

Chrony with `local stratum 10` serves time to nodes regardless of
upstream sync status. In the worst case after a prolonged power outage
without internet, the absolute time may be off by minutes or more. But
all nodes receive the same time from the same source — they are
internally consistent, which is what matters for sensor correlation and
timelapse continuity.

### Edge Cases

**Pi without internet:** Chrony attempts upstream sync, fails silently,
and serves the local clock to nodes (`local stratum 10`). Timestamps
may drift from wall-clock time but remain consistent across all nodes.
When internet becomes available, Chrony syncs automatically.

**Port 123 already in use:** If another NTP service is running (e.g.
`ntpd`), Chrony fails to bind port 123. In appliance mode the installer
disables `systemd-timesyncd` explicitly; other NTP daemons must be disabled
manually. In host mode a busy UDP 123 is only treated as a conflict when
NodeGarden was actually asked to own the NTP server — if the host's existing
service already answers LAN clients, that is the intended outcome, not a
problem.

**Firewall blocking UDP 123:** On systems with active firewalls
(`ufw`, `iptables`), port 123/UDP must be open for incoming requests from the
LAN. In **appliance** mode the installer opens it when `ufw` is active, and
records that it did. In **host** mode the installer never modifies the
firewall — not `ufw`, not `iptables`, not `nftables`. It reports the port,
the protocol and why NodeGarden needs it, and leaves the rule to the machine's
owner. On default Raspberry Pi OS, no firewall is active.

---

## 3. udev Rules (USB-Serial Permissions)

### Purpose

**Ownership:** appliance standard; opt-in (`--with-usb-flashing`) in host
mode. If it is not installed, NodeGarden still installs and runs — only
flashing a node over USB *from this machine* is unavailable, and the UI can
report that. The rule is never a reason for the whole Hub to fail.

Ensures that USB-Serial devices (ESP32 boards plugged into the hub's
USB ports) automatically receive correct group ownership and
permissions. Without this rule, hot-plugged devices may be owned by
`root:root` instead of `root:dialout`, and the FastAPI container
cannot open them for Hub-Direct Flashing.

### Install Steps

```bash
# ── 1. Verify dialout group exists ────────────────────────────
#
# On Debian/Ubuntu/Raspberry Pi OS, the group is called "dialout".
# On some other distributions it may be "uucp" or absent.
# Phase 1 targets Debian-based systems where "dialout" is standard.

if ! getent group dialout >/dev/null 2>&1; then
    echo "ERROR: 'dialout' group not found on this system."
    echo "NodeGarden Phase 1 requires a Debian-based distribution"
    echo "with the 'dialout' group for USB-Serial device access."
    exit 1
fi

# ── 2. Record the group ID for .env ──────────────────────────

DIALOUT_GID=$(getent group dialout | cut -d: -f3)

# ── 3. Write udev rule ───────────────────────────────────────

cat > /etc/udev/rules.d/99-nodegarden-esp32.rules << 'EOF'
# NodeGarden: Ensure USB-Serial devices are accessible for ESP32 flashing.
#
# Covers common USB-Serial chips used on ESP32 boards:
#   - CP210x   (Silicon Labs)     — common on DevKitC, NodeMCU
#   - CH340    (WCH)              — common on cheap clones
#   - CH9102   (WCH)              — newer WCH chip
#   - FTDI     (FT232, FT2232)    — common on quality boards
#   - ESP32 native USB-CDC        — ESP32-S2, S3, C3 built-in USB

# CP210x (Silicon Labs)
SUBSYSTEM=="tty", ATTRS{idVendor}=="10c4", ATTRS{idProduct}=="ea60", GROUP="dialout", MODE="0660"

# CH340 / CH341 (WCH)
SUBSYSTEM=="tty", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="7523", GROUP="dialout", MODE="0660"

# CH9102 (WCH)
SUBSYSTEM=="tty", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="55d4", GROUP="dialout", MODE="0660"

# FTDI FT232
SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6001", GROUP="dialout", MODE="0660"

# FTDI FT2232
SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6010", GROUP="dialout", MODE="0660"

# ESP32-S2 / S3 / C3 native USB-CDC (Espressif vendor ID)
# Product IDs vary by board manufacturer and USB mode (JTAG vs CDC),
# so we match on vendor ID only. All Espressif-VID devices getting
# dialout access is harmless.
SUBSYSTEM=="tty", ATTRS{idVendor}=="303a", GROUP="dialout", MODE="0660"
EOF

# ── 4. Reload and apply rules ────────────────────────────────

udevadm control --reload-rules
udevadm trigger
udevadm settle
```

### How It Connects to Docker

The udev rule ensures correct host-side permissions. The FastAPI
container gains access through three mechanisms working together:

```
Host: udev rule sets GROUP=dialout, MODE=0660 on USB-Serial devices
  │
  ▼
Compose: /dev:/dev mount makes device nodes visible inside container
  │
  ▼
Compose: device_cgroup_rules allow access to USB-Serial major numbers
  │
  ▼
Compose: group_add: ${DIALOUT_GID} adds container user to dialout group
  │
  ▼
FastAPI can open /dev/ttyUSB0, /dev/ttyACM0 for esptool flashing
```

All four layers are required. Missing any one of them breaks
Hub-Direct Flashing.

### Design Decisions

**Specific vendor/product IDs, not a wildcard:** A blanket rule on
`SUBSYSTEM=="tty"` would affect all serial devices on the system,
including GPS modules, Arduino boards for other projects, or serial
consoles. The specific IDs target only chips found on ESP32 boards.

**`MODE="0660"`:** Owner (root) and group (dialout) can read and
write. Others cannot. The FastAPI container is a member of the
`dialout` group via `group_add` in the Compose file.

**Espressif VID as vendor-only match:** ESP32-S2, S3, and C3 have
native USB and appear with Espressif's vendor ID (`303a`). Product IDs
vary by board manufacturer and USB mode. Matching on vendor ID only
covers all current and future Espressif boards. Non-NodeGarden
Espressif devices also getting `dialout` access is harmless.

**No stable symlinks:** Some udev setups create symlinks like
`/dev/nodegarden-esp32-1` for stable device naming. Not needed here —
FastAPI scans `/dev/ttyUSB*` and `/dev/ttyACM*` and identifies devices
by their USB vendor/product IDs at the application level. Symlinks
would add complexity without benefit.

---

## Summary

| Service | Package | Config Location | Appliance | Existing Linux |
|---|---|---|---|---|
| Avahi / hostname | `avahi-daemon` | System hostname only | Standard — host becomes `nodegarden` | **Never.** Existing identity is used as-is |
| Chrony | `chrony` | `/etc/chrony/conf.d/nodegarden.conf` | Standard — NTP server for nodes | Opt-in `--with-ntp-server` |
| systemd-timesyncd | — | — | Disabled when it conflicts | **Never touched** |
| udev | (pre-installed) | `/etc/udev/rules.d/99-nodegarden-esp32.rules` | Standard | Opt-in `--with-usb-flashing` |
| Firewall (`ufw`) | — | UDP 123 | Opened when `ufw` is active | **Never modified** |
| Docker | — | — | Expected in the image | Never installed over an existing one; `--install-docker` to allow a fresh install |
| `docker` group | — | — | Opt-in `--with-docker-group` | Opt-in `--with-docker-group` |

Membership of the `docker` group is root-equivalent, so it is explicit in both
modes rather than a side effect of either.

### Idempotency

All steps are safe to run multiple times:

- Avahi: checks if installed before installing, hostname set is
  idempotent, restart is harmless
- Chrony: checks if installed, config file overwrites cleanly,
  `confdir` line is only added once (grep guard)
- udev: rule file overwrites cleanly, reload + trigger + settle
  reapply current state
- The change record merges with the previous run, so a rerun cannot erase
  what the first run captured about the original host state

**Exception:** The hostname change (`hostnamectl set-hostname nodegarden`) is
idempotent but not harmless on a machine NodeGarden does not own. That is why
it is gated on `--mode=appliance` rather than on a developer flag.

### Install Script Checklist

Application installation — identical in both modes:

```
[ ] Preflight: OS family, arch, disk, Docker/Compose v2, ports, base, version
[ ] Show the change plan; confirm (host mode, unless --yes)
[ ] Create data/ and config/ directories with correct ownership
[ ] Detect runtime user (PUID/PGID, not root even under sudo)
[ ] Detect timezone
[ ] Write .env with an explicit, non-floating NODEGARDEN_VERSION
[ ] Place docker-compose.yml and mosquitto.conf (backing up on change)
[ ] Install nodegarden-report
[ ] Pull or build images, start the stack
[ ] Verify success gates: init exit 0, all services healthy,
    /api/health == healthy, UI reachable
[ ] Record what was changed in .uninstall-state; write install.log
```

Host ownership — appliance only, unless the matching opt-in is given:

```
[ ] Check/install avahi-daemon + avahi-utils      (appliance)
[ ] Require avahi-resolve-host-name to exist      (appliance, fatal if absent)
[ ] Check for nodegarden.local collision, warn    (appliance)
[ ] Set hostname to nodegarden                    (appliance)
[ ] Restart avahi-daemon                          (appliance)
[ ] Gate: nodegarden.local resolves to THIS host  (appliance, fatal)
[ ] Disable systemd-timesyncd                     (appliance only, never in host mode)
[ ] Check/install chrony                          (appliance | --with-ntp-server)
[ ] Verify or add confdir directive               (appliance | --with-ntp-server)
[ ] Write /etc/chrony/conf.d/nodegarden.conf      (appliance | --with-ntp-server)
[ ] Restart chrony                                (appliance | --with-ntp-server)
[ ] Open UDP 123 in ufw                           (appliance only, never in host mode)
[ ] Verify dialout group, record DIALOUT_GID      (both; falls back to 20)
[ ] Write 99-nodegarden-esp32.rules               (appliance | --with-usb-flashing)
[ ] Reload udev rules, trigger, settle            (appliance | --with-usb-flashing)
[ ] Add user to docker group                      (--with-docker-group only)
```
