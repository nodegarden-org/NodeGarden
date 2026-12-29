#!/usr/bin/env bash
#
# cleanroom.sh — install a release bundle on a machine that has never heard
# of NodeGarden.
#
#   scripts/release/cleanroom.sh
#   scripts/release/cleanroom.sh --hostile
#   scripts/release/cleanroom.sh --keep          # leave the VM running
#
# WHY A VM AND NOT A CONTAINER
# ----------------------------
# The thing under test is a *product installation onto a Linux machine*:
# systemd is running, ports are really occupied, a hostname really exists,
# Docker really gets installed. A container shares the host kernel and has no
# init, so it cannot fail the way a real machine fails — and a clean-room
# result that cannot fail is not evidence.
#
# The VM is a throwaway Debian 12 cloud image with a copy-on-write overlay.
# The base image is never written to, and the overlay is deleted afterwards.
# It runs as an ordinary user through QEMU with KVM and user-mode networking:
# no libvirt, no root, no bridge, nothing on the host is touched.
#
# WHAT ARRIVES IN THE VM
# ----------------------
# Only the release bundle, and the NodeGarden images as a docker-save
# archive. Nothing else: no repository, no git, no source, no build tools.
# That is the contract being tested. Everything else the install needs —
# Docker itself, InfluxDB, Mosquitto — it fetches the way a tester's machine
# would.
#
# The images are carried in rather than pulled because they are not published
# yet. install.sh has a defined path for exactly this ("could not download …
# using the matching images already present locally"), so the install being
# exercised is the real one minus the registry round-trip. When the packages
# are public, drop --images and the same script tests the full path.
#
# --hostile qualifies the D1 host-safety contract on a machine that is
# deliberately inconvenient: ports 80 and 1883 taken, a hostname that is not
# 'nodegarden', systemd-timesyncd running, a firewall configured. The first
# install must fail in preflight without changing anything.

set -euo pipefail
# shellcheck source=scripts/release/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

HOSTILE=0
KEEP=0
BUNDLE=""
IMAGES=""
CACHE="${NODEGARDEN_CLEANROOM_CACHE:-${HOME}/.cache/nodegarden-cleanroom}"
SSH_PORT="${NODEGARDEN_CLEANROOM_SSH_PORT:-2222}"
HTTP_FWD="${NODEGARDEN_CLEANROOM_HTTP_PORT:-18080}"
DEBIAN_URL="https://cloud.debian.org/images/cloud/bookworm/latest/debian-12-genericcloud-amd64.qcow2"

while [ $# -gt 0 ]; do
  case "$1" in
    --hostile) HOSTILE=1; shift ;;
    --keep) KEEP=1; shift ;;
    --bundle) BUNDLE="${2:?--bundle needs a path}"; shift 2 ;;
    --images) IMAGES="${2:?--images needs a path}"; shift 2 ;;
    -h|--help) sed -n '2,40p' "$0" | sed 's/^#\{0,1\} \{0,1\}//'; exit 0 ;;
    *) rel_die "unknown option: $1" ;;
  esac
done

for tool in qemu-system-x86_64 qemu-img genisoimage ssh ssh-keygen; do
  command -v "$tool" >/dev/null 2>&1 || rel_die \
    "${tool} is required for the clean-room test and is not installed"
done
[ -r /dev/kvm ] || rel_die \
  "/dev/kvm is not readable. The clean room needs hardware virtualisation;
    without it a Debian install would take hours rather than minutes."

VERSION="$(read_version)"
[ -n "$BUNDLE" ] || BUNDLE="${DIST_DIR}/$(bundle_name "$VERSION")"
[ -f "$BUNDLE" ] || rel_die "no bundle at ${BUNDLE} — build one first"

mkdir -p "$CACHE"
BASE_IMAGE="${CACHE}/debian-12-genericcloud-amd64.qcow2"
if [ ! -f "$BASE_IMAGE" ]; then
  rel_step "Fetching Debian 12 cloud image"
  curl -fSL --progress-bar -o "${BASE_IMAGE}.part" "$DEBIAN_URL"
  mv "${BASE_IMAGE}.part" "$BASE_IMAGE"
fi

WORK="$(mktemp -d -t nodegarden-cleanroom.XXXXXX)"
VM_PID=""
cleanup() {
  if [ -n "$VM_PID" ] && kill -0 "$VM_PID" 2>/dev/null; then
    if [ "$KEEP" -eq 1 ]; then
      rel_warn "VM left running (pid ${VM_PID}); ssh -p ${SSH_PORT} ng@127.0.0.1 -i ${WORK}/id_ed25519"
      return
    fi
    kill "$VM_PID" 2>/dev/null || true
    wait "$VM_PID" 2>/dev/null || true
  fi
  [ "$KEEP" -eq 1 ] || rm -rf "$WORK"
}
trap cleanup EXIT

# ── Disposable machine ────────────────────────────────────────
# Copy-on-write over the pristine image, so the download is reused and never
# modified. Grown because a NodeGarden install pulls a few GB of images.
rel_step "Preparing a throwaway Debian 12 machine"
qemu-img create -q -f qcow2 -F qcow2 -b "$BASE_IMAGE" "${WORK}/disk.qcow2" 16G

ssh-keygen -q -t ed25519 -N "" -f "${WORK}/id_ed25519" -C nodegarden-cleanroom
PUBKEY="$(cat "${WORK}/id_ed25519.pub")"

# cloud-init NoCloud seed. A key-only login, no password anywhere, and a
# hostname that is deliberately NOT 'nodegarden' — host mode must not rename
# somebody's machine, and a test that started from the target name could not
# tell whether it had.
cat > "${WORK}/user-data" <<EOF
#cloud-config
hostname: gardenhost
fqdn: gardenhost.local
users:
  - name: ng
    sudo: ALL=(ALL) NOPASSWD:ALL
    shell: /bin/bash
    lock_passwd: true
    ssh_authorized_keys:
      - ${PUBKEY}
package_update: true
EOF
printf 'instance-id: nodegarden-cleanroom\nlocal-hostname: gardenhost\n' \
  > "${WORK}/meta-data"
genisoimage -quiet -output "${WORK}/seed.iso" -volid cidata -joliet -rock \
  "${WORK}/user-data" "${WORK}/meta-data"

qemu-system-x86_64 \
  -machine q35,accel=kvm -cpu host -smp 2 -m 3072 \
  -nographic -serial "file:${WORK}/console.log" -monitor none \
  -drive "file=${WORK}/disk.qcow2,if=virtio,format=qcow2" \
  -drive "file=${WORK}/seed.iso,if=virtio,format=raw,readonly=on" \
  -netdev "user,id=net0,hostfwd=tcp::${SSH_PORT}-:22,hostfwd=tcp::${HTTP_FWD}-:80,hostfwd=tcp::$((HTTP_FWD + 8))-:8088" \
  -device virtio-net-pci,netdev=net0 \
  -display none &
VM_PID=$!

SSH_OPTS=(-p "$SSH_PORT" -i "${WORK}/id_ed25519"
          -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null
          -o LogLevel=ERROR -o ConnectTimeout=5)
vm() { ssh "${SSH_OPTS[@]}" ng@127.0.0.1 "$@"; }
vm_put() { scp -q -P "$SSH_PORT" -i "${WORK}/id_ed25519" \
             -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
             -o LogLevel=ERROR "$1" ng@127.0.0.1:"$2"; }

rel_info "waiting for the machine to come up…"
deadline=$(( $(date +%s) + 300 ))
until vm true 2>/dev/null; do
  [ "$(date +%s)" -lt "$deadline" ] || {
    tail -30 "${WORK}/console.log" >&2
    rel_die "the clean-room machine never became reachable"
  }
  sleep 5
done
rel_ok "Debian $(vm 'cat /etc/debian_version') up as '$(vm hostname)'"

# SSH answering is not the machine being ready. cloud-init is still running
# its own `apt-get update` at this point, and it holds /var/lib/apt/lists/lock
# — so an installer that starts now fails to install Docker for a reason that
# has nothing to do with NodeGarden. Waiting here is what makes this a test of
# the release rather than of a race in this script.
rel_info "waiting for cloud-init to finish…"
vm 'sudo cloud-init status --wait' >/dev/null 2>&1 || true
rel_ok "cloud-init done — $(vm 'sudo cloud-init status 2>/dev/null || echo unknown')"

# ── Evidence of a genuinely clean machine ─────────────────────
rel_step "Proving the machine knows nothing about NodeGarden"
# The premise of the whole test, so this one is fatal rather than reported.
vm 'test ! -e /opt/nodegarden' || rel_die \
  "/opt/nodegarden already exists — this is not a clean room"
rel_ok "no /opt/nodegarden"

# The rest are the developer tooling a tester must not need. Reported either
# way: "git is in the base image" is a fact about Debian, not a failure, and
# what matters is that nothing on the install path uses it.
absent() {
  if vm "! command -v $1 >/dev/null"; then rel_ok "no $1${2:+ ($2)}"
  else rel_warn "$1 is present in the base image (the install must not need it)"; fi
}
absent git
absent node
absent npm
absent python3
absent pio
absent docker "the installer will offer to install it"
rel_info "architecture: $(vm 'uname -m')"

# ── Hostile preconditions ─────────────────────────────────────
if [ "$HOSTILE" -eq 1 ]; then
  rel_step "Making the machine inconvenient"
  vm 'sudo apt-get -qq update && sudo DEBIAN_FRONTEND=noninteractive apt-get -qq install -y ufw >/dev/null 2>&1' || true
  vm 'sudo systemctl enable --now systemd-timesyncd >/dev/null 2>&1' || true
  # SSH is allowed BEFORE the firewall comes up, or this script locks itself
  # out of the machine it is testing. The firewall existing is the point; the
  # rule set is not what is under test.
  vm 'sudo ufw allow 22/tcp >/dev/null 2>&1 && sudo ufw --force enable >/dev/null 2>&1' || true

  # Two squatters on the ports NodeGarden wants. A plain listener that holds
  # the socket and does nothing — enough for ss to report it, which is what
  # the installer's preflight looks at.
  vm 'sudo tee /usr/local/bin/ng-port-squatter >/dev/null' <<'SQUATTER'
#!/usr/bin/env python3
import socket, sys, time
holds = []
for port in (int(a) for a in sys.argv[1:]):
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", port))
    s.listen(8)
    holds.append(s)
while True:
    time.sleep(3600)
SQUATTER
  vm 'sudo chmod 755 /usr/local/bin/ng-port-squatter'
  vm 'sudo systemd-run --unit=ng-port-squatter /usr/local/bin/ng-port-squatter 80 1883' \
    >/dev/null 2>&1 || rel_die "could not occupy ports 80 and 1883"
  sleep 3
  vm 'ss -ltnp 2>/dev/null | grep -E ":(80|1883) "' | sed 's/^/    /'

  HOSTNAME_BEFORE="$(vm hostname)"
  TIMESYNC_BEFORE="$(vm 'systemctl is-active systemd-timesyncd || true')"
  UFW_BEFORE="$(vm 'sudo ufw status | head -1')"
  rel_info "hostname=${HOSTNAME_BEFORE} timesyncd=${TIMESYNC_BEFORE} ${UFW_BEFORE}"
fi

# ── Deliver the release ───────────────────────────────────────
rel_step "Delivering the release bundle"
vm_put "$BUNDLE" "/home/ng/$(basename "$BUNDLE")"
vm "tar -xzf $(basename "$BUNDLE")"
rel_ok "extracted $(bundle_prefix "$VERSION")/"
vm "ls -la $(bundle_prefix "$VERSION") | sed 's/^/    /'"

# ── Hostile: the first attempt must refuse ────────────────────
if [ "$HOSTILE" -eq 1 ]; then
  rel_step "First install attempt — must fail in preflight"
  # --install-docker on purpose. Preflight checks Docker before ports, so
  # without it the run stops at "Docker is not installed" and the port
  # conflict is never reached. Authorising the Docker install makes this a
  # stronger test rather than a weaker one: the installer had permission to
  # change shared host software, and must still change nothing, because the
  # port conflict is found while preflight is still read-only.
  set +e
  vm "cd $(bundle_prefix "$VERSION") && sudo ./install.sh --yes --install-docker" \
    > "${WORK}/preflight.log" 2>&1
  status=$?
  set -e
  sed 's/^/    /' "${WORK}/preflight.log" | tail -20
  [ "$status" -ne 0 ] || rel_die \
    "the installer proceeded on a machine whose ports were occupied"
  grep -q "already in use" "${WORK}/preflight.log" || rel_die \
    "the installer failed, but not with a port-conflict explanation"
  vm 'test ! -e /opt/nodegarden' || rel_die \
    "preflight failed but /opt/nodegarden was created — mutation before consent"
  vm '! command -v docker >/dev/null' || rel_die \
    "preflight failed but Docker was installed anyway — preflight is supposed
    to complete before any mutation, and this is the most expensive one"
  rel_ok "refused before touching anything, Docker install permission included"

  rel_step "Host state after the refusal"
  [ "$(vm hostname)" = "$HOSTNAME_BEFORE" ] \
    && rel_ok "hostname unchanged (${HOSTNAME_BEFORE})" \
    || rel_die "hostname changed"
  [ "$(vm 'systemctl is-active systemd-timesyncd || true')" = "$TIMESYNC_BEFORE" ] \
    && rel_ok "systemd-timesyncd unchanged (${TIMESYNC_BEFORE})" \
    || rel_die "time service changed"
  [ "$(vm 'sudo ufw status | head -1')" = "$UFW_BEFORE" ] \
    && rel_ok "firewall unchanged" || rel_die "firewall changed"
  vm 'ss -ltn 2>/dev/null | grep -qE ":80 "' \
    && rel_ok "the existing service on port 80 is still listening"

  INSTALL_ENV="HTTP_PORT=8088 MQTT_PORT=1884"
  rel_info "second attempt will use ${INSTALL_ENV}"
else
  INSTALL_ENV=""
fi

# ── Images ────────────────────────────────────────────────────
if [ -n "$IMAGES" ]; then
  rel_step "Pre-loading the release images"
  rel_info "$(basename "$IMAGES") — these are not published yet, so they are"
  rel_info "carried in rather than pulled. Everything else is fetched normally."
  vm_put "$IMAGES" "/home/ng/images.tar"
fi

# ── Install ───────────────────────────────────────────────────
rel_step "Installing NodeGarden ${VERSION}"
INSTALL_CMD="cd $(bundle_prefix "$VERSION") && sudo ${INSTALL_ENV} ./install.sh --yes --install-docker"

set +e
if [ -n "$IMAGES" ]; then
  # Docker has to exist before an image can be loaded, and the installer is
  # what installs it. So the first run gets Docker in place and then fails at
  # the pull, because these images are not published — which is worth doing
  # deliberately: it is the exact failure a tester would hit if a release
  # were missing from the registry, and it is checked rather than skipped
  # past. Then the images are loaded and the installer runs again, which also
  # exercises the rerun path.
  rel_info "first run: installs Docker, then meets an unpublished release"
  # Same ports as the real attempt below. On a hostile host the defaults are
  # occupied, and a run that used them would stop in preflight again rather
  # than getting as far as the pull.
  vm "cd $(bundle_prefix "$VERSION") && sudo ${INSTALL_ENV} ./install.sh --yes --install-docker" \
    > "${WORK}/install-1.log" 2>&1
  first_status=$?

  if [ "$first_status" -ne 0 ]; then
    if grep -q "could not be downloaded" "${WORK}/install-1.log"; then
      rel_ok "unavailable images produce a NodeGarden-level error, not registry jargon:"
      grep -A6 "could not be downloaded" "${WORK}/install-1.log" \
        | sed 's/^/      /' | head -10
      grep -qi "manifest unknown" "${WORK}/install-1.log" \
        && rel_warn "registry jargon leaked into the user-facing output" \
        || rel_ok "no 'manifest unknown' in the user-facing output"
    else
      sed 's/^/    /' "${WORK}/install-1.log" | tail -25
      rel_die "the first run failed for an unexpected reason"
    fi
  else
    rel_warn "the first run succeeded — the images were reachable after all"
  fi

  rel_info "loading the carried images"
  vm 'sudo docker load -i /home/ng/images.tar' >> "${WORK}/install-1.log" 2>&1
  vm 'sudo docker images --format "  {{.Repository}}:{{.Tag}}"' | sed 's/^/    /'
fi
vm "$INSTALL_CMD" > "${WORK}/install.log" 2>&1
INSTALL_STATUS=$?
set -e

sed 's/^/    /' "${WORK}/install.log" | tail -45

if [ "$INSTALL_STATUS" -ne 0 ]; then
  rel_warn "installer exited ${INSTALL_STATUS}"
  vm 'sudo tail -40 /opt/nodegarden/install.log 2>/dev/null' | sed 's/^/    /' || true
  rel_die "clean-room installation failed"
fi
rel_ok "installer completed every success gate"

# ── Independent verification ──────────────────────────────────
rel_step "Verifying from outside the installer"
PORT=80; [ "$HOSTILE" -eq 1 ] && PORT=8088

health="$(vm "curl -fsS http://127.0.0.1:${PORT}/api/health")"
echo "    ${health}"
grep -q '"status": *"healthy"' <<< "$health" || rel_die "Hub is not healthy"
rel_ok "/api/health reports healthy"

grep -q "\"version\": *\"${VERSION}\"" <<< "$health" \
  && rel_ok "Hub reports version ${VERSION}" \
  || rel_warn "Hub did not report ${VERSION}"

vm "curl -fsS -o /dev/null -w '%{http_code}' http://127.0.0.1:${PORT}/" \
  | grep 200 >/dev/null && rel_ok "web UI answers 200"

rel_info "containers:"
vm 'sudo docker ps --format "  {{.Names}}\t{{.Status}}"' | sed 's/^/    /'

rel_info "the installed base contains no source tree:"
vm 'ls -A /opt/nodegarden' | sed 's/^/    /'

if [ "$HOSTILE" -eq 1 ]; then
  rel_step "Host state after a successful install"
  [ "$(vm hostname)" = "$HOSTNAME_BEFORE" ] \
    && rel_ok "hostname still ${HOSTNAME_BEFORE}" || rel_die "hostname changed"
  [ "$(vm 'systemctl is-active systemd-timesyncd || true')" = "$TIMESYNC_BEFORE" ] \
    && rel_ok "systemd-timesyncd still ${TIMESYNC_BEFORE}" || rel_die "time service changed"
  [ "$(vm 'sudo ufw status | head -1')" = "$UFW_BEFORE" ] \
    && rel_ok "firewall unchanged" || rel_die "firewall changed"
  vm 'ss -ltn 2>/dev/null | grep -qE ":80 "' \
    && rel_ok "the pre-existing service on port 80 still holds it"
  vm 'grep -E "^(HUB_MQTT_PORT|MQTT_PORT|HUB_BASE_URL)=" /opt/nodegarden/.env 2>/dev/null' \
    | sed 's/^/    /' || true
fi

echo
rel_ok "CLEAN-ROOM INSTALL PASSED — Debian 12, no source checkout, $(vm 'uname -m')"
rel_info "console log: ${WORK}/console.log"
rel_info "install log: ${WORK}/install.log"
