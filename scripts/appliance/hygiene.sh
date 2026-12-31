#!/usr/bin/env bash
#
# Shared D3.5 golden-image sanitation and static assertions.
#
# The builder calls appliance_hygiene_sanitize only for the explicit D3.5
# profile. Both the builder and the exact-artifact qualifier call
# appliance_hygiene_check, so the mutation-tested contract cannot drift from
# the implementation that produces it.

APPLIANCE_HYGIENE_PROFILE_PATH=/usr/lib/nodegarden-appliance/image-profile
APPLIANCE_HYGIENE_PROFILE_VALUE=hygiene-v1

# G1 SSH policy: secure by default, unrestricted by choice. The generator mask
# and the first-boot preset are the image's whole SSH default; OpenSSH, its
# units and the sshswitch marker consumer stay installed and unmasked.
APPLIANCE_SSH_GENERATOR_MASK=/etc/systemd/system-generators/systemd-ssh-generator
APPLIANCE_SSH_PRESET_PATH=/etc/systemd/system-preset/00-nodegarden-ssh.preset
APPLIANCE_SSH_PRESET_SOURCE=ssh/00-nodegarden-ssh.preset

appliance_hygiene_count() {
  local root="$1"; shift
  appliance_count_matches "$root" "$@"
}

appliance_hygiene_clear_directory() {
  local path="$1"
  [ -d "$path" ] || return 0
  find "$path" -xdev -mindepth 1 -delete
}

appliance_hygiene_link_resolves() {
  local root="$1" link="$2" target resolved
  [ -L "$link" ] || return 1
  target="$(readlink "$link")"
  case "$target" in
    /*) resolved="${root}${target}" ;;
    *)  resolved="$(readlink -m "$(dirname "$link")/${target}")" ;;
  esac
  [ -e "$resolved" ] || [ -L "$resolved" ]
}

# The kernel's rfkill default, as the image's kernels and kmod will apply it
# (§16.2.4). Every wlan rfkill device registers blocked only if:
#   - rfkill is a loadable module in every installed kernel (built in, it
#     never sees a modprobe.d option);
#   - among the files kmod reads -- *.conf, the first of each name in
#     /etc, /usr/local/lib, /usr/lib, /lib modprobe.d order; a symlink to
#     /dev/null masks a name -- at least one sets `options rfkill
#     default_state=0`, and no default_state assignment anywhere says
#     anything but 0;
#   - no `install rfkill` command replaces the module load;
#   - cmdline.txt sets no other rfkill.default_state.
# Prints a reason and fails, or prints the effective setting.
appliance_hygiene_rfkill_default() {
  local root="$1" boot="$2" dir kdir name path target values bad="" zero=0 kernels=0
  local -A seen=()
  local -a kdirs=("${root}/usr/lib/modules"/*/)
  [ -L "${root}/lib" ] || kdirs+=("${root}/lib/modules"/*/)
  for kdir in "${kdirs[@]}"; do
    [ -d "$kdir" ] || continue
    kernels=$((kernels + 1))
    if grep -qsxE 'kernel/net/rfkill/rfkill\.ko(\.[a-z]+)?' "${kdir}modules.builtin"; then
      echo "rfkill is built into ${kdir#${root}}"; return 1
    fi
    compgen -G "${kdir}kernel/net/rfkill/rfkill.ko*" >/dev/null || {
      echo "no rfkill module in ${kdir#${root}}"; return 1; }
  done
  [ "$kernels" -gt 0 ] || { echo "no kernel module tree"; return 1; }

  for dir in /etc/modprobe.d /usr/local/lib/modprobe.d /usr/lib/modprobe.d /lib/modprobe.d; do
    [ -d "${root}${dir}" ] || continue
    for path in "${root}${dir}"/*.conf; do
      [ -e "$path" ] || [ -L "$path" ] || continue
      name="${path##*/}"
      [ -z "${seen[$name]:-}" ] || continue
      seen[$name]=1
      if [ -L "$path" ]; then
        target="$(readlink "$path")"
        [ "$target" = /dev/null ] && continue
        case "$target" in
          /*) path="${root}${target}" ;;
          *)  path="$(readlink -m "$(dirname "$path")/${target}")" ;;
        esac
      fi
      [ -f "$path" ] && [ ! -L "$path" ] || { echo "unreadable modprobe.d entry ${dir}/${name}"; return 1; }
      values="$(awk '
        { line = line $0 }
        /\\$/ { sub(/\\$/, "", line); next }
        { n = split(line, f, /[[:space:]]+/); line = ""; i = 1; if (f[1] == "") i = 2
          if (f[i] == "install" && f[i + 1] == "rfkill") { print "install"; next }
          if (f[i] != "options" || f[i + 1] != "rfkill") next
          for (j = i + 2; j <= n; j++) if (f[j] ~ /^default_state=/) { sub(/^default_state=/, "", f[j]); print f[j] } }
        ' "$path")"
      for target in $values; do
        case "$target" in
          0) zero=$((zero + 1)) ;;
          *) bad="${bad:+${bad} }${dir}/${name}:${target}" ;;
        esac
      done
    done
  done
  for target in $(tr -s '[:space:]' '\n' < "${boot}/cmdline.txt" 2>/dev/null \
                  | sed -n 's/^rfkill\.default_state=//p'); do
    [ "$target" = 0 ] || bad="${bad:+${bad} }cmdline.txt:${target}"
  done
  [ -z "$bad" ] || { echo "rfkill default overridden: ${bad}"; return 1; }
  [ "$zero" -gt 0 ] || { echo "no effective options rfkill default_state=0"; return 1; }
  echo "options rfkill default_state=0; rfkill modular in ${kernels} kernel(s)"
}

# Unit search directories in systemd 257's system-manager precedence order.
# /run is empty in a built image but is searched all the same.
appliance_hygiene_unit_dirs() {
  local root="$1"
  printf '%s\n' /etc/systemd/system.control /run/systemd/system.control \
    /run/systemd/transient /run/systemd/generator.early /etc/systemd/system \
    /etc/systemd/system.attached /run/systemd/system /run/systemd/system.attached \
    /run/systemd/generator /usr/local/lib/systemd/system /usr/lib/systemd/system
  [ -L "${root}/lib" ] || printf '%s\n' /lib/systemd/system
  printf '%s\n' /run/systemd/generator.late
}

# The OpenSSH units that listen or serve: Debian's daemon, its alias and
# socket, the per-connection template, every name systemd-ssh-generator
# writes, and the isolate-only rescue target that requires the daemon.
# Host-key generation is not activation.
appliance_hygiene_is_ssh_unit() {
  case "$1" in
    sshd-keygen*) return 1 ;;
    ssh.service|ssh.socket|sshd.service|sshd.socket|ssh@*.service|sshd@*.service \
      |sshd-*.socket|sshd-*@*.service|rescue-ssh.target) return 0 ;;
  esac
  return 1
}

# A unit is masked when its highest-precedence entry is a link to /dev/null
# or an empty file. A masked unit loads nothing, so its dependencies are inert.
appliance_hygiene_unit_masked() {
  local root="$1" unit="$2" dir entry
  while IFS= read -r dir; do
    entry="${root}${dir}/${unit}"
    [ -e "$entry" ] || [ -L "$entry" ] || continue
    if [ -L "$entry" ]; then
      [ "$(readlink "$entry")" = /dev/null ]
      return
    fi
    [ -f "$entry" ] && [ ! -s "$entry" ]
    return
  done < <(appliance_hygiene_unit_dirs "$root")
  return 1
}

# systemd.preset(5) as systemd 257 evaluates it, offline and on first boot:
# *.preset files from these directories, the first of each name wins and a
# link to /dev/null masks it; files are read in name order and the first line
# whose glob matches decides. Debian ships no catch-all, so a unit no line
# matches is enabled. Prints enable, disable or ignore.
appliance_hygiene_preset_of() {
  local root="$1" unit="$2" dir path name target verb pattern rest
  local -A first=()
  for dir in /etc/systemd/system-preset /run/systemd/system-preset \
             /usr/local/lib/systemd/system-preset /usr/lib/systemd/system-preset; do
    for path in "${root}${dir}"/*.preset; do
      [ -e "$path" ] || [ -L "$path" ] || continue
      name="${path##*/}"
      [ -n "${first[$name]:-}" ] || first[$name]="$path"
    done
  done
  while IFS= read -r name; do
    [ -n "$name" ] || continue
    path="${first[$name]}"
    if [ -L "$path" ]; then
      target="$(readlink "$path")"
      [ "$target" != /dev/null ] || continue
      case "$target" in
        /*) path="${root}${target}" ;;
        *)  path="$(readlink -m "$(dirname "$path")/${target}")" ;;
      esac
    fi
    [ -f "$path" ] && [ ! -L "$path" ] || continue
    while read -r verb pattern rest || [ -n "$verb" ]; do
      case "$verb" in enable|disable|ignore) ;; *) continue ;; esac
      [ -n "$pattern" ] || continue
      # shellcheck disable=SC2254 # the preset line is a glob by definition
      case "$unit" in $pattern) echo "$verb"; return 0 ;; esac
    done < "$path"
  done < <(printf '%s\n' "${!first[@]}" | LC_ALL=C sort)
  echo enable
}

# Install the G1 SSH default: mask the generator, which would otherwise arm
# an sshd socket of its own on every boot, and ship the first-boot preset.
# Neither touches OpenSSH, its units or sshswitch. A rerun accepts exactly
# what it installed; anything else in its place, or a symlinked directory on
# the way, stops the build rather than being followed or overwritten.
appliance_hygiene_install_ssh_policy() {
  local root="$1" rel mask preset source
  source="${APPLIANCE_DIR}/${APPLIANCE_SSH_PRESET_SOURCE}"
  [ -f "$source" ] && [ ! -L "$source" ] || {
    echo "missing SSH preset source ${APPLIANCE_SSH_PRESET_SOURCE}" >&2; return 1; }
  for rel in /etc /etc/systemd /etc/systemd/system-generators /etc/systemd/system-preset; do
    if [ -L "${root}${rel}" ] || { [ -e "${root}${rel}" ] && [ ! -d "${root}${rel}" ]; }; then
      echo "refusing ${rel}: not a plain directory in the image" >&2; return 1
    fi
    if [ ! -e "${root}${rel}" ]; then
      mkdir -m 0755 "${root}${rel}" || return 1
      chown 0:0 "${root}${rel}"
    fi
  done

  mask="${root}${APPLIANCE_SSH_GENERATOR_MASK}"
  if [ -L "$mask" ] && [ "$(readlink "$mask")" = /dev/null ]; then
    :
  elif [ -e "$mask" ] || [ -L "$mask" ]; then
    echo "refusing ${APPLIANCE_SSH_GENERATOR_MASK}: an unexpected local entry exists" >&2
    return 1
  else
    ln -s /dev/null "$mask" || return 1
  fi
  chown -h 0:0 "$mask"

  preset="${root}${APPLIANCE_SSH_PRESET_PATH}"
  if [ -L "$preset" ] || { [ -e "$preset" ] && ! { [ -f "$preset" ] && cmp -s -- "$source" "$preset"; }; }; then
    echo "refusing ${APPLIANCE_SSH_PRESET_PATH}: an unexpected local entry exists" >&2
    return 1
  fi
  [ -e "$preset" ] || cp -- "$source" "$preset" || return 1
  chown 0:0 "$preset"
  chmod 0644 "$preset"
}

# Every way the shipped unit graph could start an SSH unit at boot, one path
# per line: an enablement entry in any .wants/.requires/.upholds directory, a
# local alias or override, a default.target that is one, and any starting
# dependency on one from a unit or drop-in that is not masked. rescue-ssh.target
# requires the daemon by design; it is reachable only by an explicit isolate
# because no shipped edge, link or default may name it.
appliance_hygiene_ssh_activation_paths() {
  local root="$1" dir entry name owner file
  local -a files=()
  while IFS= read -r dir; do
    [ -d "${root}${dir}" ] || continue
    while IFS= read -r -d '' entry; do
      name="${entry##*/}"
      appliance_hygiene_is_ssh_unit "$name" || continue
      owner="${entry%/*}"; owner="${owner##*/}"; owner="${owner%.*}"
      appliance_hygiene_unit_masked "$root" "$owner" || echo "${entry#"$root"}"
    done < <(find "${root}${dir}" -mindepth 2 -maxdepth 2 \
               \( -path '*.wants/*' -o -path '*.requires/*' -o -path '*.upholds/*' \) -print0)
    case "$dir" in
      /etc/*|/run/*)
        for entry in "${root}${dir}"/*; do
          [ -e "$entry" ] || [ -L "$entry" ] || continue
          [ "$(readlink "$entry")" != /dev/null ] || continue
          appliance_hygiene_is_ssh_unit "${entry##*/}" && echo "${entry#"$root"}"
        done ;;
    esac
    entry="${root}${dir}/default.target"
    if [ -L "$entry" ] && appliance_hygiene_is_ssh_unit "$(basename "$(readlink "$entry")")"; then
      echo "${entry#"$root"}"
    fi
    while IFS= read -r -d '' entry; do files+=("$entry"); done \
      < <(find "${root}${dir}" -type f -print0)
  done < <(appliance_hygiene_unit_dirs "$root")

  [ "${#files[@]}" -gt 0 ] || return 0
  awk '
    function ssh_unit(n) {
      return n !~ /^sshd-keygen/ && n ~ /^(ssh\.service|ssh\.socket|sshd\.service|sshd\.socket|sshd?@.*\.service|sshd-.*\.socket|sshd-.*@.*\.service|rescue-ssh\.target)$/
    }
    /^[[:space:]]*(Wants|Requires|Requisite|BindsTo|Upholds|OnSuccess|OnFailure|Unit|Service|Sockets)[[:space:]]*=/ {
      value = $0; sub(/^[^=]*=/, "", value)
      n = split(value, word, /[[:space:]]+/)
      for (i = 1; i <= n; i++)
        if (ssh_unit(word[i]) && !(FILENAME in seen)) { seen[FILENAME] = 1; print FILENAME }
    }' "${files[@]}" | while IFS= read -r file; do
      owner="${file#"$root"}"
      case "$owner" in */*.d/*) owner="${owner%/*}"; owner="${owner%.d}" ;; esac
      owner="${owner##*/}"
      [ "$owner" = rescue-ssh.target ] && continue
      appliance_hygiene_unit_masked "$root" "$owner" || echo "${file#"$root"}"
    done
}

# Kernel command-line and credential directives that would ask for an SSH
# listener, an SSH unit or SSH material at boot. The generator mask already
# makes the listener requests inert; none may ship regardless.
appliance_hygiene_ssh_boot_directives() {
  local root="$1" boot="$2" word dir entry
  while IFS= read -r word; do
    case "$word" in
      systemd.ssh_auto=0|systemd.ssh_auto=no|systemd.ssh_auto=false|systemd.ssh_auto=off) ;;
      systemd.ssh_auto|systemd.ssh_auto=*|systemd.ssh_listen=*) echo "cmdline.txt:${word%%=*}" ;;
      systemd.set_credential=ssh.*|systemd.set_credential_binary=ssh.*) echo "cmdline.txt:${word%%:*}" ;;
      systemd.wants=*|systemd.unit=*)
        appliance_hygiene_is_ssh_unit "${word#*=}" && echo "cmdline.txt:${word}" ;;
    esac
  done < <(tr -s '[:space:]' '\n' < "${boot}/cmdline.txt" 2>/dev/null)
  for dir in /etc/credstore /etc/credstore.encrypted /run/credstore /run/credstore.encrypted \
             /usr/local/lib/credstore /usr/local/lib/credstore.encrypted \
             /usr/lib/credstore /usr/lib/credstore.encrypted; do
    for entry in "${root}${dir}"/ssh.*; do
      [ -e "$entry" ] || [ -L "$entry" ] || continue
      echo "${entry#"$root"}"
    done
  done
}

# Keep the Pi 4B radio (BCM4345C0.hcd). Exclude the unrelated BCM2033
# and STLC2500 files. Run after package installation, in the mounted
# image only. The same read-only check runs again on the final image.
appliance_hygiene_bcm2033() {
  python3 -IB - "$1" "$2" <<'PY'
import hashlib
import os
from pathlib import Path
import stat
import sys

root = Path(sys.argv[1])
mode = sys.argv[2]
names = {
    "BCM2033-FW.bin": "a330e00d04685ba29f734c3c83aa1e56a5549afeee3ef6c86d06f9d9e9767b5c",
    "BCM2033-MD.hex": "f911d34b1d23214642d5be861648d1f9d8b0c10222f698248768bb28bb7ea941",
    "STLC2500_R4_00_03.ptc": "82bca21747d831687d3731eff0c9925bceba79fce50c42342ac373d4886fc449",
    "STLC2500_R4_00_06.ssf": "a9d39287885f97df4cd8514cc8e073ba68b621ef4f3e0ad986b3ee1782b2e600",
    "STLC2500_R4_02_02_WLAN.ssf": "c01e542dad85c669cebdc60cdd35a4f204e009cae23113a3f56bf50c33ccd02e",
    "STLC2500_R4_02_04.ptc": "19063102e3d732b1a8a51823dc63aa00215a8f4aa6b1cfd3256cdb06fa53ef2f",
}
rules = "".join("path-exclude=" + prefix + name + "\n"
                for prefix in ("/usr/lib/firmware/", "/lib/firmware/") for name in names).encode()


def require(ok, reason):
    if not ok:
        raise SystemExit("BCM2033: " + reason)


def regular(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, str(path))
    return info


require(mode in ("apply", "check"), "invalid mode")
require(root.is_absolute() and root.resolve(strict=True) == root and not root.samefile("/"),
        "image root required")
for rel in ("usr/lib/firmware", "usr/lib/firmware/brcm", "etc/dpkg/dpkg.cfg.d"):
    directory = root / rel
    require(directory.is_dir() and directory.resolve(strict=True) == directory, rel)
fw = root / "usr/lib/firmware"
policy = root / "etc/dpkg/dpkg.cfg.d/90nodegarden-bcm2033"
radio = fw / "brcm/BCM4345C0.hcd"
require(radio.is_file() and not radio.is_symlink() and radio.stat().st_size > 0,
        "missing Pi 4B Bluetooth firmware")
alias = fw / "brcm/BCM4345C0.raspberrypi,4-model-b.hcd"
require(alias.is_symlink() and os.readlink(alias) == radio.name, "Pi 4B alias changed")
legacy = root / "lib"
if legacy.is_symlink():
    require(os.readlink(legacy) in ("usr/lib", "/usr/lib"), "unexpected /lib link")
elif legacy.exists():
    require(legacy.is_dir() and not (legacy / "firmware").is_symlink(), "legacy path")
    for name in names:
        require(not os.path.lexists(legacy / "firmware" / name), "unmerged /lib copy")
if os.path.lexists(policy):
    regular(policy)
    require(policy.read_bytes() == rules, "dpkg rules differ")
else:
    require(mode == "apply", "dpkg exclusions missing")
pending = []
for name, digest in names.items():
    path = fw / name
    if os.path.lexists(path):
        require(mode == "apply", name + " present")
        info = regular(path)
        require(info.st_size <= 131072 and hashlib.sha256(path.read_bytes()).hexdigest() == digest,
                "unreviewed firmware " + name)
        pending.append((path, info.st_size))
if mode == "apply":
    if not policy.exists():
        with policy.open("xb") as stream:
            stream.write(rules)
        policy.chmod(0o644)
    # Unlink alone would leave the bytes in free space in a raw image.
    for path, size in pending:
        with path.open("r+b", buffering=0) as stream:
            require(stream.write(bytes(size)) == size, "short write")
            os.fsync(stream.fileno())
        path.unlink()
PY
}

appliance_hygiene_sanitize() {
  local root="$1" boot="$2" rel link target
  case "$root" in
    ''|/) echo "refusing to sanitize '${root}': not an image root" >&2; return 1 ;;
  esac
  [ -d "$root" ] && [ ! -L "$root" ] || {
    echo "refusing to sanitize '${root}': not a directory" >&2; return 1; }

  appliance_hygiene_bcm2033 "$root" apply || return 1

  # systemd's documented golden-image marker. The newline is part of the
  # canonical machine-id file representation used by the pinned base image.
  mkdir -p "${root}/etc"
  printf 'uninitialized\n' > "${root}/etc/machine-id"
  chown 0:0 "${root}/etc/machine-id"
  chmod 0444 "${root}/etc/machine-id"
  rm -f "${root}/var/lib/dbus/machine-id"

  # Mutable entropy and host credential material must be generated by the
  # physical device, never cloned from the builder.
  rm -f "${root}/var/lib/systemd/random-seed"
  rm -f "${root}/var/lib/systemd/credential.secret"
  find "${root}/etc/ssh" -maxdepth 1 -type f \
    \( -name 'ssh_host_*_key' -o -name 'ssh_host_*.pub' \) -delete 2>/dev/null || true

  # The shipped image never opts in to SSH. The upstream sshswitch service is
  # preserved, so an operator may add either marker after flashing.
  rm -f "${boot}/ssh" "${boot}/ssh.txt"
  appliance_hygiene_install_ssh_policy "$root" || return 1

  # Chrony replaces systemd-timesyncd on Debian, but the pinned upstream image
  # leaves two enablement links behind. Remove only those exact dangling links.
  for rel in \
    /etc/systemd/system/sysinit.target.wants/systemd-timesyncd.service \
    /etc/systemd/system/dbus-org.freedesktop.timesync1.service; do
    link="${root}${rel}"
    [ -L "$link" ] || continue
    target="$(readlink "$link")"
    if [ "$target" = /usr/lib/systemd/system/systemd-timesyncd.service ] \
       && ! appliance_hygiene_link_resolves "$root" "$link"; then
      rm -f "$link"
    fi
  done

  # Preserve log files and their package-defined ownership/modes, but remove
  # the build history. Journal files are removed rather than truncated because
  # an empty binary journal is not a valid journal.
  if [ -d "${root}/var/log/journal" ]; then
    find "${root}/var/log/journal" -xdev -type f -delete
  fi
  if [ -d "${root}/var/log" ]; then
    find "${root}/var/log" -xdev -type f \
      ! -path "${root}/var/log/journal/*" -exec truncate -s 0 {} +
  fi

  appliance_hygiene_clear_directory "${root}/tmp"
  appliance_hygiene_clear_directory "${root}/var/tmp"
  find "${root}/var/cache/apt/archives" -maxdepth 1 -type f -name '*.deb' \
    -delete 2>/dev/null || true

  # Known runtime-only locations. Static configuration and directory
  # scaffolding remain untouched.
  for rel in \
    /var/lib/cloud/instance /var/lib/cloud/instances /var/lib/cloud/data \
    /var/lib/cloud/sem /var/lib/avahi-autoipd; do
    appliance_hygiene_clear_directory "${root}${rel}"
  done
  find "${root}/var/lib/NetworkManager" "${root}/var/lib/dhcp" \
       "${root}/var/lib/dhcpcd5" -xdev -type f \
       \( -iname '*.lease' -o -iname '*.leases' -o -iname '*lease-*' \) \
       -delete 2>/dev/null || true

  mkdir -p "${root}$(dirname "$APPLIANCE_HYGIENE_PROFILE_PATH")"
  printf '%s\n' "$APPLIANCE_HYGIENE_PROFILE_VALUE" \
    > "${root}${APPLIANCE_HYGIENE_PROFILE_PATH}"
  chown 0:0 "${root}${APPLIANCE_HYGIENE_PROFILE_PATH}"
  chmod 0644 "${root}${APPLIANCE_HYGIENE_PROFILE_PATH}"
}

# Trixie ships two example home paths in comments. Accept only the full
# unmodified file at its installed path, never an account name or directory.
# Recheck both digests when updating the pinned base image.
appliance_hygiene_vendor_example() {
  local root="$1" file="$2" expected actual
  case "$file" in
    "$root/etc/bash_completion.d/000_bash_completion_compat.bash")
      # bash-completion 1:2.16.0-7
      expected=ffe73ddfefc93936eae2a8aac8a3f749da8ed160485717393a272e84f9c754e2 ;;
    "$root/etc/apparmor.d/tunables/alias")
      # apparmor 4.1.0-1
      expected=e7b8b278db3f7aca74e0176f22cbd3adc3c89212cc9e66a90a2787b3ceee8030 ;;
    *) return 1 ;;
  esac
  [ -f "$file" ] && [ ! -L "$file" ] || return 1
  actual="$(sha256sum < "$file")" || return 1
  [ "${actual%% *}" = "$expected" ]
}

appliance_hygiene_check() {
  local root="$1" boot="$2" failures=0 expected_uid expected_gid
  local actual count default_users pi_uid pi_pass pi_shell root_pass uid_zero
  local rel link broken="" leak_roots=() developer_leaks="" netplan_leaks=""
  local ssh_bad ssh_entry ssh_dir
  expected_uid="${APPLIANCE_HYGIENE_EXPECTED_UID:-0}"
  expected_gid="${APPLIANCE_HYGIENE_EXPECTED_GID:-0}"

  hygiene_result() {
    local status="$1" key="$2" message="$3"
    printf '%s\t%s\t%s\n' "$status" "$key" "$message"
    [ "$status" = PASS ] || failures=$((failures + 1))
  }

  if appliance_hygiene_bcm2033 "$root" check; then
    hygiene_result PASS bcm2033 "legacy USB blobs excluded, Pi 4B Bluetooth retained"
  else
    hygiene_result FAIL bcm2033 "check firmware paths, Pi radio and dpkg exclusions"
  fi

  actual="$(cat "${root}/etc/machine-id" 2>/dev/null || true)"
  if [ "$actual" = uninitialized ] \
     && [ "$(stat -c %s "${root}/etc/machine-id" 2>/dev/null || echo 0)" = 14 ]; then
    hygiene_result PASS machine-id "literal uninitialized"
  else
    hygiene_result FAIL machine-id "got '${actual:-absent}', expected canonical uninitialized file"
  fi
  if [ ! -e "${root}/var/lib/dbus/machine-id" ] \
     && [ ! -L "${root}/var/lib/dbus/machine-id" ]; then
    hygiene_result PASS dbus-machine-id absent
  else
    hygiene_result FAIL dbus-machine-id present
  fi

  for rel in /var/lib/systemd/random-seed /var/lib/systemd/credential.secret; do
    if [ ! -e "${root}${rel}" ] && [ ! -L "${root}${rel}" ]; then
      hygiene_result PASS "${rel##*/}" absent
    else
      hygiene_result FAIL "${rel##*/}" present
    fi
  done

  count="$(appliance_hygiene_count "${root}/etc/ssh" -maxdepth 1 -type f \
    \( -name 'ssh_host_*_key' -o -name 'ssh_host_*.pub' \))"
  [ "$count" = 0 ] && hygiene_result PASS ssh-host-keys absent \
    || hygiene_result FAIL ssh-host-keys "${count} file(s)"
  count="$(appliance_hygiene_count "${root}/root" "${root}/home" -type f -name authorized_keys)"
  [ "$count" = 0 ] && hygiene_result PASS authorized-keys absent \
    || hygiene_result FAIL authorized-keys "${count} file(s)"
  if [ ! -e "${boot}/ssh" ] && [ ! -L "${boot}/ssh" ] \
     && [ ! -e "${boot}/ssh.txt" ] && [ ! -L "${boot}/ssh.txt" ]; then
    hygiene_result PASS ssh-marker absent
  else
    hygiene_result FAIL ssh-marker present
  fi
  # G1: SSH is off on a factory-fresh device and stays the owner's to turn
  # on. Off means nothing in the shipped unit graph starts an SSH unit, the
  # generator cannot arm sockets of its own, and the first-boot preset cannot
  # enable one; recovery means OpenSSH and sshswitch are installed, unmasked,
  # and the marker consumer is enabled.
  actual="$(appliance_hygiene_ssh_activation_paths "$root")"
  count="$(printf '%s' "$actual" | grep -c . || true)"
  [ "$count" = 0 ] && hygiene_result PASS ssh-disabled "no SSH unit enabled, aliased or depended on" \
    || hygiene_result FAIL ssh-disabled "${count} activation path(s): $(printf '%s\n' "$actual" | head -5 | paste -sd' ' -)"

  link="${root}${APPLIANCE_SSH_GENERATOR_MASK}"
  ssh_bad=""
  for ssh_dir in /run/systemd/system-generators /etc/systemd/system-generators \
                 /usr/local/lib/systemd/system-generators; do
    for ssh_entry in "${root}${ssh_dir}"/*ssh*; do
      [ -e "$ssh_entry" ] || [ -L "$ssh_entry" ] || continue
      [ "$ssh_entry" = "$link" ] || ssh_bad="${ssh_bad}${ssh_entry#"$root"} "
    done
  done
  if [ -L "${root}/etc" ] || [ -L "${root}/etc/systemd" ] \
     || [ -L "${root}/etc/systemd/system-generators" ]; then
    hygiene_result FAIL ssh-generator-masked "symlinked generator directory"
  elif [ ! -L "$link" ] || [ "$(readlink "$link")" != /dev/null ]; then
    hygiene_result FAIL ssh-generator-masked "${APPLIANCE_SSH_GENERATOR_MASK} is not a link to /dev/null"
  elif [ "$(stat -c %u:%g "$link")" != "${expected_uid}:${expected_gid}" ]; then
    hygiene_result FAIL ssh-generator-masked "mask owned by $(stat -c %u:%g "$link")"
  elif [ -n "$ssh_bad" ]; then
    hygiene_result FAIL ssh-generator-masked "other SSH generator entries: ${ssh_bad% }"
  else
    hygiene_result PASS ssh-generator-masked "systemd-ssh-generator -> /dev/null"
  fi

  link="${root}${APPLIANCE_SSH_PRESET_PATH}"
  actual="$(stat -c '%u:%g:%a' "$link" 2>/dev/null || echo missing)"
  if [ -L "${root}/etc/systemd/system-preset" ] || [ -L "$link" ] || [ ! -f "$link" ]; then
    hygiene_result FAIL ssh-preset "${APPLIANCE_SSH_PRESET_PATH} missing or not a plain file"
  elif ! cmp -s -- "${APPLIANCE_DIR}/${APPLIANCE_SSH_PRESET_SOURCE}" "$link"; then
    hygiene_result FAIL ssh-preset "not the canonical bytes"
  elif [ "$actual" != "${expected_uid}:${expected_gid}:644" ]; then
    hygiene_result FAIL ssh-preset "got ${actual}"
  else
    hygiene_result PASS ssh-preset "00-nodegarden-ssh.preset, exact"
  fi

  # The decision systemd will make on first boot, for every installed SSH
  # unit that can be enabled at all, whichever file and directory decides it.
  ssh_bad=""; count=0
  while IFS= read -r -d '' ssh_entry; do
    rel="${ssh_entry##*/}"
    appliance_hygiene_is_ssh_unit "$rel" || continue
    grep -qs '^[[:space:]]*\[Install\]' "$ssh_entry" || continue
    count=$((count + 1))
    actual="$(appliance_hygiene_preset_of "$root" "$rel")"
    [ "$actual" = disable ] || ssh_bad="${ssh_bad}${rel}=${actual} "
  done < <(while IFS= read -r ssh_dir; do
             [ -d "${root}${ssh_dir}" ] && find "${root}${ssh_dir}" -maxdepth 1 -type f -print0
           done < <(appliance_hygiene_unit_dirs "$root"))
  actual="$(appliance_hygiene_preset_of "$root" sshswitch.service)"
  [ "$actual" = enable ] || ssh_bad="${ssh_bad}sshswitch.service=${actual} "
  [ -z "$ssh_bad" ] && hygiene_result PASS ssh-preset-effective "${count} SSH unit(s) disable; sshswitch enable" \
    || hygiene_result FAIL ssh-preset-effective "${ssh_bad% }"

  ssh_bad=""
  for rel in ssh.service sshswitch.service; do
    actual=missing
    for ssh_dir in /usr/lib/systemd/system /usr/local/lib/systemd/system /lib/systemd/system; do
      ssh_entry="${root}${ssh_dir}/${rel}"
      [ -f "$ssh_entry" ] && [ ! -L "$ssh_entry" ] && [ -s "$ssh_entry" ] && actual=installed
    done
    [ "$actual" = installed ] || ssh_bad="${ssh_bad}${rel}:missing "
    appliance_hygiene_unit_masked "$root" "$rel" && ssh_bad="${ssh_bad}${rel}:masked "
  done
  appliance_hygiene_unit_masked "$root" ssh.socket && ssh_bad="${ssh_bad}ssh.socket:masked "
  actual=""
  while IFS= read -r ssh_dir; do
    [ -d "${root}${ssh_dir}" ] || continue
    while IFS= read -r -d '' ssh_entry; do
      appliance_hygiene_link_resolves "$root" "$ssh_entry" && actual=enabled
    done < <(find "${root}${ssh_dir}" -mindepth 2 -maxdepth 2 -type l \
               -path '*.wants/sshswitch.service' -print0)
  done < <(appliance_hygiene_unit_dirs "$root")
  [ "$actual" = enabled ] || ssh_bad="${ssh_bad}sshswitch.service:not-enabled "
  [ -z "$ssh_bad" ] && hygiene_result PASS ssh-recovery "OpenSSH units unmasked; sshswitch marker consumer enabled" \
    || hygiene_result FAIL ssh-recovery "${ssh_bad% }"

  actual="$(appliance_hygiene_ssh_boot_directives "$root" "$boot" | head -5 | paste -sd' ' -)"
  [ -z "$actual" ] && hygiene_result PASS ssh-boot-directives "no SSH listener, unit or credential requested" \
    || hygiene_result FAIL ssh-boot-directives "$actual"

  default_users="$(awk -F: '$3>=1000 && $3<65534 {print $1}' "${root}/etc/passwd" 2>/dev/null | paste -sd' ' -)"
  pi_uid="$(awk -F: '$1=="pi" {print $3}' "${root}/etc/passwd" 2>/dev/null)"
  pi_pass="$(awk -F: '$1=="pi" {print $2}' "${root}/etc/shadow" 2>/dev/null)"
  pi_shell="$(awk -F: '$1=="pi" {print $7}' "${root}/etc/passwd" 2>/dev/null)"
  if [ "$default_users" = pi ] && [ "$pi_uid" = 1000 ] && [ "$pi_pass" = '!' ] \
     && [ "$pi_shell" = /usr/sbin/nologin ]; then
    hygiene_result PASS dormant-pi "locked nologin UID 1000"
  else
    hygiene_result FAIL dormant-pi "users='${default_users}' password='${pi_pass}' shell='${pi_shell}'"
  fi
  root_pass="$(awk -F: '$1=="root" {print $2}' "${root}/etc/shadow" 2>/dev/null)"
  uid_zero="$(awk -F: '$3==0 {print $1}' "${root}/etc/passwd" 2>/dev/null | paste -sd' ' -)"
  case "$root_pass" in '!'*|'*'*) actual=locked ;; *) actual=usable ;; esac
  if [ "$uid_zero" = root ] && [ "$actual" = locked ]; then
    hygiene_result PASS root-login "locked; sole UID 0 account"
  else
    hygiene_result FAIL root-login "uid0='${uid_zero}' password=${actual}"
  fi

  count="$(appliance_hygiene_count "${root}/etc/NetworkManager/system-connections" -type f)"
  [ "$count" = 0 ] && hygiene_result PASS network-profiles absent \
    || hygiene_result FAIL network-profiles "${count} file(s)"
  count="$(appliance_hygiene_count "${root}/etc/wpa_supplicant" -type f -name 'wpa_supplicant.conf')"
  [ "$count" = 0 ] && hygiene_result PASS wifi-credentials absent \
    || hygiene_result FAIL wifi-credentials "wpa_supplicant.conf present"

  # D4.5.1 — netplan is the third way a network identity can persist into an
  # image, alongside NetworkManager profiles and legacy wpa_supplicant. The
  # distributable appliance ships no user network configuration at all, so
  # the invariant is the simplest one the image authority allows: writable
  # /etc/netplan is absent or holds no configuration. The upstream renderer
  # material under /usr/lib/netplan is package-owned and deliberately not
  # inspected — only what an operator or a build mistake could persist is.
  count="$(appliance_hygiene_count "${root}/etc/netplan" -mindepth 1 \( -type f -o -type l \))"
  [ "$count" = 0 ] && hygiene_result PASS netplan-config "absent or empty" \
    || hygiene_result FAIL netplan-config "${count} persisted file(s) in /etc/netplan"
  # Independent of the empty-directory rule above, name the credential and
  # access-point material explicitly, so relaxing that rule later cannot
  # silently reopen the credential leak this check exists to catch.
  netplan_leaks=""
  if [ -d "${root}/etc/netplan" ]; then
    netplan_leaks="$(grep -rIlE --binary-files=without-match \
      '^[[:space:]]*(access-points|password|auth)[[:space:]]*:|(^|[^[:alnum:]_-])(psk|ssid|wifis)[[:space:]]*:' \
      "${root}/etc/netplan" 2>/dev/null | head -5 || true)"
  fi
  [ -z "$netplan_leaks" ] && hygiene_result PASS netplan-credentials absent \
    || hygiene_result FAIL netplan-credentials \
      "$(printf '%s' "$netplan_leaks" | sed "s|^${root}||" | tr '\n' ' ')"
  # D4.5.2a-3 — flash-time Wi-Fi provisioning is per device and runtime-only.
  # The distributable image carries no provisioning artifact, staging file or
  # AppleDouble residue on the boot FAT, no NodeGarden Wi-Fi profile, and no
  # Wi-Fi owner state (which is where the profile is staged); the radio ships
  # fenced off, and the directory the profile lands in is root-only.
  count=0
  for rel in nodegarden-wifi-provision nodegarden-wifi-provision.partial \
             ._nodegarden-wifi-provision ._nodegarden-wifi-provision.partial; do
    [ ! -e "${boot}/${rel}" ] && [ ! -L "${boot}/${rel}" ] || count=$((count + 1))
  done
  [ "$count" = 0 ] && hygiene_result PASS wifi-provisioning-artifact absent \
    || hygiene_result FAIL wifi-provisioning-artifact "${count} path(s) on the boot FAT"
  # D4.5.2a-4 (§19.3): the boot-FAT capability marker, byte for byte. It is
  # the same in every compatible image and names no device, card or build.
  if [ -f "${boot}/nodegarden-boot.id" ] && [ ! -L "${boot}/nodegarden-boot.id" ] \
     && cmp -s -- "${APPLIANCE_DIR}/provisioning/nodegarden-boot.id" "${boot}/nodegarden-boot.id"; then
    hygiene_result PASS boot-fat-marker "nodegarden-boot-fat-capability/1, exact"
  elif [ -e "${boot}/nodegarden-boot.id" ] || [ -L "${boot}/nodegarden-boot.id" ]; then
    hygiene_result FAIL boot-fat-marker "not the canonical bytes"
  else
    hygiene_result FAIL boot-fat-marker missing
  fi
  count=0
  for rel in /etc/NetworkManager/system-connections/nodegarden-wifi.nmconnection \
             /var/lib/nodegarden-appliance/wifi /run/nodegarden-appliance/wifi; do
    [ ! -e "${root}${rel}" ] && [ ! -L "${root}${rel}" ] || count=$((count + 1))
  done
  [ "$count" = 0 ] && hygiene_result PASS wifi-owner-state absent \
    || hygiene_result FAIL wifi-owner-state "${count} path(s)"
  actual="$(stat -c '%u:%g:%a' "${root}/etc/NetworkManager/system-connections" 2>/dev/null || echo missing)"
  if [ -d "${root}/etc/NetworkManager/system-connections" ] \
     && [ ! -L "${root}/etc/NetworkManager/system-connections" ] \
     && [ "$actual" = "${expected_uid}:${expected_gid}:700" ]; then
    hygiene_result PASS nm-connections-dir "root-only 0700"
  else
    hygiene_result FAIL nm-connections-dir "got ${actual}"
  fi
  # NetworkManager reads the last [main] WirelessEnabled; it must say false.
  actual=""
  if [ -f "${root}/var/lib/NetworkManager/NetworkManager.state" ] \
     && [ ! -L "${root}/var/lib/NetworkManager/NetworkManager.state" ]; then
    actual="$(awk '
      /^[[:space:]]*\[/ { group = $0; gsub(/^[[:space:]]+|[[:space:]]+$/, "", group); next }
      group == "[main]" && /^[[:space:]]*WirelessEnabled[[:space:]]*=/ {
        value = $0; sub(/^[^=]*=/, "", value); gsub(/^[[:space:]]+|[[:space:]]+$/, "", value)
      }
      END { print value }' "${root}/var/lib/NetworkManager/NetworkManager.state")"
  fi
  [ "$actual" = false ] && hygiene_result PASS nm-wireless-disabled "WirelessEnabled=false" \
    || hygiene_result FAIL nm-wireless-disabled "got '${actual:-absent}'"
  if actual="$(appliance_hygiene_rfkill_default "$root" "$boot")"; then
    hygiene_result PASS rfkill-default-blocked "$actual"
  else
    hygiene_result FAIL rfkill-default-blocked "$actual"
  fi

  count=0
  for rel in /var/lib/NetworkManager /var/lib/dhcp /var/lib/dhcpcd5; do
    count=$((count + $(appliance_hygiene_count "${root}${rel}" -type f \
      \( -iname '*.lease' -o -iname '*.leases' -o -iname '*lease-*' \))))
  done
  [ "$count" = 0 ] && hygiene_result PASS dhcp-leases absent \
    || hygiene_result FAIL dhcp-leases "${count} file(s)"

  count=0
  for rel in /var/lib/cloud/seed /var/lib/cloud/instance /var/lib/cloud/instances \
             /var/lib/cloud/data /var/lib/cloud/sem; do
    count=$((count + $(appliance_hygiene_count "${root}${rel}" -type f)))
  done
  if [ -f "${root}/etc/cloud/cloud-init.disabled" ] && [ "$count" = 0 ]; then
    hygiene_result PASS cloud-state "disabled; runtime and seed absent"
  else
    hygiene_result FAIL cloud-state "disabled marker or empty-state contract violated (${count} file(s))"
  fi
  count="$(appliance_hygiene_count "${root}/var/lib/avahi-autoipd" -mindepth 1)"
  [ "$count" = 0 ] && hygiene_result PASS avahi-state absent \
    || hygiene_result FAIL avahi-state "${count} path(s)"

  count="$(appliance_hygiene_count "${root}/var/log" -xdev -type f -size +0c)"
  [ "$count" = 0 ] && hygiene_result PASS logs "all persistent log files empty" \
    || hygiene_result FAIL logs "${count} non-empty file(s)"
  count=0
  for rel in /tmp /var/tmp; do
    count=$((count + $(appliance_hygiene_count "${root}${rel}" -mindepth 1)))
  done
  [ "$count" = 0 ] && hygiene_result PASS temp-state empty \
    || hygiene_result FAIL temp-state "${count} path(s)"
  count="$(appliance_hygiene_count "${root}/var/cache/apt/archives" -maxdepth 1 -type f -name '*.deb')"
  [ "$count" = 0 ] && hygiene_result PASS apt-cache "no downloaded packages" \
    || hygiene_result FAIL apt-cache "${count} package(s)"
  count="$(appliance_hygiene_count "${root}/root" "${root}/home" -type f \
    \( -name '.*history' -o -name '.lesshst' -o -name '.viminfo' \))"
  [ "$count" = 0 ] && hygiene_result PASS shell-history absent \
    || hygiene_result FAIL shell-history "${count} file(s)"
  count="$(appliance_hygiene_count "${root}/run" -xdev \
    \( -type s -o -type p -o -name '*.pid' -o -name '*.lock' \))"
  [ "$count" = 0 ] && hygiene_result PASS run-state absent \
    || hygiene_result FAIL run-state "${count} path(s)"

  count=0
  for rel in /var/lib/docker /var/lib/containerd; do
    count=$((count + $(appliance_hygiene_count "${root}${rel}" -mindepth 1)))
  done
  [ "$count" = 0 ] && hygiene_result PASS container-runtime "empty" \
    || hygiene_result FAIL container-runtime "${count} path(s)"
  count=0
  for rel in /opt/nodegarden /var/lib/nodegarden \
             /var/lib/nodegarden-appliance/bootstrap-complete; do
    [ ! -e "${root}${rel}" ] && [ ! -L "${root}${rel}" ] || count=$((count + 1))
  done
  [ "$count" = 0 ] && hygiene_result PASS nodegarden-runtime absent \
    || hygiene_result FAIL nodegarden-runtime "${count} path(s)"
  count=0
  for rel in /root/.docker/config.json /opt/nodegarden/.env \
             /opt/nodegarden/config/mosquitto/password_file; do
    [ ! -e "${root}${rel}" ] && [ ! -L "${root}${rel}" ] || count=$((count + 1))
  done
  [ "$count" = 0 ] && hygiene_result PASS runtime-credentials absent \
    || hygiene_result FAIL runtime-credentials "${count} file(s)"
  count=0
  for rel in /root /home /opt/nodegarden /var/lib/nodegarden; do
    count=$((count + $(appliance_hygiene_count "${root}${rel}" -xdev -type f \
      \( -name '.env' -o -name '*.key' -o -name '*.pem' \
         -o -iname '*token*' -o -iname '*credentials*' \))))
  done
  [ "$count" = 0 ] && hygiene_result PASS private-credential-files absent \
    || hygiene_result FAIL private-credential-files "${count} file(s)"

  if [ -L "${root}/etc/systemd/system/multi-user.target.wants/chrony.service" ] \
     && appliance_hygiene_link_resolves "$root" \
       "${root}/etc/systemd/system/multi-user.target.wants/chrony.service"; then
    hygiene_result PASS chrony-owner enabled
  else
    hygiene_result FAIL chrony-owner "chrony.service is not valid and enabled"
  fi
  count=0
  for rel in \
    /etc/systemd/system/sysinit.target.wants/systemd-timesyncd.service \
    /etc/systemd/system/dbus-org.freedesktop.timesync1.service; do
    [ ! -e "${root}${rel}" ] && [ ! -L "${root}${rel}" ] || count=$((count + 1))
  done
  [ "$count" = 0 ] && hygiene_result PASS timesyncd-residue absent \
    || hygiene_result FAIL timesyncd-residue "${count} link(s)"

  if [ -d "${root}/etc/systemd/system" ]; then
    while IFS= read -r link; do
      appliance_hygiene_link_resolves "$root" "$link" || broken="${broken}${link#"$root"} "
    done < <(find "${root}/etc/systemd/system" -type l -print)
  fi
  [ -z "$broken" ] && hygiene_result PASS broken-unit-links none \
    || hygiene_result FAIL broken-unit-links "$broken"

  for rel in /etc /usr/lib/systemd /usr/lib/nodegarden-appliance; do
    [ -d "${root}${rel}" ] && leak_roots+=("${root}${rel}")
  done
  [ -d "$boot" ] && leak_roots+=("$boot")
  if [ "${#leak_roots[@]}" -gt 0 ]; then
    # Match account names, excluding only complete in-image system accounts.
    if ! developer_leaks="$(
      set -o pipefail
      {
        LC_ALL=C grep -rIlZP --binary-files=without-match \
          --exclude='*.tar' --exclude='*.tar.gz' --exclude='*.img' --exclude='*.bin' \
          '/home/(?!(?:pi|node|ng)(?![A-Za-z0-9._-]))[A-Za-z0-9._-]+|/tmp/nodegarden|/github/workspace|/workspace/|Desktop/nodegarden' \
          "${leak_roots[@]}" 2>/dev/null || [ "$?" -eq 1 ]
      } | while IFS= read -r -d '' file; do
        appliance_hygiene_vendor_example "$root" "$file" || printf '%q\n' "$file"
      done | sed -n '1,5p'
    )"; then
      developer_leaks="developer path scan failed"
    fi
  fi
  [ -z "$developer_leaks" ] && hygiene_result PASS developer-paths absent \
    || hygiene_result FAIL developer-paths "$(printf '%s' "$developer_leaks" | tr '\n' ' ')"
  count="$(appliance_hygiene_count "${root}/usr/bin" -maxdepth 1 -type f -name 'qemu-*-static')"
  [ "$count" = 0 ] && hygiene_result PASS qemu-residue absent \
    || hygiene_result FAIL qemu-residue "${count} binary/binaries"
  [ ! -e "${root}/usr/sbin/policy-rc.d" ] \
    && hygiene_result PASS build-policy-residue absent \
    || hygiene_result FAIL build-policy-residue present

  count=0
  for rel in /usr/lib/nodegarden-appliance \
             /usr/lib/systemd/system/nodegarden-appliance-converge.service \
             /usr/lib/systemd/system/nodegarden-appliance-converge.timer \
             /usr/lib/systemd/system/nodegarden-wifi-import.service \
             /usr/lib/systemd/system/nodegarden-wifi-radio.service \
             /usr/lib/systemd/system/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf \
             /usr/lib/systemd/system/NetworkManager.service.d/nodegarden-wifi-gate.conf; do
    [ -e "${root}${rel}" ] || [ -L "${root}${rel}" ] || continue
    count=$((count + $(appliance_hygiene_count "${root}${rel}" ! -uid "$expected_uid")))
  done
  [ "$count" = 0 ] && hygiene_result PASS managed-ownership "expected UID ${expected_uid}" \
    || hygiene_result FAIL managed-ownership "${count} path(s) have another owner"
  count=0
  for rel in /usr/lib/nodegarden-appliance \
             /usr/lib/systemd/system/nodegarden-appliance-converge.service \
             /usr/lib/systemd/system/nodegarden-appliance-converge.timer \
             /usr/lib/systemd/system/nodegarden-wifi-import.service \
             /usr/lib/systemd/system/nodegarden-wifi-radio.service \
             /usr/lib/systemd/system/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf \
             /usr/lib/systemd/system/NetworkManager.service.d/nodegarden-wifi-gate.conf; do
    count=$((count + $(appliance_hygiene_count "${root}${rel}" -type f -perm -0002)))
  done
  [ "$count" = 0 ] && hygiene_result PASS world-writable-managed absent \
    || hygiene_result FAIL world-writable-managed "${count} file(s)"

  actual="$(cat "${root}${APPLIANCE_HYGIENE_PROFILE_PATH}" 2>/dev/null || true)"
  [ "$actual" = "$APPLIANCE_HYGIENE_PROFILE_VALUE" ] \
    && hygiene_result PASS hygiene-profile "$actual" \
    || hygiene_result FAIL hygiene-profile "got '${actual:-absent}'"

  [ "$failures" -eq 0 ]
}
