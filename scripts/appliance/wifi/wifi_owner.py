"""The NodeGarden appliance Wi-Fi owner: provisioning importer and radio owner.

D4.5.2a-3. The one Wi-Fi owner component of APPLIANCE_WIFI_ONBOARDING.md §16.
It is run as root by exactly three units, with exactly one fixed word of argv:

    systemd-rfkill.service (drop-in)   rfkill-saved-block  its ExecStartPre      (§16.2.4)
    nodegarden-wifi-import.service     import              before NetworkManager (§16.3)
    nodegarden-wifi-radio.service      radio-on            after NetworkManager  (§16.4)
                                       radio-off           its ExecStop

There is no other argument, no environment input and no configuration file.

WHAT IT OWNS

- reading, classifying and logically scrubbing the boot-FAT artifact (§15);
- the one NodeGarden NetworkManager keyfile (§16.6);
- the country intent, and applying it on every boot;
- the per-boot decision to enable the radio.

NetworkManager stays the sole network owner. This module writes its own
keyfile, and surgically ensures the single ``[main] WirelessEnabled`` field in
NetworkManager's state file, only while NetworkManager is known not to be
running; an active or unknown NetworkManager gets the rfkill block only. While
NetworkManager runs, the radio is switched only through ``nmcli radio wifi``.

NETWORK-OWNER GATE

NetworkManager lifts the rfkill block when it starts with
``WirelessEnabled=true`` (§9.3 Q4). Its drop-in ``nodegarden-wifi-gate.conf``
therefore lets it start only on this boot's permit, which the importer issues
once NetworkManager is known inactive and that field is false, before any
FAT, artifact, country or profile work, so no Wi-Fi provisioning failure
withholds it. An active or unknown NetworkManager is a network-owner
invariant failure, not a Wi-Fi failure: the importer records a hold instead,
and NetworkManager does not start again for the rest of the boot (§16.2 S7).
The only non-NetworkManager radio operations are ``iw reg set``/``iw reg get``
and the rfkill soft block. It never starts a supplicant, DHCP client, AP or
interface, and never touches READY, convergence, install.sh, accounts, SSH or
``machine-id``.

SECRETS

The SSID and PSK exist only in the artifact bytes read once into memory, the
parsed codec model, and the rendered keyfile. Neither ever reaches argv, the
environment, a log line, an exception message, a status record, the journal or
the country intent. The only argument ever passed to ``iw`` is the country.
Log lines and records carry reason codes only (§16.7, §18).

DURABILITY

Every rootfs file is committed as temp (``O_CREAT|O_EXCL|O_NOFOLLOW``, 0600)
-> write -> fchmod/fchown -> fsync -> rename -> fsync(directory) (§17.1). The
keyfile's temp lives in the root-only Wi-Fi state directory, which
NetworkManager never scans, and is renamed across on the same filesystem. The
FAT artifact is the redo log until the keyfile is durably committed; the
transaction steps T1-T8 and their power-loss resolution are §17.2/§17.3.
"""

from __future__ import annotations

import ctypes
import errno
import importlib.util
import os
import re
import stat
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

OWNER_NAME = "nodegarden-wifi"

# ── The canonical v1 codec, by explicit sibling path ───────────
# The installed layout mirrors the repository: <root>/wifi/ beside
# <root>/provisioning/wifi_provision.py. The grammar is the codec's alone.
DEFAULT_CODEC = str(
    Path(__file__).resolve().parent.parent / "provisioning" / "wifi_provision.py"
)

# ── Fixed paths (§15) ──────────────────────────────────────────
BOOT_FAT = "/boot/firmware"
ARTIFACT_NAME = "nodegarden-wifi-provision"
STAGING_NAME = "nodegarden-wifi-provision.partial"
# Every FAT name the importer ever touches. Only the first is ever input; the
# staging file and the AppleDouble companions are secret residue.
FAT_NAMES = (
    ARTIFACT_NAME,
    STAGING_NAME,
    "._" + ARTIFACT_NAME,
    "._" + STAGING_NAME,
)

CONNECTIONS_DIR = "/etc/NetworkManager/system-connections"
CONNECTIONS_DIR_MODE = 0o700
KEYFILE_NAME = "nodegarden-wifi.nmconnection"
# Staged in the NodeGarden Wi-Fi state directory, never in a directory
# NetworkManager scans, then renamed across into CONNECTIONS_DIR (§15).
KEYFILE_TEMP = ".nodegarden-wifi.nmconnection.tmp"

NM_STATE_PATH = "/var/lib/NetworkManager/NetworkManager.state"
NM_STATE_TEMP = ".NetworkManager.state.nodegarden.tmp"
NM_STATE_MAX_BYTES = 64 * 1024
NM_STATE_ABSENT_MODE = 0o644
NM_STATE_DIR_MODE = 0o700

STATE_PARENT = "/var/lib/nodegarden-appliance"
RUN_PARENT = "/run/nodegarden-appliance"
PARENT_DIR_MODE = 0o755
OWNER_DIR = "wifi"
OWNER_DIR_MODE = 0o700
RECORD_MODE = 0o600
KEYFILE_MODE = 0o600

COUNTRY_NAME = "country"
# The new intent while T5 is unresolved, and with it the pair guard (§17.2):
# never a staging temp, so I0 keeps it.
PENDING_COUNTRY_NAME = "country-pending"
JOURNAL_NAME = "journal"
IMPORT_STATUS_NAME = "import-status"
RADIO_STATUS_NAME = "radio-status"
# NetworkManager's start gate (§16.2 S7), read by its drop-in
# nodegarden-wifi-gate.conf. Both live in the run directory, a tmpfs, so
# neither outlives the boot.
NM_PERMIT_NAME = "nm-permit"  # empty; its existence is the permit
NM_HOLD_NAME = "nm-hold"
STATE_TEMPS = tuple(f".{name}.tmp" for name in (COUNTRY_NAME, JOURNAL_NAME, IMPORT_STATUS_NAME)) + (
    KEYFILE_TEMP,
)
RUN_TEMPS = tuple(f".{name}.tmp" for name in (RADIO_STATUS_NAME, NM_PERMIT_NAME, NM_HOLD_NAME))
MAX_RECORD_BYTES = 1024
MAX_KEYFILE_BYTES = 64 * 1024

BOOT_ID_PATH = "/proc/sys/kernel/random/boot_id"
MOUNTINFO_PATH = "/proc/self/mountinfo"
MAX_MOUNTINFO_BYTES = 1024 * 1024
RFKILL_CLASS = "/sys/class/rfkill"
# systemd-rfkill's saved per-device states (§16.2.4). systemd owns the
# directory and its files; only an existing wlan entry is ever replaced, and
# only by "blocked". systemd 257 names a device's entry ``<ID_PATH>:wlan``, or
# plain ``wlan`` for a device without an ID_PATH.
SAVED_RFKILL_DIR = "/var/lib/systemd/rfkill"
SAVED_RFKILL_TYPE = "wlan"
SAVED_RFKILL_BLOCKED = b"1\n"
SAVED_RFKILL_MODE = 0o644
SAVED_RFKILL_TEMP = ".nodegarden-wifi-rfkill.tmp"
SAVED_RFKILL_MAX_BYTES = 64

IW = "/usr/sbin/iw"
RFKILL = "/usr/sbin/rfkill"
NMCLI = "/usr/bin/nmcli"
SYSTEMCTL = "/usr/bin/systemctl"
# Children get a fixed, minimal environment: nothing inherited, and a C locale
# so that the one nmcli value this module reads is never translated.
CHILD_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}

# ── Schemas and vocabularies (§15, §16.7) ──────────────────────
COUNTRY_SCHEMA = "nodegarden-wifi-country/1"
JOURNAL_SCHEMA = "nodegarden-wifi-import-journal/1"
IMPORT_STATUS_SCHEMA = "nodegarden-wifi-import-status/1"
RADIO_STATUS_SCHEMA = "nodegarden-wifi-radio-status/1"
NM_HOLD_SCHEMA = "nodegarden-wifi-nm-hold/1"

COUNTRY_KEYS = ("schema", "country")
JOURNAL_KEYS = ("schema", "boot_id", "state", "outcome", "reason", "codec_reason")
IMPORT_STATUS_KEYS = ("schema", "boot_id", "utc", "outcome", "reason", "codec_reason", "scrub")
RADIO_STATUS_KEYS = ("schema", "boot_id", "utc", "state", "reason")
NM_HOLD_KEYS = ("schema", "utc", "reason")

IMPORT_OUTCOMES = ("imported", "refused", "skipped")
IMPORT_REASONS = (
    "none",
    "invalid_artifact",
    "partial_artifact",
    "artifact_unreadable",
    "country_rejected",
    "commit_failed",
    "fat_unavailable",
    "fat_unhardened",
)
SCRUB_RESULTS = ("done", "resumed", "failed", "not_attempted")
JOURNAL_STATES = ("scrub_pending",)
RADIO_STATES = ("blocked", "country_verified", "enabled")
RADIO_BLOCKED_REASONS = (
    "no_profile",
    "country_missing",
    "country_unverified",
    "rfkill_unavailable",
    "fence_failed",
    "nm_already_active",
    "nm_state_unknown",
    "nm_unavailable",
    "enable_failed",
    "country_lost",
)
RADIO_REASONS = ("none",) + RADIO_BLOCKED_REASONS
# Loss of certainty over NetworkManager ownership or order (§16.2 S7).
NM_HOLD_REASONS = ("nm_already_active", "nm_state_unknown")

# ── Bounds ─────────────────────────────────────────────────────
RFKILL_WAIT_SECONDS = 20.0  # §16.3 I1.2: at most 20 s for the wlan device
RFKILL_SETTLE_SECONDS = 15.0  # bound on re-asserting the block after a restore
RFKILL_STABLE_SECONDS = 2.0
POLL_SECONDS = 0.25
REG_VERIFY_SECONDS = 5.0
RETAIN_SETTLE_SECONDS = 2.0
COMMAND_TIMEOUT_SECONDS = 10.0

_BOOT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_COUNTRY = re.compile(r"[A-Z]{2}")
_IW_COUNTRY = re.compile(r"country ([0-9A-Z]{2}):")

EXIT_OK = 0
EXIT_INTERNAL = 1
EXIT_USAGE = 2
EXIT_NM_HELD = 3  # NetworkManager may not start this boot (§16.2 S7)


class OwnerError(Exception):
    """An expected, classified I/O refusal. Its message is a fixed code."""


class TransactionUnresolved(Exception):
    """The profile/intent pair is not provably consistent and durable (§16.5).

    Deliberately not an ``OwnerError``: no import outcome is recorded. The
    importer's fail-closed path re-blocks RF and exits 1 with NetworkManager's
    permit intact, and the artifact stays on the FAT as the redo input. Its
    message is a fixed code.
    """


# ── Injectable system boundary ─────────────────────────────────

@dataclass(frozen=True)
class Sources:
    """Every path and bound this module uses. Tests point them at a fixture."""

    boot_fat: str = BOOT_FAT
    mountinfo: str = MOUNTINFO_PATH
    boot_id: str = BOOT_ID_PATH
    nm_state: str = NM_STATE_PATH
    connections: str = CONNECTIONS_DIR
    state_parent: str = STATE_PARENT
    run_parent: str = RUN_PARENT
    rfkill_class: str = RFKILL_CLASS
    saved_rfkill: str = SAVED_RFKILL_DIR
    codec: str = DEFAULT_CODEC
    iw: str = IW
    rfkill: str = RFKILL
    nmcli: str = NMCLI
    systemctl: str = SYSTEMCTL
    # The owner every committed file and directory must have, and the owner the
    # boot FAT must present (§12): root, unless a test fixture says otherwise.
    owner_uid: int = 0
    owner_gid: int = 0
    rfkill_wait: float = RFKILL_WAIT_SECONDS
    rfkill_settle: float = RFKILL_SETTLE_SECONDS
    rfkill_stable: float = RFKILL_STABLE_SECONDS


def _run(argv: list[str], timeout: float) -> tuple[int, bytes]:
    try:
        done = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            env=CHILD_ENV,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return 127, b""
    return done.returncode, done.stdout[:65536]


def _syncfs(fd: int) -> None:
    """``syncfs(2)`` on the filesystem holding ``fd``; ``sync(2)`` if absent."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.syncfs(fd) == 0:
            return
    except (OSError, AttributeError):
        pass
    os.sync()


def _no_fault(point: str) -> None:
    return None


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


@dataclass
class System:
    """Side effects that tests replace: processes, time, syncfs, fault points."""

    run: Callable[[list[str], float], tuple[int, bytes]] = _run
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    syncfs: Callable[[int], None] = _syncfs
    utc: Callable[[], str] = _utc_now
    new_uuid: Callable[[], str] = lambda: str(uuid.uuid4())
    # Called with a fixed point name before every durability-relevant step.
    # The product never sets it; tests raise from it to model power loss or
    # an I/O error at exactly that step.
    fault: Callable[[str], None] = _no_fault


def _log(message: str) -> None:
    # Reason codes and fixed words only, never input.
    try:
        print(f"{OWNER_NAME}: {message}", file=sys.stderr, flush=True)
    except Exception:
        pass


def load_codec(path: str):
    spec = importlib.util.spec_from_file_location("nodegarden_wifi_provision", path)
    if spec is None or spec.loader is None:
        raise ImportError("codec unavailable")
    module = importlib.util.module_from_spec(spec)
    # The frozen, slotted dataclass resolves its module while it is created.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# ── Low-level file primitives ──────────────────────────────────

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("short write")
        view = view[written:]


def _read_bounded(fd: int, limit: int) -> bytearray:
    """At most ``limit`` bytes, in one bounded read session."""
    buf = bytearray()
    while len(buf) < limit:
        chunk = os.read(fd, limit - len(buf))
        if not chunk:
            break
        buf += chunk
    return buf


def _read_small(dir_fd: int, name: str, limit: int) -> bytes | None:
    """A regular file's bytes, or ``None`` if absent; refuses anything else."""
    try:
        fd = os.open(name, _READ_FLAGS, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OwnerError("not_regular")
        data = bytes(_read_bounded(fd, limit + 1))
    finally:
        os.close(fd)
    if len(data) > limit:
        raise OwnerError("oversize")
    return data


def _unlink_quiet(dir_fd: int, name: str) -> None:
    try:
        os.unlink(name, dir_fd=dir_fd)
    except FileNotFoundError:
        pass


def _stage(
    dir_fd: int, temp: str, payload: bytes, *, mode: int, uid: int, gid: int,
    system: System, point: str,
) -> None:
    """Temp file, written, owned, moded and fsynced (§17.1 steps 1-2)."""
    _unlink_quiet(dir_fd, temp)
    system.fault(f"{point}.create")
    fd = os.open(
        temp,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
        dir_fd=dir_fd,
    )
    try:
        system.fault(f"{point}.write")
        _write_all(fd, payload)
        os.fchmod(fd, mode)
        os.fchown(fd, uid, gid)
        system.fault(f"{point}.fsync")
        os.fsync(fd)
    except Exception:
        os.close(fd)
        fd = -1
        try:
            _unlink_quiet(dir_fd, temp)
        except OSError:
            pass
        raise
    finally:
        if fd >= 0:
            os.close(fd)


def _rename(
    dir_fd: int, temp: str, name: str, *, system: System, point: str, dst_dir_fd: int | None = None,
) -> None:
    system.fault(f"{point}.rename")
    os.rename(temp, name, src_dir_fd=dir_fd,
              dst_dir_fd=dir_fd if dst_dir_fd is None else dst_dir_fd)


def _dirsync(dir_fd: int, *, system: System, point: str) -> None:
    system.fault(f"{point}.dirsync")
    os.fsync(dir_fd)


def _commit(
    dir_fd: int, name: str, payload: bytes, *, mode: int, uid: int, gid: int,
    system: System, point: str, temp: str | None = None,
) -> None:
    """The whole §17.1 ext4 primitive for one file."""
    temp = temp or f".{name}.tmp"
    _stage(dir_fd, temp, payload, mode=mode, uid=uid, gid=gid, system=system, point=point)
    try:
        _rename(dir_fd, temp, name, system=system, point=point)
    except OSError:
        _unlink_quiet(dir_fd, temp)
        raise
    _dirsync(dir_fd, system=system, point=point)


def _open_owned_dir(path: str, uid: int) -> int:
    """A real directory owned by ``uid`` that nobody else can write."""
    fd = os.open(path, _DIR_FLAGS)
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o022:
        os.close(fd)
        raise OwnerError("directory_untrusted")
    return fd


def _ensure_dir(parent: str, name: str, mode: int, sources: Sources) -> int:
    """``parent/name`` as an owner-only directory, created if missing."""
    try:
        os.mkdir(parent, PARENT_DIR_MODE)
        # The unit's UMask=0077 must not make the shared appliance directory
        # owner-only: the status reader traverses it as its own account.
        os.chmod(parent, PARENT_DIR_MODE, follow_symlinks=False)
    except FileExistsError:
        pass
    parent_fd = _open_owned_dir(parent, sources.owner_uid)
    try:
        try:
            os.mkdir(name, mode, dir_fd=parent_fd)
        except FileExistsError:
            pass
        fd = os.open(name, _DIR_FLAGS, dir_fd=parent_fd)
    finally:
        os.close(parent_fd)
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != sources.owner_uid:
        os.close(fd)
        raise OwnerError("directory_untrusted")
    if stat.S_IMODE(info.st_mode) != mode:
        os.fchmod(fd, mode)
    return fd


# ── Closed-schema key=value records ────────────────────────────

def render_record(keys: tuple[str, ...], values: dict[str, str]) -> bytes:
    for key in keys:
        value = values[key]
        if not re.fullmatch(r"[A-Za-z0-9_./:-]+", value):
            raise AssertionError("unrenderable record value")
    return "".join(f"{key}={values[key]}\n" for key in keys).encode("ascii")


def parse_record(data: bytes | None, keys: tuple[str, ...], schema: str) -> dict[str, str] | None:
    """Exactly ``keys``, in order, LF-terminated, with ``schema`` first."""
    if data is None or len(data) > MAX_RECORD_BYTES:
        return None
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        return None
    lines = text.split("\n")
    if lines[-1] != "" or len(lines) - 1 != len(keys):
        return None
    values: dict[str, str] = {}
    for key, line in zip(keys, lines):
        name, sep, value = line.partition("=")
        if not sep or name != key or not re.fullmatch(r"[A-Za-z0-9_./:-]+", value):
            return None
        values[key] = value
    if values["schema"] != schema:
        return None
    return values


def _valid_import_status(values: dict[str, str], codec_reasons: tuple[str, ...]) -> bool:
    return (
        bool(_BOOT_ID.fullmatch(values["boot_id"]))
        and bool(_UTC.fullmatch(values["utc"]))
        and values["outcome"] in IMPORT_OUTCOMES
        and values["reason"] in IMPORT_REASONS
        and (values["codec_reason"] == "none" or values["codec_reason"] in codec_reasons)
        and values["scrub"] in SCRUB_RESULTS
    )


def parse_journal(data: bytes | None, codec_reasons: tuple[str, ...]) -> dict[str, str] | None:
    values = parse_record(data, JOURNAL_KEYS, JOURNAL_SCHEMA)
    if values is None:
        return None
    ok = (
        bool(_BOOT_ID.fullmatch(values["boot_id"]))
        and values["state"] in JOURNAL_STATES
        and values["outcome"] in ("imported", "refused")
        and values["reason"] in IMPORT_REASONS
        and (values["codec_reason"] == "none" or values["codec_reason"] in codec_reasons)
    )
    return values if ok else None


def parse_radio_status(data: bytes | None) -> dict[str, str] | None:
    values = parse_record(data, RADIO_STATUS_KEYS, RADIO_STATUS_SCHEMA)
    if values is None:
        return None
    state, reason = values["state"], values["reason"]
    ok = (
        bool(_BOOT_ID.fullmatch(values["boot_id"]))
        and bool(_UTC.fullmatch(values["utc"]))
        and state in RADIO_STATES
        and (reason == "none" if state != "blocked" else reason in RADIO_BLOCKED_REASONS)
    )
    return values if ok else None


def parse_country(data: bytes | None) -> str | None:
    values = parse_record(data, COUNTRY_KEYS, COUNTRY_SCHEMA)
    if values is None or not _COUNTRY.fullmatch(values["country"]):
        return None
    return values["country"]


def render_country(country: str) -> bytes:
    if not _COUNTRY.fullmatch(country):
        raise AssertionError("invalid country intent")
    return render_record(COUNTRY_KEYS, {"schema": COUNTRY_SCHEMA, "country": country})


# ── The NodeGarden keyfile (§16.6) ─────────────────────────────

def escape_psk(psk: bytes) -> bytes:
    """GKeyFile string escaping exactly as §16.6 fixes it: ``\\`` and space."""
    return psk.replace(b"\\", b"\\\\").replace(b" ", b"\\s")


def render_keyfile(model, connection_uuid: str) -> bytes:
    """The one NodeGarden keyfile. Contains the credential by necessity."""
    if str(uuid.UUID(connection_uuid)) != connection_uuid:
        raise AssertionError("non-canonical connection uuid")
    ssid = "".join(f"{byte};" for byte in model.ssid).encode("ascii")
    return b"".join((
        b"[connection]\n",
        b"id=nodegarden-wifi\n",
        b"uuid=", connection_uuid.encode("ascii"), b"\n",
        b"type=wifi\n",
        b"interface-name=wlan0\n",
        b"autoconnect=true\n",
        b"permissions=\n",
        b"\n",
        b"[wifi]\n",
        b"mode=infrastructure\n",
        b"ssid=", ssid, b"\n",
        b"hidden=false\n",
        b"\n",
        b"[wifi-security]\n",
        b"key-mgmt=wpa-psk\n",
        b"psk=", escape_psk(model.psk), b"\n",
        b"psk-flags=0\n",
        b"\n",
        b"[ipv4]\n",
        b"method=auto\n",
        b"\n",
        b"[ipv6]\n",
        b"method=auto\n",
    ))


def existing_uuid(data: bytes | None) -> str | None:
    """The ``[connection] uuid`` of the current NodeGarden keyfile, if valid."""
    if data is None:
        return None
    group = None
    found = None
    for raw in data.split(b"\n"):
        line = raw.strip(b" \t")
        if line.startswith(b"[") and line.endswith(b"]"):
            group = line[1:-1]
        elif group == b"connection" and line.startswith(b"uuid="):
            found = line[5:].strip(b" \t")
    if found is None:
        return None
    try:
        text = found.decode("ascii")
        return text if str(uuid.UUID(text)) == text else None
    except (UnicodeDecodeError, ValueError):
        return None


# ── NetworkManager.state: one field, surgically (§16.3 I1.1) ───

def surgical_wireless_disabled(data: bytes) -> bytes | None:
    """``data`` with ``[main] WirelessEnabled=false`` ensured, or ``None``.

    ``None`` means the bytes cannot be parsed as a key file and must not be
    rewritten. Equal bytes back mean nothing needs writing. Otherwise only the
    value of that key changes, or the key (or ``[main]``) is added; every other
    byte -- keys, groups, comments, blank lines, order -- is kept.
    """
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if "\r" in text or "\x00" in text:
        return None
    trailing = text.endswith("\n")
    lines = text.split("\n")
    if trailing or text == "":
        lines = lines[:-1]
    group: str | None = None
    current_main = -1
    main_headers: list[int] = []
    last_main_key: dict[int, int] = {}
    hits: list[tuple[int, str]] = []
    for index, raw in enumerate(lines):
        line = raw.lstrip(" \t")
        if line == "" or line.startswith("#"):
            continue
        if line.startswith("["):
            header = line.rstrip(" \t")
            name = header[1:-1]
            if not header.endswith("]") or not name or "[" in name or "]" in name:
                return None
            group = name
            if name == "main":
                current_main = index
                main_headers.append(index)
            continue
        key, sep, value = line.partition("=")
        if group is None or not sep or not key.strip(" \t"):
            return None
        if group == "main":
            last_main_key[current_main] = index
            if key.strip(" \t") == "WirelessEnabled":
                hits.append((index, value))

    if hits:
        if all(value.strip(" \t") == "false" for _, value in hits):
            return data
        for index, _ in hits:
            raw = lines[index]
            lines[index] = raw[: raw.index("=") + 1] + "false"
        at_end = False
    elif main_headers:
        header = main_headers[-1]
        at = last_main_key.get(header, header) + 1
        lines.insert(at, "WirelessEnabled=false")
        at_end = at == len(lines) - 1
    else:
        lines += ["[main]", "WirelessEnabled=false"]
        at_end = True
    out = "\n".join(lines)
    if trailing or at_end:
        out += "\n"
    return out.encode("utf-8")


def ensure_nm_wireless_disabled(sources: Sources, system: System) -> bool:
    """I1.1. ``True`` when the field reads false afterwards; never raises."""
    directory, name = os.path.split(sources.nm_state)
    try:
        try:
            dir_fd = os.open(directory, _DIR_FLAGS)
        except FileNotFoundError:
            os.mkdir(directory, NM_STATE_DIR_MODE)
            dir_fd = os.open(directory, _DIR_FLAGS)
        try:
            _unlink_quiet(dir_fd, NM_STATE_TEMP)
            try:
                fd = os.open(name, _READ_FLAGS, dir_fd=dir_fd)
            except FileNotFoundError:
                # NetworkManager defaults to enabled without the file.
                _commit(
                    dir_fd, name, b"[main]\nWirelessEnabled=false\n",
                    mode=NM_STATE_ABSENT_MODE, uid=sources.owner_uid, gid=sources.owner_gid,
                    system=system, point="nm_state", temp=NM_STATE_TEMP,
                )
                return True
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    return False
                data = bytes(_read_bounded(fd, NM_STATE_MAX_BYTES + 1))
            finally:
                os.close(fd)
            if len(data) > NM_STATE_MAX_BYTES:
                return False
            updated = surgical_wireless_disabled(data)
            if updated is None:
                return False
            if updated == data:
                return True
            _commit(
                dir_fd, name, updated,
                mode=stat.S_IMODE(info.st_mode), uid=info.st_uid, gid=info.st_gid,
                system=system, point="nm_state", temp=NM_STATE_TEMP,
            )
            return True
        finally:
            os.close(dir_fd)
    except (OSError, OwnerError):
        return False


# ── rfkill (§16.3 I1.2-I1.4) ───────────────────────────────────

def wlan_soft_states(sources: Sources) -> list[str]:
    """The ``soft`` value of every wlan rfkill device, in sysfs order."""
    states = []
    try:
        entries = sorted(os.listdir(sources.rfkill_class))
    except OSError:
        return []
    for entry in entries:
        base = os.path.join(sources.rfkill_class, entry)
        try:
            with open(os.path.join(base, "type"), "rb") as stream:
                kind = stream.read(32).strip()
            if kind != b"wlan":
                continue
            with open(os.path.join(base, "soft"), "rb") as stream:
                states.append(stream.read(8).strip().decode("ascii", "replace"))
        except OSError:
            states.append("?")
    return states


def _rfkill_block(sources: Sources, system: System) -> None:
    # Type-wide, so a wlan device that registers later starts blocked too.
    system.run([sources.rfkill, "block", "wlan"], COMMAND_TIMEOUT_SECONDS)


def _systemd_rfkill_idle(sources: Sources, system: System) -> bool:
    rc, out = system.run(
        [sources.systemctl, "show", "--property=ActiveState", "--value",
         "systemd-rfkill.service"],
        COMMAND_TIMEOUT_SECONDS,
    )
    return rc != 0 or out.strip() in (b"inactive", b"failed")


def rfkill_fence(sources: Sources, system: System) -> str:
    """Block wlan and keep it blocked through any systemd-rfkill restore.

    ``"ok"``, ``"rfkill_unavailable"`` (no wlan device by the deadline) or
    ``"fence_failed"`` (a device that cannot be held blocked).
    """
    _rfkill_block(sources, system)
    deadline = system.monotonic() + sources.rfkill_wait
    while not wlan_soft_states(sources):
        if system.monotonic() >= deadline:
            _rfkill_block(sources, system)
            return "rfkill_unavailable"
        system.sleep(POLL_SECONDS)

    # systemd-rfkill may restore a saved unblocked state when it processes
    # the device, possibly after our block. Re-assert until the block has
    # held for a while and systemd-rfkill has gone idle, within a bound.
    _rfkill_block(sources, system)
    deadline = system.monotonic() + sources.rfkill_settle
    stable_since = system.monotonic()
    while True:
        now = system.monotonic()
        states = wlan_soft_states(sources)
        if not states or any(state != "1" for state in states):
            _rfkill_block(sources, system)
            stable_since = now
        elif now - stable_since >= sources.rfkill_stable and _systemd_rfkill_idle(sources, system):
            return "ok"
        if now >= deadline:
            # Out of time: held only if the block has stayed in force for the
            # stable window (systemd-rfkill may merely still be lingering).
            # A block that keeps being undone is not a fence.
            if now - stable_since >= sources.rfkill_stable:
                return "ok"
            return "fence_failed"
        system.sleep(POLL_SECONDS)


def _saved_wlan_entry(name: str) -> bool:
    """A name systemd-rfkill would read to restore a wlan device."""
    return name == SAVED_RFKILL_TYPE or name.endswith(":" + SAVED_RFKILL_TYPE)


def _saved_entry_blocked(dir_fd: int, name: str, info: os.stat_result, uid: int) -> bool:
    """True only for the exact, root-owned, single-link regular file ``1``."""
    if (info.st_uid != uid or info.st_mode & 0o022 or info.st_nlink != 1
            or info.st_size > SAVED_RFKILL_MAX_BYTES):
        return False
    fd = os.open(name, _READ_FLAGS, dir_fd=dir_fd)
    try:
        now = os.fstat(fd)
        if not stat.S_ISREG(now.st_mode) or (now.st_dev, now.st_ino) != (info.st_dev, info.st_ino):
            raise OwnerError("saved_state_changed")
        data = bytes(_read_bounded(fd, SAVED_RFKILL_MAX_BYTES + 1))
    finally:
        os.close(fd)
    return data == SAVED_RFKILL_BLOCKED


def _saved_wlan_infos(dir_fd: int) -> list[tuple[str, os.stat_result]]:
    """Every wlan entry, which must be a regular file; anything else refuses."""
    out = []
    for name in sorted(os.listdir(dir_fd)):
        if not _saved_wlan_entry(name):
            continue
        info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode):
            # A symlink, directory or special file is nothing systemd itself
            # writes there. It is neither followed nor repaired: the restore
            # does not run (§16.2.4).
            raise OwnerError("saved_state_not_regular")
        out.append((name, info))
    return out


def block_saved_wlan_states(sources: Sources, system: System) -> tuple[int, int]:
    """§16.2.4: prove every saved wlan rfkill state reads blocked.

    systemd-rfkill restores, at each device's registration ADD, the value it
    saved for the device. After a Wi-Fi-enabled shutdown or a power cut that
    value is "unblocked" (§9.3 Q4), and on a first boot systemd-rfkill saves
    the registration ADD's own soft=0 (systemd 257 ``load_state``: no entry
    yet, so the event's state is written). Run as systemd-rfkill's
    ``ExecStartPre=``, so before every one of its starts, this makes each
    wlan entry the exact root-owned regular file ``1``: an entry already so is
    kept; any other regular file -- ``0``, unparseable, empty, oversize, not
    root-owned, writable by others or hard-linked -- is atomically replaced.
    A wlan entry that is not a regular file (symlink, directory, special
    file) is refused, never followed or repaired. Other radio types are left
    alone. A missing directory holds nothing to restore.

    It then re-reads every wlan entry and raises unless each is the exact
    blocked file, so a return means nothing systemd-rfkill can restore lifts
    the kernel's block. Returns ``(kept, replaced)``. Raises ``OwnerError`` or
    ``OSError``; the caller exits non-zero, so systemd-rfkill does not run.
    """
    try:
        dir_fd = _open_owned_dir(sources.saved_rfkill, sources.owner_uid)
    except FileNotFoundError:
        return 0, 0
    kept = replaced = 0
    try:
        _unlink_quiet(dir_fd, SAVED_RFKILL_TEMP)
        for name, info in _saved_wlan_infos(dir_fd):
            if _saved_entry_blocked(dir_fd, name, info, sources.owner_uid):
                kept += 1
                continue
            # The rename replaces the entry itself; a hard link's other name
            # keeps the old inode and is checked under its own name.
            _commit(
                dir_fd, name, SAVED_RFKILL_BLOCKED, mode=SAVED_RFKILL_MODE,
                uid=sources.owner_uid, gid=sources.owner_gid, system=system,
                point="saved_rfkill", temp=SAVED_RFKILL_TEMP,
            )
            replaced += 1
        system.fault("saved_rfkill.verify")
        for name, info in _saved_wlan_infos(dir_fd):
            if not _saved_entry_blocked(dir_fd, name, info, sources.owner_uid):
                raise OwnerError("saved_state_unverified")
    finally:
        os.close(dir_fd)
    return kept, replaced


def confirm_fence(sources: Sources, system: System) -> bool:
    """I4: the block still holds; re-asserted once if it does not."""
    states = wlan_soft_states(sources)
    if states and all(state == "1" for state in states):
        return True
    _rfkill_block(sources, system)
    states = wlan_soft_states(sources)
    return bool(states) and all(state == "1" for state in states)


# ── Regulatory domain ──────────────────────────────────────────

def global_country(text: bytes) -> str | None:
    """The ``global`` section's country from ``iw reg get``; ``phy#N`` ignored."""
    section = None
    for raw in text.decode("ascii", "replace").splitlines():
        if raw.startswith("global"):
            section = "global"
            continue
        if raw.startswith("phy#"):
            section = "phy"
            continue
        match = _IW_COUNTRY.match(raw)
        if match and section == "global":
            return match.group(1)
    return None


def read_global_country(sources: Sources, system: System) -> str | None:
    rc, out = system.run([sources.iw, "reg", "get"], COMMAND_TIMEOUT_SECONDS)
    return global_country(out) if rc == 0 else None


def set_and_verify_country(country: str, sources: Sources, system: System) -> bool:
    """``iw reg set <CC>``, then poll until the global domain reports it."""
    if not _COUNTRY.fullmatch(country):
        return False
    rc, _ = system.run([sources.iw, "reg", "set", country], COMMAND_TIMEOUT_SECONDS)
    if rc != 0:
        return False
    deadline = system.monotonic() + REG_VERIFY_SECONDS
    while True:
        if read_global_country(sources, system) == country:
            return True
        if system.monotonic() >= deadline:
            return False
        system.sleep(POLL_SECONDS)


# ── Boot-FAT boundary (§12, §16.3 I2) ──────────────────────────

def _unescape_mount(text: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), text)


def verify_boot_fat(sources: Sources) -> str:
    """``"ok"``, ``"fat_unavailable"`` or ``"fat_unhardened"``.

    The topmost mount at the boot-FAT path must be vfat whose superblock
    options make every file 0600 and every directory 0700 root:root, and the
    path must resolve to that very mount.
    """
    try:
        with open(sources.mountinfo, "rb") as stream:
            raw = stream.read(MAX_MOUNTINFO_BYTES)
        text = raw.decode("utf-8", "replace")
    except OSError:
        return "fat_unavailable"
    entry = None
    for line in text.splitlines():
        fields = line.split(" ")
        if len(fields) >= 10 and _unescape_mount(fields[4]) == sources.boot_fat:
            entry = fields
    if entry is None or "-" not in entry[6:]:
        return "fat_unavailable"
    tail = entry[entry.index("-", 6) + 1:]
    if len(tail) < 3:
        return "fat_unavailable"
    try:
        major, minor = (int(part) for part in entry[2].split(":"))
        device = os.stat(sources.boot_fat).st_dev
    except (OSError, ValueError):
        return "fat_unavailable"
    if (os.major(device), os.minor(device)) != (major, minor):
        return "fat_unavailable"
    if tail[0] != "vfat":
        return "fat_unhardened"
    options: dict[str, str] = {}
    for option in tail[2].split(","):
        key, _, value = option.partition("=")
        options[key] = value
    try:
        fmask = int(options["fmask"], 8)
        dmask = int(options["dmask"], 8)
    except (KeyError, ValueError):
        return "fat_unhardened"
    # vfat prints uid=/gid= only when they are not root.
    owner_ok = options.get("uid", "0") == "0" and options.get("gid", "0") == "0"
    if not owner_ok or fmask & 0o177 != 0o177 or dmask & 0o077 != 0o077:
        return "fat_unhardened"
    return "ok"


@dataclass
class Artifact:
    kind: str  # "absent", "unreadable", "unhardened" or "data"
    data: bytearray = field(default_factory=bytearray)


def read_artifact(fat_fd: int, sources: Sources, limit: int) -> Artifact:
    """T1/T2: lstat, then exactly one bounded read of a regular file."""
    try:
        before = os.lstat(ARTIFACT_NAME, dir_fd=fat_fd)
    except FileNotFoundError:
        return Artifact("absent")
    except OSError:
        return Artifact("unreadable")
    if not stat.S_ISREG(before.st_mode):
        return Artifact("unreadable")
    try:
        fd = os.open(ARTIFACT_NAME, _READ_FLAGS, dir_fd=fat_fd)
    except OSError:
        return Artifact("unreadable")
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode)
                or (info.st_dev, info.st_ino) != (before.st_dev, before.st_ino)):
            return Artifact("unreadable")
        if info.st_uid != sources.owner_uid or info.st_mode & 0o077:
            return Artifact("unhardened")
        return Artifact("data", _read_bounded(fd, limit + 1))
    except OSError:
        return Artifact("unreadable")
    finally:
        os.close(fd)


def fat_names_present(boot_fat: str) -> bool:
    for name in FAT_NAMES:
        try:
            os.lstat(os.path.join(boot_fat, name))
            return True
        except FileNotFoundError:
            continue
        except OSError:
            return True
    return False


def logical_scrub(fat_fd: int, system: System) -> bool:
    """§17.1 logical scrub of every FAT name; ``True`` iff all are durably absent.

    Overwrite the live contents with zeros for their full length, fsync,
    unlink, fsync the FAT root, syncfs, then verify pathname absence. A
    failed FAT root fsync or syncfs is a failed scrub. This is removal from
    the live filesystem, not physical erasure.
    """
    for name in FAT_NAMES:
        try:
            info = os.lstat(name, dir_fd=fat_fd)
        except FileNotFoundError:
            continue
        except OSError:
            continue
        try:
            if stat.S_ISREG(info.st_mode):
                fd = os.open(
                    name, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                    dir_fd=fat_fd,
                )
                try:
                    opened = os.fstat(fd)
                    if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                        raise OwnerError("replaced")
                    system.fault("scrub.overwrite")
                    remaining = opened.st_size
                    zeros = bytes(min(remaining, 65536))
                    while remaining > 0:
                        _write_all(fd, zeros[: min(remaining, len(zeros))])
                        remaining -= min(remaining, len(zeros))
                    system.fault("scrub.fsync")
                    os.fsync(fd)
                finally:
                    os.close(fd)
            # A link is removed, never followed; a directory cannot be, and
            # stays a failed scrub.
            system.fault("scrub.unlink")
            os.unlink(name, dir_fd=fat_fd)
        except (OSError, OwnerError):
            continue
    try:
        system.fault("scrub.dirsync")
        os.fsync(fat_fd)
        system.syncfs(fat_fd)
    except OSError:
        return False  # pathname absence alone never acknowledges the scrub (§17.1)
    for name in FAT_NAMES:
        try:
            os.lstat(name, dir_fd=fat_fd)
            return False
        except FileNotFoundError:
            continue
        except OSError:
            return False
    return True


# ── The owner context ──────────────────────────────────────────

@dataclass
class Context:
    sources: Sources
    system: System
    codec: object
    boot_id: str
    state_fd: int = -1
    run_fd: int = -1

    def close(self) -> None:
        for fd in (self.state_fd, self.run_fd):
            if fd >= 0:
                os.close(fd)
        self.state_fd = self.run_fd = -1

    def commit_state(self, name: str, payload: bytes, point: str) -> None:
        _commit(
            self.state_fd, name, payload, mode=RECORD_MODE,
            uid=self.sources.owner_uid, gid=self.sources.owner_gid,
            system=self.system, point=point,
        )

    def write_radio_status(self, state: str, reason: str) -> None:
        payload = render_record(RADIO_STATUS_KEYS, {
            "schema": RADIO_STATUS_SCHEMA, "boot_id": self.boot_id,
            "utc": self.system.utc(), "state": state, "reason": reason,
        })
        _commit(
            self.run_fd, RADIO_STATUS_NAME, payload, mode=RECORD_MODE,
            uid=self.sources.owner_uid, gid=self.sources.owner_gid,
            system=self.system, point="radio_status",
        )

    def write_import_status(
        self, boot_id: str, outcome: str, reason: str, codec_reason: str, scrub: str,
    ) -> None:
        payload = render_record(IMPORT_STATUS_KEYS, {
            "schema": IMPORT_STATUS_SCHEMA, "boot_id": boot_id, "utc": self.system.utc(),
            "outcome": outcome, "reason": reason, "codec_reason": codec_reason,
            "scrub": scrub,
        })
        self.commit_state(IMPORT_STATUS_NAME, payload, "import_status")

    def read_intent(self) -> str | None:
        try:
            return parse_country(_read_small(self.state_fd, COUNTRY_NAME, MAX_RECORD_BYTES))
        except (OSError, OwnerError):
            return None


def read_boot_id(sources: Sources) -> str | None:
    try:
        with open(sources.boot_id, "rb") as stream:
            value = stream.read(64).strip().decode("ascii")
    except (OSError, UnicodeDecodeError):
        return None
    return value if _BOOT_ID.fullmatch(value) else None


def _keyfile_present(sources: Sources) -> bool:
    try:
        return stat.S_ISREG(os.lstat(os.path.join(sources.connections, KEYFILE_NAME)).st_mode)
    except OSError:
        return False


NM_INACTIVE = "inactive"
NM_ACTIVE = "active"
NM_UNKNOWN = "unknown"
# systemd ActiveState values. Only these two say no NetworkManager process runs.
_NM_INACTIVE_STATES = (b"inactive", b"failed")
_NM_ACTIVE_STATES = (b"active", b"activating", b"deactivating", b"reloading", b"refreshing")


def nm_activity(sources: Sources, system: System) -> str:
    """NetworkManager's unit state: ``NM_INACTIVE``, ``NM_ACTIVE`` or ``NM_UNKNOWN``.

    Only a successful query answering ``inactive`` or ``failed`` is
    ``NM_INACTIVE``, the one answer that permits the import transaction. A
    failed, timed-out or unrecognised answer is ``NM_UNKNOWN`` and is never
    read as inactive: unknown ownership is no permission to mutate.
    """
    rc, out = system.run(
        [sources.systemctl, "show", "--property=ActiveState", "--value",
         "NetworkManager.service"],
        COMMAND_TIMEOUT_SECONDS,
    )
    if rc != 0:
        return NM_UNKNOWN
    value = out.strip()
    if value in _NM_INACTIVE_STATES:
        return NM_INACTIVE
    if value in _NM_ACTIVE_STATES:
        return NM_ACTIVE
    return NM_UNKNOWN


# ── The network-owner gate (§16.2 S7) ──────────────────────────
#
# NetworkManager clears the wlan soft block when it starts with
# WirelessEnabled=true (§9.3 Q4), so the rfkill block alone cannot keep RF off
# until a country is verified. NetworkManager's drop-in lets it start only
# while this boot's permit exists and no hold does. The permit is issued once
# NetworkManager is known inactive and its persisted radio state is off; the
# hold records that ownership or order could not be established, and is never
# lifted within the boot. No Wi-Fi provisioning outcome touches either.

def _hold_reason(run_fd: int) -> str | None:
    """The recorded hold's reason, or ``None``. An unreadable hold still holds."""
    try:
        os.stat(NM_HOLD_NAME, dir_fd=run_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    except OSError:
        return "nm_state_unknown"
    try:
        record = parse_record(_read_small(run_fd, NM_HOLD_NAME, MAX_RECORD_BYTES),
                              NM_HOLD_KEYS, NM_HOLD_SCHEMA)
    except (OSError, OwnerError):
        record = None
    if record is None or record["reason"] not in NM_HOLD_REASONS:
        return "nm_state_unknown"
    return record["reason"]


def _open_run_dir(sources: Sources) -> int:
    """The existing run directory; never creates it."""
    return _open_owned_dir(os.path.join(sources.run_parent, OWNER_DIR), sources.owner_uid)


def recorded_hold(sources: Sources) -> str | None:
    """This boot's hold, if an earlier run recorded one.

    A run directory that cannot be trusted proves no absence of a hold.
    """
    try:
        run_fd = _open_run_dir(sources)
    except FileNotFoundError:
        return None
    except (OSError, OwnerError):
        return "nm_state_unknown"
    try:
        return _hold_reason(run_fd)
    finally:
        os.close(run_fd)


def _withdraw_permit(sources: Sources) -> None:
    """Remove an earlier run's permit, if any. Creates nothing."""
    try:
        run_fd = _open_run_dir(sources)
    except (OSError, OwnerError):
        return
    try:
        _unlink_quiet(run_fd, NM_PERMIT_NAME)
    except OSError:
        pass
    finally:
        os.close(run_fd)


def grant_permit(sources: Sources, system: System) -> bool:
    """Issue this boot's NetworkManager start permit; ``False`` leaves it held."""
    try:
        run_fd = _ensure_dir(sources.run_parent, OWNER_DIR, OWNER_DIR_MODE, sources)
    except Exception:
        return False
    try:
        if _hold_reason(run_fd) is not None:
            return False
        _commit(
            run_fd, NM_PERMIT_NAME, b"", mode=RECORD_MODE,
            uid=sources.owner_uid, gid=sources.owner_gid, system=system, point="nm_permit",
        )
        return True
    except Exception:
        try:
            _unlink_quiet(run_fd, NM_PERMIT_NAME)
        except OSError:
            pass
        return False
    finally:
        os.close(run_fd)


def record_hold(sources: Sources, system: System, reason: str) -> bool:
    """Withdraw the permit and record the hold; ``True`` once both hold."""
    try:
        run_fd = _ensure_dir(sources.run_parent, OWNER_DIR, OWNER_DIR_MODE, sources)
    except Exception:
        _withdraw_permit(sources)
        return False
    try:
        withdrawn = True
        try:
            _unlink_quiet(run_fd, NM_PERMIT_NAME)
        except OSError:
            withdrawn = False
        if _hold_reason(run_fd) is None:
            _commit(
                run_fd, NM_HOLD_NAME,
                render_record(NM_HOLD_KEYS, {
                    "schema": NM_HOLD_SCHEMA, "utc": system.utc(), "reason": reason,
                }),
                mode=RECORD_MODE, uid=sources.owner_uid, gid=sources.owner_gid,
                system=system, point="nm_hold",
            )
        return withdrawn
    except Exception:
        return False
    finally:
        os.close(run_fd)


def gate_open(run_fd: int) -> bool:
    """NetworkManager's start condition, as its drop-in reads it."""
    if _hold_reason(run_fd) is not None:
        return False
    try:
        return stat.S_ISREG(os.stat(NM_PERMIT_NAME, dir_fd=run_fd, follow_symlinks=False).st_mode)
    except OSError:
        return False


# ── I2: the import transaction (§17) ───────────────────────────

@dataclass
class Outcome:
    boot_id: str
    outcome: str
    reason: str
    codec_reason: str = "none"


def _open_connections(sources: Sources) -> int:
    """NetworkManager's system-connections directory, as root:root ``0700`` (§15).

    Created ``0700`` if missing. An existing one must be a real directory
    owned by root that nobody else can write; its group and mode are then
    narrowed to root and ``0700`` if they are not already, never widened.
    """
    try:
        os.mkdir(sources.connections, CONNECTIONS_DIR_MODE)
    except FileExistsError:
        pass
    fd = _open_owned_dir(sources.connections, sources.owner_uid)
    try:
        info = os.fstat(fd)
        if info.st_gid != sources.owner_gid:
            os.fchown(fd, -1, sources.owner_gid)
        if stat.S_IMODE(info.st_mode) != CONNECTIONS_DIR_MODE:
            os.fchmod(fd, CONNECTIONS_DIR_MODE)
        info = os.fstat(fd)
        if (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (
            sources.owner_uid, sources.owner_gid, CONNECTIONS_DIR_MODE,
        ):
            raise OwnerError("directory_untrusted")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _same_filesystem(a_fd: int, b_fd: int) -> bool:
    return os.fstat(a_fd).st_dev == os.fstat(b_fd).st_dev


def pair_guard_present(state_fd: int) -> bool:
    """The T5 pair guard (§17.2): a pending intent, or anything at its name.

    Only a clean ``ENOENT`` rules it out; whatever else is there, or cannot
    be examined, leaves the pair unresolved.
    """
    try:
        os.lstat(PENDING_COUNTRY_NAME, dir_fd=state_fd)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def _commit_profile(ctx: Context, model, conn_fd: int) -> None:
    """T4 + T5 (§17.2).

    The new intent first becomes durable as the pending intent, the pair
    guard. The keyfile is then renamed into place and made durable, and only
    after that does the pending intent become the committed one, which
    clears the guard. The committed intent therefore always belongs to the
    keyfile beside it whenever no guard exists.

    Raises OSError/OwnerError with the keyfile never renamed and this
    attempt's guard withdrawn; ``TransactionUnresolved`` once a rename may
    have changed the pair and that cannot be undone or confirmed.

    The keyfile is staged in the Wi-Fi state directory, which NetworkManager
    never scans, and renamed across into ``conn_fd``. That rename is atomic
    only within one filesystem, so a different one is refused before staging.
    """
    system, sources = ctx.system, ctx.sources
    if not _same_filesystem(ctx.state_fd, conn_fd):
        raise OwnerError("cross_filesystem")
    try:
        current = _read_small(conn_fd, KEYFILE_NAME, MAX_KEYFILE_BYTES)
    except OwnerError:
        current = None
    connection_uuid = existing_uuid(current) or system.new_uuid()
    keyfile = render_keyfile(model, connection_uuid)
    # An earlier boot's guard is not this attempt's to withdraw: the keyfile
    # rename it covers may have happened.
    inherited_guard = pair_guard_present(ctx.state_fd)

    # T4: both staged and fsynced before either is renamed.
    _stage(
        ctx.state_fd, KEYFILE_TEMP, keyfile, mode=KEYFILE_MODE,
        uid=sources.owner_uid, gid=sources.owner_gid, system=system, point="keyfile",
    )
    try:
        _stage(
            ctx.state_fd, f".{COUNTRY_NAME}.tmp", render_country(model.country),
            mode=RECORD_MODE, uid=sources.owner_uid, gid=sources.owner_gid,
            system=system, point="intent",
        )
    except Exception:
        _unlink_quiet(ctx.state_fd, KEYFILE_TEMP)
        raise

    # T5a: the guard, durable before the profile changes.
    try:
        _rename(ctx.state_fd, f".{COUNTRY_NAME}.tmp", PENDING_COUNTRY_NAME, system=system, point="intent")
    except OSError:
        _unlink_quiet(ctx.state_fd, f".{COUNTRY_NAME}.tmp")
        _unlink_quiet(ctx.state_fd, KEYFILE_TEMP)
        raise
    try:
        _dirsync(ctx.state_fd, system=system, point="intent")
        # T5b: the keyfile.
        _rename(ctx.state_fd, KEYFILE_TEMP, KEYFILE_NAME, system=system, point="keyfile",
                dst_dir_fd=conn_fd)
    except OSError:
        try:
            _unlink_quiet(ctx.state_fd, KEYFILE_TEMP)
        finally:
            if not inherited_guard:
                _withdraw_guard(ctx)
        raise
    # Both directories changed: the new name, then the staging name's removal.
    try:
        _dirsync(conn_fd, system=system, point="keyfile")
    except OSError:
        # Renamed, but a cut may revert it: the guard and the artifact stay.
        raise TransactionUnresolved("keyfile_durability_unknown") from None
    try:
        _dirsync(ctx.state_fd, system=system, point="keyfile_staging")
    except OSError:
        pass  # a staging name that reappears is deleted by the next I0
    # T5c: the pending intent becomes the committed one; the guard clears.
    try:
        _rename(ctx.state_fd, PENDING_COUNTRY_NAME, COUNTRY_NAME, system=system, point="intent_commit")
        _dirsync(ctx.state_fd, system=system, point="intent_commit")
    except OSError:
        raise TransactionUnresolved("intent_commit_unconfirmed") from None


def _withdraw_guard(ctx: Context) -> None:
    """Undo T5a after a failed keyfile rename: the prior pair is intact.

    The committed intent was never touched. A guard that cannot be removed
    durably stays, and the pair stays unresolved (§16.5).
    """
    try:
        ctx.system.fault("intent_rollback.unlink")
        _unlink_quiet(ctx.state_fd, PENDING_COUNTRY_NAME)
        _dirsync(ctx.state_fd, system=ctx.system, point="intent_rollback")
    except OSError:
        raise TransactionUnresolved("intent_rollback_failed") from None


def import_transaction(ctx: Context) -> Outcome | None:
    """I2. The resulting import record's fields, or ``None`` if nothing ran."""
    sources, system, codec = ctx.sources, ctx.system, ctx.codec
    journal_bytes = None
    try:
        journal_bytes = _read_small(ctx.state_fd, JOURNAL_NAME, MAX_RECORD_BYTES)
    except OwnerError:
        journal_bytes = b""
    had_journal = journal_bytes is not None
    journal = parse_journal(journal_bytes, codec.REASONS) if had_journal else None

    if not had_journal and not fat_names_present(sources.boot_fat):
        return None

    mount = verify_boot_fat(sources)
    if mount != "ok":
        result = Outcome(ctx.boot_id, "skipped", mount)
        ctx.write_import_status(result.boot_id, "skipped", mount, "none", "not_attempted")
        return result
    fat_fd = os.open(sources.boot_fat, _DIR_FLAGS)
    try:
        info = os.fstat(fat_fd)
        device = os.stat(sources.boot_fat).st_dev
        if info.st_dev != device or info.st_uid != sources.owner_uid or info.st_mode & 0o077:
            result = Outcome(ctx.boot_id, "skipped", "fat_unhardened")
            ctx.write_import_status(result.boot_id, "skipped", "fat_unhardened", "none", "not_attempted")
            return result
        return _transaction_on_fat(ctx, fat_fd, journal, had_journal)
    finally:
        os.close(fat_fd)


def _transaction_on_fat(ctx: Context, fat_fd: int, journal, had_journal: bool) -> Outcome:
    sources, system, codec = ctx.sources, ctx.system, ctx.codec

    # T1 + T2: one bounded read, parsed exactly once.
    artifact = read_artifact(fat_fd, sources, codec.MAX_ARTIFACT_BYTES)
    if artifact.kind == "unhardened":
        ctx.write_import_status(ctx.boot_id, "skipped", "fat_unhardened", "none", "not_attempted")
        return Outcome(ctx.boot_id, "skipped", "fat_unhardened")

    model = None
    refusal: Outcome | None = None
    if artifact.kind == "data":
        try:
            model = codec.parse(artifact.data)
        except codec.ProvisionError as error:
            refusal = Outcome(ctx.boot_id, "refused", "invalid_artifact", error.code)
        finally:
            artifact.data[:] = bytes(len(artifact.data))
    elif artifact.kind == "unreadable":
        refusal = Outcome(ctx.boot_id, "refused", "artifact_unreadable")

    if model is not None:
        # T3: the artifact's country, with RF fenced.
        if not set_and_verify_country(model.country, sources, system):
            result = Outcome(ctx.boot_id, "refused", "country_rejected")
        else:
            try:
                conn_fd = _open_connections(sources)
                try:
                    _commit_profile(ctx, model, conn_fd)
                finally:
                    os.close(conn_fd)
                result = Outcome(ctx.boot_id, "imported", "none")
            except (OSError, OwnerError):
                if pair_guard_present(ctx.state_fd):
                    # An earlier boot's unresolved pair: this valid artifact
                    # is its only redo input, so it is never scrubbed here.
                    raise TransactionUnresolved("pair_unresolved") from None
                result = Outcome(ctx.boot_id, "refused", "commit_failed")
        model = None
    elif journal is not None:
        # A present artifact the parser refuses, while a journal exists, is
        # residue of a torn scrub: the journaled outcome stands (§17.3).
        result = Outcome(journal["boot_id"], journal["outcome"], journal["reason"],
                         journal["codec_reason"])
    elif refusal is not None:
        result = refusal
    else:
        # Staging or AppleDouble residue without an artifact (or, after disk
        # corruption, an unreadable journal): never input, always scrubbed.
        result = Outcome(ctx.boot_id, "refused", "partial_artifact")

    # T6: the scrub-pending journal, durable before the FAT is touched.
    if journal is None or (result.boot_id, result.outcome, result.reason, result.codec_reason) != (
        journal["boot_id"], journal["outcome"], journal["reason"], journal["codec_reason"]
    ):
        try:
            ctx.commit_state(JOURNAL_NAME, render_record(JOURNAL_KEYS, {
                "schema": JOURNAL_SCHEMA, "boot_id": result.boot_id, "state": "scrub_pending",
                "outcome": result.outcome, "reason": result.reason,
                "codec_reason": result.codec_reason,
            }), "journal")
        except (OSError, OwnerError):
            # The artifact stays as the redo log; the next boot retries.
            ctx.write_import_status(result.boot_id, result.outcome, result.reason,
                                    result.codec_reason, "not_attempted")
            return result

    # T7: logical scrub of the artifact and every residue name.
    scrubbed = logical_scrub(fat_fd, system)

    # T8: the record, then the journal goes.
    scrub = ("resumed" if had_journal else "done") if scrubbed else "failed"
    ctx.write_import_status(result.boot_id, result.outcome, result.reason,
                            result.codec_reason, scrub)
    if scrubbed:
        system.fault("journal.unlink")
        _unlink_quiet(ctx.state_fd, JOURNAL_NAME)
        _dirsync(ctx.state_fd, system=system, point="journal_clear")
    return result


# ── Entry points ───────────────────────────────────────────────

def _open_context(sources: Sources, system: System, boot_id: str) -> Context:
    codec = load_codec(sources.codec)
    ctx = Context(sources=sources, system=system, codec=codec, boot_id=boot_id)
    try:
        ctx.state_fd = _ensure_dir(sources.state_parent, OWNER_DIR, OWNER_DIR_MODE, sources)
        ctx.run_fd = _ensure_dir(sources.run_parent, OWNER_DIR, OWNER_DIR_MODE, sources)
    except Exception:
        ctx.close()
        raise
    return ctx


def _hold_off(sources: Sources, system: System, boot_id: str | None, reason: str) -> int:
    """I0 failed: a network-owner invariant failure, not a Wi-Fi failure.

    NetworkManager is not provably inactive (``nm_already_active``,
    ``nm_state_unknown``), or an earlier run of this boot found it so. The
    permit is withdrawn and the hold recorded first, so no NetworkManager
    start of this boot passes its gate (§16.2 S7), then RF is blocked by the
    bounded rfkill fence. Nothing else changes: no NetworkManager.state write,
    no profile, intent or journal change, no FAT read or scrub (the artifact
    stays the redo input for a later boot), and no ``country_verified``
    record. ``EXIT_NM_HELD`` surfaces it; the gate, not the exit status,
    keeps NetworkManager down.
    """
    held = record_hold(sources, system, reason)
    try:
        rfkill_fence(sources, system)
    except Exception:
        pass
    recorded = False
    if boot_id is not None:
        try:
            ctx = _open_context(sources, system, boot_id)
        except Exception:
            ctx = None
        if ctx is not None:
            try:
                ctx.write_radio_status("blocked", reason)
                recorded = True
            except Exception:
                pass
            finally:
                ctx.close()
    if not recorded:
        # No record at all is still no country_verified record.
        try:
            run_fd = _open_run_dir(sources)
            try:
                _unlink_quiet(run_fd, RADIO_STATUS_NAME)
            finally:
                os.close(run_fd)
        except (OSError, OwnerError):
            pass
    _log(f"network_owner=held reason={reason}; nm_start=refused_this_boot"
         f"{'' if held else ' hold=incomplete'}; radio=blocked{'' if recorded else ' record=none'}")
    return EXIT_NM_HELD


def run_import(sources: Sources | None = None, system: System | None = None) -> int:
    """§16.3 I0-I4.

    Exit 0 for every classified Wi-Fi outcome and ``EXIT_INTERNAL`` for an
    unexpected error or an import left unresolved (§16.5), both with
    NetworkManager free to start; exactly when it may not start this boot,
    ``EXIT_NM_HELD``.
    """
    sources = sources or Sources()
    system = system or System()
    boot_id = read_boot_id(sources)

    # I0: network ownership (§16.2 S7). Only a NetworkManager known to be
    # inactive, in a boot that has not already lost that certainty, permits
    # any mutation beyond the hold and the rfkill block.
    reason = recorded_hold(sources)
    if reason is None:
        activity = nm_activity(sources, system)
        if activity == NM_ACTIVE:
            reason = "nm_already_active"
        elif activity != NM_INACTIVE:
            reason = "nm_state_unknown"
    if reason is not None:
        return _hold_off(sources, system, boot_id, reason)
    # A re-run within the boot proves it afresh: an earlier permit does not
    # survive until I1.1 holds again.
    _withdraw_permit(sources)

    # I1 first of all radio mutations, and independent of FAT, artifact,
    # state directories or even a readable boot id.
    nm_fenced = ensure_nm_wireless_disabled(sources, system)
    # The gate opens here, and no later Wi-Fi outcome closes it: NetworkManager
    # is known inactive and starting it cannot lift the rfkill block (Q4).
    permitted = nm_fenced and grant_permit(sources, system)
    if not nm_fenced:
        _log("network_owner=held reason=fence_failed; nm_start=refused_this_boot")
    elif not permitted:
        _log("internal_error permit_unavailable; nm_start=refused_this_boot")
    # An internal error below leaves the gate as it is; the exit says which.
    failed = EXIT_INTERNAL if permitted else EXIT_NM_HELD
    try:
        rf = rfkill_fence(sources, system)
    except Exception:
        rf = "fence_failed"

    if boot_id is None:
        _log("internal_error boot_id_unavailable; radio stays blocked")
        return failed
    try:
        ctx = _open_context(sources, system, boot_id)
    except Exception:
        _log("internal_error state_unavailable; radio stays blocked")
        return failed
    try:
        # I0, completed: no earlier verdict of this boot survives, and no
        # staging file of an interrupted run is ever used.
        for name in RUN_TEMPS + (RADIO_STATUS_NAME,):
            _unlink_quiet(ctx.run_fd, name)
        for name in STATE_TEMPS:
            _unlink_quiet(ctx.state_fd, name)

        # I2: resolves every §17.3 state before I3 reads the profile/intent.
        result = import_transaction(ctx)
        if result is not None:
            _log(f"import outcome={result.outcome} reason={result.reason} "
                 f"codec_reason={result.codec_reason}")

        # I3: country, only with a NodeGarden profile whose pair is resolved.
        if not _keyfile_present(sources):
            radio = "no_profile"
        elif pair_guard_present(ctx.state_fd):
            # §17.3: a T5 this boot could not redo. Neither intent is
            # provably the keyfile's, so the profile has no committed one.
            radio = "country_missing"
        else:
            country = ctx.read_intent()
            if country is None:
                radio = "country_missing"
            elif set_and_verify_country(country, sources, system):
                radio = "country_verified"
            else:
                radio = "country_unverified"

        # I4: the fence still holds, then the boot's verdict.
        held = confirm_fence(sources, system)
        if not nm_fenced or rf == "fence_failed" or (rf == "ok" and not held):
            radio = "fence_failed"
        elif rf == "rfkill_unavailable":
            radio = "rfkill_unavailable"
        if radio == "country_verified":
            ctx.write_radio_status("country_verified", "none")
        else:
            ctx.write_radio_status("blocked", radio)
        _log(f"radio={'country_verified' if radio == 'country_verified' else 'blocked'} "
             f"reason={'none' if radio == 'country_verified' else radio}")
        return EXIT_OK if permitted else EXIT_NM_HELD
    except Exception as error:
        # Fail closed: no country_verified record, RF re-blocked. An
        # unresolved pair also keeps its guard and its artifact (§16.5).
        try:
            _rfkill_block(sources, system)
        except Exception:
            pass
        if isinstance(error, TransactionUnresolved):
            _log(f"import unresolved reason={error}; artifact kept; radio stays blocked")
        else:
            _log("internal_error; radio stays blocked")
        return failed
    finally:
        ctx.close()


def _current_radio_status(ctx: Context) -> dict[str, str] | None:
    try:
        record = parse_radio_status(_read_small(ctx.run_fd, RADIO_STATUS_NAME, MAX_RECORD_BYTES))
    except (OSError, OwnerError):
        return None
    if record is None or record["boot_id"] != ctx.boot_id:
        return None
    return record


def _country_retained(country: str, sources: Sources, system: System) -> bool:
    if read_global_country(sources, system) != country:
        return False
    system.sleep(RETAIN_SETTLE_SECONDS)
    return read_global_country(sources, system) == country


def _radio_off(sources: Sources, system: System) -> int:
    rc, _ = system.run([sources.nmcli, "radio", "wifi", "off"], COMMAND_TIMEOUT_SECONDS)
    return rc


def run_radio_on(sources: Sources | None = None, system: System | None = None) -> int:
    """§16.4. Enable only on this boot's ``country_verified``, a profile with
    no pair guard beside it, and an open network-owner gate (a permit, no
    hold)."""
    sources = sources or Sources()
    system = system or System()
    boot_id = read_boot_id(sources)
    if boot_id is None:
        _log("radio unchanged: boot_id_unavailable")
        return EXIT_OK
    try:
        ctx = _open_context(sources, system, boot_id)
    except Exception:
        _log("internal_error; radio unchanged")
        return EXIT_INTERNAL
    try:
        record = _current_radio_status(ctx)
        if (record is None or record["state"] != "country_verified"
                or not _keyfile_present(sources) or not gate_open(ctx.run_fd)):
            _log("radio unchanged: no current-boot country_verified record, profile and open gate")
            return EXIT_OK

        def blocked(reason: str) -> int:
            _rfkill_block(sources, system)
            ctx.write_radio_status("blocked", reason)
            _log(f"radio=blocked reason={reason}")
            return EXIT_OK

        rc, out = system.run([sources.nmcli, "-t", "-f", "RUNNING", "general"],
                             COMMAND_TIMEOUT_SECONDS)
        if rc != 0 or out.strip() != b"running":
            return blocked("nm_unavailable")
        country = None if pair_guard_present(ctx.state_fd) else ctx.read_intent()
        if country is None:
            return blocked("country_missing")
        if read_global_country(sources, system) != country:
            return blocked("country_lost")
        rc, _ = system.run([sources.nmcli, "radio", "wifi", "on"], COMMAND_TIMEOUT_SECONDS)
        if rc != 0:
            _radio_off(sources, system)
            return blocked("enable_failed")
        if not _country_retained(country, sources, system):
            _radio_off(sources, system)
            return blocked("country_lost")
        ctx.write_radio_status("enabled", "none")
        _log("radio=enabled reason=none")
        return EXIT_OK
    except Exception:
        try:
            _radio_off(sources, system)
            _rfkill_block(sources, system)
        except Exception:
            pass
        _log("internal_error; radio off")
        return EXIT_INTERNAL
    finally:
        ctx.close()


def run_radio_off(sources: Sources | None = None, system: System | None = None) -> int:
    """ExecStop: radio off through NetworkManager, so it persists ``false``.

    After a clean off, this boot's verified country is again the radio's
    state: an ``enabled`` record returns to ``country_verified``, so a
    NetworkManager restart within the same boot re-runs §16.4 in full
    (re-verify, enable, re-verify). Anything else is left as it is.
    """
    sources = sources or Sources()
    system = system or System()
    rc = _radio_off(sources, system)
    boot_id = read_boot_id(sources)
    if rc != 0 or boot_id is None:
        _log("radio off requested; record unchanged")
        return EXIT_OK
    try:
        ctx = _open_context(sources, system, boot_id)
    except Exception:
        return EXIT_OK
    try:
        record = _current_radio_status(ctx)
        if record is not None and record["state"] == "enabled":
            ctx.write_radio_status("country_verified", "none")
        _log("radio off")
        return EXIT_OK
    except Exception:
        _log("radio off; record unchanged")
        return EXIT_OK
    finally:
        ctx.close()


def run_rfkill_saved_block(sources: Sources | None = None, system: System | None = None) -> int:
    """ExecStartPre of systemd-rfkill.service, by NodeGarden's drop-in (§16.2.4).

    Exits 0 only once every saved wlan state is proven blocked. Any refusal or
    I/O failure exits non-zero, and systemd then does not run systemd-rfkill
    for that start, so no saved state is restored. Nothing else depends on
    systemd-rfkill: Ethernet, NetworkManager and the importer still start,
    and the kernel's default block and the importer's fence (§16.3 I1) hold.
    """
    sources = sources or Sources()
    system = system or System()
    try:
        kept, replaced = block_saved_wlan_states(sources, system)
    except OwnerError as error:
        _log(f"REFUSED saved wlan rfkill state not proven blocked: {error}")
        return EXIT_INTERNAL
    except OSError as error:
        _log(f"REFUSED saved wlan rfkill state not proven blocked: {errno.errorcode.get(error.errno, 'OSError')}")
        return EXIT_INTERNAL
    except Exception as error:
        _log(f"REFUSED saved wlan rfkill state not proven blocked: {type(error).__name__}")
        return EXIT_INTERNAL
    _log(f"saved wlan rfkill state blocked: kept={kept} replaced={replaced}")
    return EXIT_OK


COMMANDS = {
    "rfkill-saved-block": run_rfkill_saved_block,
    "import": run_import,
    "radio-on": run_radio_on,
    "radio-off": run_radio_off,
}


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in COMMANDS:
        _log("REFUSED: exactly one of rfkill-saved-block, import, radio-on, radio-off")
        return EXIT_USAGE
    return COMMANDS[argv[1]]()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
