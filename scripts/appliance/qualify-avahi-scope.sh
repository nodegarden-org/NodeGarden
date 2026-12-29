#!/usr/bin/env bash
# Prove a LAN-side mDNS client receives the Appliance LAN address, not an
# address from the Appliance's Docker bridge.

set -euo pipefail

if [ "${NG_AVAHI_SCOPE_INSIDE:-0}" != 1 ]; then
  exec env NG_AVAHI_SCOPE_INSIDE=1 unshare -Urnmu "$0"
fi

command -v avahi-daemon >/dev/null
command -v nsenter >/dev/null
command -v python3 >/dev/null

client_pid=""
avahi_pid=""
config="$(mktemp /tmp/nodegarden-avahi-scope.XXXXXX)"
passwd_file="$(mktemp /tmp/nodegarden-avahi-passwd.XXXXXX)"
group_file="$(mktemp /tmp/nodegarden-avahi-group.XXXXXX)"
daemon_log="$(mktemp /tmp/nodegarden-avahi-daemon.XXXXXX)"
cleanup() {
  local rc=$?
  set +e
  [ -n "$avahi_pid" ] && kill "$avahi_pid" 2>/dev/null
  [ -n "$client_pid" ] && kill "$client_pid" 2>/dev/null
  rm -f "$config" "$passwd_file" "$group_file" "$daemon_log"
  exit "$rc"
}
trap cleanup EXIT INT TERM

mount --make-rprivate /
mount -t tmpfs tmpfs /run
hostname nodegarden

# A single-ID unprivileged user namespace cannot chown Avahi's runtime
# directory to the host's `avahi` UID. The daemon is explicitly kept as root
# for this disposable proof, so map its NSS identity to the namespace root.
sed 's/^avahi:[^:]*:[0-9]*:[0-9]*:/avahi:x:0:0:/' /etc/passwd > "$passwd_file"
sed 's/^avahi:[^:]*:[0-9]*:/avahi:x:0:/' /etc/group > "$group_file"
mount --bind "$passwd_file" /etc/passwd
mount --bind "$group_file" /etc/group

unshare -n sleep 30 &
client_pid=$!

ip link set lo up
ip link add appliance-lan type veth peer name client-lan
ip link set client-lan netns "$client_pid"
ip address add 192.0.2.1/24 dev appliance-lan
ip link set appliance-lan up

nsenter -t "$client_pid" -n ip link set lo up
nsenter -t "$client_pid" -n ip address add 192.0.2.2/24 dev client-lan
nsenter -t "$client_pid" -n ip link set client-lan up

ip link add docker0 type dummy
ip address add 172.17.0.1/16 dev docker0
ip link set docker0 up

cat > "$config" <<'EOF'
[server]
use-ipv4=yes
use-ipv6=no
enable-dbus=no
check-response-ttl=yes

[wide-area]
enable-wide-area=no

[publish]
publish-addresses=yes
publish-hinfo=no
publish-workstation=no

[reflector]
enable-reflector=no
EOF

avahi-daemon --no-chroot --no-drop-root --no-rlimits --file="$config" --debug \
  >"$daemon_log" 2>&1 &
avahi_pid=$!

for _attempt in 1 2 3 4 5; do
  kill -0 "$avahi_pid" 2>/dev/null || {
    sed -n '1,120p' "$daemon_log" >&2
    exit 1
  }
  sleep 0.2
done

answers="$(nsenter -t "$client_pid" -n python3 - <<'PY'
import socket
import struct
import time


def name_at(packet, offset):
    labels = []
    end = None
    seen = set()
    while True:
        if offset in seen:
            raise ValueError("DNS compression loop")
        seen.add(offset)
        length = packet[offset]
        if length == 0:
            offset += 1
            break
        if length & 0xC0 == 0xC0:
            if end is None:
                end = offset + 2
            offset = ((length & 0x3F) << 8) | packet[offset + 1]
            continue
        offset += 1
        labels.append(packet[offset:offset + length].decode("ascii"))
        offset += length
    return ".".join(labels), end or offset


question = b"\x00\x00\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00"
question += b"\x0anodegarden\x05local\x00" + struct.pack("!HH", 1, 1)

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
sock.bind(("", 5353))
iface = socket.inet_aton("192.0.2.2")
sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                socket.inet_aton("224.0.0.251") + iface)
sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, iface)
sock.settimeout(0.2)
sock.sendto(question, ("224.0.0.251", 5353))

found = set()
deadline = time.monotonic() + 3
while time.monotonic() < deadline:
    try:
        packet, _peer = sock.recvfrom(9000)
    except socket.timeout:
        continue
    if len(packet) < 12:
        continue
    _ident, _flags, qd, an, ns, ar = struct.unpack("!HHHHHH", packet[:12])
    offset = 12
    try:
        for _ in range(qd):
            _name, offset = name_at(packet, offset)
            offset += 4
        for _ in range(an + ns + ar):
            name, offset = name_at(packet, offset)
            rtype, _rclass, _ttl, rdlength = struct.unpack("!HHIH", packet[offset:offset + 10])
            offset += 10
            rdata = packet[offset:offset + rdlength]
            offset += rdlength
            if name.rstrip(".") == "nodegarden.local" and rtype == 1 and rdlength == 4:
                found.add(socket.inet_ntoa(rdata))
    except (IndexError, struct.error, UnicodeDecodeError, ValueError):
        continue

for address in sorted(found):
    print(address)
PY
)"

if [ "$answers" != "192.0.2.1" ]; then
  echo "FAIL: LAN query returned '${answers:-no address}', expected only 192.0.2.1" >&2
  echo "Appliance interfaces:" >&2
  ip -brief address >&2
  exit 1
fi

echo "PASS: LAN-side nodegarden.local answer is 192.0.2.1"
echo "PASS: Docker bridge address 172.17.0.1 was not exposed to the LAN client"
