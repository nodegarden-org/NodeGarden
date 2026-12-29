#!/usr/bin/env bash
#
# NodeGarden installer — one shared installation core, two ownership postures.
#
# Usage:
#   ./install.sh [--mode=host|appliance] [options]
#
#   --mode=host        (default) Install onto an existing Linux machine.
#                      NodeGarden behaves as a guest: it confines itself to
#                      NODEGARDEN_BASE and never takes over the machine's
#                      hostname, time stack, firewall or Docker installation.
#   --mode=appliance   Install onto a machine NodeGarden owns. Hostname,
#                      mDNS identity, NTP service and udev integration are
#                      NodeGarden's to manage.
#
# Host integrations (host mode: opt-in; appliance mode: standard):
#   --with-usb-flashing / --no-usb-flashing
#                      Install the scoped ESP32 udev rule so nodes can be
#                      flashed over USB from this machine.
#   --with-ntp-server / --no-ntp-server
#                      Let NodeGarden serve NTP to nodes via Chrony. This
#                      changes a shared host resource.
#   --with-docker-group
#                      Add the invoking user to the 'docker' group. This is
#                      root-equivalent access and is never done implicitly.
#   --install-docker   Permit installing Docker when it is absent. Required
#                      for an unattended install on a machine without Docker.
#
#   --yes / -y         Non-interactive. Approves the plan that is printed,
#                      never arbitrary host takeover. Never prompts.
#   --dev              Developer install. Orthogonal to --mode: it changes
#                      nothing about host ownership. It permits local/dev
#                      image tags and building from a source checkout.
#   --build            Build images from a source checkout (developer only).
#
# The application half of the install — images, Compose topology, data layout,
# SQLite/MQTT/InfluxDB bootstrap, firmware seed, health verification — is
# identical in both modes. Mode selects host-ownership posture only.
#
# Idempotent: safe to re-run. Re-running preserves all data under $BASE/data.

set -euo pipefail

# ── Output helpers ─────────────────────────────────────────────
C_OK="\033[0;32m"; C_WARN="\033[0;33m"; C_ERR="\033[0;31m"; C_OFF="\033[0m"
info(){ echo -e "  $*"; log INFO "$*"; }
ok(){   echo -e "${C_OK}✓${C_OFF} $*"; log OK "$*"; }
warn(){ echo -e "${C_WARN}!${C_OFF} $*"; log WARN "$*"; }
die(){  echo -e "${C_ERR}✗ $*${C_OFF}" >&2; log FATAL "$*"; exit 1; }
step(){ echo; echo -e "── $* ──"; log STEP "$*"; }

# A mandatory-preflight or success-gate failure. Says what failed, why it
# matters and what the user can do — never a stack trace for an expected
# conflict.
fail_clearly() {
  local what="$1" why="$2" fix="$3"
  echo >&2
  echo -e "${C_ERR}✗ ${what}${C_OFF}" >&2
  echo "  Why it matters: ${why}" >&2
  echo "  What you can do: ${fix}" >&2
  log FATAL "${what} | ${why} | ${fix}"
  exit 1
}

# ── install.log ────────────────────────────────────────────────
# Logging starts in a temp file because $BASE must not be created until
# preflight has passed. It is flushed into $BASE/install.log afterwards.
# Secrets are never passed to log(); callers log presence, not values.
LOG_TARGET="${LOG_TARGET:-}"
LOG_MAX_LINES=5000

log() {
  [ -n "${LOG_TARGET:-}" ] || return 0
  local level="$1"; shift
  printf '%s [%-5s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$level" "$*" \
    >> "$LOG_TARGET" 2>/dev/null || true
}

init_install_log() {
  LOG_TARGET="$(mktemp -t nodegarden-install.XXXXXX)"
  chmod 600 "$LOG_TARGET" 2>/dev/null || true
}

flush_install_log() {
  local dest="$1" tmp
  [ -n "${LOG_TARGET:-}" ] || return 0
  [ "$LOG_TARGET" = "$dest" ] && return 0
  cat "$LOG_TARGET" >> "$dest" 2>/dev/null || return 0
  rm -f "$LOG_TARGET"
  LOG_TARGET="$dest"
  chmod 600 "$dest" 2>/dev/null || true
  # Keep the log bounded across many reruns.
  if [ "$(wc -l < "$dest" 2>/dev/null || echo 0)" -gt "$LOG_MAX_LINES" ]; then
    tmp="$(mktemp "${dest}.tmp.XXXXXX")"
    tail -n "$LOG_MAX_LINES" "$dest" > "$tmp" && chmod 600 "$tmp" && mv "$tmp" "$dest"
  fi
}

# ── Install change record ($BASE/.uninstall-state) ─────────────
# Records host-level changes NodeGarden actually made, so a later uninstall
# can reverse them. Never holds secrets. Values from a previous run are
# preserved so an idempotent rerun cannot erase the original host state.
declare -A NG_STATE=()
STATE_TARGET=""

state_set() { NG_STATE["$1"]="$2"; }
state_get() { printf '%s' "${NG_STATE[$1]:-}"; }

state_add_file() {
  local file="$1" current
  current="$(state_get files_outside_base)"
  case ";${current};" in
    *";${file};"*) return 0 ;;
  esac
  [ -n "$current" ] && current="${current};"
  state_set files_outside_base "${current}${file}"
}

load_state() {
  local path="$1" line key value
  STATE_TARGET="$path"
  [ -f "$path" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      \#*|"") continue ;;
      *=*) key="${line%%=*}"; value="${line#*=}"; NG_STATE["$key"]="$value" ;;
    esac
  done < "$path"
}

save_state() {
  local tmp key
  [ -n "${STATE_TARGET:-}" ] || return 0
  tmp="$(mktemp "${STATE_TARGET}.tmp.XXXXXX")" || return 0
  {
    echo "# NodeGarden install change record — host changes NodeGarden made."
    echo "# Written by install.sh. Contains no secrets. Used for later rollback."
    for key in $(printf '%s\n' "${!NG_STATE[@]}" | sort); do
      printf '%s=%s\n' "$key" "${NG_STATE[$key]}"
    done
  } > "$tmp"
  chmod 644 "$tmp"; mv "$tmp" "$STATE_TARGET"
}

# ── Mode / argument parsing ────────────────────────────────────
usage() {
  sed -n '2,40p' "${BASH_SOURCE[0]}" | sed 's/^#\{0,1\} \{0,1\}//'
}

# parse_args sets the mode and flag globals. It returns non-zero on a usage
# error instead of exiting, so the contract is directly testable.
parse_args() {
  INSTALL_MODE="host"
  DEV_MODE=0
  BUILD_MODE=0
  ASSUME_YES=0
  WITH_USB_FLASHING=""
  WITH_NTP_SERVER=""
  WITH_DOCKER_GROUP=""
  INSTALL_DOCKER_OK=0
  local arg
  for arg in "$@"; do
    case "$arg" in
      --mode=*)             INSTALL_MODE="${arg#*=}" ;;
      --mode)               echo "--mode requires a value: --mode=host or --mode=appliance" >&2; return 2 ;;
      --dev)                DEV_MODE=1 ;;
      --build)              BUILD_MODE=1 ;;
      --yes|-y)             ASSUME_YES=1 ;;
      --with-usb-flashing)  WITH_USB_FLASHING=1 ;;
      --no-usb-flashing)    WITH_USB_FLASHING=0 ;;
      --with-ntp-server)    WITH_NTP_SERVER=1 ;;
      --no-ntp-server)      WITH_NTP_SERVER=0 ;;
      --with-docker-group)  WITH_DOCKER_GROUP=1 ;;
      --install-docker)     INSTALL_DOCKER_OK=1 ;;
      -h|--help)            usage; return 3 ;;
      *)
        echo "Unknown option: $arg" >&2
        echo "Run './install.sh --help' for usage." >&2
        return 2 ;;
    esac
  done
  case "$INSTALL_MODE" in
    host|appliance) ;;
    *)
      echo "Invalid --mode='${INSTALL_MODE}'. Expected --mode=host or --mode=appliance." >&2
      return 2 ;;
  esac
  return 0
}

# The single predicate that separates the two ownership postures. Every
# host-level action is gated on this, never on --dev.
host_owns_machine() { [ "${INSTALL_MODE:-host}" = "appliance" ]; }

# Appliance Mode is installed by a machine, not by a person: there is no
# console to answer on and nobody to answer. Every resolution step therefore
# runs non-interactively whether or not --yes was passed, so a normal
# appliance install never depends on stdin. Host mode is unchanged: it is
# non-interactive only when the user said --yes.
noninteractive_install() {
  [ "${ASSUME_YES:-0}" -eq 1 ] && return 0
  host_owns_machine
}

# The account NodeGarden's containers run as on a machine it owns. A name,
# not a hardcoded number: the UID is whatever the system allocates on first
# install and is then stable for that machine.
NG_SERVICE_USER="${NODEGARDEN_SERVICE_USER:-nodegarden}"

# Where the release images come from. One spelling, used by the plan, the
# image step and every failure message.
NG_GHCR_NAMESPACE="ghcr.io/nodegarden-org"

# An optional host integration is applied when explicitly requested, or when
# appliance mode makes it standard. Never implicitly in host mode.
integration_enabled() {
  local requested="$1"
  case "$requested" in
    1) return 0 ;;
    0) return 1 ;;
  esac
  host_owns_machine
}

# ── Network detection helpers ──────────────────────────────────
# Defined before the execution guard so tests can source this file without
# touching host services or a live installation.

# D4.5.1 — the NodeGarden setup-interface contract.
#
# A future guided Wi-Fi onboarding component may bring up a temporary setup
# network so a phone can reach the appliance before it has a home network.
# That network is a means of configuration, never the address a garden runs
# on: its IPv4 address must never become HUB_ADDRESS and its SSID must never
# become HUB_WIFI_SSID, or flashed ESP32 nodes would be pinned to an address
# that disappears the moment onboarding finishes.
#
# The authority for "this is the setup network" is the interface's identity,
# not its address (10.42.0.1 is merely NetworkManager's shared-mode default)
# and not its SSID (an SSID is user-visible text, not a contract). The
# onboarding owner is therefore required to run its access point on its own
# dedicated interface — e.g. a virtual AP interface added alongside wlan0 —
# rather than switching wlan0 itself into AP mode. wlan0 in normal station
# mode stays a fully valid LAN interface and is never excluded.
#
# The name is deterministic and may be overridden only within the reserved
# `ng-` namespace, so no override can silently suppress a real interface.
NG_SETUP_INTERFACE_DEFAULT=ng-setup0

nodegarden_setup_interface() {
  local name="${NODEGARDEN_SETUP_INTERFACE:-}"
  if [ -z "$name" ]; then printf '%s\n' "$NG_SETUP_INTERFACE_DEFAULT"; return 0; fi
  if [[ "$name" =~ ^ng-[A-Za-z0-9_-]{1,11}$ ]]; then printf '%s\n' "$name"; return 0; fi
  warn "Ignoring NODEGARDEN_SETUP_INTERFACE='${name}': a NodeGarden setup interface must be named ng-*." >&2
  printf '%s\n' "$NG_SETUP_INTERFACE_DEFAULT"
}

is_nodegarden_setup_interface() {
  [ -n "${1:-}" ] || return 1
  [ "$1" = "$(nodegarden_setup_interface)" ]
}

is_excluded_hub_interface() {
  is_nodegarden_setup_interface "$1" && return 0
  case "$1" in
    lo|docker*|br-*|veth*|virbr*|tailscale*|wg*|tun*|tap*|zt*|nebula*|podman*|cni*|flannel*) return 0 ;;
    *) return 1 ;;
  esac
}

is_usable_hub_ipv4() {
  local address="$1" a b c d extra octet number
  IFS=. read -r a b c d extra <<< "$address"
  [ -z "${extra:-}" ] || return 1
  for octet in "$a" "$b" "$c" "$d"; do
    [[ "$octet" =~ ^[0-9]{1,3}$ ]] || return 1
    number=$((10#$octet))
    [ "$number" -le 255 ] || return 1
  done
  [ "$((10#$a))" -ne 0 ] || return 1
  [ "$((10#$a))" -ne 127 ] || return 1
  if [ "$((10#$a))" -eq 169 ] && [ "$((10#$b))" -eq 254 ]; then return 1; fi
  [ "$((10#$a))" -lt 224 ]
}

is_valid_hub_address() {
  local address="$1"
  [ -n "$address" ] || return 1
  [[ "$address" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || return 1
  [ "$address" != "localhost" ] && [ "$address" != "0.0.0.0" ] || return 1
  if [[ "$address" =~ ^[0-9.]+$ ]]; then is_usable_hub_ipv4 "$address"; fi
}

list_hub_candidates() {
  command -v ip >/dev/null 2>&1 || return 0
  { ip -o -4 addr show scope global 2>/dev/null || true; } |
    while read -r _index iface _family cidr _rest; do
      iface="${iface%%@*}"
      local address="${cidr%%/*}"
      is_excluded_hub_interface "$iface" && continue
      is_usable_hub_ipv4 "$address" || continue
      printf '%s\t%s\n' "$address" "$iface"
    done | awk '!seen[$0]++'
}

list_default_route_interfaces() {
  local line iface metric i
  local -a fields
  command -v ip >/dev/null 2>&1 || return 0
  while IFS= read -r line; do
    read -r -a fields <<< "$line"
    iface=""; metric=0
    for ((i = 0; i < ${#fields[@]}; i++)); do
      case "${fields[$i]}" in
        dev) iface="${fields[$((i + 1))]:-}" ;;
        metric) metric="${fields[$((i + 1))]:-0}" ;;
      esac
    done
    [ -n "$iface" ] || continue
    is_excluded_hub_interface "$iface" && continue
    [[ "$metric" =~ ^[0-9]+$ ]] || metric=0
    printf '%s\t%s\n' "$iface" "$metric"
  done < <(ip -4 route show default 2>/dev/null || true)
}

detect_hub_address() {
  local row address iface metric best_metric="" candidate
  local -a candidates routes preferred
  local -A addresses_by_iface=()
  mapfile -t candidates < <(list_hub_candidates)
  [ "${#candidates[@]}" -gt 0 ] || return 1
  for row in "${candidates[@]}"; do
    IFS=$'\t' read -r address iface <<< "$row"
    addresses_by_iface["$iface"]+="${address}"$'\n'
  done
  mapfile -t routes < <(list_default_route_interfaces)
  for row in "${routes[@]}"; do
    IFS=$'\t' read -r iface metric <<< "$row"
    [ -n "${addresses_by_iface[$iface]:-}" ] || continue
    if [ -z "$best_metric" ] || [ "$metric" -lt "$best_metric" ]; then
      best_metric="$metric"; preferred=()
    fi
    if [ "$metric" -eq "$best_metric" ]; then
      while IFS= read -r candidate; do
        [ -n "$candidate" ] && preferred+=("$candidate")
      done <<< "${addresses_by_iface[$iface]}"
    fi
  done
  if [ -n "$best_metric" ]; then
    mapfile -t preferred < <(printf '%s\n' "${preferred[@]}" | awk '!seen[$0]++')
    [ "${#preferred[@]}" -eq 1 ] || return 1
    printf '%s\n' "${preferred[0]}"
    return 0
  fi
  # Offline LANs can have no default gateway. One plausible global address
  # remains a high-confidence choice; two or more require guidance.
  [ "${#candidates[@]}" -eq 1 ] || return 1
  printf '%s\n' "${candidates[0]%%$'\t'*}"
}

# Wireless interfaces that could plausibly carry a home-network association.
# The NodeGarden setup interface is excluded here by identity, which is what
# keeps a temporary onboarding SSID out of HUB_WIFI_SSID — no SSID text is
# ever matched. `iw dev` is the authority when present; /sys is the fallback
# so a host without iw still enumerates per interface rather than blindly.
list_wifi_client_interfaces() {
  local iface path
  if command -v iw >/dev/null 2>&1; then
    while read -r iface; do
      [ -n "$iface" ] || continue
      is_excluded_hub_interface "$iface" && continue
      printf '%s\n' "$iface"
    done < <(iw dev 2>/dev/null | awk '$1 == "Interface" {print $2}')
    return 0
  fi
  for path in /sys/class/net/*/wireless; do
    [ -e "$path" ] || continue
    iface="${path%/wireless}"; iface="${iface##*/}"
    is_excluded_hub_interface "$iface" && continue
    printf '%s\n' "$iface"
  done
}

detect_wifi_ssid() {
  local line ssid iface device
  local -a ssids=()
  if command -v nmcli >/dev/null 2>&1; then
    # DEVICE precedes SSID so that a colon inside an SSID cannot be mistaken
    # for a field separator; an interface name never contains one.
    while IFS= read -r line; do
      case "$line" in yes:*) line="${line#yes:}" ;; *) continue ;; esac
      device="${line%%:*}"
      ssid="${line#*:}"
      is_nodegarden_setup_interface "$device" && continue
      [ -n "$ssid" ] && ssids+=("$ssid")
    done < <(nmcli --terse --escape no --fields ACTIVE,DEVICE,SSID device wifi list --rescan no 2>/dev/null || true)
    mapfile -t ssids < <(printf '%s\n' "${ssids[@]}" | awk 'NF && !seen[$0]++')
    if [ "${#ssids[@]}" -eq 1 ]; then printf '%s\n' "${ssids[0]}"; return 0; fi
    [ "${#ssids[@]}" -eq 0 ] || return 1
  fi
  while read -r iface; do
    [ -n "$iface" ] || continue
    ssid=""
    if command -v iwgetid >/dev/null 2>&1; then
      ssid="$(iwgetid "$iface" --raw 2>/dev/null || true)"
    fi
    if [ -z "$ssid" ] && command -v iw >/dev/null 2>&1; then
      ssid="$(iw dev "$iface" link 2>/dev/null | sed -n 's/^[[:space:]]*SSID: //p' | head -n 1)"
    fi
    [ -n "$ssid" ] && ssids+=("$ssid")
  done < <(list_wifi_client_interfaces)
  mapfile -t ssids < <(printf '%s\n' "${ssids[@]}" | awk 'NF && !seen[$0]++')
  [ "${#ssids[@]}" -eq 1 ] || return 1
  printf '%s\n' "${ssids[0]}"
}

# The machine's own identity, used to print a usable URL in host mode without
# renaming anything. Returns e.g. "myserver.local" when Avahi already
# publishes the existing hostname, otherwise the plain hostname.
detect_host_identity() {
  local name
  name="$(hostname 2>/dev/null || true)"
  [ -n "$name" ] || return 1
  name="${name%%.*}"
  [ "$name" != "localhost" ] || return 1
  if command -v avahi-daemon >/dev/null 2>&1 \
     && systemctl is-active avahi-daemon >/dev/null 2>&1; then
    printf '%s.local\n' "$name"
  else
    printf '%s\n' "$name"
  fi
}

# ── .env read/write ────────────────────────────────────────────
read_env_value() {
  local file="$1" key="$2" line raw="" found=1
  [ -f "$file" ] || return 1
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in "$key="*) raw="${line#*=}"; found=0 ;; esac
  done < "$file"
  [ "$found" -eq 0 ] || return 1
  if [[ "$raw" == \'*\' ]] && [ "${#raw}" -ge 2 ]; then
    raw="${raw:1:${#raw}-2}"; raw="${raw//\\\'/\'}"
  elif [[ "$raw" == \"*\" ]] && [ "${#raw}" -ge 2 ]; then
    raw="${raw:1:${#raw}-2}"; raw="${raw//\$\$/\$}"
    raw="${raw//\\\"/\"}"; raw="${raw//\\\\/\\}"
  fi
  printf '%s' "$raw"
}

dotenv_quote() {
  local value="$1"
  case "$value" in *$'\n'*|*$'\r'*) return 1 ;; esac
  value="${value//\\/\\\\}"; value="${value//\"/\\\"}"; value="${value//\$/\$\$}"
  printf '"%s"' "$value"
}

write_env_value() {
  local key="$1" value="$2"
  printf '%s=' "$key"; dotenv_quote "$value" || die "$key contains an unsupported newline."; printf '\n'
}

is_managed_env_key() {
  case "$1" in
    NODEGARDEN_BASE|NODEGARDEN_VERSION|PUID|PGID|TZ|DIALOUT_GID|HTTP_BIND_ADDR|HTTP_PORT|MQTT_BIND_ADDR|MQTT_PORT|HUB_ADDRESS|HUB_BASE_URL|HUB_WIFI_SSID) return 0 ;;
    *) return 1 ;;
  esac
}

write_install_env() {
  local env_path="$1" tmp line key
  tmp="$(mktemp "${env_path}.tmp.XXXXXX")"
  {
    echo "# NodeGarden Hub environment — generated by install.sh"
    write_env_value NODEGARDEN_BASE "$BASE"
    write_env_value NODEGARDEN_VERSION "$VERSION"
    write_env_value PUID "$PUID"
    write_env_value PGID "$PGID"
    write_env_value TZ "$TZ_VALUE"
    write_env_value DIALOUT_GID "$DIALOUT_GID"
    write_env_value HTTP_BIND_ADDR "$HTTP_BIND_ADDR_VALUE"
    write_env_value HTTP_PORT "$HTTP_PORT_VALUE"
    write_env_value MQTT_BIND_ADDR "$MQTT_BIND_ADDR_VALUE"
    write_env_value MQTT_PORT "$MQTT_PORT_VALUE"
    write_env_value HUB_ADDRESS "$HUB_ADDRESS_VALUE"
    write_env_value HUB_BASE_URL "$HUB_BASE_URL_VALUE"
    write_env_value HUB_WIFI_SSID "$HUB_WIFI_SSID_VALUE"
    if [ -f "$env_path" ]; then
      while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in
          [A-Za-z_]*=*) key="${line%%=*}"; is_managed_env_key "$key" || printf '%s\n' "$line" ;;
        esac
      done < "$env_path"
    fi
  } > "$tmp"
  chmod 600 "$tmp"; mv "$tmp" "$env_path"
}

# ── Appliance network state ────────────────────────────────────
# An appliance that boots without a usable LAN address has not failed to
# install. It is waiting for one, and waiting is a normal internal state it
# may sit in indefinitely — no console prompt, no fatal error, no request for
# a hostname or a HUB_ADDRESS. The state is written as a machine-readable
# file so a later Wi-Fi onboarding flow (D4) can render it. It is NOT a
# configuration file: install.sh rewrites it on every run and a hand edit is
# simply overwritten.
NG_NETWORK_WAIT_SINCE=""
NG_NETWORK_WAIT_ATTEMPTS=0
NG_NETWORK_SCHEMA="nodegarden-appliance-network/1"

appliance_network_state_path() {
  printf '%s\n' "${NODEGARDEN_NETWORK_STATE_PATH:-${BASE:-/opt/nodegarden}/.appliance-network}"
}

appliance_boot_id() {
  local path="${NODEGARDEN_BOOT_ID_PATH:-/proc/sys/kernel/random/boot_id}" value extra
  [ -f "$path" ] && [ ! -L "$path" ] || return 1
  IFS= read -r value < "$path" || return 1
  IFS= read -r extra < <(sed -n '2p' "$path") || true
  [ -z "$extra" ] || return 1
  [[ "$value" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]] \
    || return 1
  printf '%s\n' "$value"
}

write_appliance_network_state() {
  local state="$1" reason="$2" address="${3:-}" path dir tmp boot_id
  path="$(appliance_network_state_path)"
  [ -n "$path" ] || return 0
  dir="$(dirname "$path")"
  [ -d "$dir" ] || return 0
  boot_id="$(appliance_boot_id)" || return 0
  [ ! -e "$path" ] || { [ -f "$path" ] && [ ! -L "$path" ]; } || return 0
  tmp="$(mktemp "${path}.tmp.XXXXXX")" || return 0
  {
    echo "# NodeGarden appliance network state - written by install.sh."
    echo "# Machine-readable status, not a setting. Edits are overwritten."
    printf 'schema=%s\n' "$NG_NETWORK_SCHEMA"
    printf 'boot_id=%s\n' "$boot_id"
    printf 'state=%s\n' "$state"
    printf 'reason=%s\n' "$reason"
    printf 'hub_address=%s\n' "$address"
    printf 'waiting_since=%s\n' "$NG_NETWORK_WAIT_SINCE"
    printf 'attempts=%s\n' "$NG_NETWORK_WAIT_ATTEMPTS"
    printf 'updated=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  } > "$tmp"
  chmod 644 "$tmp"
  mv -fT -- "$tmp" "$path" || { rm -f -- "$tmp"; return 0; }
}

# Why detect_hub_address could not name exactly one address. Absence of a
# network and an ambiguous network are different facts for D4 to present,
# and both are the same non-fatal wait here.
hub_address_wait_reason() {
  local -a candidates=()
  mapfile -t candidates < <(list_hub_candidates)
  if [ "${#candidates[@]}" -eq 0 ]; then
    printf 'no_lan_address\n'
  else
    printf 'ambiguous_lan_address\n'
  fi
}

# Block until this machine has exactly one unambiguous LAN address, then
# print it. Deliberately unbounded: an appliance on a desk with no cable is
# waiting, not broken, and the install resumes by itself the moment an
# address appears. Nobody has to re-run install.sh, systemctl or docker.
#
# It never guesses. An ambiguous network keeps waiting rather than picking an
# address a node might not be able to reach — zero-interaction, not
# guess-at-all-costs.
await_hub_address() {
  local interval="${NODEGARDEN_NETWORK_WAIT_INTERVAL:-10}"
  local detected reason announced=0
  NG_NETWORK_WAIT_SINCE="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  NG_NETWORK_WAIT_ATTEMPTS=0
  while :; do
    NG_NETWORK_WAIT_ATTEMPTS=$((NG_NETWORK_WAIT_ATTEMPTS + 1))
    if detected="$(detect_hub_address)"; then
      write_appliance_network_state ready resolved "$detected"
      # The address is this function's stdout; progress goes to stderr.
      [ "$announced" -eq 1 ] && ok "Network available — continuing installation." >&2
      printf '%s\n' "$detected"
      return 0
    fi
    reason="$(hub_address_wait_reason)"
    write_appliance_network_state waiting_for_network "$reason"
    if [ "$announced" -eq 0 ]; then
      announced=1
      case "$reason" in
        no_lan_address)
          info "No LAN address yet. The appliance is waiting for a network." >&2 ;;
        *)
          info "No single unambiguous LAN address yet. Waiting rather than guessing." >&2 ;;
      esac
      info "This is a normal state and is safe to leave running. The" >&2
      info "installation continues on its own as soon as an address appears." >&2
      log INFO "appliance waiting for network (${reason})"
    fi
    sleep "$interval"
  done
}

# The fifth argument selects the appliance posture: instead of failing or
# asking when no address can be named, wait for one. Host mode never passes
# it, so its behaviour — detect, otherwise ask, otherwise fail an unattended
# run — is exactly as before.
resolve_hub_address() {
  local env_path="$1" non_interactive="$2" override_set="$3" override="$4"
  local wait_for_network="${5:-0}"
  local existing detected reply row address iface index
  local -a candidates=()
  if [ "$override_set" -eq 1 ]; then
    is_valid_hub_address "$override" || die "HUB_ADDRESS is not a valid IPv4 address or hostname."
    printf '%s\n' "$override"; return 0
  fi
  if existing="$(read_env_value "$env_path" HUB_ADDRESS)" && [ -n "$existing" ]; then
    if is_valid_hub_address "$existing"; then
      # Keep the state file describing THIS run, not the one that first
      # resolved the address — D4 reads it to know where the appliance is.
      [ "$wait_for_network" -eq 1 ] && write_appliance_network_state ready resolved "$existing"
      printf '%s\n' "$existing"; return 0
    fi
    warn "Ignoring invalid HUB_ADDRESS in the existing .env." >&2
  fi
  if detected="$(detect_hub_address)"; then
    [ "$wait_for_network" -eq 1 ] && write_appliance_network_state ready resolved "$detected"
    printf '%s\n' "$detected"; return 0
  fi
  if [ "$wait_for_network" -eq 1 ]; then
    await_hub_address
    return $?
  fi
  mapfile -t candidates < <(list_hub_candidates)
  if [ "$non_interactive" -eq 1 ]; then
    die "No unambiguous LAN address found. Set HUB_ADDRESS for this unattended install."
  fi
  if [ "${#candidates[@]}" -gt 0 ]; then
    echo >&2; echo "  NodeGarden found these possible local Hub addresses:" >&2; index=1
    for row in "${candidates[@]}"; do
      IFS=$'\t' read -r address iface <<< "$row"
      printf '    %d. %-15s (%s)\n' "$index" "$address" "$iface" >&2; index=$((index + 1))
    done
  fi
  while true; do
    if [ "${#candidates[@]}" -gt 0 ]; then
      read -r -p "  Which address should ESP32 nodes use? [number or address] " reply || die "No Hub address selected."
      if [[ "$reply" =~ ^[0-9]+$ ]] && [ "$reply" -ge 1 ] && [ "$reply" -le "${#candidates[@]}" ]; then
        printf '%s\n' "${candidates[$((reply - 1))]%%$'\t'*}"; return 0
      fi
    else
      read -r -p "  Hub address reachable by ESP32 nodes (IPv4 or hostname): " reply || die "No Hub address supplied."
    fi
    if is_valid_hub_address "$reply"; then printf '%s\n' "$reply"; return 0; fi
    warn "Enter a valid IPv4 address/hostname or one of the listed numbers." >&2
  done
}

resolve_wifi_ssid() {
  local env_path="$1" non_interactive="$2" override_set="$3" override="$4"
  local existing detected reply
  if [ "$override_set" -eq 1 ]; then printf '%s\n' "$override"; return 0; fi
  if existing="$(read_env_value "$env_path" HUB_WIFI_SSID)"; then printf '%s\n' "$existing"; return 0; fi
  if detected="$(detect_wifi_ssid)"; then printf '%s\n' "$detected"; return 0; fi
  if [ "$non_interactive" -eq 1 ]; then
    warn "WiFi SSID not detected; HUB_WIFI_SSID remains empty. Supply it for flash-page prefill." >&2
    printf '\n'; return 0
  fi
  read -r -p "  WiFi SSID for ESP32 nodes (leave blank to enter it when flashing): " reply || reply=""
  printf '%s\n' "$reply"
}

resolve_hub_base_url() {
  local env_path="$1" override_set="$2" override="$3" force_derive="$4"
  local address="$5" port="$6" value
  if [ "$override_set" -eq 1 ]; then
    value="$override"
  elif [ "$force_derive" -ne 1 ] && value="$(read_env_value "$env_path" HUB_BASE_URL)"; then
    :
  else
    value="http://${address}:${port}"
  fi
  [[ "$value" =~ ^https?://[^[:space:]]+$ ]] || \
    die "HUB_BASE_URL must be an http:// or https:// URL without whitespace."
  printf '%s\n' "$value"
}

# ── D4.5.1c — HUB seed provenance ──────────────────────────────
#
# HUB_ADDRESS and HUB_BASE_URL are the PERSISTED NODE-PROVISIONING SEED: the
# address baked into every node's factory NVS at flash time. They are NOT
# current LAN truth. Current LAN truth is boot-scoped, lives in
# .appliance-network, and is owned by D4.5.1b. Conflating the two is the
# mistake this record exists to prevent.
#
# The seed can go stale — DHCP moves the appliance and every node flashed
# afterwards is mis-provisioned. Correcting it automatically is only safe if
# NodeGarden can tell its own value from one a human chose, and the invariant
# is absolute: an operator who edits .env with an editor, knowing nothing
# about this file, must never have that edit silently overwritten.
#
# A mode flag alone cannot do that — the operator does not know to change it.
# So the record binds BOTH an explicit mode AND the last value NodeGarden
# actually wrote. The value binding is what makes the mechanism self-arming:
# any edit makes .env disagree with the record, and disagreement means
# operator-owned, permanently, with no action required from the operator.
#
# The record is root-owned and 0600 in appliance mode, deliberately NOT in
# .env: .env is chowned to the container-runtime account, which must not be
# able to forge provenance for the file it owns.
#
# It is DATA. It is parsed with a closed allow-list and a fixed key order,
# never sourced and never eval'd, so it cannot run a command whoever wrote it.
NG_HUB_PROVENANCE_SCHEMA="nodegarden-hub-seed-provenance/1"
# Fixed order. A record whose keys differ, repeat or are reordered is refused
# rather than interpreted — the same discipline .appliance-network uses.
NG_HUB_PROVENANCE_FIELDS="schema mode mode_source managed_address managed_base_url managed_base_url_derived managed_http_port managed_utc pending_address pending_base_url pending_utc"

# Populated only by a successful read_hub_seed_provenance.
NG_PROV_MODE=""; NG_PROV_MODE_SOURCE=""
NG_PROV_ADDRESS=""; NG_PROV_BASE_URL=""; NG_PROV_BASE_URL_DERIVED=""
NG_PROV_HTTP_PORT=""; NG_PROV_UTC=""
NG_PROV_PENDING_ADDRESS=""; NG_PROV_PENDING_BASE_URL=""; NG_PROV_PENDING_UTC=""
# Why the last read refused, for diagnostics. Never a reason to guess.
NG_PROV_ERROR=""

hub_seed_provenance_path() {
  printf '%s\n' "${NODEGARDEN_HUB_PROVENANCE_PATH:-${BASE:-/opt/nodegarden}/.hub-seed-provenance}"
}

# How the seed was reached. `derived` is the only origin that may ever
# become auto mode.
#
# Classified by the CALLER, not inside resolve_hub_address: that function is
# invoked in a command substitution, so a global it set would never reach the
# parent shell. Every input needed is already known here, and the ambiguous
# case fails closed.
#
#   override     an explicit HUB_ADDRESS was supplied
#   preserved    a valid value was already in .env and was kept
#   derived      the installer itself selected it, unattended
#   interactive  a human chose or typed it at the prompt
#
# `derived` requires an unattended run. An interactive host install that
# happened to auto-detect is classified `interactive`, because the two cannot
# be told apart from out here and the safe answer is "a human may have
# chosen this". Nothing is lost: host mode installs no convergence unit, so
# no automatic correction can ever run there.
classify_hub_address_origin() {
  local override_set="$1" previous="$2" resolved="$3" non_interactive="$4"
  if [ "$override_set" -eq 1 ]; then printf 'override\n'; return 0; fi
  if [ -n "$previous" ] && [ "$previous" = "$resolved" ]; then
    printf 'preserved\n'; return 0
  fi
  if [ "$non_interactive" -eq 1 ]; then printf 'derived\n'; return 0; fi
  printf 'interactive\n'
}

classify_hub_base_url_origin() {
  local override_set="$1" force_derive="$2" previous="$3"
  if [ "$override_set" -eq 1 ]; then printf 'override\n'; return 0; fi
  if [ "$force_derive" -ne 1 ] && [ -n "$previous" ]; then
    printf 'preserved\n'; return 0
  fi
  printf 'derived\n'
}

NG_HUB_ADDRESS_ORIGIN=""
NG_HUB_BASE_URL_ORIGIN=""

hub_provenance_timestamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }

is_hub_provenance_timestamp() {
  [[ "${1:-}" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]]
}

# One atomic, durable replacement of a single file. The content arrives on
# stdin. Durability matters here in a way it does not for the other records
# in this file: provenance is one half of a two-file transaction, and a
# renamed-but-empty record after power loss would make the journal unreadable.
atomic_write_private_file() {
  local path="$1" mode="$2" dir tmp
  dir="$(dirname -- "$path")"
  [ -d "$dir" ] || return 1
  [ ! -e "$path" ] || { [ -f "$path" ] && [ ! -L "$path" ]; } || return 1
  tmp="$(mktemp "${path}.tmp.XXXXXX")" || return 1
  if ! { cat > "$tmp"; }; then rm -f -- "$tmp"; return 1; fi
  chmod "$mode" "$tmp" || { rm -f -- "$tmp"; return 1; }
  # Content durable before the rename, directory entry durable after it.
  sync --data -- "$tmp" 2>/dev/null || true
  mv -fT -- "$tmp" "$path" || { rm -f -- "$tmp"; return 1; }
  sync --data -- "$dir" 2>/dev/null || true
}

write_hub_seed_provenance() {
  local mode="$1" mode_source="$2" address="$3" base_url="$4" derived="$5"
  local port="$6" utc="$7" p_address="${8:-}" p_base_url="${9:-}" p_utc="${10:-}"
  local path
  path="$(hub_seed_provenance_path)"
  atomic_write_private_file "$path" 0600 <<EOF
# NodeGarden HUB provisioning-seed provenance — written by install.sh.
# Machine-readable ownership record, not a setting. Never sourced.
# It says which HUB_ADDRESS NodeGarden itself last wrote, so an operator
# edit to .env is recognised and never silently overwritten.
schema=${NG_HUB_PROVENANCE_SCHEMA}
mode=${mode}
mode_source=${mode_source}
managed_address=${address}
managed_base_url=${base_url}
managed_base_url_derived=${derived}
managed_http_port=${port}
managed_utc=${utc}
pending_address=${p_address}
pending_base_url=${p_base_url}
pending_utc=${p_utc}
EOF
}

# Strict reader. Every refusal sets NG_PROV_ERROR and returns 1; a refused
# record is treated exactly like an absent one by every caller, which is what
# makes legacy and corrupt states fail conservative rather than guess.
read_hub_seed_provenance() {
  local path line key value seen="" expected
  local -A values=()
  NG_PROV_MODE=""; NG_PROV_MODE_SOURCE=""; NG_PROV_ADDRESS=""
  NG_PROV_BASE_URL=""; NG_PROV_BASE_URL_DERIVED=""; NG_PROV_HTTP_PORT=""
  NG_PROV_UTC=""; NG_PROV_PENDING_ADDRESS=""; NG_PROV_PENDING_BASE_URL=""
  NG_PROV_PENDING_UTC=""; NG_PROV_ERROR=""
  path="$(hub_seed_provenance_path)"
  [ -e "$path" ] || { NG_PROV_ERROR=absent; return 1; }
  [ ! -L "$path" ] || { NG_PROV_ERROR=not_a_regular_file; return 1; }
  [ -f "$path" ] || { NG_PROV_ERROR=not_a_regular_file; return 1; }
  [ "$(stat -c %s -- "$path" 2>/dev/null || echo 99999)" -le 4096 ] \
    || { NG_PROV_ERROR=oversize; return 1; }
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in \#*|"") continue ;; esac
    case "$line" in *$'\r'*) NG_PROV_ERROR=malformed_line; return 1 ;; esac
    [[ "$line" =~ ^([a-z][a-z0-9_]*)=(.*)$ ]] || { NG_PROV_ERROR=malformed_line; return 1; }
    key="${BASH_REMATCH[1]}"; value="${BASH_REMATCH[2]}"
    case " $NG_HUB_PROVENANCE_FIELDS " in
      *" $key "*) ;;
      *) NG_PROV_ERROR=unknown_key; return 1 ;;
    esac
    [ -z "${values[$key]+set}" ] || { NG_PROV_ERROR=duplicate_key; return 1; }
    values["$key"]="$value"
    seen="${seen}${key} "
  done < "$path"
  expected="$(printf '%s ' $NG_HUB_PROVENANCE_FIELDS)"
  [ "$seen" = "$expected" ] || { NG_PROV_ERROR=missing_or_out_of_order_key; return 1; }
  [ "${values[schema]}" = "$NG_HUB_PROVENANCE_SCHEMA" ] \
    || { NG_PROV_ERROR=unknown_schema; return 1; }
  case "${values[mode]}" in auto|pinned) ;; *) NG_PROV_ERROR=invalid_mode; return 1 ;; esac
  case "${values[mode_source]}" in
    installer_derived|explicit_override|operator_return_to_auto) ;;
    *) NG_PROV_ERROR=invalid_mode_source; return 1 ;;
  esac
  is_valid_hub_address "${values[managed_address]}" \
    || { NG_PROV_ERROR=invalid_managed_address; return 1; }
  [[ "${values[managed_base_url]}" =~ ^https?://[^[:space:]]+$ ]] \
    || { NG_PROV_ERROR=invalid_managed_base_url; return 1; }
  case "${values[managed_base_url_derived]}" in
    true|false) ;; *) NG_PROV_ERROR=invalid_derived_flag; return 1 ;;
  esac
  [[ "${values[managed_http_port]}" =~ ^[0-9]{1,5}$ ]] \
    || { NG_PROV_ERROR=invalid_managed_http_port; return 1; }
  is_hub_provenance_timestamp "${values[managed_utc]}" \
    || { NG_PROV_ERROR=invalid_managed_utc; return 1; }
  # The journal is all-or-nothing: three empty fields, or three coherent ones.
  if [ -n "${values[pending_address]}" ] || [ -n "${values[pending_base_url]}" ] \
     || [ -n "${values[pending_utc]}" ]; then
    is_valid_hub_address "${values[pending_address]}" \
      || { NG_PROV_ERROR=invalid_pending_address; return 1; }
    [[ "${values[pending_base_url]}" =~ ^https?://[^[:space:]]+$ ]] \
      || { NG_PROV_ERROR=invalid_pending_base_url; return 1; }
    is_hub_provenance_timestamp "${values[pending_utc]}" \
      || { NG_PROV_ERROR=invalid_pending_utc; return 1; }
  fi
  NG_PROV_MODE="${values[mode]}"
  NG_PROV_MODE_SOURCE="${values[mode_source]}"
  NG_PROV_ADDRESS="${values[managed_address]}"
  NG_PROV_BASE_URL="${values[managed_base_url]}"
  NG_PROV_BASE_URL_DERIVED="${values[managed_base_url_derived]}"
  NG_PROV_HTTP_PORT="${values[managed_http_port]}"
  NG_PROV_UTC="${values[managed_utc]}"
  NG_PROV_PENDING_ADDRESS="${values[pending_address]}"
  NG_PROV_PENDING_BASE_URL="${values[pending_base_url]}"
  NG_PROV_PENDING_UTC="${values[pending_utc]}"
}

# Called once per install, after .env is written. The only path that may
# create `auto`. A preserved legacy seed deliberately records NOTHING: we
# cannot prove NodeGarden wrote it, and writing `pinned` would record a guess
# as a fact. Absent provenance already means "not auto-correctable".
record_hub_seed_provenance() {
  local address="$1" base_url="$2" port="$3" mode mode_source derived utc
  local path; path="$(hub_seed_provenance_path)"
  [ -d "$(dirname -- "$path")" ] || return 0
  case "$NG_HUB_ADDRESS_ORIGIN" in
    override)
      mode=pinned; mode_source=explicit_override ;;
    derived)
      if [ "$NG_HUB_BASE_URL_ORIGIN" = override ]; then
        mode=pinned; mode_source=explicit_override
      else
        mode=auto; mode_source=installer_derived
      fi ;;
    interactive)
      # The operator typed or chose it. Their intent, not ours to revise.
      mode=pinned; mode_source=explicit_override ;;
    preserved)
      # A seed we cannot prove we own stays exactly as it is: no provenance,
      # a record we refuse, a record naming a different address (an operator
      # edit) or an unresolved journal all mean "not ours to touch".
      read_hub_seed_provenance || return 0
      [ "$NG_PROV_ADDRESS" = "$address" ] || return 0
      [ -z "$NG_PROV_PENDING_ADDRESS" ] || return 0
      # Ownership proven. The address was kept, but this run may still have
      # changed the URL, and the record must describe what is now in .env.
      case "$NG_HUB_BASE_URL_ORIGIN" in
        override)
          # The operator supplied the URL. Their intent wins over our
          # ownership of the address, exactly as on a fresh install.
          mode=pinned; mode_source=explicit_override ;;
        derived)
          # We re-derived it (e.g. HTTP_PORT changed). Refresh our own
          # metadata only; the mode is not ours to change in either direction.
          mode="$NG_PROV_MODE"; mode_source="$NG_PROV_MODE_SOURCE" ;;
        *)
          return 0 ;;
      esac ;;
    *) return 0 ;;
  esac
  derived=false
  [ "$NG_HUB_BASE_URL_ORIGIN" = derived ] && derived=true
  utc="$(hub_provenance_timestamp)"
  write_hub_seed_provenance "$mode" "$mode_source" "$address" "$base_url" \
    "$derived" "$port" "$utc" "" "" "" || return 0
  state_add_file "$path"
}

# ── D4.5.1c — guarded automatic correction ─────────────────────
#
# Replace only a seed NodeGarden itself wrote, only when it is provably dead,
# and only when exactly one replacement exists. Every other state declines.
# Ambiguity is never resolved by guessing: two candidates means the seed
# choice is a decision, and this code does not make decisions.

# Surgical: replaces only the two seed lines and preserves every other byte,
# the owner and the mode. Regenerating .env here would need the full installer
# value set, which a later-boot correction does not have.
rewrite_env_hub_seed() {
  local env_path="$1" address="$2" base_url="$3" line owner mode dir tmp
  [ -f "$env_path" ] && [ ! -L "$env_path" ] || return 1
  owner="$(stat -c '%u:%g' -- "$env_path" 2>/dev/null)" || return 1
  mode="$(stat -c '%a' -- "$env_path" 2>/dev/null)" || return 1
  dir="$(dirname -- "$env_path")"
  tmp="$(mktemp "${env_path}.tmp.XXXXXX")" || return 1
  {
    while IFS= read -r line || [ -n "$line" ]; do
      case "$line" in
        HUB_ADDRESS=*)  write_env_value HUB_ADDRESS "$address" ;;
        HUB_BASE_URL=*) write_env_value HUB_BASE_URL "$base_url" ;;
        *) printf '%s\n' "$line" ;;
      esac
    done < "$env_path"
  } > "$tmp" || { rm -f -- "$tmp"; return 1; }
  chmod "$mode" "$tmp" || { rm -f -- "$tmp"; return 1; }
  chown "$owner" "$tmp" 2>/dev/null || true
  sync --data -- "$tmp" 2>/dev/null || true
  mv -fT -- "$tmp" "$env_path" || { rm -f -- "$tmp"; return 1; }
  sync --data -- "$dir" 2>/dev/null || true
}

# Resolve a journal left by an interrupted correction.
#   0 — nothing pending, or the pending entry was resolved
#   1 — unresolved; the state is ambiguous and nothing may be corrected
#
# The journal is what makes a two-file update recoverable. Without it, a
# crash between the .env write and the provenance commit is indistinguishable
# from an operator edit, and the seed would pin itself forever.
reconcile_hub_seed_journal() {
  local env_path="$1" current
  [ -n "$NG_PROV_PENDING_ADDRESS" ] || return 0
  current="$(read_env_value "$env_path" HUB_ADDRESS)" || current=""
  if [ "$current" = "$NG_PROV_PENDING_ADDRESS" ]; then
    # The apply landed; only the commit was lost. Finish it.
    write_hub_seed_provenance "$NG_PROV_MODE" "$NG_PROV_MODE_SOURCE" \
      "$NG_PROV_PENDING_ADDRESS" "$NG_PROV_PENDING_BASE_URL" \
      "$NG_PROV_BASE_URL_DERIVED" "$NG_PROV_HTTP_PORT" \
      "$NG_PROV_PENDING_UTC" "" "" "" || return 1
    read_hub_seed_provenance || return 1
    return 0
  fi
  if [ "$current" = "$NG_PROV_ADDRESS" ]; then
    # The apply never happened. Abandon the intent; the next evaluation may
    # propose it again from a fresh observation.
    write_hub_seed_provenance "$NG_PROV_MODE" "$NG_PROV_MODE_SOURCE" \
      "$NG_PROV_ADDRESS" "$NG_PROV_BASE_URL" "$NG_PROV_BASE_URL_DERIVED" \
      "$NG_PROV_HTTP_PORT" "$NG_PROV_UTC" "" "" "" || return 1
    read_hub_seed_provenance || return 1
    return 0
  fi
  # .env matches neither: someone changed it while a correction was pending.
  # Operator intent wins and the journal stays, so nothing corrects again.
  return 1
}

# The whole decision. Prints a one-line machine-readable outcome and returns
# 0 when the seed was corrected, 1 otherwise. Never prints a secret.
maybe_correct_hub_seed() {
  local env_path="$1" current_address current_url row address iface
  local new_address new_url utc derived_now
  local -a candidates=()
  if ! read_hub_seed_provenance; then
    printf 'skipped provenance_%s\n' "$NG_PROV_ERROR"; return 1
  fi
  if ! reconcile_hub_seed_journal "$env_path"; then
    printf 'skipped unresolved_journal\n'; return 1
  fi
  [ "$NG_PROV_MODE" = auto ] || { printf 'skipped mode_%s\n' "$NG_PROV_MODE"; return 1; }
  current_address="$(read_env_value "$env_path" HUB_ADDRESS)" || current_address=""
  [ "$current_address" = "$NG_PROV_ADDRESS" ] \
    || { printf 'skipped operator_edited_address\n'; return 1; }
  # One snapshot decides both questions below. Enumerating twice could mix
  # two different networks into one decision.
  mapfile -t candidates < <(list_hub_candidates) || true
  for row in "${candidates[@]}"; do
    IFS=$'\t' read -r address iface <<< "$row"
    [ "$address" = "$NG_PROV_ADDRESS" ] || continue
    printf 'skipped seed_still_present\n'; return 1
  done
  [ "${#candidates[@]}" -eq 1 ] \
    || { printf 'skipped candidates_%s\n' "${#candidates[@]}"; return 1; }
  IFS=$'\t' read -r new_address iface <<< "${candidates[0]}"
  is_valid_hub_address "$new_address" \
    || { printf 'skipped invalid_candidate\n'; return 1; }
  # The URL moves only while it is still demonstrably the one we derived.
  current_url="$(read_env_value "$env_path" HUB_BASE_URL)" || current_url=""
  new_url="$current_url"
  derived_now=false
  if [ "$NG_PROV_BASE_URL_DERIVED" = true ] \
     && [ "$current_url" = "$NG_PROV_BASE_URL" ] \
     && [ "$current_url" = "http://${NG_PROV_ADDRESS}:${NG_PROV_HTTP_PORT}" ]; then
    new_url="http://${new_address}:${NG_PROV_HTTP_PORT}"
    derived_now=true
  fi
  utc="$(hub_provenance_timestamp)"
  # PREPARE: the intent is durable before .env changes, so a crash is always
  # classifiable afterwards.
  write_hub_seed_provenance "$NG_PROV_MODE" "$NG_PROV_MODE_SOURCE" \
    "$NG_PROV_ADDRESS" "$NG_PROV_BASE_URL" "$NG_PROV_BASE_URL_DERIVED" \
    "$NG_PROV_HTTP_PORT" "$NG_PROV_UTC" "$new_address" "$new_url" "$utc" \
    || { printf 'skipped journal_write_failed\n'; return 1; }
  # APPLY
  if ! rewrite_env_hub_seed "$env_path" "$new_address" "$new_url"; then
    printf 'skipped env_write_failed\n'; return 1
  fi
  # COMMIT
  write_hub_seed_provenance "$NG_PROV_MODE" "$NG_PROV_MODE_SOURCE" \
    "$new_address" "$new_url" "$derived_now" "$NG_PROV_HTTP_PORT" "$utc" \
    "" "" "" || { printf 'corrected_commit_pending %s\n' "$new_address"; return 0; }
  printf 'corrected %s\n' "$new_address"
}

# ── Version source of truth ────────────────────────────────────
# The root VERSION file is the project's release-version source of truth.
# Release version is never inferred from a git branch name.
read_version_file() {
  local root="${1:-}" path value
  path="${root%/}/VERSION"
  [ -f "$path" ] || return 1
  value="$(tr -d '[:space:]' < "$path" 2>/dev/null || true)"
  [ -n "$value" ] || return 1
  printf '%s\n' "$value"
}

# A production install must never silently resolve to a moving tag.
is_floating_version() {
  case "${1:-}" in
    ""|latest|main|master|edge|nightly|dev) return 0 ;;
    *) return 1 ;;
  esac
}

# Precedence: explicit env override > existing .env > VERSION file.
resolve_install_version() {
  local root="$1" env_path="$2" dev_mode="$3" override_set="$4" override="$5"
  local value=""
  if [ "$override_set" -eq 1 ]; then
    value="$override"
  elif value="$(read_env_value "$env_path" NODEGARDEN_VERSION)" && [ -n "$value" ]; then
    :
  else
    value="$(read_version_file "$root" 2>/dev/null || true)"
  fi
  if [ "$dev_mode" -eq 1 ]; then
    # A developer install may point at a locally built tag, but never at
    # nothing at all.
    [ -n "$value" ] || return 1
    printf '%s\n' "$value"
    return 0
  fi
  is_floating_version "$value" && return 1
  printf '%s\n' "$value"
}

# ── Required image set ─────────────────────────────────────────
# Which images this release actually needs is derived from the Compose file
# that is about to be started, never from a hand-maintained list that can
# drift. The stack is more than Hub + Frontend — InfluxDB and Mosquitto are
# just as required — and checking only two of them is how an incomplete
# offline payload could report success.
image_present() { docker image inspect "$1" >/dev/null 2>&1; }

compose_required_images() {
  local base="$1" images=""
  images="$( (cd "$base" && docker compose config --images) 2>/dev/null || true)"
  if [ -z "$images" ]; then
    # Compose without --images: read them out of the rendered configuration,
    # which is still authoritative and still not a second hardcoded list.
    images="$( (cd "$base" && docker compose config) 2>/dev/null \
               | sed -n 's/^[[:space:]]*image:[[:space:]]*//p' || true)"
  fi
  printf '%s\n' "$images" | awk 'NF && !seen[$0]++'
}

missing_images() {
  local image
  for image in "$@"; do
    image_present "$image" || printf '%s\n' "$image"
  done
}

# ── Port helpers ───────────────────────────────────────────────
is_valid_port() {
  local port="${1:-}"
  [[ "$port" =~ ^[0-9]+$ ]] || return 1
  [ "$port" -ge 1 ] && [ "$port" -le 65535 ]
}

tcp_port_in_use() {
  local port="$1"
  command -v ss >/dev/null 2>&1 || return 1
  [ -n "$(ss -H -lnt "sport = :${port}" 2>/dev/null || true)" ]
}

udp_port_in_use() {
  local port="$1"
  command -v ss >/dev/null 2>&1 || return 1
  [ -n "$(ss -H -lnu "sport = :${port}" 2>/dev/null || true)" ]
}

describe_port_listener() {
  local port="$1" proto="${2:-tcp}" flag="-lntp" out
  [ "$proto" = "udp" ] && flag="-lnup"
  command -v ss >/dev/null 2>&1 || { printf 'unknown process\n'; return 0; }
  # ss prints  users:(("python3",pid=543,fd=3))  — take the name between the
  # quotes. The previous form kept the closing quote, so the conflict message
  # read: already in use by python3"
  out="$(ss -H $flag "sport = :${port}" 2>/dev/null | grep -o 'users:(("[^"]*"' | head -n1 | sed 's/.*(("//; s/"$//' || true)"
  [ -n "$out" ] || out="unknown process"
  printf '%s\n' "$out"
}

# A port published by our own already-running stack is not a conflict — this
# is what makes a rerun converge instead of failing preflight.
nodegarden_publishes_port() {
  local port="$1"
  command -v docker >/dev/null 2>&1 || return 1
  docker ps --filter "label=com.docker.compose.project=nodegarden" \
    --format '{{.Ports}}' 2>/dev/null | grep -q ":${port}->"
}

# Returns: free | ours | conflict
classify_port() {
  local port="$1" proto="${2:-tcp}"
  if [ "$proto" = "udp" ]; then
    udp_port_in_use "$port" || { printf 'free\n'; return 0; }
  else
    tcp_port_in_use "$port" || { printf 'free\n'; return 0; }
  fi
  if nodegarden_publishes_port "$port"; then printf 'ours\n'; return 0; fi
  printf 'conflict\n'
}

# ── Docker / OS / disk preflight primitives ────────────────────
# Distinguishes the partial installation D0 found: Docker present but
# Compose v2 absent must never fall through to get.docker.com.
detect_docker_state() {
  command -v docker >/dev/null 2>&1 || { printf 'absent\n'; return 0; }
  if ! docker compose version >/dev/null 2>&1; then
    printf 'compose-missing\n'; return 0
  fi
  if ! docker info >/dev/null 2>&1; then
    printf 'daemon-down\n'; return 0
  fi
  printf 'ready\n'
}

detect_os_family() {
  local id="" id_like=""
  [ -r /etc/os-release ] || { printf 'unknown\n'; return 0; }
  id="$(. /etc/os-release 2>/dev/null; printf '%s' "${ID:-}")"
  id_like="$(. /etc/os-release 2>/dev/null; printf '%s' "${ID_LIKE:-}")"
  case " ${id} ${id_like} " in
    *" debian "*|*" ubuntu "*|*" raspbian "*) printf 'debian\n' ;;
    *) printf '%s\n' "${id:-unknown}" ;;
  esac
}

nearest_existing_dir() {
  local path="$1"
  while [ ! -d "$path" ] && [ "$path" != "/" ]; do path="$(dirname "$path")"; done
  printf '%s\n' "$path"
}

free_disk_mb() {
  local path
  path="$(nearest_existing_dir "$1")"
  df -Pm "$path" 2>/dev/null | awk 'NR==2 {print $4}'
}

# NODEGARDEN_BASE must be an absolute path, and usable if it already exists.
validate_base_path() {
  local base="$1"
  case "$base" in
    /*) ;;
    *) printf 'NODEGARDEN_BASE must be an absolute path.\n'; return 1 ;;
  esac
  case "$base" in
    /|/usr|/etc|/var|/bin|/sbin|/lib|/boot|/dev|/proc|/sys)
      printf 'NODEGARDEN_BASE must not be a system directory.\n'; return 1 ;;
  esac
  if [ -e "$base" ] && [ ! -d "$base" ]; then
    printf '%s exists and is not a directory.\n' "$base"; return 1
  fi
  return 0
}

# Does the host already answer NTP for LAN clients? If so, host mode keeps it
# and NodeGarden does not need to own the time stack at all.
host_provides_ntp() {
  udp_port_in_use 123
}

detect_time_sync_provider() {
  local unit
  for unit in chrony chronyd systemd-timesyncd ntp ntpsec openntpd; do
    if systemctl is-active "$unit" >/dev/null 2>&1; then printf '%s\n' "$unit"; return 0; fi
  done
  printf 'none\n'
}

# ── Appliance package installation ─────────────────────────────
# The appliance image is expected to CARRY its runtime payload — Docker,
# Avahi, Chrony — because a first boot may legitimately have no Internet, and
# on a networkless boot apt cannot fetch anything. Installing here is the
# fallback for a machine that was not built that way, and when it cannot
# work the reason is said plainly rather than surfacing as a bare abort from
# `set -e` half way through a host takeover.
install_appliance_packages() {
  local what="$1"; shift
  local -a packages=("$@")
  [ "${#packages[@]}" -gt 0 ] || return 0
  info "Installing ${what}: ${packages[*]}"
  if apt-get update -qq && apt-get install -y -qq "${packages[@]}"; then
    return 0
  fi
  fail_clearly \
    "The appliance could not install ${what} (${packages[*]})" \
    "A NodeGarden appliance needs these packages and could not fetch them — usually because this machine has no Internet access yet. An appliance image is expected to ship them preinstalled so that a first boot works on a purely local network." \
    "Give this machine Internet access once and re-run, or install them yourself:
      sudo apt-get install -y ${packages[*]}"
}

# ── mDNS verification ──────────────────────────────────────────
# Provided by the Debian package avahi-utils, which is separate from
# avahi-daemon. Never used as a silent skip for a required appliance gate.
appliance_mdns_verifier_present() {
  command -v avahi-resolve-host-name >/dev/null 2>&1
}

# avahi-resolve-host-name has no timeout of its own: asked for a name that
# does not exist it simply never returns. On a first appliance install
# nodegarden.local does NOT exist yet — that is the whole point of the
# collision check — so every call here is bounded. Prints the resolved IPv4
# address, or nothing.
resolve_mdns_ipv4() {
  local name="$1" seconds="${NODEGARDEN_MDNS_QUERY_TIMEOUT:-5}"
  # "Did not resolve" is an answer, not an error: under `set -e` a non-zero
  # status here would abort the install with nothing printed, which is how a
  # name that simply is not on the network yet would look.
  timeout "$seconds" avahi-resolve-host-name -4 "$name" 2>/dev/null \
    | awk 'NF >= 2 {print $2; exit}' || true
}

# This machine's own IPv4 addresses, one per line.
own_ipv4_addresses() {
  local address
  for address in $(hostname -I 2>/dev/null || true); do
    case "$address" in *:*) continue ;; esac
    printf '%s\n' "$address"
  done
}

# Prove that nodegarden.local is actually published by THIS machine — not
# merely that a hostname was set and a daemon was started. Called once the
# appliance has a LAN address, so it is a check that can genuinely run.
#
# A name that resolves to somebody else is a real collision: Avahi will have
# renamed this host to nodegarden-2.local, the appliance is not reachable
# under the name the product promises, and node recovery would point at the
# wrong machine. That is a failed appliance install, not a warning.
verify_appliance_mdns() {
  host_owns_machine || return 0
  local attempts=0 max="${NODEGARDEN_MDNS_VERIFY_ATTEMPTS:-10}" resolved

  appliance_mdns_verifier_present || fail_clearly \
    "The appliance cannot verify its own mDNS identity" \
    "nodegarden.local is how this appliance is reached. Without avahi-resolve-host-name (Debian package avahi-utils) that identity can only be assumed." \
    "Install it and re-run: sudo apt-get install -y avahi-utils"

  while :; do
    attempts=$((attempts + 1))
    resolved="$(resolve_mdns_ipv4 nodegarden.local)"
    if [ -n "$resolved" ]; then
      if own_ipv4_addresses | grep -qxF "$resolved"; then
        state_set appliance_mdns_verified yes
        ok "nodegarden.local resolves to this appliance (${resolved})"
        # Avahi publishes on every interface it can see, including Docker's
        # bridges, and a lookup returns whichever A record answers first.
        # Owning the name is what this gate decides, and it does. But an
        # answer that is not the LAN address is useless to a phone on the
        # LAN, so it is said out loud rather than left to be discovered.
        if [ -n "${HUB_ADDRESS_VALUE:-}" ] && [ "$resolved" != "$HUB_ADDRESS_VALUE" ]; then
          warn "That is not this appliance's LAN address (${HUB_ADDRESS_VALUE})."
          warn "Avahi also publishes the name on virtual interfaces such as"
          warn "Docker's bridges. Browsers and nodes on the LAN normally still"
          warn "resolve the LAN address; ${HUB_ADDRESS_VALUE} always works directly."
        fi
        return 0
      fi
      state_set appliance_mdns_verified "collision:${resolved}"
      fail_clearly \
        "nodegarden.local already belongs to another machine (${resolved})" \
        "Two appliances cannot share the name. This one has been renamed by Avahi, so it is not reachable at nodegarden.local and nodes recovering a changed Hub address would find the wrong machine." \
        "Remove or rename the other NodeGarden appliance on this network, then re-run."
    fi
    [ "$attempts" -lt "$max" ] || break
    sleep "${NODEGARDEN_MDNS_RETRY_INTERVAL:-2}"
  done

  state_set appliance_mdns_verified no
  fail_clearly \
    "The appliance could not resolve its own nodegarden.local name" \
    "nodegarden.local is the appliance's published identity: it is how the web interface is opened and how a node recovers a Hub address that changed. Avahi is running but the name did not resolve." \
    "Check 'systemctl status avahi-daemon' and that multicast/UDP 5353 is not blocked on this network, then re-run."
}

# ── Runtime identity ───────────────────────────────────────────
# Which UID/GID the containers run as.
#
# Host mode: the invoking user, exactly as before. NodeGarden is a guest and
# the files it writes belong to the person who installed it.
#
# Appliance mode: a dedicated non-login service account. The previous answer
# was ${SUDO_USER}, which does not exist when systemd starts the install on a
# machine that owns itself — so PUID/PGID silently became 0:0 and every
# container ran as root by accident. The appliance identity is deliberate,
# the same on every boot however the install was invoked, and never root.
#
# Sets RUN_USER / PUID / PGID. PUID and PGID are left empty when the
# appliance account does not exist yet: preflight must not create it, because
# preflight runs before the plan is shown and consented to.
resolve_runtime_identity() {
  RUNTIME_IDENTITY_PENDING=0
  if host_owns_machine; then
    RUN_USER="$NG_SERVICE_USER"
    if getent passwd "$RUN_USER" >/dev/null 2>&1; then
      PUID="$(id -u "$RUN_USER")"
      PGID="$(id -g "$RUN_USER")"
    else
      PUID=""; PGID=""
      RUNTIME_IDENTITY_PENDING=1
    fi
    return 0
  fi
  RUN_USER="${SUDO_USER:-root}"
  if [ "$RUN_USER" = "root" ]; then
    warn "No SUDO_USER detected; files will be owned by root."
    PUID=0; PGID=0
  else
    PUID="$(id -u "$RUN_USER")"
    PGID="$(id -g "$RUN_USER")"
  fi
}

# A shell the account cannot log in with. Debian ships nologin; the fallback
# keeps this working on a minimal image that does not.
nologin_shell() {
  local candidate
  for candidate in /usr/sbin/nologin /sbin/nologin /bin/false /usr/bin/false; do
    [ -x "$candidate" ] && { printf '%s\n' "$candidate"; return 0; }
  done
  printf '/bin/false\n'
}

# ═══════════════════════════════════════════════════════════════
# HOST OWNERSHIP
#
# Every function below can mutate the machine outside NODEGARDEN_BASE.
# Each one is gated on host_owns_machine() or an explicit opt-in, and each
# records what it actually did. In host mode with no opt-ins, none of them
# invokes a single host-mutating command — which is what the host-safety
# tests assert by stubbing those commands and proving they are never called.
# ═══════════════════════════════════════════════════════════════

# ── Appliance runtime identity ─────────────────────────────────
# Idempotent: created once, reused on every later run, so PUID/PGID — and
# therefore the ownership of everything under $BASE/data — stay stable across
# reruns and upgrades. Deliberately NOT added to the docker group: the
# containers need the account, the account does not need to administer
# Docker. Root/systemd drives Docker during install; the containers do not.
apply_runtime_identity() {
  local user="$NG_SERVICE_USER" shell

  if ! host_owns_machine; then
    state_set runtime_identity "host:${RUN_USER}"
    return 0
  fi

  # Recorded affirmatively only, like every other "NodeGarden installed
  # this" flag. Writing `no` on a rerun would erase the fact that the FIRST
  # run created the account, and a later uninstall would leave it behind.
  if ! getent passwd "$user" >/dev/null 2>&1; then
    shell="$(nologin_shell)"
    if getent group "$user" >/dev/null 2>&1; then
      useradd --system --gid "$user" --no-create-home --home-dir "$BASE" \
              --shell "$shell" "$user" \
        || fail_clearly \
             "Could not create the NodeGarden service account '${user}'" \
             "The appliance runs its containers as a dedicated non-root account rather than as root." \
             "Check 'getent passwd ${user}' and 'useradd' on this system, then re-run."
    else
      useradd --system --user-group --no-create-home --home-dir "$BASE" \
              --shell "$shell" "$user" \
        || fail_clearly \
             "Could not create the NodeGarden service account '${user}'" \
             "The appliance runs its containers as a dedicated non-root account rather than as root." \
             "Check 'getent passwd ${user}' and 'useradd' on this system, then re-run."
    fi
    state_set service_user_created_by_nodegarden "yes:${user}"
  fi

  RUN_USER="$user"
  PUID="$(id -u "$user")"
  PGID="$(id -g "$user")"
  RUNTIME_IDENTITY_PENDING=0
  [ "$PUID" != "0" ] && [ "$PGID" != "0" ] || fail_clearly \
    "The appliance runtime identity resolved to root" \
    "Appliance containers must not run as root; that was the accidental behaviour this replaces." \
    "Remove or fix the '${user}' account (it must be an unprivileged system account) and re-run."
  state_set runtime_identity "appliance:${user}:${PUID}:${PGID}"
  ok "Appliance runtime identity: ${user} (PUID=${PUID} PGID=${PGID}, no login shell)"
}

# ── Hostname / mDNS identity ───────────────────────────────────
apply_hostname_identity() {
  local current existing_ip local_ips
  current="$(hostname 2>/dev/null || true)"

  if ! host_owns_machine; then
    # Host mode never renames the machine and never claims nodegarden.local.
    state_set hostname_changed_by_nodegarden no
    info "Hostname left unchanged (${current:-unknown}). NodeGarden does not claim this machine's identity."
    return 0
  fi

  # avahi-daemon publishes the name; avahi-resolve-host-name proves it was
  # published. The verifier lives in a DIFFERENT package (avahi-utils), and
  # installing only the daemon left every mDNS check guarded by a
  # `command -v` that was never satisfied — a required appliance gate that
  # silently reported success. Both packages are part of the contract now.
  local -a mdns_packages=()
  command -v avahi-daemon >/dev/null 2>&1 || mdns_packages+=(avahi-daemon)
  appliance_mdns_verifier_present || mdns_packages+=(avahi-utils)
  if [ "${#mdns_packages[@]}" -gt 0 ]; then
    install_appliance_packages "mDNS support" "${mdns_packages[@]}"
    state_set avahi_installed_by_nodegarden yes
  fi
  systemctl enable --now avahi-daemon >/dev/null 2>&1 || true

  appliance_mdns_verifier_present || fail_clearly \
    "The appliance cannot verify its own mDNS identity" \
    "nodegarden.local is how this appliance is reached and how nodes recover a changed Hub address. avahi-resolve-host-name (Debian package avahi-utils) is missing, so that identity could only be assumed, never checked." \
    "Install it and re-run: sudo apt-get install -y avahi-utils"

  if [ "$current" = "nodegarden" ]; then
    info "Hostname already 'nodegarden'."
  else
    # Collision check before claiming the name. Not fatal here: a reinstall
    # on the same device legitimately answers to it already, and the hard
    # decision belongs to verify_appliance_mdns once the rename has settled.
    existing_ip="$(resolve_mdns_ipv4 nodegarden.local)"
    if [ -n "$existing_ip" ]; then
      local_ips="$(hostname -I 2>/dev/null || true)"
      if ! echo "$local_ips" | grep -qw "$existing_ip"; then
        warn "nodegarden.local already exists on this network ($existing_ip)."
        warn "If this is a reinstall on the same device, you can ignore this."
      fi
    fi
    state_set previous_hostname "$current"
    hostnamectl set-hostname nodegarden
    state_set hostname_changed_by_nodegarden yes
  fi
  systemctl restart avahi-daemon >/dev/null 2>&1 || true
  ok "Appliance identity: nodegarden → http://nodegarden.local"
}

# ── Time sync / NTP for nodes ──────────────────────────────────
# ESP32 nodes need a time source. Owning the host time stack is standard for
# the appliance and strictly opt-in on a shared host.
write_chrony_dropin() {
  # Paths are overridable so host-safety tests can prove that host mode
  # writes nothing here, without touching the developer's /etc.
  local confd="${NODEGARDEN_CHRONY_CONFD:-/etc/chrony/conf.d}"
  local conf="${NODEGARDEN_CHRONY_CONF:-/etc/chrony/chrony.conf}"
  if ! grep -Eq '^(confdir|include).*/etc/chrony/conf\.d' "$conf" 2>/dev/null; then
    mkdir -p "$confd"
    { echo ""; echo "# Added by NodeGarden installer"; echo "confdir /etc/chrony/conf.d"; } >> "$conf"
    state_set chrony_confdir_appended yes
    state_add_file "$conf"
    info "Added confdir directive to chrony.conf"
  fi
  mkdir -p "$confd"
  cat > "${confd}/nodegarden.conf" << 'CHRONYEOF'
# NodeGarden NTP server configuration
# Serves NTP time to ESP32 nodes on the local network.
allow 192.168.0.0/16
allow 10.0.0.0/8
allow 172.16.0.0/12
# Serve time even before upstream sync (offline-friendly).
local stratum 10
CHRONYEOF
  state_set chrony_dropin_installed yes
  state_add_file "${confd}/nodegarden.conf"
}

apply_time_sync() {
  local provider
  provider="$(detect_time_sync_provider)"

  if host_owns_machine; then
    # Appliance: NodeGarden owns the machine's time stack.
    if systemctl is-enabled systemd-timesyncd >/dev/null 2>&1; then
      state_set previous_systemd_timesyncd enabled
      systemctl disable --now systemd-timesyncd >/dev/null 2>&1 || true
      state_set systemd_timesyncd_disabled_by_nodegarden yes
    else
      state_set previous_systemd_timesyncd "${provider}"
      state_set systemd_timesyncd_disabled_by_nodegarden no
    fi
    if ! command -v chronyd >/dev/null 2>&1; then
      install_appliance_packages "the NTP server" chrony
      state_set chrony_installed_by_nodegarden yes
    fi
    write_chrony_dropin
    if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
      if ufw allow 123/udp >/dev/null 2>&1; then
        state_set firewall_rule_added "ufw:123/udp"
        info "Opened UDP 123 in ufw (appliance-owned firewall)."
      else
        warn "ufw active — ensure UDP 123 is open for node time sync."
      fi
    fi
    systemctl enable --now chrony >/dev/null 2>&1 || true
    systemctl restart chrony >/dev/null 2>&1 || true
    state_set nodegarden_ntp_integration installed
    ok "Chrony serving NTP to nodes"
    return 0
  fi

  # ── Host mode ────────────────────────────────────────────────
  # Never disable systemd-timesyncd. Never replace another NTP daemon.
  # Never touch the firewall.
  if ! integration_enabled "${WITH_NTP_SERVER:-}"; then
    state_set nodegarden_ntp_integration not-installed
    if host_provides_ntp; then
      ok "Existing host NTP service (${provider}) answers on UDP 123 — preserved and reused."
    else
      warn "This host does not serve NTP to the LAN (time provider: ${provider})."
      warn "ESP32 nodes need a time source. Either point them at an existing LAN"
      warn "NTP server, or re-run with --with-ntp-server to let NodeGarden serve"
      warn "time via Chrony (this changes a shared host resource)."
    fi
    return 0
  fi

  # Explicit opt-in. Narrow: install Chrony if absent, write NodeGarden's
  # drop-in, and leave every other part of the host time stack alone.
  info "NodeGarden NTP integration was explicitly requested."
  if ! command -v chronyd >/dev/null 2>&1; then
    apt-get update -qq && apt-get install -y -qq chrony
    state_set chrony_installed_by_nodegarden yes
  fi
  write_chrony_dropin
  systemctl enable --now chrony >/dev/null 2>&1 || true
  systemctl restart chrony >/dev/null 2>&1 || true
  state_set nodegarden_ntp_integration installed-opt-in
  if [ "$provider" = "systemd-timesyncd" ]; then
    warn "systemd-timesyncd is still enabled and NodeGarden has not touched it."
    warn "If Chrony cannot bind UDP 123, disable timesyncd yourself:"
    warn "  sudo systemctl disable --now systemd-timesyncd"
  fi
  ok "NodeGarden Chrony NTP integration installed (opt-in)."
}

# ── USB flashing (udev) ────────────────────────────────────────
apply_usb_flashing() {
  # Overridable for the same reason as the chrony paths above.
  local rule="${NODEGARDEN_UDEV_RULE_PATH:-/etc/udev/rules.d/99-nodegarden-esp32.rules}"

  if ! integration_enabled "${WITH_USB_FLASHING:-}"; then
    state_set udev_rule_installed no
    info "USB flashing integration not installed — flashing nodes from this"
    info "machine over USB is unavailable. Everything else works; re-run with"
    info "--with-usb-flashing to add it."
    return 0
  fi

  cat > "$rule" << 'UDEVEOF'
# NodeGarden: USB-Serial access for ESP32 flashing.
SUBSYSTEM=="tty", ATTRS{idVendor}=="10c4", ATTRS{idProduct}=="ea60", GROUP="dialout", MODE="0660"
SUBSYSTEM=="tty", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="7523", GROUP="dialout", MODE="0660"
SUBSYSTEM=="tty", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="55d4", GROUP="dialout", MODE="0660"
SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6001", GROUP="dialout", MODE="0660"
SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6010", GROUP="dialout", MODE="0660"
SUBSYSTEM=="tty", ATTRS{idVendor}=="303a", GROUP="dialout", MODE="0660"
UDEVEOF
  udevadm control --reload-rules >/dev/null 2>&1 || true
  udevadm trigger >/dev/null 2>&1 || true
  udevadm settle >/dev/null 2>&1 || true
  state_set udev_rule_installed yes
  state_add_file "$rule"
  ok "udev rules installed (USB flashing available)"
}

# ── Docker group membership ────────────────────────────────────
# Membership of 'docker' is root-equivalent. Never implicit, in either mode.
apply_docker_group() {
  local user="${1:-}"
  if [ "${WITH_DOCKER_GROUP:-}" != "1" ]; then
    state_set docker_group_changed no
    return 0
  fi
  if [ -z "$user" ] || [ "$user" = "root" ]; then
    state_set docker_group_changed no
    return 0
  fi
  if ! getent group docker >/dev/null 2>&1; then
    warn "No 'docker' group on this system; leaving group membership alone."
    state_set docker_group_changed no
    return 0
  fi
  if id -nG "$user" 2>/dev/null | tr ' ' '\n' | grep -qx docker; then
    info "$user is already in the 'docker' group."
    state_set docker_group_changed no
    return 0
  fi
  usermod -aG docker "$user"
  state_set docker_group_changed "yes:${user}"
  warn "Added $user to the 'docker' group — this is root-equivalent access."
  warn "It takes effect at the next login."
}

# ── Docker installation ────────────────────────────────────────
install_docker_engine() {
  info "Installing Docker (get.docker.com convenience script)…"
  curl -fsSL https://get.docker.com | sh
  systemctl enable --now docker
  state_set docker_installed_by_nodegarden yes
  ok "Docker installed"
}

# ── Shipped configuration files + bounded backup ───────────────
# NodeGarden owns docker-compose.yml and mosquitto.conf inside $BASE. Keep one
# previous copy when the content actually changes, so an interrupted upgrade
# is recoverable. An identical rerun creates no backup churn.
install_shipped_file() {
  local src="$1" dst="$2" name
  name="$(basename "$dst")"

  if [ ! -e "$dst" ]; then
    cp "$src" "$dst"
    log INFO "installed shipped file ${dst}"
    return 0
  fi
  if [ "$(realpath "$src" 2>/dev/null)" = "$(realpath "$dst" 2>/dev/null)" ]; then
    info "$name already in place; skipping self-copy"
    return 0
  fi
  if cmp -s "$src" "$dst"; then
    log INFO "shipped file ${dst} unchanged; not rewritten"
    return 0
  fi
  cp -p "$dst" "${dst}.bak"
  cp "$src" "$dst"
  info "$name updated (previous copy kept as ${name}.bak)"
  log INFO "shipped file ${dst} changed; backup written to ${dst}.bak"
}

# ── Image acquisition ──────────────────────────────────────────
# Appliance Mode permanently carries its runtime payload, so "every required
# image is already here" is the normal first-boot path, not a download that
# failed. It needs a LAN, not the Internet.
#
# The completeness question is asked about the whole stack. Checking Hub and
# Frontend alone would call an appliance payload missing InfluxDB or
# Mosquitto a success, and then fail later as a broken stack instead of as
# the incomplete payload it is.
acquire_release_images() {
  local line
  local -a required=() missing=()

  mapfile -t required < <(compose_required_images "$BASE")
  [ "${#required[@]}" -gt 0 ] || fail_clearly \
    "Could not determine which images NodeGarden ${VERSION} needs" \
    "The installer reads the required image set from the Compose file it is about to start; without it, a missing image cannot be told from a present one." \
    "Check 'docker compose config' in ${BASE}, then re-run."
  mapfile -t missing < <(missing_images "${required[@]}")
  log INFO "images required=${#required[@]} missing=${#missing[@]}"

  if [ "${#missing[@]}" -eq 0 ] && host_owns_machine; then
    ok "All ${#required[@]} required images are already present (no download needed)"
    return 0
  fi

  info "Pulling images…"
  # The registry's own wording ("manifest unknown for ...") is a fact about a
  # protocol, not an explanation. It goes to install.log for diagnosis; the
  # user gets told what happened to NodeGarden.
  local pull_log
  pull_log="$(mktemp -t nodegarden-pull.XXXXXX)"
  if (cd "$BASE" && docker compose pull) > "$pull_log" 2>&1; then
    rm -f "$pull_log"
    ok "Images downloaded"
    return 0
  fi
  while IFS= read -r line; do log INFO "pull: ${line}"; done < "$pull_log"
  rm -f "$pull_log"

  # Re-derive rather than trusting the pre-pull answer: a pull can fail part
  # way through, having already fetched some of what was missing.
  mapfile -t missing < <(missing_images "${required[@]}")
  if [ "${#missing[@]}" -eq 0 ]; then
    if host_owns_machine; then
      ok "All ${#required[@]} required images are already present (no download needed)"
    else
      warn "Could not download ${VERSION}; using the matching images already present locally."
    fi
    return 0
  fi

  # Deliberately no fallback to a floating tag. Installing something other
  # than the version that was asked for is not a recovery.
  fail_clearly \
    "NodeGarden ${VERSION} could not be downloaded" \
    "The release images for this version are not available from ${NG_GHCR_NAMESPACE}. Either this machine cannot reach the registry, or that release has not been published. NodeGarden will not install a different version instead. Still missing: ${missing[*]}" \
    "Check this machine's internet access, then re-run.
      If you are testing an unreleased version, build it from a source checkout:
      sudo ./install.sh --mode=${INSTALL_MODE} --dev --build
      Full registry output is in ${BASE}/install.log."
}

# ── Change plan / consent ──────────────────────────────────────
render_install_plan() {
  local mode_label="Existing Linux"
  host_owns_machine && mode_label="Appliance"

  echo
  echo "NodeGarden installation plan"
  echo
  echo "  Mode:    ${mode_label} (--mode=${INSTALL_MODE})"
  echo "  Version: ${PLAN_VERSION}"
  echo "  Base:    ${BASE}"
  echo
  echo "  Will create/update:"
  echo "    ${BASE}/data/**            (preserved if it already exists)"
  echo "    ${BASE}/config/mosquitto/mosquitto.conf"
  echo "    ${BASE}/docker-compose.yml"
  echo "    ${BASE}/.env"
  echo "    ${BASE}/install.log"
  echo "    ${BASE}/.uninstall-state"
  echo "    ${BASE}/nodegarden-report"
  echo "    Docker containers for the NodeGarden stack"
  echo
  echo "  Ports (host side):"
  echo "    HTTP ${HTTP_BIND_ADDR_VALUE}:${HTTP_PORT_VALUE}"
  echo "    MQTT ${MQTT_BIND_ADDR_VALUE}:${MQTT_PORT_VALUE}"
  echo

  if host_owns_machine; then
    echo "  This machine is NodeGarden's to own. Will change:"
    echo "    hostname            → nodegarden (mDNS: nodegarden.local)"
    echo "    packages            → avahi-daemon, avahi-utils, chrony"
    if [ "${RUNTIME_IDENTITY_PENDING:-0}" -eq 1 ]; then
      echo "    service account     → ${NG_SERVICE_USER} (system, no login shell)"
    else
      echo "    service account     → ${NG_SERVICE_USER} (already present, reused)"
    fi
    echo "    time sync           → Chrony serves NTP to nodes"
    echo "    systemd-timesyncd   → disabled where it conflicts"
    echo "    udev                → scoped ESP32 USB-Serial rule"
    echo "    firewall            → UDP 123 opened when ufw is active"
    if [ "${DOCKER_STATE}" = "absent" ]; then
      echo "    Docker              → installed (get.docker.com)"
    fi
    echo
    echo "  No console interaction. Without a usable LAN address the install"
    echo "  waits and continues by itself once one appears."
  else
    echo "  Will NOT modify:"
    echo "    hostname"
    echo "    mDNS / nodegarden.local host identity"
    echo "    firewall (ufw / iptables / nftables)"
    echo "    system time service (systemd-timesyncd or other NTP daemon)"
    echo "    an existing Docker installation"
    echo "    docker group membership"
    echo
    echo "  Optional host integrations:"
    if integration_enabled "${WITH_USB_FLASHING:-}"; then
      echo "    USB flashing support  ENABLED  (writes /etc/udev/rules.d/99-nodegarden-esp32.rules)"
    else
      echo "    USB flashing support  off      (--with-usb-flashing)"
    fi
    if integration_enabled "${WITH_NTP_SERVER:-}"; then
      echo "    NodeGarden NTP server ENABLED  (installs/configures Chrony on this host)"
    else
      echo "    NodeGarden NTP server off      (--with-ntp-server)"
    fi
    if [ "${WITH_DOCKER_GROUP:-}" = "1" ]; then
      echo "    docker group for ${RUN_USER}  ENABLED  (root-equivalent access)"
    else
      echo "    docker group          off      (--with-docker-group)"
    fi
    if [ "${DOCKER_STATE}" = "absent" ]; then
      if [ "${INSTALL_DOCKER_OK}" = "1" ]; then
        echo "    Install Docker        ENABLED  (get.docker.com)"
      else
        echo "    Install Docker        will be offered (--install-docker)"
      fi
    fi
  fi
  echo
}

confirm_plan() {
  local reply
  if [ "$ASSUME_YES" -eq 1 ]; then
    info "--yes: proceeding with the plan above."
    return 0
  fi
  if host_owns_machine; then
    # Appliance ownership is predetermined; the plan is disclosure, not a
    # decision. D3 invokes this non-interactively.
    return 0
  fi
  if [ ! -t 0 ]; then
    fail_clearly \
      "Cannot confirm the installation plan" \
      "Host mode asks for confirmation before changing anything, and there is no terminal to ask on." \
      "Re-run with --yes to approve the plan above non-interactively."
  fi
  read -r -p "  Proceed with this plan? [y/N] " reply || reply=""
  case "$reply" in
    y|Y|yes|YES) return 0 ;;
    *) echo "  Aborted. Nothing was changed."; log INFO "user declined plan"; exit 0 ;;
  esac
}

# ── Success gates ──────────────────────────────────────────────
# Installation means a genuinely healthy, usable Hub. Not "compose up
# returned", and never "degraded but HTTP answered".
compose_container_id() { docker compose ps -aq "$1" 2>/dev/null | head -n1; }

container_field() {
  local id="$1" template="$2"
  docker inspect -f "$template" "$id" 2>/dev/null || true
}

gate_service_running() {
  local service="$1" id state health
  id="$(compose_container_id "$service")"
  [ -n "$id" ] || { GATE_DETAIL="no container for ${service}"; return 1; }
  state="$(container_field "$id" '{{.State.Status}}')"
  [ "$state" = "running" ] || { GATE_DETAIL="${service} is ${state}"; return 1; }
  health="$(container_field "$id" '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}')"
  case "$health" in
    healthy|none) return 0 ;;
    *) GATE_DETAIL="${service} health is ${health}"; return 1 ;;
  esac
}

gate_init_completed() {
  local id state code
  id="$(compose_container_id nodegarden-init)"
  [ -n "$id" ] || { GATE_DETAIL="nodegarden-init never ran"; return 1; }
  state="$(container_field "$id" '{{.State.Status}}')"
  code="$(container_field "$id" '{{.State.ExitCode}}')"
  [ "$state" = "exited" ] || { GATE_DETAIL="nodegarden-init is ${state}"; return 1; }
  [ "$code" = "0" ] || { GATE_DETAIL="nodegarden-init exited ${code}"; return 1; }
  return 0
}

# The address the stack is actually reachable on. A bind address of 0.0.0.0
# means every interface, so loopback is the reliable probe; a specific bind
# address means loopback is exactly where it is NOT listening.
health_host() {
  case "${HTTP_BIND_ADDR_VALUE:-0.0.0.0}" in
    0.0.0.0|"") printf '127.0.0.1\n' ;;
    *) printf '%s\n' "$HTTP_BIND_ADDR_VALUE" ;;
  esac
}

health_json() {
  curl -fsS --max-time 5 \
    "http://$(health_host):${HTTP_PORT_VALUE}/api/health" 2>/dev/null || true
}

health_status_of() {
  printf '%s' "${1:-}" | sed -n 's/.*"status"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p' | head -n1
}

health_version_of() {
  printf '%s' "${1:-}" | sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n1
}

gate_ui_reachable() {
  curl -fsS --max-time 5 -o /dev/null \
    "http://$(health_host):${HTTP_PORT_VALUE}/" 2>/dev/null
}

# The Mosquitto healthcheck proves the broker is listening AND enforcing
# auth (anonymous CONNECT must be refused), so a healthy container is the
# broker-credential gate. Confirm the bootstrap artefact exists too.
gate_broker_bootstrap() {
  [ -s "$BASE/config/mosquitto/password_file" ] || {
    GATE_DETAIL="mosquitto password_file missing or empty"; return 1; }
  return 0
}

gate_sqlite_bootstrap() {
  [ -s "$BASE/data/sqlite/nodegarden.db" ] || {
    GATE_DETAIL="SQLite database missing or empty"; return 1; }
  return 0
}

gate_firmware_storage() {
  [ -d "$BASE/data/firmware" ] || {
    GATE_DETAIL="firmware storage directory missing"; return 1; }
  return 0
}

# /api/health must report healthy. 'degraded' is not a successful install.
gate_health_healthy() {
  local body status
  body="$(health_json)"
  [ -n "$body" ] || { GATE_DETAIL="no response from /api/health"; return 1; }
  HEALTH_BODY="$body"
  status="$(health_status_of "$body")"
  case "$status" in
    healthy) return 0 ;;
    "") GATE_DETAIL="unparseable health response"; return 1 ;;
    *) GATE_DETAIL="health status is '${status}'"; return 1 ;;
  esac
}

# ── Preflight ──────────────────────────────────────────────────
# Runs to completion before ANY mutation. A mandatory failure stops here,
# with the machine and the installation untouched.
run_preflight() {
  local os_family free_mb base_error http_class mqtt_class ntp_listener listener

  step "Preflight"
  info "Mode: ${INSTALL_MODE}$([ "${DEV_MODE}" -eq 1 ] && echo ' (developer install)')"

  # ── Privileges ─────────────────────────────────────────────
  if [ "$(id -u)" -ne 0 ]; then
    fail_clearly \
      "This installer needs root" \
      "It creates ${BASE}, and writes host integration files under /etc for any integration you opt into." \
      "Re-run with: sudo ./install.sh --mode=${INSTALL_MODE}"
  fi

  # The person (or nobody) who invoked the installer. Distinct from the
  # runtime identity: --with-docker-group has always meant "the invoking
  # user", and it keeps meaning exactly that on an appliance.
  INVOKING_USER="${SUDO_USER:-root}"

  resolve_runtime_identity
  if [ "${RUNTIME_IDENTITY_PENDING:-0}" -eq 1 ]; then
    ok "Runtime user: ${RUN_USER} (dedicated service account, created during install)"
  else
    ok "Runtime user: $RUN_USER (PUID=$PUID PGID=$PGID)"
  fi

  # ── OS family ──────────────────────────────────────────────
  os_family="$(detect_os_family)"
  if [ "$os_family" != "debian" ]; then
    fail_clearly \
      "Unsupported Linux distribution (detected: ${os_family})" \
      "Closed Alpha is qualified on Debian-family Linux only (Debian, Ubuntu, Raspberry Pi OS). Other families are untested." \
      "Install on a Debian-family host, or run the stack directly with Docker Compose using docs/DOCKER_COMPOSE.md."
  fi
  ok "Supported OS family: debian"

  ARCH="$(uname -m)"
  case "$ARCH" in
    x86_64|aarch64|arm64) ok "Architecture: $ARCH" ;;
    *) warn "Architecture ${ARCH} is not a qualified Alpha target (expected x86_64 or aarch64)." ;;
  esac

  # ── Timezone ───────────────────────────────────────────────
  if [ -f /etc/timezone ]; then
    TZ_VALUE="$(cat /etc/timezone)"
  else
    TZ_VALUE="$(timedatectl show -p Timezone --value 2>/dev/null || echo UTC)"
  fi
  ok "Timezone: $TZ_VALUE"

  # ── Install root ───────────────────────────────────────────
  if ! base_error="$(validate_base_path "$BASE")"; then
    fail_clearly \
      "NODEGARDEN_BASE is not usable: ${base_error}" \
      "Everything NodeGarden owns lives under this directory." \
      "Set NODEGARDEN_BASE to an absolute path NodeGarden may own, e.g. NODEGARDEN_BASE=/opt/nodegarden"
  fi
  ok "Install root: $BASE"

  # ── Disk space ─────────────────────────────────────────────
  free_mb="$(free_disk_mb "$BASE")"
  if [ -n "$free_mb" ] && [ "$free_mb" -lt 1024 ]; then
    fail_clearly \
      "Not enough free disk space (${free_mb} MB available)" \
      "The NodeGarden images, InfluxDB and camera media need room; a full disk corrupts the time-series database." \
      "Free at least 2 GB on the filesystem holding ${BASE}, then re-run."
  fi
  [ -n "$free_mb" ] && ok "Disk space: ${free_mb} MB free"

  # ── Release version ────────────────────────────────────────
  if ! PLAN_VERSION="$(resolve_install_version "$SCRIPT_DIR" "$BASE/.env" "$DEV_MODE" \
        "$NODEGARDEN_VERSION_INPUT_SET" "$NODEGARDEN_VERSION_INPUT")"; then
    fail_clearly \
      "No pinned NodeGarden version" \
      "A production install must pin an explicit version so restarts and upgrades are reproducible. A floating tag like 'latest' silently changes what runs." \
      "Ship a VERSION file at the repository root, or pass NODEGARDEN_VERSION=<version> explicitly. Developer installs may use --dev with a local tag."
  fi
  ok "NodeGarden version: ${PLAN_VERSION}"

  # ── Docker ─────────────────────────────────────────────────
  DOCKER_STATE="$(detect_docker_state)"
  case "$DOCKER_STATE" in
    ready)
      ok "Docker + Compose v2 present"
      ;;
    compose-missing)
      # D0's partial case. Never reinstall Docker over this.
      if host_owns_machine; then
        fail_clearly \
          "Docker is installed but Compose v2 is missing" \
          "The appliance image is expected to ship a qualified Docker stack; NodeGarden will not modify package sources to repair it." \
          "Fix the appliance image build so the docker-compose-plugin is present, then re-run."
      fi
      fail_clearly \
        "Docker is installed but Compose v2 is missing" \
        "NodeGarden runs as a Compose v2 project. Reinstalling Docker over your existing installation could conflict with the distro-managed packages, so this installer will not do it." \
        "Install the Compose v2 plugin with your package manager, e.g.:
      sudo apt-get install docker-compose-plugin
    then verify with 'docker compose version' and re-run this installer."
      ;;
    daemon-down)
      fail_clearly \
        "The Docker daemon is not responding" \
        "NodeGarden cannot start any container while the daemon is down." \
        "Start it with 'sudo systemctl start docker', check 'systemctl status docker', then re-run."
      ;;
    absent)
      if host_owns_machine; then
        fail_clearly \
          "Docker is not installed" \
          "The appliance image is expected to ship a qualified Docker stack." \
          "Fix the appliance image build so Docker and Compose v2 are present, then re-run."
      fi
      if [ "$INSTALL_DOCKER_OK" -ne 1 ] && [ "$ASSUME_YES" -eq 1 ]; then
        fail_clearly \
          "Docker is not installed" \
          "Installing Docker changes shared host software, so an unattended run will not do it implicitly." \
          "Install Docker with your package manager, or re-run with --install-docker to allow the get.docker.com script."
      fi
      warn "Docker is not installed on this host."
      ;;
  esac

  # ── Ports ──────────────────────────────────────────────────
  is_valid_port "$HTTP_PORT_VALUE" || fail_clearly \
    "HTTP_PORT='${HTTP_PORT_VALUE}' is not a valid port" \
    "The Hub UI is published on this host port." \
    "Set HTTP_PORT to a number between 1 and 65535."
  is_valid_port "$MQTT_PORT_VALUE" || fail_clearly \
    "MQTT_PORT='${MQTT_PORT_VALUE}' is not a valid port" \
    "ESP32 nodes connect to the broker on this host port." \
    "Set MQTT_PORT to a number between 1 and 65535."

  http_class="$(classify_port "$HTTP_PORT_VALUE" tcp)"
  case "$http_class" in
    free) ok "HTTP port ${HTTP_PORT_VALUE} available" ;;
    ours) ok "HTTP port ${HTTP_PORT_VALUE} already published by this NodeGarden stack" ;;
    conflict)
      listener="$(describe_port_listener "$HTTP_PORT_VALUE" tcp)"
      fail_clearly \
        "TCP port ${HTTP_PORT_VALUE} is already in use by ${listener}" \
        "NodeGarden publishes the Hub UI on this port. It will not pick a different port behind your back, because the address you hand out would then be wrong." \
        "Either stop ${listener}, or choose another port explicitly:
      sudo HTTP_PORT=8088 ./install.sh --mode=${INSTALL_MODE}"
      ;;
  esac

  mqtt_class="$(classify_port "$MQTT_PORT_VALUE" tcp)"
  case "$mqtt_class" in
    free) ok "MQTT port ${MQTT_PORT_VALUE} available" ;;
    ours) ok "MQTT port ${MQTT_PORT_VALUE} already published by this NodeGarden stack" ;;
    conflict)
      listener="$(describe_port_listener "$MQTT_PORT_VALUE" tcp)"
      fail_clearly \
        "TCP port ${MQTT_PORT_VALUE} is already in use by ${listener}" \
        "ESP32 nodes reach the MQTT broker on this host port." \
        "Either stop ${listener}, or choose another port explicitly:
      sudo MQTT_PORT=1884 ./install.sh --mode=${INSTALL_MODE}"
      ;;
  esac

  # ── NTP / UDP 123 ──────────────────────────────────────────
  # Only a blocking concern when NodeGarden will actually own the NTP server.
  if host_owns_machine || integration_enabled "${WITH_NTP_SERVER:-}"; then
    if udp_port_in_use 123; then
      ntp_listener="$(describe_port_listener 123 udp)"
      if [ "$ntp_listener" = "chronyd" ] || [ "$ntp_listener" = "chrony" ]; then
        ok "UDP 123 held by chronyd — NodeGarden's own NTP implementation"
      elif host_owns_machine; then
        warn "UDP 123 is held by ${ntp_listener}; the appliance will take it over."
      else
        fail_clearly \
          "UDP port 123 is already served by ${ntp_listener}" \
          "You asked NodeGarden to serve NTP with Chrony, but another time daemon already owns the port, and host mode will not disable it for you." \
          "Either drop --with-ntp-server and point nodes at the existing NTP server, or stop ${ntp_listener} yourself first."
      fi
    else
      ok "UDP 123 available for NodeGarden NTP"
    fi
  else
    if host_provides_ntp; then
      ok "Host already answers NTP on UDP 123 — NodeGarden will reuse it"
    else
      info "No host NTP service detected (nodes will need a time source — see the summary)."
    fi
  fi

  ok "Preflight complete — nothing has been modified yet"
  log INFO "preflight passed mode=${INSTALL_MODE} version=${PLAN_VERSION} docker=${DOCKER_STATE} base=${BASE}"
}

# ── Hub network summary ────────────────────────────────────────
# Appliance Mode is run by the converge service, whose stdout and stderr are
# the system journal: there the SSID is reported as present or absent only,
# as install.log and nodegarden-report already do (§16.8, G10). A person
# running Host Mode still sees the SSID that will be prefilled.
print_hub_network_summary() {
  echo "  Hub network:"
  echo "    Node address: $HUB_ADDRESS_VALUE"
  echo "    Hub URL:      $HUB_BASE_URL_VALUE"
  if [ -z "$HUB_WIFI_SSID_VALUE" ]; then
    echo "    Node WiFi:    (enter during node flashing)"
  elif host_owns_machine; then
    echo "    Node WiFi:    (set, not shown)"
  else
    echo "    Node WiFi:    $HUB_WIFI_SSID_VALUE"
  fi
}

# ── Completion UX ──────────────────────────────────────────────
print_completion() {
  local primary="" fallback=""

  # Port 80 is implied in a URL; printing it is noise the user has to ignore.
  local suffix=":${HTTP_PORT_VALUE}"
  [ "$HTTP_PORT_VALUE" = "80" ] && suffix=""

  if host_owns_machine; then
    primary="http://nodegarden.local${suffix}"
    fallback="http://${HUB_ADDRESS_VALUE}${suffix}"
  else
    local identity
    identity="$(detect_host_identity 2>/dev/null || true)"
    if [ -n "$identity" ]; then
      primary="http://${identity}${suffix}"
      fallback="http://${HUB_ADDRESS_VALUE}${suffix}"
    else
      primary="http://${HUB_ADDRESS_VALUE}${suffix}"
    fi
  fi

  echo
  echo -e "${C_OK}NodeGarden is ready.${C_OFF}"
  echo
  echo "Open:"
  echo "  ${primary}"
  if [ -n "$fallback" ] && [ "$fallback" != "$primary" ]; then
    echo
    echo "Fallback:"
    echo "  ${fallback}"
  fi
  echo
  echo "Data:"
  echo "  ${BASE}"
  echo
  echo "Diagnostics:"
  echo "  ${BASE}/nodegarden-report"
  echo
  echo "Nodes connect to MQTT at ${HUB_ADDRESS_VALUE}:${MQTT_PORT_VALUE}."
  if ! host_owns_machine && ! integration_enabled "${WITH_USB_FLASHING:-}"; then
    echo "USB flashing from this machine is not enabled (--with-usb-flashing)."
  fi
  echo
  echo "Advanced: cd ${BASE} && docker compose ps | logs -f | down"
  echo
}

# ═══════════════════════════════════════════════════════════════
# Sourcing exposes only the testable helpers above. Everything below this
# guard mutates the machine or the installation.
# ═══════════════════════════════════════════════════════════════
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then return 0; fi

# Capture caller-supplied overrides before assigning installer values.
HUB_ADDRESS_INPUT_SET=0; HUB_ADDRESS_INPUT=""
HUB_BASE_URL_INPUT_SET=0; HUB_BASE_URL_INPUT=""
HUB_WIFI_SSID_INPUT_SET=0; HUB_WIFI_SSID_INPUT=""
NODEGARDEN_VERSION_INPUT_SET=0; NODEGARDEN_VERSION_INPUT=""
HTTP_BIND_ADDR_INPUT_SET=0; HTTP_BIND_ADDR_INPUT=""
HTTP_PORT_INPUT_SET=0; HTTP_PORT_INPUT=""
MQTT_BIND_ADDR_INPUT_SET=0; MQTT_BIND_ADDR_INPUT=""
MQTT_PORT_INPUT_SET=0; MQTT_PORT_INPUT=""
if [[ -v HUB_ADDRESS ]]; then HUB_ADDRESS_INPUT_SET=1; HUB_ADDRESS_INPUT="$HUB_ADDRESS"; fi
if [[ -v HUB_BASE_URL ]]; then HUB_BASE_URL_INPUT_SET=1; HUB_BASE_URL_INPUT="$HUB_BASE_URL"; fi
if [[ -v HUB_WIFI_SSID ]]; then HUB_WIFI_SSID_INPUT_SET=1; HUB_WIFI_SSID_INPUT="$HUB_WIFI_SSID"; fi
if [[ -v NODEGARDEN_VERSION ]]; then NODEGARDEN_VERSION_INPUT_SET=1; NODEGARDEN_VERSION_INPUT="$NODEGARDEN_VERSION"; fi
if [[ -v HTTP_BIND_ADDR ]]; then HTTP_BIND_ADDR_INPUT_SET=1; HTTP_BIND_ADDR_INPUT="$HTTP_BIND_ADDR"; fi
if [[ -v HTTP_PORT ]]; then HTTP_PORT_INPUT_SET=1; HTTP_PORT_INPUT="$HTTP_PORT"; fi
if [[ -v MQTT_BIND_ADDR ]]; then MQTT_BIND_ADDR_INPUT_SET=1; MQTT_BIND_ADDR_INPUT="$MQTT_BIND_ADDR"; fi
if [[ -v MQTT_PORT ]]; then MQTT_PORT_INPUT_SET=1; MQTT_PORT_INPUT="$MQTT_PORT"; fi

PARSE_STATUS=0
parse_args "$@" || PARSE_STATUS=$?
case "$PARSE_STATUS" in
  0) ;;
  3) exit 0 ;;
  *) exit "$PARSE_STATUS" ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="${NODEGARDEN_BASE:-/opt/nodegarden}"

init_install_log
log INFO "install.sh started mode=${INSTALL_MODE} dev=${DEV_MODE} build=${BUILD_MODE} yes=${ASSUME_YES}"

# Read-only resolution of the externally published bindings, so preflight can
# check the ports the install will actually use.
if [ "$HTTP_BIND_ADDR_INPUT_SET" -eq 1 ]; then
  HTTP_BIND_ADDR_VALUE="$HTTP_BIND_ADDR_INPUT"
elif ! HTTP_BIND_ADDR_VALUE="$(read_env_value "$BASE/.env" HTTP_BIND_ADDR)"; then
  HTTP_BIND_ADDR_VALUE="0.0.0.0"
fi
if [ "$HTTP_PORT_INPUT_SET" -eq 1 ]; then
  HTTP_PORT_VALUE="$HTTP_PORT_INPUT"
elif ! HTTP_PORT_VALUE="$(read_env_value "$BASE/.env" HTTP_PORT)"; then
  HTTP_PORT_VALUE="80"
fi
if [ "$MQTT_BIND_ADDR_INPUT_SET" -eq 1 ]; then
  MQTT_BIND_ADDR_VALUE="$MQTT_BIND_ADDR_INPUT"
elif ! MQTT_BIND_ADDR_VALUE="$(read_env_value "$BASE/.env" MQTT_BIND_ADDR)"; then
  MQTT_BIND_ADDR_VALUE="0.0.0.0"
fi
if [ "$MQTT_PORT_INPUT_SET" -eq 1 ]; then
  MQTT_PORT_VALUE="$MQTT_PORT_INPUT"
elif ! MQTT_PORT_VALUE="$(read_env_value "$BASE/.env" MQTT_PORT)"; then
  MQTT_PORT_VALUE="1883"
fi

# ── 0. Preflight — before any mutation ─────────────────────────
run_preflight

# ── 1. Disclose the plan, then ask ─────────────────────────────
render_install_plan
confirm_plan

# ── 2. Install root (first mutation) ───────────────────────────
step "Directories & config"

mkdir -p \
  "$BASE/data/influxdb" "$BASE/data/sqlite" "$BASE/data/mosquitto" \
  "$BASE/data/snapshots" "$BASE/data/timelapse" "$BASE/data/firmware" \
  "$BASE/config/mosquitto"

flush_install_log "$BASE/install.log"
load_state "$BASE/.uninstall-state"

# Resolve (appliance: create) the account the containers run as before
# anything under $BASE is handed to it.
apply_runtime_identity

# Existing runtime state is never cleared or recreated — mkdir -p converges.
if [ "$RUN_USER" != "root" ]; then
  chown -R "$PUID:$PGID" "$BASE/data" "$BASE/config"
fi

state_set install_mode "$INSTALL_MODE"
state_set nodegarden_version "$PLAN_VERSION"
state_set install_base "$BASE"
state_set last_install_utc "$(date -u +%Y-%m-%dT%H:%M:%SZ)"

install_shipped_file "$SCRIPT_DIR/docker-compose.yml" "$BASE/docker-compose.yml"
install_shipped_file "$SCRIPT_DIR/config/mosquitto/mosquitto.conf" "$BASE/config/mosquitto/mosquitto.conf"
if [ -f "$SCRIPT_DIR/scripts/nodegarden-report" ]; then
  install_shipped_file "$SCRIPT_DIR/scripts/nodegarden-report" "$BASE/nodegarden-report"
  chmod 755 "$BASE/nodegarden-report"
fi
ok "Layout ready under $BASE"

# ── 3. Docker ──────────────────────────────────────────────────
if [ "$DOCKER_STATE" = "absent" ]; then
  step "Docker"
  # An appliance owns the machine and has nobody at a console to ask. Host
  # mode still asks, and an unattended host install still requires the
  # explicit --install-docker.
  if [ "$INSTALL_DOCKER_OK" -ne 1 ] && ! host_owns_machine; then
    read -r -p "  Install Docker via get.docker.com? [y/N] " reply || reply=""
    case "$reply" in
      y|Y|yes|YES) ;;
      *) fail_clearly \
           "Docker is required and was not installed" \
           "NodeGarden runs entirely in containers." \
           "Install Docker with your package manager and re-run, or re-run with --install-docker." ;;
    esac
  fi
  install_docker_engine
  DOCKER_STATE="$(detect_docker_state)"
  [ "$DOCKER_STATE" = "ready" ] || fail_clearly \
    "Docker installation did not produce a working Compose v2 setup" \
    "NodeGarden runs as a Compose v2 project." \
    "Check 'docker compose version' and 'systemctl status docker', then re-run."
fi
apply_docker_group "${INVOKING_USER:-$RUN_USER}"

# ── 4. Host integrations ───────────────────────────────────────
step "Host identity"
apply_hostname_identity

step "Time sync (NTP for nodes)"
apply_time_sync

step "USB flashing (udev)"
if getent group dialout >/dev/null 2>&1; then
  DIALOUT_GID="$(getent group dialout | cut -d: -f3)"
else
  DIALOUT_GID="20"
  warn "No 'dialout' group on this system; USB flashing will be unavailable."
fi
apply_usb_flashing
save_state

# ── 5. .env ────────────────────────────────────────────────────
step ".env"

VERSION="$PLAN_VERSION"

# Appliance mode resolves everything without a console, and waits for a LAN
# address rather than asking for one or giving up.
NON_INTERACTIVE=0
noninteractive_install && NON_INTERACTIVE=1
WAIT_FOR_NETWORK=0
host_owns_machine && WAIT_FOR_NETWORK=1

# D4.5.1c. Captured BEFORE resolution: what .env already held is how the
# caller later tells a preserved seed from one the installer chose.
PRE_EXISTING_HUB_ADDRESS="$(read_env_value "$BASE/.env" HUB_ADDRESS 2>/dev/null || true)"
PRE_EXISTING_HUB_BASE_URL="$(read_env_value "$BASE/.env" HUB_BASE_URL 2>/dev/null || true)"

HUB_ADDRESS_VALUE="$(resolve_hub_address \
  "$BASE/.env" "$NON_INTERACTIVE" "$HUB_ADDRESS_INPUT_SET" "$HUB_ADDRESS_INPUT" \
  "$WAIT_FOR_NETWORK")"

FORCE_DERIVE_HUB_URL=0
if [ "$HUB_ADDRESS_INPUT_SET" -eq 1 ] || [ "$HTTP_PORT_INPUT_SET" -eq 1 ]; then
  FORCE_DERIVE_HUB_URL=1
fi
HUB_BASE_URL_VALUE="$(resolve_hub_base_url "$BASE/.env" \
  "$HUB_BASE_URL_INPUT_SET" "$HUB_BASE_URL_INPUT" "$FORCE_DERIVE_HUB_URL" \
  "$HUB_ADDRESS_VALUE" "$HTTP_PORT_VALUE")"

NG_HUB_ADDRESS_ORIGIN="$(classify_hub_address_origin "$HUB_ADDRESS_INPUT_SET" \
  "$PRE_EXISTING_HUB_ADDRESS" "$HUB_ADDRESS_VALUE" "$NON_INTERACTIVE")"
NG_HUB_BASE_URL_ORIGIN="$(classify_hub_base_url_origin "$HUB_BASE_URL_INPUT_SET" \
  "$FORCE_DERIVE_HUB_URL" "$PRE_EXISTING_HUB_BASE_URL")"

HUB_WIFI_SSID_VALUE="$(resolve_wifi_ssid \
  "$BASE/.env" "$NON_INTERACTIVE" "$HUB_WIFI_SSID_INPUT_SET" "$HUB_WIFI_SSID_INPUT")"

write_install_env "$BASE/.env"
chown "$PUID:$PGID" "$BASE/.env" 2>/dev/null || true
# D4.5.1c. Root-owned, and written after .env so the record can only ever
# describe a seed that is actually in place.
record_hub_seed_provenance "$HUB_ADDRESS_VALUE" "$HUB_BASE_URL_VALUE" "$HTTP_PORT_VALUE"
ok ".env written (version pinned: $VERSION)"
# The SSID value itself is never written to install.log.
log INFO "env written version=${VERSION} http=${HTTP_BIND_ADDR_VALUE}:${HTTP_PORT_VALUE} mqtt=${MQTT_BIND_ADDR_VALUE}:${MQTT_PORT_VALUE} hub_address=${HUB_ADDRESS_VALUE} wifi_ssid=$([ -n "$HUB_WIFI_SSID_VALUE" ] && echo set || echo unset)"
print_hub_network_summary

# ── 6. Images ──────────────────────────────────────────────────
step "Images"

GHCR_NAMESPACE_MSG="$NG_GHCR_NAMESPACE"
HUB_IMAGE="${GHCR_NAMESPACE_MSG}/hub:${VERSION}"
FRONTEND_IMAGE="${GHCR_NAMESPACE_MSG}/frontend:${VERSION}"

if [ "$BUILD_MODE" -eq 1 ]; then
  # Developer-only: building requires a source checkout. The deployed install
  # base holds no build contexts, so this is never a product install path.
  if [ ! -f "$SCRIPT_DIR/hub/Dockerfile" ] || [ ! -f "$SCRIPT_DIR/frontend/Dockerfile" ]; then
    fail_clearly \
      "--build needs a NodeGarden source checkout" \
      "The installed base contains no build contexts, so there is nothing to build from here." \
      "Run --build from a git clone of the repository, or drop --build to use released images."
  fi
  info "Building images from source (developer workflow)…"
  # Context is the repository root with an explicit -f, matching how the
  # release images are built (scripts/release/build-images.sh). One build
  # recipe: a developer build and a release build cannot drift apart, and
  # both images pick up the root LICENSE the same way.
  docker build -f "$SCRIPT_DIR/hub/Dockerfile" -t "$HUB_IMAGE" "$SCRIPT_DIR"
  docker build -f "$SCRIPT_DIR/frontend/Dockerfile" -t "$FRONTEND_IMAGE" "$SCRIPT_DIR"
  ok "Built ${HUB_IMAGE} and ${FRONTEND_IMAGE}"
else
  acquire_release_images
fi

# ── 7. Start the stack ─────────────────────────────────────────
step "Starting stack"
cd "$BASE"
docker compose up -d

# ── 8. Success gates ───────────────────────────────────────────
# Installation succeeds only when the Hub is genuinely healthy and usable.
step "Verifying the installation"

GATE_DETAIL=""
HEALTH_BODY=""
GATE_DEADLINE=$(( $(date +%s) + 180 ))

# Usage: wait_for_gate <label> <why-it-matters> <what-to-do> <command...>
wait_for_gate() {
  local label="$1" why="$2" fix="$3"
  shift 3
  GATE_DETAIL=""
  while :; do
    if "$@"; then
      ok "$label"
      return 0
    fi
    if [ "$(date +%s)" -ge "$GATE_DEADLINE" ]; then
      fail_clearly "${label} — failed (${GATE_DETAIL:-timed out})" "$why" "$fix"
    fi
    sleep 3
  done
}

DIAG="Inspect the stack with:
      cd ${BASE} && docker compose ps
      cd ${BASE} && docker compose logs nodegarden-init fastapi --tail=50
    then re-run the installer once the cause is fixed."

wait_for_gate "nodegarden-init completed successfully" \
  "Bootstrap runs the SQLite migrations, the MQTT credential bootstrap and the InfluxDB setup. Nothing else can be trusted until it has finished cleanly." \
  "$DIAG" gate_init_completed

wait_for_gate "InfluxDB healthy" \
  "The time-series database stores every sensor reading." \
  "$DIAG" gate_service_running influxdb

wait_for_gate "Mosquitto healthy and enforcing auth" \
  "Nodes cannot publish readings without an authenticated broker." \
  "$DIAG" gate_service_running mosquitto

wait_for_gate "FastAPI healthy" \
  "The Hub application serves the API, MQTT ingestion and flashing." \
  "$DIAG" gate_service_running fastapi

wait_for_gate "Nginx healthy" \
  "Nginx serves the web UI and proxies the API." \
  "$DIAG" gate_service_running nginx

wait_for_gate "SQLite schema bootstrapped" \
  "The Hub keeps nodes, calibration and secrets in SQLite." \
  "$DIAG" gate_sqlite_bootstrap

wait_for_gate "Broker credentials bootstrapped" \
  "Without a generated password_file the broker cannot authenticate the Hub or any node." \
  "$DIAG" gate_broker_bootstrap

wait_for_gate "Firmware storage ready" \
  "Flashing and OTA serve firmware from this directory." \
  "$DIAG" gate_firmware_storage

wait_for_gate "/api/health reports healthy" \
  "A 'degraded' Hub answers HTTP but has lost MQTT or InfluxDB, so readings would silently not be recorded. That is not a successful installation." \
  "$DIAG" gate_health_healthy

wait_for_gate "Web UI reachable on the configured port" \
  "This is the URL handed to the user, so it is verified rather than assumed." \
  "$DIAG" gate_ui_reachable

REPORTED_VERSION="$(health_version_of "${HEALTH_BODY}")"
if [ -n "$REPORTED_VERSION" ]; then
  if [ "$REPORTED_VERSION" = "$VERSION" ]; then
    ok "Hub reports version ${REPORTED_VERSION}"
  else
    warn "Hub reports version ${REPORTED_VERSION}, installer pinned ${VERSION}."
  fi
fi

# ── Appliance-only gates ───────────────────────────────────────
if host_owns_machine; then
  if [ "$(hostname 2>/dev/null || true)" = "nodegarden" ]; then
    ok "Appliance hostname is 'nodegarden'"
  else
    fail_clearly \
      "Appliance hostname is not 'nodegarden'" \
      "The appliance's browser identity and node discovery both depend on it." \
      "Check 'hostnamectl status' and re-run."
  fi
  # Was: `command -v ... && avahi-resolve-host-name ... || warn`. The tool it
  # guarded on lives in avahi-utils, which the appliance did not install, so
  # this "gate" evaluated to a warning on every appliance ever built. It is a
  # gate now, and it checks the answer rather than only the exit status.
  verify_appliance_mdns
  if udp_port_in_use 123; then
    ok "NTP server answering on UDP 123"
  else
    fail_clearly \
      "The appliance is not serving NTP on UDP 123" \
      "ESP32 nodes have no real-time clock and get their time from the Hub." \
      "Check 'systemctl status chrony' and re-run."
  fi
fi

state_set last_install_result success
save_state
log INFO "install complete mode=${INSTALL_MODE} version=${VERSION} status=healthy"

print_completion
