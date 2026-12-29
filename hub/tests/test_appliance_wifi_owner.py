"""D4.5.2a-3 — the Wi-Fi provisioning importer and the radio owner.

Authority: docs/distribution/APPLIANCE_WIFI_ONBOARDING.md §15-§18. Tests run
the real ``scripts/appliance/wifi/wifi_owner.py`` against a fixture root.
The kernel (rfkill, the regulatory domain), NetworkManager and systemd are a
simulated, recorded boundary. A Trixie integration check reads vendor-unit
text; nothing here changes the host's networking, radio or units.
"""

from __future__ import annotations

import base64
import dataclasses
import importlib.util
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
WIFI_DIR = REPO_ROOT / "scripts/appliance/wifi"
OWNER_PATH = WIFI_DIR / "wifi_owner.py"
CODEC_PATH = REPO_ROOT / "scripts/appliance/provisioning/wifi_provision.py"
IMPORT_UNIT = WIFI_DIR / "nodegarden-wifi-import.service"
RADIO_UNIT = WIFI_DIR / "nodegarden-wifi-radio.service"
GATE_DROPIN = WIFI_DIR / "nodegarden-wifi-gate.conf"
SAVED_DROPIN = WIFI_DIR / "nodegarden-wifi-rfkill-saved.conf"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


wo = _load("appliance_wifi_owner", OWNER_PATH)
wp = _load("appliance_wifi_provision_owner_tests", CODEC_PATH)

BOOT_A = "11111111-1111-4111-8111-111111111111"
BOOT_B = "22222222-2222-4222-8222-222222222222"
BOOT_C = "33333333-3333-4333-8333-333333333333"
UUID_1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
UUID_2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
PRIOR_UUID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
UTC = "2026-10-05T12:00:00Z"

# Qualification-style canaries (§21 G3): an SSID with a space and `;`, and a
# PSK with leading/trailing spaces, `\` and `#`.
SSID_CANARY = b"NG canary;SSID"
PSK_CANARY = b" NG\\canary#PSK 9x "
SECRETS = (
    SSID_CANARY, PSK_CANARY,
    base64.b64encode(SSID_CANARY), base64.b64encode(PSK_CANARY),
    b"NGcanaryPSK", b"canary#PSK",
)

ARTIFACT = "nodegarden-wifi-provision"
STAGING = "nodegarden-wifi-provision.partial"
APPLEDOUBLE = ("._nodegarden-wifi-provision", "._nodegarden-wifi-provision.partial")


class PowerLoss(BaseException):
    """The process stops dead at a fault point: nothing after it runs."""


def artifact(country: str = "DE", ssid: bytes = SSID_CANARY, psk: bytes = PSK_CANARY) -> bytes:
    return wp.encode(wp.WifiProvision(country=country, ssid=ssid, psk=psk))


def gkeyfile_value(raw: bytes) -> bytes:
    """What GKeyFile returns for a string value: trimmed, then unescaped."""
    raw = raw.strip(b" \t")
    out, i = bytearray(), 0
    while i < len(raw):
        if raw[i:i + 1] == b"\\":
            nxt = raw[i + 1:i + 2]
            out += {b"s": b" ", b"n": b"\n", b"t": b"\t", b"r": b"\r", b"\\": b"\\"}[nxt]
            i += 2
        else:
            out += raw[i:i + 1]
            i += 1
    return bytes(out)


class Machine:
    """A fixture Pi: boot FAT, rootfs paths, and a simulated kernel/NM/systemd."""

    def __init__(self, tmp_path: Path):
        self.root = root = tmp_path / "pi"
        self.boot = root / "boot/firmware"
        self.boot.mkdir(parents=True)
        self.boot.chmod(0o700)
        self.connections = root / "etc/NetworkManager/system-connections"
        self.connections.mkdir(parents=True)
        self.connections.chmod(0o755)  # as the image ships it
        nm_dir = root / "var/lib/NetworkManager"
        nm_dir.mkdir(parents=True)
        nm_dir.chmod(0o700)
        self.nm_state = nm_dir / "NetworkManager.state"
        self.nm_state.write_bytes(b"[main]\nWirelessEnabled=false\n")
        self.nm_state.chmod(0o644)
        (root / "run").mkdir()
        self.rfkill_class = root / "sys/class/rfkill"
        self.rfkill_class.mkdir(parents=True)
        (root / "proc").mkdir()
        self.boot_id_file = root / "proc/boot_id"
        self.mountinfo = root / "proc/mountinfo"
        self.state_dir = root / "var/lib/nodegarden-appliance/wifi"
        self.run_dir = root / "run/nodegarden-appliance/wifi"
        self.keyfile = self.connections / "nodegarden-wifi.nmconnection"
        self.sources = wo.Sources(
            boot_fat=str(self.boot), mountinfo=str(self.mountinfo), boot_id=str(self.boot_id_file),
            nm_state=str(self.nm_state), connections=str(self.connections),
            state_parent=str(root / "var/lib/nodegarden-appliance"),
            run_parent=str(root / "run/nodegarden-appliance"),
            rfkill_class=str(self.rfkill_class),
            owner_uid=os.geteuid(), owner_gid=os.getegid(),
        )
        self.write_mountinfo()
        # The simulated world.
        self.clock = 1000.0
        self.calls: list[list[str]] = []
        self.accepted = {"DE", "FR", "NL", "US"}
        self.global_cc = "00"
        self.nm_unit = "inactive"
        self.systemctl_rc = 0
        self.nm_running = True
        self.radio_on = False
        self.nmcli_on_rc = 0
        self.drift_on_enable: str | None = None
        self.device_after = 0.0
        self.no_device = False
        self.restores = 0
        self.pending_restore = False
        self.always_unblock = False
        self.rfkill_busy_until = 0.0
        self.syncfs_calls = 0
        self.fault_at: str | None = None
        self.fault_exc: type[BaseException] = PowerLoss
        self.points: list[str] = []
        # Side effects a test injects at exactly one fault point.
        self.hooks: dict[str, object] = {}
        self.uuids = [UUID_1, UUID_2]
        self.reboot(BOOT_A)

    # ── fixture state ──
    def write_mountinfo(self, fstype: str = "vfat", options: str | None = None,
                        mountpoint: str | None = None, device: tuple[int, int] | None = None):
        dev = os.stat(self.boot).st_dev
        major, minor = device or (os.major(dev), os.minor(dev))
        options = options or "rw,fmask=0177,dmask=0077,allow_utime=0022,codepage=437,iocharset=ascii,shortname=mixed,errors=remount-ro"
        mountpoint = mountpoint or str(self.boot)
        self.mountinfo.write_text(
            f"25 1 179:2 / / rw,noatime shared:1 - ext4 /dev/mmcblk0p2 rw\n"
            f"36 25 {major}:{minor} / {mountpoint} rw,relatime shared:7 - {fstype} /dev/mmcblk0p1 {options}\n"
        )

    def reboot(self, boot_id: str):
        self.boot_id_file.write_text(boot_id + "\n")
        shutil.rmtree(self.root / "run", ignore_errors=True)
        (self.root / "run").mkdir()
        shutil.rmtree(self.rfkill_class, ignore_errors=True)
        self.rfkill_class.mkdir(parents=True)
        bluetooth = self.rfkill_class / "rfkill1"
        bluetooth.mkdir()
        (bluetooth / "type").write_text("bluetooth\n")
        (bluetooth / "soft").write_text("0\n")
        self.global_cc = "00"  # the country does not persist across boots
        self.radio_on = False
        self.nm_unit = "inactive"
        self.boot_start = self.clock
        self.device_present = False
        self.maybe_device()

    def maybe_device(self):
        if self.no_device or self.device_present:
            return
        if self.clock - self.boot_start >= self.device_after:
            device = self.rfkill_class / "rfkill0"
            device.mkdir()
            (device / "type").write_text("wlan\n")
            (device / "soft").write_text("1\n")  # rfkill default_state=0
            self.device_present = True

    def soft(self) -> str | None:
        path = self.rfkill_class / "rfkill0/soft"
        return path.read_text().strip() if path.exists() else None

    def set_soft(self, value: str):
        path = self.rfkill_class / "rfkill0/soft"
        if path.exists():
            path.write_text(value + "\n")

    # ── the simulated boundary ──
    def run(self, argv: list[str], timeout: float) -> tuple[int, bytes]:
        self.calls.append(list(argv))
        s = self.sources
        if argv[:3] == [s.iw, "reg", "set"] and len(argv) == 4:
            if argv[3] in self.accepted:
                self.global_cc = argv[3]
            return 0, b""
        if argv == [s.iw, "reg", "get"]:
            return 0, (
                f"global\ncountry {self.global_cc}: DFS-ETSI\n"
                "\t(2400 - 2483 @ 40), (N/A, 20), (N/A)\n\n"
                "phy#0\ncountry 99: DFS-UNSET\n\t(2402 - 2482 @ 40), (6, 20), (N/A)\n"
            ).encode()
        if argv == [s.rfkill, "block", "wlan"]:
            self.set_soft("1")
            if self.restores and self.device_present:
                self.pending_restore = True
            return 0, b""
        if argv[:2] == [s.systemctl, "show"]:
            if argv[-1] == "NetworkManager.service":
                return self.systemctl_rc, self.nm_unit.encode() + b"\n"
            if argv[-1] == "systemd-rfkill.service":
                busy = self.clock < self.rfkill_busy_until
                return 0, b"active\n" if busy else b"inactive\n"
        if argv == [s.nmcli, "-t", "-f", "RUNNING", "general"]:
            return (0, b"running\n") if self.nm_running else (8, b"")
        if argv == [s.nmcli, "radio", "wifi", "on"]:
            if self.nmcli_on_rc:
                return self.nmcli_on_rc, b""
            self.radio_on = True
            self.set_soft("0")  # NetworkManager unblocks when it enables (Q5)
            if self.drift_on_enable:
                self.global_cc = self.drift_on_enable
            return 0, b""
        if argv == [s.nmcli, "radio", "wifi", "off"]:
            if not self.nm_running:
                return 8, b""
            self.radio_on = False
            return 0, b""
        raise AssertionError(f"unexpected command: {argv}")

    def sleep(self, seconds: float):
        self.clock += seconds
        self.maybe_device()
        if self.pending_restore:
            # systemd-rfkill processes the device and restores a saved
            # unblocked state after our block.
            self.set_soft("0")
            self.pending_restore = False
            self.restores -= 1
        if self.always_unblock:
            self.set_soft("0")

    def fault(self, point: str):
        self.points.append(point)
        hook = self.hooks.pop(point, None)
        if hook is not None:
            hook()
        if point == self.fault_at:
            self.fault_at = None
            if self.fault_exc is OSError:
                raise OSError(5, "injected I/O error")
            raise self.fault_exc(point)

    def syncfs(self, fd: int):
        self.syncfs_calls += 1

    def new_uuid(self) -> str:
        return self.uuids.pop(0)

    @property
    def system(self):
        return wo.System(
            run=self.run, monotonic=lambda: self.clock, sleep=self.sleep, syncfs=self.syncfs,
            utc=lambda: UTC, new_uuid=self.new_uuid, fault=self.fault,
        )

    # ── actions ──
    def put(self, data: bytes, name: str = ARTIFACT, mode: int = 0o600) -> Path:
        path = self.boot / name
        path.write_bytes(data)
        path.chmod(mode)
        return path

    def run_import(self) -> int:
        return wo.run_import(self.sources, self.system)

    def radio_on_unit(self) -> int:
        self.nm_unit = "active"
        return wo.run_radio_on(self.sources, self.system)

    def radio_off_unit(self) -> int:
        return wo.run_radio_off(self.sources, self.system)

    def nm_may_start(self) -> bool:
        """NetworkManager's start conditions from the shipped drop-in, as
        systemd evaluates them when the start job runs: every
        ConditionPathExists= holds, `!` negating, paths on this Pi."""
        return all(os.path.exists(self.root / path.lstrip("/")) != negated
                   for negated, path in gate_conditions())

    def boot_transaction(self) -> int:
        """The importer, then NetworkManager only if its gate lets it start,
        then the radio unit only if NetworkManager runs (``Requisite=``)."""
        rc = self.run_import()
        self.nm_started = self.nm_may_start()
        if self.nm_started:
            self.radio_on_unit()
        return rc

    def record(self, path: Path) -> dict[str, str]:
        return dict(line.split("=", 1) for line in path.read_text().splitlines())

    @property
    def import_status(self) -> dict[str, str]:
        return self.record(self.state_dir / "import-status")

    @property
    def radio_status(self) -> dict[str, str]:
        return self.record(self.run_dir / "radio-status")

    @property
    def intent(self) -> bytes:
        return (self.state_dir / "country").read_bytes()

    def fat_names(self) -> list[str]:
        return sorted(p.name for p in self.boot.iterdir())

    def commands(self, program: str) -> list[list[str]]:
        return [c[1:] for c in self.calls if c[0] == program]

    def all_bytes(self) -> list[tuple[Path, bytes]]:
        out = []
        for path in sorted(self.root.rglob("*")):
            if path.is_file() and not path.is_symlink():
                out.append((path, path.read_bytes()))
        return out


@pytest.fixture
def pi(tmp_path):
    return Machine(tmp_path)


def gate_conditions() -> list[tuple[bool, str]]:
    """(negated, path) for each ConditionPathExists= of the shipped drop-in."""
    return [(value.startswith("!"), value.lstrip("!"))
            for value in _directives(GATE_DROPIN)["[Unit]ConditionPathExists"]]


def keyfile_for(ssid: bytes, psk_escaped: bytes, connection_uuid: str) -> bytes:
    ssid_list = "".join(f"{b};" for b in ssid).encode()
    return (
        b"[connection]\nid=nodegarden-wifi\nuuid=" + connection_uuid.encode() + b"\n"
        b"type=wifi\ninterface-name=wlan0\nautoconnect=true\npermissions=\n\n"
        b"[wifi]\nmode=infrastructure\nssid=" + ssid_list + b"\nhidden=false\n\n"
        b"[wifi-security]\nkey-mgmt=wpa-psk\npsk=" + psk_escaped + b"\npsk-flags=0\n\n"
        b"[ipv4]\nmethod=auto\n\n[ipv6]\nmethod=auto\n"
    )


CANARY_KEYFILE = keyfile_for(SSID_CANARY, rb"\sNG\\canary#PSK\s9x\s", UUID_1)


def _seed_prior_profile(pi: Machine, country: str = "NL") -> bytes:
    prior = keyfile_for(b"Prior-Net", b"prior-passphrase", PRIOR_UUID)
    pi.keyfile.write_bytes(prior)
    pi.keyfile.chmod(0o600)
    pi.state_dir.mkdir(parents=True, exist_ok=True)
    pi.state_dir.parent.chmod(0o755)
    pi.state_dir.chmod(0o700)
    (pi.state_dir / "country").write_bytes(
        f"schema=nodegarden-wifi-country/1\ncountry={country}\n".encode()
    )
    (pi.state_dir / "country").chmod(0o600)
    return prior


# ── 1. valid import, end to end ────────────────────────────────


def test_valid_artifact_is_imported_country_verified_and_scrubbed(pi):
    pi.put(artifact())
    assert pi.run_import() == 0

    assert pi.keyfile.read_bytes() == CANARY_KEYFILE
    assert pi.intent == b"schema=nodegarden-wifi-country/1\ncountry=DE\n"
    assert pi.import_status == {
        "schema": "nodegarden-wifi-import-status/1", "boot_id": BOOT_A, "utc": UTC,
        "outcome": "imported", "reason": "none", "codec_reason": "none", "scrub": "done",
    }
    assert pi.radio_status == {
        "schema": "nodegarden-wifi-radio-status/1", "boot_id": BOOT_A, "utc": UTC,
        "state": "country_verified", "reason": "none",
    }
    assert pi.fat_names() == []
    assert not (pi.state_dir / "journal").exists()
    assert pi.global_cc == "DE"
    assert pi.soft() == "1", "the importer never enables RF"
    assert pi.syncfs_calls == 1
    # Country set (T3), then re-set and verified on the committed intent (I3).
    assert [c for c in pi.commands(pi.sources.iw) if c[1] == "set"] == [
        ["reg", "set", "DE"], ["reg", "set", "DE"],
    ]
    assert not pi.radio_on


def test_import_then_post_nm_enable(pi):
    pi.put(artifact())
    pi.run_import()
    assert pi.radio_on_unit() == 0
    assert pi.radio_on and pi.radio_status["state"] == "enabled"
    assert pi.radio_status["reason"] == "none"
    assert pi.global_cc == "DE"


# ── 2-5. the keyfile contract ──────────────────────────────────


def test_replacement_keeps_the_existing_uuid(pi):
    _seed_prior_profile(pi)
    pi.put(artifact())
    pi.run_import()
    assert pi.keyfile.read_bytes() == keyfile_for(SSID_CANARY, rb"\sNG\\canary#PSK\s9x\s", PRIOR_UUID)
    assert pi.uuids == [UUID_1, UUID_2], "no new UUID is drawn when one is kept"


def test_an_invalid_existing_uuid_is_replaced_by_a_fresh_one(pi):
    _seed_prior_profile(pi)
    pi.keyfile.write_bytes(pi.keyfile.read_bytes().replace(PRIOR_UUID.encode(), b"not-a-uuid"))
    pi.put(artifact())
    pi.run_import()
    assert f"uuid={UUID_1}\n".encode() in pi.keyfile.read_bytes()


@pytest.mark.parametrize("ssid,expected", [
    (b"A B;\x00\xff", b"ssid=65;32;66;59;0;255;\n"),
    (bytes(range(32)), b"ssid=" + "".join(f"{b};" for b in range(32)).encode() + b"\n"),
    ("Café".encode(), b"ssid=67;97;102;195;169;\n"),
    (b"\xff" * 32, b"ssid=" + b"255;" * 32 + b"\n"),
])
def test_ssid_octets_are_written_exactly_as_a_decimal_byte_list(pi, ssid, expected):
    pi.put(artifact(ssid=ssid))
    pi.run_import()
    data = pi.keyfile.read_bytes()
    assert expected in data
    line = next(l for l in data.split(b"\n") if l.startswith(b"ssid="))
    assert bytes(int(v) for v in line[5:].split(b";")[:-1]) == ssid
    assert b"hidden=false\n" in data


@pytest.mark.parametrize("psk,escaped", [
    (PSK_CANARY, rb"\sNG\\canary#PSK\s9x\s"),
    (b"plain-passphrase", b"plain-passphrase"),
    (b"\\\\  \\sXYZW", rb"\\\\\s\s\\sXYZW"),
    (b"semi;colon=equals[x]", b"semi;colon=equals[x]"),
    (b"0123456789abcdefABCDEF0123456789abcdefABCDEF0123456789abcdef0123",
     b"0123456789abcdefABCDEF0123456789abcdefABCDEF0123456789abcdef0123"),
])
def test_psk_is_keyfile_escaped_and_round_trips_through_gkeyfile_rules(pi, psk, escaped):
    pi.put(artifact(psk=psk))
    pi.run_import()
    line = next(l for l in pi.keyfile.read_bytes().split(b"\n") if l.startswith(b"psk="))
    assert line == b"psk=" + escaped
    assert gkeyfile_value(line[4:]) == psk


def test_keyfile_mode_and_owner_contract(pi):
    pi.put(artifact())
    pi.run_import()
    info = pi.keyfile.lstat()
    assert stat.S_ISREG(info.st_mode)
    assert stat.S_IMODE(info.st_mode) == 0o600
    assert (info.st_uid, info.st_gid) == (pi.sources.owner_uid, pi.sources.owner_gid)
    # The product owner is root:root; only the fixture overrides it.
    assert (wo.Sources().owner_uid, wo.Sources().owner_gid) == (0, 0)
    assert wo.KEYFILE_MODE == 0o600
    assert sorted(p.name for p in pi.connections.iterdir()) == ["nodegarden-wifi.nmconnection"]
    # The image ships system-connections root:root 0700; a looser one (the
    # fixture starts at upstream's 0755) is narrowed before the commit.
    info = pi.connections.lstat()
    assert stat.S_IMODE(info.st_mode) == wo.CONNECTIONS_DIR_MODE == 0o700
    assert (info.st_uid, info.st_gid) == (pi.sources.owner_uid, pi.sources.owner_gid)
    for path in (pi.state_dir, pi.run_dir):
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
    for path in (pi.state_dir / "country", pi.state_dir / "import-status", pi.run_dir / "radio-status"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_other_profiles_are_never_touched(pi):
    other = pi.connections / "Wired connection 1.nmconnection"
    other.write_bytes(b"[connection]\nid=Wired\n")
    other.chmod(0o600)
    pi.put(artifact())
    pi.run_import()
    assert other.read_bytes() == b"[connection]\nid=Wired\n"


KEYFILE_TEMP = ".nodegarden-wifi.nmconnection.tmp"


@pytest.mark.parametrize("point", ["keyfile.fsync", "intent.create", "intent.rename", "keyfile.rename"])
def test_the_keyfile_is_staged_outside_any_directory_networkmanager_scans(pi, point):
    prior = _seed_prior_profile(pi)
    new = keyfile_for(SSID_CANARY, rb"\sNG\\canary#PSK\s9x\s", PRIOR_UUID)
    pi.put(artifact())
    pi.fault_at = point
    with pytest.raises(PowerLoss):
        pi.run_import()
    # Staged: in the root-only Wi-Fi state directory, 0600, complete.
    assert wo.KEYFILE_TEMP == KEYFILE_TEMP
    temp = pi.state_dir / KEYFILE_TEMP
    info = temp.lstat()
    assert stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
    assert (info.st_uid, info.st_gid) == (pi.sources.owner_uid, pi.sources.owner_gid)
    assert stat.S_IMODE(pi.state_dir.stat().st_mode) == 0o700
    assert temp.read_bytes() == new
    assert temp.stat().st_dev == pi.connections.stat().st_dev, "the keyfile's own filesystem"
    # NetworkManager's directory never holds anything but the real keyfile.
    assert sorted(p.name for p in pi.connections.iterdir()) == ["nodegarden-wifi.nmconnection"]
    assert pi.keyfile.read_bytes() == prior
    # The next I0 deletes the stale staging file, and the redo commits.
    pi.reboot(BOOT_B)
    pi.run_import()
    assert pi.keyfile.read_bytes() == new
    assert not temp.exists()


def test_the_committed_keyfile_is_the_staged_inode(pi):
    inodes = {}
    pi.hooks["keyfile.rename"] = lambda: inodes.update(temp=(pi.state_dir / KEYFILE_TEMP).stat().st_ino)
    pi.put(artifact())
    pi.run_import()
    assert pi.keyfile.stat().st_ino == inodes["temp"], "one atomic rename, no copy"
    assert not (pi.state_dir / KEYFILE_TEMP).exists()
    assert sorted(p.name for p in pi.state_dir.iterdir()) == ["country", "import-status"]


def test_keyfile_staging_is_exclusive_and_never_follows_a_planted_name(pi):
    prior = _seed_prior_profile(pi)
    target = pi.root / "elsewhere"
    target.write_bytes(b"untouched\n")
    # Something plants the staging name between I0's sweep and the create.
    pi.hooks["keyfile.create"] = lambda: (pi.state_dir / KEYFILE_TEMP).symlink_to(target)
    pi.put(artifact())
    assert pi.run_import() == 0
    _assert_prior_kept(pi, prior)
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("refused", "commit_failed")
    assert target.read_bytes() == b"untouched\n", "O_EXCL|O_NOFOLLOW: never written through"
    assert sorted(p.name for p in pi.connections.iterdir()) == ["nodegarden-wifi.nmconnection"]


def test_a_staging_directory_on_another_filesystem_is_refused_before_staging(pi, monkeypatch):
    prior = _seed_prior_profile(pi)
    monkeypatch.setattr(wo, "_same_filesystem", lambda a, b: False)
    pi.put(artifact())
    assert pi.run_import() == 0
    _assert_prior_kept(pi, prior)
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("refused", "commit_failed")
    assert not any(p.startswith(("keyfile.", "intent.")) for p in pi.points)
    assert not (pi.state_dir / KEYFILE_TEMP).exists()


@pytest.mark.parametrize("mode", [0o755, 0o750, 0o711, 0o700])
def test_the_connections_directory_is_narrowed_to_0700_never_widened(pi, mode):
    pi.connections.chmod(mode)
    pi.put(artifact())
    pi.run_import()
    assert pi.import_status["outcome"] == "imported"
    assert stat.S_IMODE(pi.connections.stat().st_mode) == 0o700


@pytest.mark.parametrize("mode", [0o775, 0o757, 0o777])
def test_a_writable_connections_directory_is_untrusted_and_left_alone(pi, mode):
    prior = _seed_prior_profile(pi)
    pi.connections.chmod(mode)
    pi.put(artifact())
    assert pi.run_import() == 0
    _assert_prior_kept(pi, prior)
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("refused", "commit_failed")
    assert stat.S_IMODE(pi.connections.stat().st_mode) == mode
    pi.connections.chmod(0o755)


def test_a_symlinked_connections_directory_is_never_followed(pi):
    real = pi.root / "elsewhere-connections"
    real.mkdir(mode=0o755)
    pi.connections.rmdir()
    pi.connections.symlink_to(real)
    pi.put(artifact())
    assert pi.run_import() == 0
    assert pi.import_status["reason"] == "commit_failed"
    assert list(real.iterdir()) == [] and stat.S_IMODE(real.stat().st_mode) == 0o755


def test_a_missing_connections_directory_is_created_0700(pi):
    pi.connections.rmdir()
    pi.put(artifact())
    pi.run_import()
    assert stat.S_IMODE(pi.connections.stat().st_mode) == 0o700
    assert pi.keyfile.read_bytes() == CANARY_KEYFILE


def test_a_boot_without_a_commit_never_touches_the_connections_directory(pi):
    _seed_prior_profile(pi)
    inode, mode = pi.connections.stat().st_ino, stat.S_IMODE(pi.connections.stat().st_mode)
    for boot in (BOOT_B, BOOT_C):
        pi.reboot(boot)
        pi.run_import()
        assert pi.radio_status["state"] == "country_verified"
    assert (pi.connections.stat().st_ino, stat.S_IMODE(pi.connections.stat().st_mode)) == (inode, mode)


# ── 6-10. refusals keep the prior profile ──────────────────────


def _assert_prior_kept(pi: Machine, prior: bytes, country: str = "NL"):
    assert pi.keyfile.read_bytes() == prior
    assert pi.intent == f"schema=nodegarden-wifi-country/1\ncountry={country}\n".encode()


@pytest.mark.parametrize("data,codec_reason", [
    (artifact()[:-1], "unterminated"),                      # truncated: no final LF
    (artifact()[: len(artifact()) // 2], "unterminated"),   # cut mid-line
    (b"schema=nodegarden-wifi-provision/2\n", "unsupported_schema"),
    (artifact().replace(b"security=wpa-psk", b"security=sae"), "unsupported_security"),
    (artifact() + b"hidden=true\n", "unknown_key"),
    (b"\x00" * 119 + b"\n", "control_byte"),               # a torn scrub
    (b"", "empty"),
])
def test_invalid_or_truncated_artifact_is_refused_prior_kept_and_scrubbed(pi, data, codec_reason):
    prior = _seed_prior_profile(pi)
    pi.put(data)
    assert pi.run_import() == 0
    _assert_prior_kept(pi, prior)
    status = pi.import_status
    assert (status["outcome"], status["reason"], status["codec_reason"], status["scrub"]) == (
        "refused", "invalid_artifact", codec_reason, "done",
    )
    assert pi.fat_names() == []
    # The prior profile still works under its prior country.
    assert pi.radio_status["state"] == "country_verified"
    assert pi.global_cc == "NL"


def test_oversize_artifact_is_refused_after_one_bounded_read(pi):
    prior = _seed_prior_profile(pi)
    pi.put(artifact() + b"x" * (1024 * 1024))
    pi.run_import()
    _assert_prior_kept(pi, prior)
    assert (pi.import_status["reason"], pi.import_status["codec_reason"]) == ("invalid_artifact", "oversize")
    assert pi.fat_names() == []


def test_exactly_4096_bytes_is_read_whole(pi):
    # One byte under the bound plus the read limit: framing is what refuses.
    data = artifact()
    data = data + b"x" * (4096 - len(data))
    pi.put(data)
    pi.run_import()
    assert pi.import_status["codec_reason"] in wp.REASONS
    assert pi.import_status["codec_reason"] != "oversize"


def test_symlink_artifact_is_refused_never_followed_and_removed(pi):
    prior = _seed_prior_profile(pi)
    target = pi.root / "elsewhere"
    target.write_bytes(artifact())
    (pi.boot / ARTIFACT).symlink_to(target)
    pi.run_import()
    _assert_prior_kept(pi, prior)
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("refused", "artifact_unreadable")
    assert target.read_bytes() == artifact(), "the link target is never read or overwritten"
    assert pi.fat_names() == []


def test_fifo_artifact_is_refused_without_blocking(pi):
    prior = _seed_prior_profile(pi)
    os.mkfifo(pi.boot / ARTIFACT, 0o600)
    pi.run_import()
    _assert_prior_kept(pi, prior)
    assert pi.import_status["reason"] == "artifact_unreadable"
    assert pi.fat_names() == []


def test_directory_artifact_is_refused_and_its_scrub_fails(pi):
    prior = _seed_prior_profile(pi)
    (pi.boot / ARTIFACT).mkdir(mode=0o700)
    pi.run_import()
    _assert_prior_kept(pi, prior)
    assert (pi.import_status["reason"], pi.import_status["scrub"]) == ("artifact_unreadable", "failed")
    assert (pi.state_dir / "journal").exists(), "a failed scrub is retried every boot"


def test_partial_is_never_imported_even_when_canonical(pi):
    pi.put(artifact(), name=STAGING)
    pi.run_import()
    assert not pi.keyfile.exists()
    assert not (pi.state_dir / "country").exists()
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("refused", "partial_artifact")
    assert pi.fat_names() == []
    assert pi.radio_status == {**pi.radio_status, "state": "blocked", "reason": "no_profile"}
    assert [c for c in pi.commands(pi.sources.iw) if c[1] == "set"] == []


def test_partial_alone_does_not_mutate_the_current_profile(pi):
    prior = _seed_prior_profile(pi)
    pi.put(artifact(ssid=b"other"), name=STAGING)
    pi.run_import()
    _assert_prior_kept(pi, prior)
    assert pi.fat_names() == []


def test_artifact_and_residue_are_handled_together(pi):
    pi.put(artifact())
    pi.put(b"half a credential", name=STAGING)
    for name in APPLEDOUBLE:
        pi.put(b"\x00\x05\x16\x07 resource fork", name=name)
    pi.run_import()
    assert pi.import_status["outcome"] == "imported"
    assert pi.fat_names() == []


@pytest.mark.parametrize("data,fault,outcome,reason", [
    (artifact(), None, "imported", "none"),
    (artifact()[:-1], None, "refused", "invalid_artifact"),
    (artifact(country="ZZ"), None, "refused", "country_rejected"),
    (artifact(), "keyfile.rename", "refused", "commit_failed"),
])
def test_every_classified_handling_scrubs_all_four_fat_names(pi, data, fault, outcome, reason):
    pi.put(data)
    pi.put(b"half a credential", name=STAGING)
    for name in APPLEDOUBLE:
        pi.put(b"\x00\x05\x16\x07 resource fork", name=name)
    if fault:
        pi.fault_at, pi.fault_exc = fault, OSError
    assert pi.run_import() == 0
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == (outcome, reason)
    assert pi.import_status["scrub"] == "done"
    assert pi.fat_names() == []


def test_appledouble_residue_alone_is_scrubbed_never_read(pi):
    for name in APPLEDOUBLE:
        pi.put(artifact(), name=name)
    pi.run_import()
    assert not pi.keyfile.exists()
    assert pi.import_status["reason"] == "partial_artifact"
    assert pi.fat_names() == []


def test_unrelated_fat_files_are_never_touched(pi):
    for name in ("config.txt", "cmdline.txt", "nodegarden-boot.id", "NODEGARDEN-WIFI-PROVISION.BAK"):
        pi.put(b"keep\n", name=name)
    pi.put(artifact())
    pi.run_import()
    assert pi.fat_names() == sorted(["config.txt", "cmdline.txt", "nodegarden-boot.id",
                                     "NODEGARDEN-WIFI-PROVISION.BAK"])


# ── 11-12. logical scrub ───────────────────────────────────────


@pytest.mark.parametrize("name", [ARTIFACT, STAGING, *APPLEDOUBLE])
def test_scrub_overwrites_full_length_with_zeros_before_unlink(pi, name):
    data = artifact()
    pi.put(data, name=name)
    pi.fault_at = "scrub.unlink"
    with pytest.raises(PowerLoss):
        pi.run_import()
    assert (pi.boot / name).read_bytes() == bytes(len(data))
    # A torn scrub can never parse as a credential (§17.1).
    with pytest.raises(wp.ProvisionError):
        wp.parse((pi.boot / name).read_bytes())


def test_scrub_order_is_overwrite_fsync_unlink_dirsync_syncfs(pi):
    pi.put(artifact())
    pi.run_import()
    scrub = [p for p in pi.points if p.startswith("scrub.")]
    assert scrub == ["scrub.overwrite", "scrub.fsync", "scrub.unlink", "scrub.dirsync"]
    assert pi.syncfs_calls == 1


def test_a_failed_scrub_is_reported_and_retried_next_boot(pi):
    pi.put(artifact())
    pi.fault_at = "scrub.unlink"
    pi.fault_exc = OSError
    pi.run_import()
    assert pi.import_status["scrub"] == "failed"
    assert pi.import_status["outcome"] == "imported"
    assert (pi.state_dir / "journal").exists()
    assert pi.fat_names() == [ARTIFACT]
    assert (pi.boot / ARTIFACT).read_bytes() == bytes(len(artifact()))

    pi.reboot(BOOT_B)
    pi.run_import()
    assert pi.fat_names() == []
    assert (pi.import_status["outcome"], pi.import_status["scrub"]) == ("imported", "resumed")
    assert pi.import_status["boot_id"] == BOOT_A, "the journaled outcome stands"
    assert not (pi.state_dir / "journal").exists()
    assert pi.keyfile.read_bytes() == CANARY_KEYFILE


# ── 13-14. no secret anywhere but the keyfile ──────────────────


def test_no_ssid_psk_or_artifact_form_outside_the_keyfile(pi, capfd):
    _seed_prior_profile(pi)
    pi.put(artifact())
    pi.run_import()
    pi.radio_on_unit()
    pi.radio_off_unit()
    # A refused one too.
    pi.reboot(BOOT_B)
    pi.put(artifact()[:-1])
    pi.run_import()

    for path, data in pi.all_bytes():
        if path == pi.keyfile:
            continue
        for secret in SECRETS:
            assert secret not in data, (path, secret)
    keyfile = pi.keyfile.read_bytes()
    assert rb"\sNG\\canary#PSK\s9x\s" in keyfile

    for argv in pi.calls:
        joined = "\0".join(argv).encode()
        for secret in SECRETS:
            assert secret not in joined, argv
    assert all(c in (["reg", "get"], ["reg", "set", "DE"], ["reg", "set", "NL"])
               for c in pi.commands(pi.sources.iw))

    out, err = capfd.readouterr()
    for secret in SECRETS:
        assert secret.decode("latin-1") not in out + err
    for line in err.splitlines():
        assert re.fullmatch(r"nodegarden-wifi: [a-z_=. ;,0-9-]+", line), line


def test_status_records_carry_reason_codes_only(pi):
    pi.put(artifact())
    pi.run_import()
    for path, keys in ((pi.state_dir / "import-status", wo.IMPORT_STATUS_KEYS),
                       (pi.run_dir / "radio-status", wo.RADIO_STATUS_KEYS)):
        record = pi.record(path)
        assert tuple(record) == keys
        assert "country" not in record and "ssid" not in record and "psk" not in record
        assert "DE" not in path.read_text()


# ── 15. NetworkManager.state, surgically ───────────────────────


NM_FULL_TRUE = (
    b"# managed by NetworkManager\n"
    b"[main]\nNetworkingEnabled=true\nWirelessEnabled=true\nWWANEnabled=true\n\n"
    b"[other]\nWirelessEnabled=true\n"
)


@pytest.mark.parametrize("before,after", [
    (b"[main]\nWirelessEnabled=false\n", None),
    (b"[main]\nNetworkingEnabled=true\nWirelessEnabled=false\nWWANEnabled=true\n", None),
    (b"[main]\nWirelessEnabled = false \n", None),
    (NM_FULL_TRUE, NM_FULL_TRUE.replace(b"[main]\nNetworkingEnabled=true\nWirelessEnabled=true",
                                        b"[main]\nNetworkingEnabled=true\nWirelessEnabled=false")),
    (b"[main]\nWirelessEnabled = true\n", b"[main]\nWirelessEnabled =false\n"),
    (b"[main]\nWirelessEnabled=0\n", b"[main]\nWirelessEnabled=false\n"),
    (b"[main]\nNetworkingEnabled=true\nWWANEnabled=true\n\n[x]\nk=v\n",
     b"[main]\nNetworkingEnabled=true\nWWANEnabled=true\nWirelessEnabled=false\n\n[x]\nk=v\n"),
    (b"[main]\n", b"[main]\nWirelessEnabled=false\n"),
    (b"[main]\nNetworkingEnabled=true", b"[main]\nNetworkingEnabled=true\nWirelessEnabled=false\n"),
    (b"# only a comment\n[device]\nwifi.scan=1\n",
     b"# only a comment\n[device]\nwifi.scan=1\n[main]\nWirelessEnabled=false\n"),
    (b"", b"[main]\nWirelessEnabled=false\n"),
    (b"[main]\nWirelessEnabled=true\n[main]\nWirelessEnabled=false\n",
     b"[main]\nWirelessEnabled=false\n[main]\nWirelessEnabled=false\n"),
])
def test_nm_state_update_is_surgical(pi, before, after):
    pi.nm_state.write_bytes(before)
    pi.nm_state.chmod(0o640)
    inode = pi.nm_state.stat().st_ino
    pi.run_import()
    if after is None:
        assert pi.nm_state.read_bytes() == before
        assert pi.nm_state.stat().st_ino == inode, "already false: nothing is written"
        assert not any(p.startswith("nm_state.") for p in pi.points)
    else:
        assert pi.nm_state.read_bytes() == after
        assert pi.nm_state.stat().st_ino != inode, "replaced by rename"
        assert [p for p in pi.points if p.startswith("nm_state.")] == [
            "nm_state.create", "nm_state.write", "nm_state.fsync", "nm_state.rename",
            "nm_state.dirsync",
        ]
    assert stat.S_IMODE(pi.nm_state.stat().st_mode) == 0o640, "mode is preserved"
    assert pi.radio_status["reason"] != "fence_failed"
    assert sorted(p.name for p in pi.nm_state.parent.iterdir()) == ["NetworkManager.state"]


def test_absent_nm_state_is_created_minimal_0644(pi):
    pi.nm_state.unlink()
    pi.run_import()
    assert pi.nm_state.read_bytes() == b"[main]\nWirelessEnabled=false\n"
    assert stat.S_IMODE(pi.nm_state.stat().st_mode) == 0o644
    assert pi.nm_state.stat().st_uid == pi.sources.owner_uid


@pytest.mark.parametrize("garbage", [
    b"WirelessEnabled=true\n",                 # a key before any group
    b"[main\nWirelessEnabled=true\n",          # unterminated group
    b"[main]\nthis line has no separator\n",
    b"[main]\n=true\n",
    b"[main]\r\nWirelessEnabled=true\r\n",
    b"[main]\nWirelessEnabled=\xff\n",
    b"[]\nWirelessEnabled=true\n",
])
def test_unparseable_nm_state_is_never_rewritten_and_fails_closed(pi, garbage):
    _seed_prior_profile(pi)
    pi.nm_state.write_bytes(garbage)
    # NetworkManager would read its own state and could lift the block (Q4).
    assert pi.run_import() == wo.EXIT_NM_HELD
    assert not pi.nm_may_start()
    assert pi.nm_state.read_bytes() == garbage
    assert pi.radio_status["state"] == "blocked"
    assert pi.radio_status["reason"] == "fence_failed"
    assert pi.soft() == "1"
    assert pi.radio_on_unit() == 0
    assert not pi.radio_on
    assert ["radio", "wifi", "on"] not in pi.commands(pi.sources.nmcli)


def test_nm_state_symlink_is_not_followed(pi):
    target = pi.root / "elsewhere.state"
    target.write_bytes(b"[main]\nWirelessEnabled=true\n")
    pi.nm_state.unlink()
    pi.nm_state.symlink_to(target)
    pi.run_import()
    assert target.read_bytes() == b"[main]\nWirelessEnabled=true\n"
    assert pi.radio_status["reason"] == "fence_failed"


def test_surgical_function_returns_none_only_for_unparseable():
    assert wo.surgical_wireless_disabled(b"[main]\n") == b"[main]\nWirelessEnabled=false\n"
    assert wo.surgical_wireless_disabled(b"k=v\n") is None


# Deliberately nontrivial, still a valid key file: comments in several forms,
# unknown groups and keys, a locale-suffixed and a commented-out lookalike, a
# lookalike in another group, a second [main], whitespace-only and indented
# lines, values holding `=`, `;`, `#` and brackets, and no final newline.
NM_NONTRIVIAL_LINES = [
    "# NetworkManager state, hand-kept for this fixture",
    "",
    "   # an indented comment",
    "[device-wlan0]",
    "managed=true",
    "\t",
    "[main]",
    "WWANEnabled=false",
    "  NetworkingEnabled = true",
    "\tWirelessEnabled\t=  true",
    "X-Vendor-Unknown=a value; with = signs, # and [brackets]",
    "WirelessEnabled[de]=true",
    "#WirelessEnabled=true",
    "",
    "[x-vendor group]",
    "WirelessEnabled=true",
    "key with spaces = v ",
    "[main]",
    "Zeta=last-in-file",
]
NM_FIELD_LINE = NM_NONTRIVIAL_LINES.index("\tWirelessEnabled\t=  true")


def test_nm_state_surgery_preserves_every_unrelated_byte(pi):
    before = "\n".join(NM_NONTRIVIAL_LINES).encode()
    pi.nm_state.write_bytes(before)
    pi.nm_state.chmod(0o640)
    assert pi.run_import() == 0
    after_lines = pi.nm_state.read_bytes().decode().split("\n")
    expected = list(NM_NONTRIVIAL_LINES)
    expected[NM_FIELD_LINE] = "\tWirelessEnabled\t=false"
    assert after_lines == expected
    changed = [i for i, (a, b) in enumerate(zip(NM_NONTRIVIAL_LINES, after_lines)) if a != b]
    assert changed == [NM_FIELD_LINE] and len(after_lines) == len(NM_NONTRIVIAL_LINES)
    assert not pi.nm_state.read_bytes().endswith(b"\n"), "no final newline invented"
    assert stat.S_IMODE(pi.nm_state.stat().st_mode) == 0o640
    assert pi.nm_state.stat().st_uid == pi.sources.owner_uid
    assert pi.radio_status["reason"] != "fence_failed"
    # The result is a fixed point: nothing further is written.
    inode = pi.nm_state.stat().st_ino
    pi.reboot(BOOT_B)
    pi.run_import()
    assert pi.nm_state.stat().st_ino == inode
    assert wo.surgical_wireless_disabled(pi.nm_state.read_bytes()) == pi.nm_state.read_bytes()


# ── 16-18. country ─────────────────────────────────────────────


def test_country_is_set_while_rf_is_blocked_before_any_enable(pi):
    pi.put(artifact())
    pi.run_import()
    pi.radio_on_unit()
    order = [c for c in pi.calls if c[0] in (pi.sources.iw, pi.sources.nmcli, pi.sources.rfkill)]
    first_set = order.index([pi.sources.iw, "reg", "set", "DE"])
    first_block = order.index([pi.sources.rfkill, "block", "wlan"])
    enable = order.index([pi.sources.nmcli, "radio", "wifi", "on"])
    assert first_block < first_set < enable


def test_kernel_unverifiable_artifact_country_is_rejected_prior_kept(pi):
    prior = _seed_prior_profile(pi)
    pi.put(artifact(country="ZZ"))
    assert pi.run_import() == 0
    _assert_prior_kept(pi, prior)
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("refused", "country_rejected")
    assert pi.fat_names() == []
    assert pi.radio_status["state"] == "country_verified", "prior profile under the prior country"
    assert pi.global_cc == "NL"


def test_country_rejected_without_prior_profile_leaves_wifi_off(pi):
    pi.put(artifact(country="ZZ"))
    pi.run_import()
    assert not pi.keyfile.exists()
    assert pi.radio_status["reason"] == "no_profile"


def test_committed_country_unverifiable_later_fails_closed(pi):
    pi.put(artifact(country="FR"))
    pi.run_import()
    pi.reboot(BOOT_B)
    pi.accepted.discard("FR")
    assert pi.run_import() == 0
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_unverified")
    assert pi.soft() == "1"
    assert pi.radio_on_unit() == 0
    assert not pi.radio_on
    assert pi.keyfile.exists(), "kept, retried next boot"
    pi.reboot(BOOT_C)
    pi.accepted.add("FR")
    pi.run_import()
    assert pi.radio_status["state"] == "country_verified"


def test_missing_or_corrupt_intent_is_country_missing(pi):
    pi.put(artifact())
    pi.run_import()
    for content in (None, b"schema=nodegarden-wifi-country/1\ncountry=de\n", b"garbage"):
        pi.reboot(BOOT_B)
        if content is None:
            (pi.state_dir / "country").unlink(missing_ok=True)
        else:
            (pi.state_dir / "country").write_bytes(content)
        pi.run_import()
        assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_missing")


def test_global_country_parser_ignores_phy_sections():
    text = b"global\ncountry 00: DFS-UNSET\n\t(2402 - 2472 @ 40)\n\nphy#0\ncountry DE: DFS-ETSI\n"
    assert wo.global_country(text) == "00"
    assert wo.global_country(b"phy#0 (self-managed)\ncountry DE: DFS-ETSI\n") is None


# ── 19-21. the post-NetworkManager radio owner ─────────────────


def test_radio_on_requires_this_boots_country_verified_record(pi):
    pi.put(artifact())
    pi.run_import()
    record = (pi.run_dir / "radio-status").read_bytes()

    # Another boot's verdict authorizes nothing.
    (pi.run_dir / "radio-status").write_bytes(record.replace(BOOT_A.encode(), BOOT_B.encode()))
    assert pi.radio_on_unit() == 0
    assert not pi.radio_on

    for state, reason in (("blocked", "no_profile"), ("blocked", "country_unverified")):
        (pi.run_dir / "radio-status").write_bytes(
            record.replace(b"state=country_verified\nreason=none", f"state={state}\nreason={reason}".encode())
        )
        assert pi.radio_on_unit() == 0
        assert not pi.radio_on

    (pi.run_dir / "radio-status").unlink()
    assert pi.radio_on_unit() == 0
    assert not pi.radio_on
    assert ["radio", "wifi", "on"] not in pi.commands(pi.sources.nmcli)

    (pi.run_dir / "radio-status").write_bytes(record)
    assert pi.radio_on_unit() == 0
    assert pi.radio_on


def test_radio_on_requires_the_profile(pi):
    pi.put(artifact())
    pi.run_import()
    pi.keyfile.unlink()
    pi.radio_on_unit()
    assert not pi.radio_on


def test_radio_on_reverifies_before_enable(pi):
    pi.put(artifact())
    pi.run_import()
    pi.global_cc = "US"  # something changed the domain after the importer
    pi.radio_on_unit()
    assert not pi.radio_on
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_lost")
    assert ["radio", "wifi", "on"] not in pi.commands(pi.sources.nmcli)


def test_country_lost_after_enable_turns_radio_off_and_blocks(pi):
    pi.put(artifact())
    pi.run_import()
    pi.drift_on_enable = "US"
    pi.radio_on_unit()
    assert not pi.radio_on
    assert pi.soft() == "1"
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_lost")
    nmcli = pi.commands(pi.sources.nmcli)
    assert nmcli.index(["radio", "wifi", "on"]) < nmcli.index(["radio", "wifi", "off"])


def test_nm_enable_error_is_enable_failed_with_radio_off(pi):
    pi.put(artifact())
    pi.run_import()
    pi.nmcli_on_rc = 4
    pi.radio_on_unit()
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "enable_failed")
    assert pi.soft() == "1"
    assert ["radio", "wifi", "off"] in pi.commands(pi.sources.nmcli)


def test_nm_not_running_is_nm_unavailable(pi):
    pi.put(artifact())
    pi.run_import()
    pi.nm_running = False
    pi.radio_on_unit()
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "nm_unavailable")


def test_radio_off_persists_off_and_allows_same_boot_nm_restart(pi):
    pi.put(artifact())
    pi.run_import()
    pi.radio_on_unit()
    assert pi.radio_off_unit() == 0
    assert not pi.radio_on
    assert pi.radio_status["state"] == "country_verified"
    # NetworkManager restarted (PartOf=): the full §16.4 sequence again.
    pi.radio_on_unit()
    assert pi.radio_on and pi.radio_status["state"] == "enabled"


def test_radio_off_never_upgrades_a_blocked_record(pi):
    pi.put(artifact(country="FR"))
    pi.run_import()
    pi.reboot(BOOT_B)
    pi.accepted.discard("FR")
    pi.run_import()
    pi.radio_off_unit()
    assert pi.radio_status["state"] == "blocked"


def _enabled(pi: Machine) -> None:
    pi.put(artifact())
    pi.run_import()
    pi.radio_on_unit()
    assert pi.radio_status["state"] == "enabled"


def test_same_boot_nm_restart_reruns_every_gate_in_order(pi):
    _enabled(pi)
    assert pi.radio_off_unit() == 0
    assert (pi.radio_status["state"], pi.radio_status["boot_id"]) == ("country_verified", BOOT_A)
    pi.calls.clear()
    pi.radio_on_unit()
    s = pi.sources
    assert [c for c in pi.calls if c[0] != s.systemctl] == [
        [s.nmcli, "-t", "-f", "RUNNING", "general"],
        [s.iw, "reg", "get"],                   # re-verify before enabling
        [s.nmcli, "radio", "wifi", "on"],
        [s.iw, "reg", "get"], [s.iw, "reg", "get"],  # country retained
    ]
    assert (pi.radio_status["state"], pi.radio_status["boot_id"]) == ("enabled", BOOT_A)


def test_a_failed_radio_off_never_downgrades_enabled(pi):
    _enabled(pi)
    record = (pi.run_dir / "radio-status").read_bytes()
    pi.nm_running = False  # `nmcli radio wifi off` fails
    assert pi.radio_off_unit() == 0
    assert (pi.run_dir / "radio-status").read_bytes() == record
    assert pi.radio_status["state"] == "enabled"
    # Nothing re-enables from an `enabled` record: only country_verified does.
    pi.nm_running = True
    pi.calls.clear()
    pi.radio_on_unit()
    assert ["radio", "wifi", "on"] not in pi.commands(pi.sources.nmcli)
    assert (pi.run_dir / "radio-status").read_bytes() == record


def test_radio_off_converts_only_this_boots_enabled_record(pi):
    _enabled(pi)
    stale = (pi.run_dir / "radio-status").read_bytes().replace(BOOT_A.encode(), BOOT_B.encode())
    (pi.run_dir / "radio-status").write_bytes(stale)
    assert pi.radio_off_unit() == 0
    assert (pi.run_dir / "radio-status").read_bytes() == stale, "another boot's record is never rewritten"
    pi.calls.clear()
    pi.radio_on_unit()
    assert ["radio", "wifi", "on"] not in pi.commands(pi.sources.nmcli)


def _drop_profile(pi: Machine):
    pi.keyfile.unlink()


def _drop_intent(pi: Machine):
    (pi.state_dir / "country").unlink()


def _move_domain(pi: Machine):
    pi.global_cc = "US"


def _stop_nm(pi: Machine):
    pi.nm_running = False


def _drift_on_enable(pi: Machine):
    pi.drift_on_enable = "US"


@pytest.mark.parametrize("change,expected", [
    (_drop_profile, None),
    (_drop_intent, ("blocked", "country_missing")),
    (_move_domain, ("blocked", "country_lost")),
    (_stop_nm, ("blocked", "nm_unavailable")),
    (_drift_on_enable, ("blocked", "country_lost")),
])
def test_a_restart_reenable_still_needs_the_profile_and_every_gate(pi, change, expected):
    _enabled(pi)
    pi.radio_off_unit()
    assert pi.radio_status["state"] == "country_verified"
    change(pi)
    pi.calls.clear()
    assert pi.radio_on_unit() == 0
    assert not pi.radio_on
    if expected is None:
        assert pi.radio_status["state"] == "country_verified", "nothing done without the profile"
        assert pi.commands(pi.sources.nmcli) == []
    else:
        assert (pi.radio_status["state"], pi.radio_status["reason"]) == expected
        assert pi.soft() == "1"


# ── 22. exit semantics, fence independence ─────────────────────


def test_every_classified_outcome_exits_zero(pi):
    assert pi.run_import() == 0  # no artifact, no profile
    assert pi.nm_may_start()
    pi.reboot(BOOT_B)
    pi.put(b"junk")
    assert pi.run_import() == 0
    assert pi.nm_may_start()
    pi.reboot(BOOT_C)
    pi.write_mountinfo(options="rw,fmask=0022,dmask=0022")
    pi.put(artifact())
    assert pi.run_import() == 0
    assert pi.nm_may_start()


def test_internal_error_exits_nonzero_but_fence_already_holds(pi, tmp_path):
    pi.nm_state.write_bytes(b"[main]\nWirelessEnabled=true\n")
    broken = wo.Sources(**{**pi.sources.__dict__, "codec": str(tmp_path / "missing.py")})
    pi.put(artifact())
    assert wo.run_import(broken, pi.system) == 1
    assert pi.nm_state.read_bytes() == b"[main]\nWirelessEnabled=false\n"
    assert pi.soft() == "1"
    assert pi.nm_may_start(), "an internal error after the gate keeps NetworkManager free"
    assert not (pi.run_dir / "radio-status").exists(), "no country_verified record"
    assert pi.fat_names() == [ARTIFACT], "nothing read or scrubbed"


def test_unreadable_boot_id_still_fences(pi):
    pi.nm_state.write_bytes(b"[main]\nWirelessEnabled=true\n")
    pi.boot_id_file.write_text("garbage\n")
    assert pi.run_import() == 1
    assert pi.nm_state.read_bytes() == b"[main]\nWirelessEnabled=false\n"
    assert pi.soft() == "1"
    assert pi.nm_may_start()


@pytest.mark.parametrize("rc,answer,expected", [
    (0, "inactive", wo.NM_INACTIVE),
    (0, "failed", wo.NM_INACTIVE),
    (0, "active", wo.NM_ACTIVE),
    (0, "activating", wo.NM_ACTIVE),
    (0, "deactivating", wo.NM_ACTIVE),
    (0, "reloading", wo.NM_ACTIVE),
    (0, "refreshing", wo.NM_ACTIVE),
    (1, "inactive", wo.NM_UNKNOWN),     # a failed query is never "inactive"
    (127, "", wo.NM_UNKNOWN),           # not runnable, or timed out
    (0, "", wo.NM_UNKNOWN),
    (0, "maintenance", wo.NM_UNKNOWN),
    (0, "Inactive", wo.NM_UNKNOWN),
    (0, "inactive\nactive", wo.NM_UNKNOWN),
])
def test_nm_activity_is_three_valued_and_only_a_clean_inactive_is_inactive(pi, rc, answer, expected):
    pi.systemctl_rc, pi.nm_unit = rc, answer
    assert wo.nm_activity(pi.sources, pi.system) == expected


# Every durability point of a mutation other than the boot's radio record and
# the network-owner hold.
MUTATION_POINT_PREFIXES = (
    "nm_state.", "nm_permit.", "keyfile.", "keyfile_staging.", "intent.", "journal.", "scrub.",
    "import_status.",
)


def _seed_everything(pi: Machine) -> dict[Path, tuple[bytes, int]]:
    """A prior profile and intent, a journal, NM.state saying true, and every FAT name."""
    _seed_prior_profile(pi)
    (pi.state_dir / "journal").write_bytes(
        f"schema=nodegarden-wifi-import-journal/1\nboot_id={BOOT_C}\nstate=scrub_pending\n"
        "outcome=imported\nreason=none\ncodec_reason=none\n".encode()
    )
    pi.nm_state.write_bytes(b"[main]\nWirelessEnabled=true\n")
    pi.put(artifact(ssid=b"redo-log"))
    pi.put(b"half a credential", name=STAGING)
    for name in APPLEDOUBLE:
        pi.put(b"\x00\x05\x16\x07 resource fork", name=name)
    paths = [pi.keyfile, pi.state_dir / "country", pi.state_dir / "journal", pi.nm_state,
             *(pi.boot / name for name in (ARTIFACT, STAGING, *APPLEDOUBLE))]
    return {path: (path.read_bytes(), path.stat().st_ino) for path in paths}


def _assert_held_off(pi: Machine, before: dict[Path, tuple[bytes, int]], reason: str):
    for path, (data, inode) in before.items():
        assert (path.read_bytes(), path.stat().st_ino) == (data, inode), path
    assert pi.fat_names() == sorted([ARTIFACT, STAGING, *APPLEDOUBLE]), "the artifact stays the redo input"
    assert sorted(p.name for p in pi.state_dir.iterdir()) == ["country", "journal"]
    assert sorted(p.name for p in pi.connections.iterdir()) == ["nodegarden-wifi.nmconnection"]
    assert stat.S_IMODE(pi.connections.stat().st_mode) == 0o755, "NetworkManager's directory untouched"
    assert not any(p.startswith(MUTATION_POINT_PREFIXES) for p in pi.points), pi.points
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", reason)
    assert pi.radio_status["boot_id"] == BOOT_A
    # RF blocked, by rfkill alone.
    assert pi.soft() == "1"
    assert pi.commands(pi.sources.rfkill) and all(
        c == ["block", "wlan"] for c in pi.commands(pi.sources.rfkill))
    assert pi.commands(pi.sources.iw) == [] and pi.commands(pi.sources.nmcli) == []
    # NetworkManager's gate is shut for the rest of the boot: no permit, a hold.
    assert not pi.nm_may_start()
    assert not (pi.run_dir / "nm-permit").exists()
    assert pi.record(pi.run_dir / "nm-hold") == {
        "schema": "nodegarden-wifi-nm-hold/1", "utc": UTC, "reason": reason,
    }
    assert sorted(p.name for p in pi.run_dir.iterdir()) == ["nm-hold", "radio-status"]


@pytest.mark.parametrize("answer", ["active", "activating", "deactivating", "reloading"])
def test_an_active_networkmanager_is_never_imported_into_and_is_held(pi, answer):
    before = _seed_everything(pi)
    pi.set_soft("0")
    pi.nm_unit = answer
    assert pi.run_import() == wo.EXIT_NM_HELD
    _assert_held_off(pi, before, "nm_already_active")
    assert not (pi.state_dir / "import-status").exists(), "no import happened"


@pytest.mark.parametrize("rc,answer", [(1, "inactive"), (127, ""), (0, ""), (0, "maintenance")])
def test_an_unknown_networkmanager_state_holds_networkmanager_and_mutates_nothing(pi, rc, answer):
    before = _seed_everything(pi)
    pi.set_soft("0")
    pi.systemctl_rc, pi.nm_unit = rc, answer
    assert pi.run_import() == wo.EXIT_NM_HELD
    _assert_held_off(pi, before, "nm_state_unknown")
    # Even run by hand, the radio unit finds no country_verified record and a
    # shut gate: nothing is enabled.
    pi.systemctl_rc = 0
    assert pi.radio_on_unit() == 0
    assert not pi.radio_on
    assert ["radio", "wifi", "on"] not in pi.commands(pi.sources.nmcli)


@pytest.mark.parametrize("rc,answer", [(1, "inactive"), (127, ""), (0, "active")])
def test_a_held_boot_never_reaches_a_networkmanager_start(pi, rc, answer):
    _seed_prior_profile(pi)
    pi.put(artifact())
    pi.systemctl_rc, pi.nm_unit = rc, answer
    assert pi.boot_transaction() == wo.EXIT_NM_HELD
    assert not pi.nm_started
    assert not pi.radio_on and pi.soft() == "1"
    assert pi.fat_names() == [ARTIFACT]


@pytest.mark.parametrize("rc,answer,reason", [
    (1, "inactive", "nm_state_unknown"), (0, "activating", "nm_already_active"),
])
def test_the_hold_lasts_for_the_rest_of_the_boot(pi, rc, answer, reason):
    """A later NetworkManager start pulls the failed importer in again. It
    finds the hold and stays held, even once the query would answer inactive."""
    before = _seed_everything(pi)
    pi.systemctl_rc, pi.nm_unit = rc, answer
    pi.run_import()
    hold = (pi.run_dir / "nm-hold").read_bytes()
    pi.points.clear()
    pi.calls.clear()
    pi.systemctl_rc, pi.nm_unit = 0, "inactive"
    assert pi.run_import() == wo.EXIT_NM_HELD
    _assert_held_off(pi, before, reason)
    assert (pi.run_dir / "nm-hold").read_bytes() == hold, "the first verdict stands"
    assert [c for c in pi.calls if c[-1] == "NetworkManager.service"] == [], "not even asked again"


def test_an_unreadable_hold_still_holds(pi):
    pi.run_dir.parent.mkdir()
    pi.run_dir.parent.chmod(0o755)
    pi.run_dir.mkdir()
    pi.run_dir.chmod(0o700)
    (pi.run_dir / "nm-hold").write_bytes(b"not a hold record\n")
    pi.put(artifact())
    assert pi.run_import() == wo.EXIT_NM_HELD
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "nm_state_unknown")
    assert pi.fat_names() == [ARTIFACT] and not pi.keyfile.exists()
    assert not pi.nm_may_start()


def test_a_rerun_against_a_running_networkmanager_withdraws_the_permit(pi):
    pi.put(artifact())
    assert pi.boot_transaction() == 0
    assert pi.nm_started and pi.radio_on
    pi.points.clear()
    assert pi.run_import() == wo.EXIT_NM_HELD  # NetworkManager is active now
    assert not pi.nm_may_start(), "a NetworkManager restart would not pass the gate"
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "nm_already_active")
    assert pi.soft() == "1"
    assert not any(p.startswith(MUTATION_POINT_PREFIXES) for p in pi.points), pi.points


def test_radio_on_needs_an_open_gate_even_with_a_country_verified_record(pi):
    pi.put(artifact())
    pi.run_import()
    verified = (pi.run_dir / "radio-status").read_bytes()
    assert b"state=country_verified" in verified
    pi.nm_unit = "active"
    pi.run_import()
    # As if the hold-off's record had never replaced this boot's verdict.
    (pi.run_dir / "radio-status").write_bytes(verified)
    assert pi.radio_on_unit() == 0
    assert not pi.radio_on
    (pi.run_dir / "nm-hold").unlink()  # no hold, but no permit either
    assert pi.radio_on_unit() == 0
    assert not pi.radio_on
    (pi.run_dir / "nm-permit").write_bytes(b"")
    assert pi.radio_on_unit() == 0
    assert pi.radio_on, "the gate was the only thing missing"


def test_unknown_state_fences_through_a_systemd_rfkill_restore(pi):
    pi.restores = 1
    pi.rfkill_busy_until = pi.clock + 4.0
    pi.systemctl_rc = 1
    pi.run_import()
    assert pi.restores == 0 and pi.soft() == "1"
    assert pi.radio_status["reason"] == "nm_state_unknown"


def test_unknown_state_without_a_wlan_device_is_bounded(pi):
    shutil.rmtree(pi.rfkill_class / "rfkill0")
    pi.device_present = False
    pi.no_device = True
    pi.systemctl_rc = 1
    start = pi.clock
    assert pi.run_import() == wo.EXIT_NM_HELD
    assert pi.clock - start <= wo.RFKILL_WAIT_SECONDS + 1
    assert pi.radio_status["reason"] == "nm_state_unknown"
    assert not pi.nm_may_start()


def test_unknown_state_replaces_a_current_boot_country_verified_record(pi):
    pi.put(artifact())
    pi.run_import()
    assert pi.radio_status["state"] == "country_verified"
    assert pi.nm_may_start()
    pi.systemctl_rc = 1  # the importer re-run in the same boot, its query failing
    assert pi.run_import() == wo.EXIT_NM_HELD
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "nm_state_unknown")
    assert not pi.nm_may_start()
    pi.systemctl_rc = 0
    pi.radio_on_unit()
    assert not pi.radio_on


def test_a_failed_hold_off_record_leaves_no_radio_record(pi):
    pi.put(artifact())
    pi.run_import()
    pi.systemctl_rc = 1
    pi.fault_at, pi.fault_exc = "radio_status.rename", OSError
    assert pi.run_import() == wo.EXIT_NM_HELD
    assert not (pi.run_dir / "radio-status").exists()
    assert pi.soft() == "1"
    assert not pi.nm_may_start()


def test_a_hold_that_cannot_be_recorded_still_withdraws_the_permit(pi):
    pi.put(artifact())
    pi.run_import()
    assert pi.nm_may_start()
    pi.systemctl_rc = 1
    pi.fault_at, pi.fault_exc = "nm_hold.create", OSError
    assert pi.run_import() == wo.EXIT_NM_HELD
    assert not (pi.run_dir / "nm-hold").exists()
    assert not (pi.run_dir / "nm-permit").exists()
    assert not pi.nm_may_start()
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "nm_state_unknown")


def test_the_preserved_artifact_is_imported_once_networkmanager_is_known_inactive(pi):
    _seed_prior_profile(pi)
    pi.put(artifact())
    pi.systemctl_rc = 1
    pi.run_import()
    assert pi.fat_names() == [ARTIFACT]
    assert not pi.nm_may_start()
    pi.reboot(BOOT_B)  # the hold ends with the boot
    pi.systemctl_rc = 0
    assert pi.run_import() == 0
    assert pi.import_status == {**pi.import_status, "boot_id": BOOT_B, "outcome": "imported", "scrub": "done"}
    assert pi.keyfile.read_bytes() == keyfile_for(SSID_CANARY, rb"\sNG\\canary#PSK\s9x\s", PRIOR_UUID)
    assert pi.fat_names() == []
    assert pi.radio_status["state"] == "country_verified"
    assert pi.nm_may_start()


def test_a_failed_networkmanager_unit_is_inactive_and_imports(pi):
    pi.nm_unit = "failed"
    pi.put(artifact())
    assert pi.run_import() == 0
    assert pi.import_status["outcome"] == "imported"
    assert pi.nm_may_start()


# Wi-Fi provisioning failures, and internal errors after the gate opened:
# none of them keeps NetworkManager, and so Ethernet, down.
def _invalid(pi):
    pi.put(b"schema=nodegarden-wifi-provision/1\njunk\n")


def _truncated(pi):
    pi.put(artifact()[:40])


def _partial_only(pi):
    pi.put(artifact(), name=STAGING)


def _country_rejected(pi):
    pi.accepted = {"NL"}
    pi.put(artifact(country="DE"))


def _commit_failed(pi):
    pi.put(artifact())
    pi.fault_at, pi.fault_exc = "keyfile.rename", OSError


def _fat_unhardened(pi):
    pi.write_mountinfo(options="rw,fmask=0022,dmask=0022")
    pi.put(artifact())


def _country_unverified_later(pi):
    pi.accepted = set()


def _rfkill_never_holds(pi):
    pi.always_unblock = True
    pi.put(artifact())


def _no_wlan_device(pi):
    shutil.rmtree(pi.rfkill_class / "rfkill0")
    pi.device_present = False
    pi.no_device = True


def _codec_missing(pi):
    pi.put(artifact())
    pi.sources = wo.Sources(**{**pi.sources.__dict__, "codec": str(pi.root / "missing.py")})


def _boot_id_unreadable(pi):
    pi.boot_id_file.write_text("garbage\n")


ORDINARY_FAILURES = {
    "no_artifact": lambda pi: None, "invalid_artifact": _invalid, "truncated_artifact": _truncated,
    "partial_only": _partial_only, "country_rejected": _country_rejected,
    "commit_failed": _commit_failed, "fat_unhardened": _fat_unhardened,
    "country_unverified_later": _country_unverified_later, "rfkill_never_holds": _rfkill_never_holds,
    "no_wlan_device": _no_wlan_device, "codec_missing": _codec_missing,
    "boot_id_unreadable": _boot_id_unreadable,
}


@pytest.mark.parametrize("case", sorted(ORDINARY_FAILURES))
def test_wifi_failures_never_keep_networkmanager_or_ethernet_down(pi, case):
    _seed_prior_profile(pi)
    pi.nm_state.write_bytes(b"[main]\nWirelessEnabled=true\n")
    ORDINARY_FAILURES[case](pi)
    assert pi.boot_transaction() in (wo.EXIT_OK, wo.EXIT_INTERNAL)
    assert pi.nm_started, "NetworkManager, and so Ethernet, starts"
    assert sorted(p.name for p in pi.run_dir.iterdir() if p.name.startswith("nm-")) == ["nm-permit"]
    assert pi.nm_state.read_bytes() == b"[main]\nWirelessEnabled=false\n", "behind a fenced NM.state"


def test_an_importer_killed_after_the_gate_leaves_networkmanager_free_to_start(pi):
    pi.put(artifact())
    pi.fault_at = "keyfile.create"  # power-loss model: the process just stops
    with pytest.raises(PowerLoss):
        pi.run_import()
    assert pi.nm_may_start()
    assert pi.nm_state.read_bytes() == b"[main]\nWirelessEnabled=false\n"


def test_an_importer_killed_before_the_gate_leaves_networkmanager_held(pi):
    pi.nm_state.write_bytes(b"[main]\nWirelessEnabled=true\n")
    pi.fault_at = "nm_state.rename"
    with pytest.raises(PowerLoss):
        pi.run_import()
    assert not pi.nm_may_start(), "NetworkManager would start on WirelessEnabled=true"


def test_an_importer_that_never_ran_leaves_networkmanager_held(pi):
    assert not pi.nm_may_start()


def test_an_unfenceable_nm_state_withholds_the_permit_but_records_no_hold(pi):
    _seed_prior_profile(pi)
    pi.nm_state.write_bytes(b"[main]\r\nWirelessEnabled=true\r\n")
    pi.put(artifact())
    assert pi.run_import() == wo.EXIT_NM_HELD
    assert not pi.nm_may_start(), "NetworkManager would lift the block itself (Q4)"
    assert not (pi.run_dir / "nm-hold").exists()
    assert pi.import_status["outcome"] == "imported", "the Wi-Fi work itself still ran"
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "fence_failed")
    # Ownership itself was never in doubt: a re-run that can fence opens the gate.
    pi.nm_state.write_bytes(b"[main]\nWirelessEnabled=true\n")
    assert pi.run_import() == 0
    assert pi.nm_may_start()


@pytest.mark.parametrize("broken", ["codec", "boot_id"])
def test_exit_3_exactly_when_networkmanager_is_held_even_after_an_internal_error(pi, broken):
    pi.nm_state.write_bytes(b"[main\nWirelessEnabled=true\n")
    if broken == "codec":
        pi.sources = wo.Sources(**{**pi.sources.__dict__, "codec": str(pi.root / "missing.py")})
    else:
        pi.boot_id_file.write_text("garbage\n")
    assert pi.run_import() == wo.EXIT_NM_HELD
    assert not pi.nm_may_start()
    pi.nm_state.write_bytes(b"[main]\nWirelessEnabled=true\n")
    assert pi.run_import() == wo.EXIT_INTERNAL
    assert pi.nm_may_start()


def test_a_permit_that_cannot_be_issued_leaves_networkmanager_held(pi):
    pi.put(artifact())
    pi.fault_at, pi.fault_exc = "nm_permit.rename", OSError
    assert pi.run_import() == wo.EXIT_NM_HELD
    assert not pi.nm_may_start()
    assert not (pi.run_dir / "nm-hold").exists()
    assert pi.import_status["outcome"] == "imported"


def test_the_permit_follows_the_nm_state_fence_and_precedes_all_wifi_work(pi):
    _seed_prior_profile(pi)
    pi.nm_state.write_bytes(b"[main]\nWirelessEnabled=true\n")
    pi.put(artifact())
    pi.run_import()
    assert pi.points[:10] == [
        "nm_state.create", "nm_state.write", "nm_state.fsync", "nm_state.rename", "nm_state.dirsync",
        "nm_permit.create", "nm_permit.write", "nm_permit.fsync", "nm_permit.rename", "nm_permit.dirsync",
    ]
    permit = pi.run_dir / "nm-permit"
    assert permit.read_bytes() == b""
    assert stat.S_IMODE(permit.stat().st_mode) == 0o600
    assert stat.S_IMODE(pi.run_dir.stat().st_mode) == 0o700


def test_a_rerun_withdraws_the_permit_before_it_fences_again(pi):
    pi.run_import()
    assert pi.nm_may_start()
    pi.nm_state.write_bytes(b"[main]\nWirelessEnabled=true\n")  # persisted by NetworkManager meanwhile
    seen = []
    pi.hooks["nm_state.create"] = lambda: seen.append(pi.nm_may_start())
    assert pi.run_import() == 0
    assert seen == [False], "no permit while NetworkManager.state is being fenced"
    assert pi.nm_may_start()


def test_fence_is_the_first_mutation(pi):
    pi.nm_state.write_bytes(b"[main]\nWirelessEnabled=true\n")
    pi.put(artifact())
    pi.run_import()
    assert pi.points[:5] == [
        "nm_state.create", "nm_state.write", "nm_state.fsync", "nm_state.rename", "nm_state.dirsync",
    ]
    first_mutation = next(i for i, c in enumerate(pi.calls) if c[0] != pi.sources.systemctl)
    assert pi.calls[first_mutation] == [pi.sources.rfkill, "block", "wlan"]


# ── rfkill fence details (§16.3 I1.2-I1.4) ─────────────────────


def test_fence_waits_for_a_late_wlan_device_and_blocks_it(pi):
    pi.reboot(BOOT_A)
    shutil.rmtree(pi.rfkill_class / "rfkill0")
    pi.device_present = False
    pi.device_after = 6.0
    pi.put(artifact())
    pi.run_import()
    assert pi.soft() == "1"
    assert pi.radio_status["state"] == "country_verified"


def test_fence_reasserts_after_a_systemd_rfkill_restore(pi):
    pi.restores = 2
    pi.rfkill_busy_until = pi.clock + 4.0
    pi.put(artifact())
    pi.run_import()
    assert pi.restores == 0, "both restores happened during the fence"
    assert pi.soft() == "1"
    assert pi.radio_status["state"] == "country_verified"
    blocks = pi.commands(pi.sources.rfkill)
    assert len(blocks) >= 4 and all(b == ["block", "wlan"] for b in blocks)


def test_fence_that_cannot_hold_is_fence_failed(pi):
    pi.always_unblock = True
    pi.put(artifact())
    assert pi.run_import() == 0
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "fence_failed")
    pi.always_unblock = False
    pi.radio_on_unit()
    assert not pi.radio_on


def test_no_wlan_device_is_rfkill_unavailable_and_still_fences_nm(pi):
    pi.nm_state.write_bytes(b"[main]\nWirelessEnabled=true\n")
    shutil.rmtree(pi.rfkill_class / "rfkill0")
    pi.device_present = False
    pi.no_device = True
    start = pi.clock
    pi.put(artifact())
    assert pi.run_import() == 0
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "rfkill_unavailable")
    assert pi.nm_state.read_bytes() == b"[main]\nWirelessEnabled=false\n"
    assert pi.clock - start <= wo.RFKILL_WAIT_SECONDS + 2 * wo.REG_VERIFY_SECONDS + 1
    assert pi.import_status["outcome"] == "imported", "import does not depend on the radio"


def test_only_wlan_rfkill_devices_are_considered(pi):
    pi.run_import()
    assert (pi.rfkill_class / "rfkill1/soft").read_text() == "0\n"
    assert wo.wlan_soft_states(pi.sources) == ["1"]


# ── boot-FAT boundary (§12, §16.3 I2) ──────────────────────────


@pytest.mark.parametrize("change,reason", [
    (dict(fstype="ext4"), "fat_unhardened"),
    (dict(options="rw,fmask=0022,dmask=0022"), "fat_unhardened"),
    (dict(options="rw,uid=1000,fmask=0177,dmask=0077"), "fat_unhardened"),
    (dict(options="rw,dmask=0077"), "fat_unhardened"),
    (dict(mountpoint="/boot"), "fat_unavailable"),
    (dict(device=(254, 254)), "fat_unavailable"),
])
def test_unverified_boot_fat_means_nothing_read_or_scrubbed(pi, change, reason):
    prior = _seed_prior_profile(pi)
    pi.write_mountinfo(**change)
    pi.put(artifact(ssid=b"other"))
    assert pi.run_import() == 0
    _assert_prior_kept(pi, prior)
    assert pi.import_status == {
        **pi.import_status, "outcome": "skipped", "reason": reason, "scrub": "not_attempted",
    }
    assert pi.fat_names() == [ARTIFACT]
    assert (pi.boot / ARTIFACT).read_bytes() == artifact(ssid=b"other")
    assert not any(p.startswith("scrub.") for p in pi.points)


def test_hardened_mount_options_are_read_semantically(pi):
    pi.write_mountinfo(options="rw,uid=0,gid=0,fmask=0777,dmask=0777")
    pi.put(artifact())
    pi.run_import()
    assert pi.import_status["outcome"] == "imported"


def test_a_file_the_mount_does_not_show_as_0600_root_is_not_read(pi):
    pi.put(artifact(), mode=0o644)
    pi.run_import()
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("skipped", "fat_unhardened")
    assert pi.fat_names() == [ARTIFACT]


def test_missing_mountinfo_is_fat_unavailable(pi):
    pi.mountinfo.unlink()
    pi.put(artifact())
    pi.run_import()
    assert pi.import_status["reason"] == "fat_unavailable"


def test_no_artifact_no_journal_writes_no_import_status(pi):
    # §21 G2: the Ethernet-only baseline.
    pi.nm_state.write_bytes(b"[main]\nWirelessEnabled=true\n")
    assert pi.run_import() == 0
    assert not (pi.state_dir / "import-status").exists()
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "no_profile")
    assert pi.nm_state.read_bytes() == b"[main]\nWirelessEnabled=false\n"
    assert pi.soft() == "1"
    assert not pi.keyfile.exists()
    assert pi.commands(pi.sources.iw) == []
    assert sorted(p.name for p in pi.state_dir.iterdir()) == []


# ── 23-24. idempotency ─────────────────────────────────────────


def test_repeated_boots_do_not_reimport_and_reestablish_country(pi):
    pi.put(artifact())
    pi.run_import()
    keyfile = pi.keyfile.read_bytes()
    status = (pi.state_dir / "import-status").read_bytes()
    for boot in (BOOT_B, BOOT_C):
        pi.reboot(boot)
        assert pi.global_cc == "00"
        pi.run_import()
        assert pi.keyfile.read_bytes() == keyfile
        assert (pi.state_dir / "import-status").read_bytes() == status
        assert pi.global_cc == "DE"
        assert pi.radio_status == {**pi.radio_status, "boot_id": boot, "state": "country_verified"}
        pi.radio_on_unit()
        assert pi.radio_on


def test_reimporting_the_same_artifact_is_byte_identical(pi):
    pi.put(artifact())
    pi.run_import()
    first = pi.keyfile.read_bytes()
    pi.reboot(BOOT_B)
    pi.put(artifact())
    pi.run_import()
    assert pi.keyfile.read_bytes() == first
    assert pi.import_status["boot_id"] == BOOT_B


def test_a_new_artifact_on_any_later_boot_replaces_the_profile(pi):
    pi.put(artifact())
    pi.run_import()
    pi.reboot(BOOT_B)
    pi.put(artifact(country="FR", ssid=b"moved-home", psk=b"another-secret"))
    pi.run_import()
    data = pi.keyfile.read_bytes()
    assert f"uuid={UUID_1}".encode() in data
    assert b"psk=another-secret\n" in data
    assert pi.intent.endswith(b"country=FR\n")
    assert pi.global_cc == "FR"


def test_stale_staging_files_are_removed_and_never_used(pi):
    prior = _seed_prior_profile(pi)
    (pi.state_dir / ".nodegarden-wifi.nmconnection.tmp").write_bytes(b"[connection]\nid=evil\n")
    for name in (".country.tmp", ".journal.tmp", ".import-status.tmp"):
        (pi.state_dir / name).write_bytes(b"stale\n")
    (pi.nm_state.parent / ".NetworkManager.state.nodegarden.tmp").write_bytes(b"stale\n")
    pi.run_import()
    _assert_prior_kept(pi, prior)
    assert sorted(p.name for p in pi.connections.iterdir()) == ["nodegarden-wifi.nmconnection"]
    assert sorted(p.name for p in pi.state_dir.iterdir()) == ["country"]
    assert sorted(p.name for p in pi.nm_state.parent.iterdir()) == ["NetworkManager.state"]


# ── 25. power loss and I/O faults at every step (§17.3) ────────

# Every durability point the import transaction passes, in order.
IMPORT_POINTS = [
    "keyfile.create", "keyfile.write", "keyfile.fsync",
    "intent.create", "intent.write", "intent.fsync",
    "intent.rename", "intent.dirsync", "keyfile.rename", "keyfile.dirsync", "keyfile_staging.dirsync",
    "intent_commit.rename", "intent_commit.dirsync",
    "journal.create", "journal.write", "journal.fsync", "journal.rename", "journal.dirsync",
    "scrub.overwrite", "scrub.fsync", "scrub.unlink", "scrub.dirsync",
    "import_status.create", "import_status.write", "import_status.fsync",
    "import_status.rename", "import_status.dirsync",
    "journal.unlink", "journal_clear.dirsync",
]

# The D4.5.2a-3 matrix as it was frozen. D4.5.2 I1 keeps every point, in
# order, and adds only the pair guard's own boundary (§17.2 T5c).
D452A3_IMPORT_POINTS = [
    "keyfile.create", "keyfile.write", "keyfile.fsync",
    "intent.create", "intent.write", "intent.fsync",
    "intent.rename", "intent.dirsync", "keyfile.rename", "keyfile.dirsync", "keyfile_staging.dirsync",
    "journal.create", "journal.write", "journal.fsync", "journal.rename", "journal.dirsync",
    "scrub.overwrite", "scrub.fsync", "scrub.unlink", "scrub.dirsync",
    "import_status.create", "import_status.write", "import_status.fsync",
    "import_status.rename", "import_status.dirsync",
    "journal.unlink", "journal_clear.dirsync",
]


def test_the_d452a3_crash_matrix_is_retained_in_order():
    assert len(D452A3_IMPORT_POINTS) == 27
    assert [p for p in IMPORT_POINTS if p in D452A3_IMPORT_POINTS] == D452A3_IMPORT_POINTS
    assert [p for p in IMPORT_POINTS if p not in D452A3_IMPORT_POINTS] == [
        "intent_commit.rename", "intent_commit.dirsync",
    ]


def test_the_fault_point_list_is_the_real_transaction(pi):
    _seed_prior_profile(pi)
    pi.put(artifact())
    pi.run_import()
    transaction = [p for p in pi.points if not p.startswith(("nm_state.", "nm_permit.", "radio_status."))]
    assert transaction == IMPORT_POINTS


def _assert_consistent_after_recovery(pi: Machine, prior: bytes, new: bytes):
    keyfile = pi.keyfile.read_bytes()
    assert keyfile in (prior, new), "never a torn or third keyfile"
    intent = pi.intent
    if keyfile == new:
        assert intent.endswith(b"country=DE\n")
    else:
        assert intent.endswith(b"country=NL\n")
    assert pi.fat_names() == [], "no plaintext artifact is an accepted steady state"
    assert not (pi.state_dir / "journal").exists()
    assert sorted(p.name for p in pi.state_dir.iterdir()) == ["country", "import-status"]
    assert sorted(p.name for p in pi.connections.iterdir()) == ["nodegarden-wifi.nmconnection"]
    assert pi.import_status["scrub"] in ("done", "resumed")
    assert pi.radio_status["state"] == "country_verified"


@pytest.mark.parametrize("point", IMPORT_POINTS)
def test_power_loss_at_any_step_recovers_on_the_next_boot(pi, point):
    prior = _seed_prior_profile(pi)
    new = keyfile_for(SSID_CANARY, rb"\sNG\\canary#PSK\s9x\s", PRIOR_UUID)
    pi.put(artifact())
    pi.fault_at = point
    with pytest.raises(PowerLoss):
        pi.run_import()
    # Between the crash and the next boot, the keyfile is whole.
    assert pi.keyfile.read_bytes() in (prior, new)
    pi.reboot(BOOT_B)
    assert pi.run_import() == 0
    _assert_consistent_after_recovery(pi, prior, new)
    assert pi.keyfile.read_bytes() == new
    assert pi.import_status["outcome"] == "imported"


@pytest.mark.parametrize("point", [
    "keyfile.create", "keyfile.write", "keyfile.fsync", "intent.create", "intent.write",
    "intent.fsync", "intent.rename", "intent.dirsync", "keyfile.rename",
])
def test_commit_io_failure_keeps_the_prior_pair_and_is_commit_failed(pi, point):
    prior = _seed_prior_profile(pi)
    pi.put(artifact())
    pi.fault_at = point
    pi.fault_exc = OSError
    assert pi.run_import() == 0
    _assert_prior_kept(pi, prior)
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("refused", "commit_failed")
    assert pi.fat_names() == [], "classified, then scrubbed (§17.2)"
    assert pi.radio_status["state"] == "country_verified"
    assert sorted(p.name for p in pi.connections.iterdir()) == ["nodegarden-wifi.nmconnection"]
    assert not (pi.state_dir / KEYFILE_TEMP).exists(), "a failed commit leaves no staged keyfile"


def test_commit_failure_without_prior_intent_removes_the_new_one(pi):
    pi.put(artifact())
    pi.fault_at = "keyfile.rename"
    pi.fault_exc = OSError
    pi.run_import()
    assert not pi.keyfile.exists()
    assert not (pi.state_dir / "country").exists()
    assert pi.radio_status["reason"] == "no_profile"


@pytest.mark.parametrize("point", ["journal.create", "journal.fsync", "journal.rename"])
def test_journal_failure_keeps_the_artifact_as_redo_log(pi, point):
    pi.put(artifact())
    pi.fault_at = point
    pi.fault_exc = OSError
    pi.run_import()
    assert pi.import_status["scrub"] == "not_attempted"
    assert pi.fat_names() == [ARTIFACT]
    pi.reboot(BOOT_B)
    pi.run_import()
    assert pi.fat_names() == []
    assert pi.import_status["scrub"] == "done"


def test_torn_scrub_keeps_the_journaled_outcome(pi):
    """Inside T7: partially zeroed. The parser refuses it, the journal stands."""
    pi.put(artifact())
    pi.fault_at = "scrub.overwrite"
    with pytest.raises(PowerLoss):
        pi.run_import()
    torn = bytearray((pi.boot / ARTIFACT).read_bytes())
    torn[:17] = bytes(17)
    (pi.boot / ARTIFACT).write_bytes(bytes(torn))
    pi.reboot(BOOT_B)
    pi.run_import()
    assert pi.import_status == {**pi.import_status, "boot_id": BOOT_A, "outcome": "imported",
                                "reason": "none", "scrub": "resumed"}
    assert pi.fat_names() == []
    assert pi.keyfile.read_bytes() == CANARY_KEYFILE


def test_journaled_refusal_survives_into_the_record(pi):
    prior = _seed_prior_profile(pi)
    pi.put(artifact()[:-1])
    pi.fault_at = "scrub.dirsync"
    with pytest.raises(PowerLoss):
        pi.run_import()
    pi.reboot(BOOT_B)
    pi.run_import()
    _assert_prior_kept(pi, prior)
    assert (pi.import_status["reason"], pi.import_status["codec_reason"], pi.import_status["scrub"]) == (
        "invalid_artifact", "unterminated", "resumed",
    )


def test_owner_replaced_artifact_after_power_cut_is_imported(pi):
    """A present, parseable artifact is always input, journal or not."""
    pi.put(artifact())
    pi.fault_at = "scrub.overwrite"
    with pytest.raises(PowerLoss):
        pi.run_import()
    pi.put(artifact(country="FR", ssid=b"replacement", psk=b"replacement-psk"))
    pi.reboot(BOOT_B)
    pi.run_import()
    assert b"psk=replacement-psk\n" in pi.keyfile.read_bytes()
    assert pi.import_status["boot_id"] == BOOT_B
    assert pi.fat_names() == []


def test_journal_or_scrub_failure_never_marks_country_unverified(pi):
    pi.put(artifact())
    pi.fault_at = "scrub.overwrite"
    pi.fault_exc = OSError
    pi.run_import()
    assert pi.radio_status["state"] == "country_verified"


# ── 25a. unresolved transactions fail closed (D4.5.2 I1) ───────
#
# §16.5, §17.2 T5 and §17.3. A profile/intent pair that is not provably the
# complete prior or the complete new one is never country-verified, Ethernet
# still starts, and the artifact stays on the FAT until a boot can redo the
# commit. The cases are stated as behaviour, so they are meaningful against
# the D4.5.2a-3 importer as well.

NEW_KEYFILE = keyfile_for(SSID_CANARY, rb"\sNG\\canary#PSK\s9x\s", PRIOR_UUID)
PRIOR_INTENT = b"schema=nodegarden-wifi-country/1\ncountry=NL\n"
NEW_INTENT = b"schema=nodegarden-wifi-country/1\ncountry=DE\n"
PENDING = "country-pending"  # the T5 pair guard (§15, §17.2)
BOOT_D = "44444444-4444-4444-8444-444444444444"
BOOT_E = "55555555-5555-4555-8555-555555555555"
BOOT_F = "66666666-6666-4666-8666-666666666666"


class Disk:
    """Power-loss model of the root filesystem's directory entries.

    Every rename and unlink in the Wi-Fi state directory and the keyfile
    directory is recorded as per-directory effects, in order, each with its
    undo. A rename across the two directories is two independent effects:
    the new name in the target, the old name's removal in the source. A
    successful ``fsync`` of a directory makes its effects so far durable.

    A power cut keeps, in each directory independently, its durable effects
    and any longer prefix of the rest. Nothing orders one directory's
    entries against another's (stricter than ext4's ordered journal, which
    would also commit them in order). ``crash(keep)`` applies one such
    choice. File contents are not modelled: the importer fsyncs every file
    before it renames it. The FAT and /run are outside the model.
    """

    ROLES = ("connections", "state")

    def __init__(self, pi: Machine):
        self.role = {os.path.realpath(pi.state_dir): "state", os.path.realpath(pi.connections): "connections"}
        self.ops: list[tuple[str, object]] = []  # (role, undo)
        self.synced: dict[str, int] = {}

    def _dir(self, fd):
        if fd is None:
            return None
        path = os.readlink(f"/proc/self/fd/{fd}")
        return path if path in self.role else None

    def shape(self) -> dict[str, int]:
        return {r: sum(1 for role, _ in self.ops if role == r) for r in self.ROLES}

    @staticmethod
    def _snap(path: str):
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(info.st_mode):
            return ("link", os.readlink(path))
        if stat.S_ISREG(info.st_mode):
            with open(path, "rb") as stream:
                return ("file", stream.read(), stat.S_IMODE(info.st_mode))
        return ("other",)

    @staticmethod
    def _restore(path: str, snap):
        current = Disk._snap(path)
        if current is not None and current[0] != "other":
            os.unlink(path)
        if snap is None or snap[0] == "other":
            return
        if snap[0] == "link":
            os.symlink(snap[1], path)
        else:
            with open(path, "wb") as stream:
                stream.write(snap[1])
            os.chmod(path, snap[2])

    def install(self, m, real_rename=os.rename, real_unlink=os.unlink, real_fsync=os.fsync):
        def rename(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
            sdir, ddir = self._dir(src_dir_fd), self._dir(dst_dir_fd)
            if sdir is None and ddir is None:
                return real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
            spath = os.path.join(sdir or os.readlink(f"/proc/self/fd/{src_dir_fd}"), src)
            dpath = os.path.join(ddir or os.readlink(f"/proc/self/fd/{dst_dir_fd}"), dst)
            before = (self._snap(spath), self._snap(dpath))
            real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
            if sdir == ddir:
                self.ops.append((self.role[ddir], lambda: (self._restore(dpath, before[1]),
                                                           self._restore(spath, before[0]))))
                return
            if ddir:
                self.ops.append((self.role[ddir], lambda: self._restore(dpath, before[1])))
            if sdir:
                self.ops.append((self.role[sdir], lambda: self._restore(spath, before[0])))

        def unlink(path, *, dir_fd=None):
            directory = self._dir(dir_fd)
            if directory is None:
                return real_unlink(path, dir_fd=dir_fd)
            full = os.path.join(directory, path)
            before = self._snap(full)
            real_unlink(path, dir_fd=dir_fd)
            self.ops.append((self.role[directory], lambda: self._restore(full, before)))

        def fsync(fd):
            real_fsync(fd)
            directory = self._dir(fd)
            if directory is not None:
                self.synced[self.role[directory]] = self.shape()[self.role[directory]]

        m.setattr(wo.os, "rename", rename)
        m.setattr(wo.os, "unlink", unlink)
        m.setattr(wo.os, "fsync", fsync)

    def choices(self) -> list[dict[str, int]]:
        """Every crash state: per directory, how many of its effects survive."""
        states: list[dict[str, int]] = [{}]
        for role, n in self.shape().items():
            states = [{**s, role: k} for s in states for k in range(self.synced.get(role, 0), n + 1)]
        return states

    def crash(self, keep: dict[str, int]):
        seen = dict.fromkeys(self.ROLES, 0)
        lost = []
        for role, undo in self.ops:
            seen[role] += 1
            if seen[role] > keep[role]:
                lost.append(undo)
        for undo in reversed(lost):
            undo()


def _pair(pi: Machine) -> tuple[bytes | None, bytes | None]:
    country = pi.state_dir / "country"
    return (pi.keyfile.read_bytes() if pi.keyfile.exists() else None,
            country.read_bytes() if country.exists() else None)


def _assert_no_wifi_on_an_unresolved_pair(pi: Machine, prior: bytes):
    """S2 and §17.3: a verified or enabled radio covers only the complete
    prior or the complete new pair, never a mixed or unresolved one."""
    verified = (pi.run_dir / "radio-status").exists() and pi.radio_status["state"] != "blocked"
    if verified or pi.radio_on or pi.soft() != "1":
        assert _pair(pi) in ((prior, PRIOR_INTENT), (NEW_KEYFILE, NEW_INTENT)), "never a mixed pair"
        assert not (pi.state_dir / PENDING).exists(), "never an unresolved pair"


def _boot_checked(pi: Machine, prior: bytes) -> int:
    """One boot, checked on I3's own verdict and again after the radio unit;
    NetworkManager, and with it Ethernet, always starts."""
    rc = pi.run_import()
    _assert_no_wifi_on_an_unresolved_pair(pi, prior)
    pi.nm_started = pi.nm_may_start()
    assert pi.nm_started, "Ethernet: NetworkManager passes its gate"
    pi.radio_on_unit()
    _assert_no_wifi_on_an_unresolved_pair(pi, prior)
    return rc


def _assert_recovered(pi: Machine):
    assert _pair(pi) == (NEW_KEYFILE, NEW_INTENT)
    assert wo.existing_uuid(pi.keyfile.read_bytes()) == PRIOR_UUID, "the redo keeps the UUID"
    assert pi.fat_names() == []
    assert sorted(p.name for p in pi.state_dir.iterdir()) == ["country", "import-status"]
    assert pi.import_status["outcome"] == "imported"
    assert (pi.radio_status["state"], pi.radio_on, pi.soft()) == ("enabled", True, "0")


def _fat(pi: Machine, state: str):
    """The boot FAT for the next boot: ``present`` (mounted, hardened),
    ``unmounted`` (no name visible, not in mountinfo) or ``unhardened``
    (names visible, never read)."""
    _fat_restored(pi)
    if state == "unmounted":
        away = pi.root / "fat-away"
        away.mkdir()
        for path in list(pi.boot.iterdir()):
            path.rename(away / path.name)
        pi.write_mountinfo(mountpoint="/boot")
    elif state == "unhardened":
        pi.write_mountinfo(fstype="ext4")


def _fat_restored(pi: Machine):
    away = pi.root / "fat-away"
    if away.exists():
        for path in list(away.iterdir()):
            path.rename(pi.boot / path.name)
        away.rmdir()
    pi.write_mountinfo()


def _artifact_kept(pi: Machine) -> bool:
    for where in (pi.boot, pi.root / "fat-away"):
        if (where / ARTIFACT).exists():
            return (where / ARTIFACT).read_bytes() == artifact()
    return False


def _state_dir_unlink_fails(names: tuple[str, ...]):
    """After the keyfile rename was attempted, unlinking ``names`` in the
    Wi-Fi state directory fails (the D4.5.2a-3 restore, too)."""
    def extra(pi: Machine, m):
        real_unlink = wo.os.unlink
        state = os.path.realpath(pi.state_dir)

        def unlink(path, *, dir_fd=None):
            if (dir_fd is not None and path in names and "keyfile.rename" in pi.points
                    and os.readlink(f"/proc/self/fd/{dir_fd}") == state):
                raise OSError(5, "injected unlink failure")
            return real_unlink(path, dir_fd=dir_fd)

        def restore_fails():
            raise OSError(5, "injected rollback write failure")

        m.setattr(wo.os, "unlink", unlink)
        pi.hooks["intent_rollback.create"] = restore_fails
    return extra


def _rollback_dirsync_fails(pi: Machine, m):
    def fails():
        raise OSError(5, "injected rollback directory sync failure")
    pi.hooks["intent_rollback.dirsync"] = fails


# (fault point, exception, extra injection): every way the commit can stop
# with the pair not provably consistent and durable.
UNRESOLVED = {
    "keyfile_dirsync_failed": ("keyfile.dirsync", OSError, None),
    "guard_commit_rename_failed": ("intent_commit.rename", OSError, None),
    "guard_commit_dirsync_failed": ("intent_commit.dirsync", OSError, None),
    "rollback_and_removal_failed": ("keyfile.rename", OSError, _state_dir_unlink_fails(("country", PENDING))),
    "rollback_dirsync_failed": ("keyfile.rename", OSError, _rollback_dirsync_fails),
}


def _attempt(pi: Machine, m, point: str, exc, extra=None, *, prior: bool = True):
    """One import with ``point`` failing, under the disk model."""
    seeded = _seed_prior_profile(pi) if prior else None
    pi.put(artifact())
    pi.fault_at, pi.fault_exc = point, exc
    disk = Disk(pi)
    disk.install(m)
    if extra is not None:
        extra(pi, m)
    try:
        rc = pi.run_import()
    except PowerLoss:
        rc = None
    pi.nm_started = pi.nm_may_start()
    return disk, seeded, rc


def _crash_states(tmp_path: Path, monkeypatch, point: str, exc, extra=None):
    """``(pi, prior)`` once for every state the disk model lets a power cut
    right after the attempt leave behind."""
    with monkeypatch.context() as m:
        probe, _, _ = _attempt(Machine(tmp_path / "probe"), m, point, exc, extra)
    for index, keep in enumerate(probe.choices()):
        pi = Machine(tmp_path / f"crash{index}")
        with monkeypatch.context() as m:
            disk, prior, _ = _attempt(pi, m, point, exc, extra)
        assert (disk.shape(), disk.synced) == (probe.shape(), probe.synced), "deterministic"
        disk.crash(keep)
        yield pi, prior


@pytest.mark.parametrize("case", sorted(UNRESOLVED))
def test_an_unresolved_commit_fails_closed_this_boot_and_keeps_its_redo_input(pi, monkeypatch, case):
    """D1/D2: no successful import claim, no Wi-Fi, NetworkManager free."""
    point, exc, extra = UNRESOLVED[case]
    with monkeypatch.context() as m:
        _, prior, rc = _attempt(pi, m, point, exc, extra)
    assert rc == wo.EXIT_INTERNAL
    assert _artifact_kept(pi), "the artifact is the redo input"
    assert not any(p.startswith(("journal.", "scrub.")) for p in pi.points), "stops before T6"
    assert not (pi.state_dir / "import-status").exists(), "no import outcome is claimed"
    assert not (pi.run_dir / "radio-status").exists(), "no country_verified record"
    assert pi.soft() == "1" and pi.nm_may_start()
    pi.radio_on_unit()
    assert not pi.radio_on and pi.soft() == "1"
    # A clean reboot with the FAT present redoes the pair.
    pi.reboot(BOOT_B)
    assert pi.boot_transaction() == 0
    _assert_recovered(pi)


@pytest.mark.parametrize("fat", ["present", "unmounted", "unhardened"])
@pytest.mark.parametrize("case", sorted(UNRESOLVED))
def test_an_unresolved_commit_then_power_loss_never_uses_a_mixed_pair(tmp_path, monkeypatch, case, fat):
    """D14: whatever the cut keeps, the next boot, with or without its redo
    input, never verifies a mixed pair; the FAT's return resolves it."""
    point, exc, extra = UNRESOLVED[case]
    for pi, prior in _crash_states(tmp_path, monkeypatch, point, exc, extra):
        assert pi.keyfile.read_bytes() in (prior, NEW_KEYFILE), "never a torn keyfile"
        pi.reboot(BOOT_B)
        _fat(pi, fat)
        assert _boot_checked(pi, prior) == 0
        assert _artifact_kept(pi) or fat == "present"
        _fat_restored(pi)
        pi.reboot(BOOT_C)
        assert pi.boot_transaction() == 0
        _assert_recovered(pi)


@pytest.mark.parametrize("fat", ["present", "unmounted", "unhardened"])
@pytest.mark.parametrize("point", IMPORT_POINTS)
def test_power_loss_at_any_step_with_unsynced_metadata_lost_never_uses_a_mixed_pair(
    tmp_path, monkeypatch, point, fat,
):
    """The crash matrix under the disk model: a cut before ``point`` may
    also revert any rename or unlink no directory fsync has covered yet."""
    for pi, prior in _crash_states(tmp_path, monkeypatch, point, PowerLoss):
        assert pi.keyfile.read_bytes() in (prior, NEW_KEYFILE)
        pi.reboot(BOOT_B)
        _fat(pi, fat)
        assert _boot_checked(pi, prior) == 0
        _fat_restored(pi)
        pi.reboot(BOOT_C)
        assert pi.boot_transaction() == 0
        _assert_recovered(pi)


@pytest.mark.parametrize("fat", ["unmounted", "unhardened"])
def test_an_interrupted_commit_stays_blocked_on_every_boot_until_its_redo_input_returns(pi, fat):
    """D14, repeated recovery boots: inside T5, then the FAT is missing for
    three boots. Each is Wi-Fi off and Ethernet on; the FAT's return
    redoes the pair once, and later boots neither re-import nor block."""
    prior = _seed_prior_profile(pi)
    pi.put(artifact())
    pi.fault_at = "keyfile.rename"
    with pytest.raises(PowerLoss):
        pi.run_import()
    assert _pair(pi)[0] == prior
    for boot in (BOOT_B, BOOT_C, BOOT_D):
        pi.reboot(boot)
        _fat(pi, fat)
        pi.calls.clear()
        assert pi.run_import() == 0
        assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_missing"), "I3"
        assert _boot_checked(pi, prior) == 0
        assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_missing")
        assert not pi.radio_on and pi.soft() == "1"
        assert ["radio", "wifi", "on"] not in pi.commands(pi.sources.nmcli)
        assert _pair(pi)[0] == prior and _artifact_kept(pi)
    _fat_restored(pi)
    pi.reboot(BOOT_E)
    assert pi.boot_transaction() == 0
    _assert_recovered(pi)
    pi.reboot(BOOT_F)
    pi.points.clear()
    assert pi.boot_transaction() == 0
    assert not any(p.startswith(("keyfile.", "intent")) for p in pi.points), "no re-import"
    assert (pi.radio_status["state"], pi.radio_on) == ("enabled", True)


def _torn(pi: Machine):
    data = bytearray((pi.boot / ARTIFACT).read_bytes())
    data[:17] = bytes(17)
    (pi.boot / ARTIFACT).write_bytes(bytes(data))


def _partial_only(pi: Machine):
    (pi.boot / ARTIFACT).rename(pi.boot / STAGING)


def _foreign_country(pi: Machine):
    pi.put(artifact(country="CH"))  # the kernel does not accept CH here


@pytest.mark.parametrize("damage,reason", [
    (_torn, "invalid_artifact"), (_partial_only, "partial_artifact"), (_foreign_country, "country_rejected"),
])
def test_an_unusable_artifact_after_an_interrupted_commit_never_resolves_the_pair(pi, damage, reason):
    """A refused artifact is still scrubbed (§17.3), but it cannot tell which
    keyfile the cut left, so Wi-Fi stays off until a valid one arrives."""
    prior = _seed_prior_profile(pi)
    pi.put(artifact())
    pi.fault_at = "keyfile.rename"
    with pytest.raises(PowerLoss):
        pi.run_import()
    damage(pi)
    pi.reboot(BOOT_B)
    assert pi.run_import() == 0
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_missing"), "I3"
    assert _boot_checked(pi, prior) == 0
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("refused", reason)
    assert pi.fat_names() == []
    assert pi.nm_started and not pi.radio_on and pi.soft() == "1"
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_missing")
    assert _pair(pi)[0] == prior
    pi.put(artifact())
    pi.reboot(BOOT_C)
    assert pi.boot_transaction() == 0
    _assert_recovered(pi)


@pytest.mark.parametrize("point", ["intent.create", "intent.write", "intent.fsync", "intent.rename", "intent.dirsync"])
def test_a_pair_guard_that_cannot_be_set_is_an_ordinary_commit_failure(pi, point):
    prior = _seed_prior_profile(pi)
    pi.put(artifact())
    pi.fault_at, pi.fault_exc = point, OSError
    assert pi.run_import() == 0
    _assert_prior_kept(pi, prior)
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("refused", "commit_failed")
    assert pi.radio_status["state"] == "country_verified"
    assert sorted(p.name for p in pi.state_dir.iterdir()) == ["country", "import-status"]


def test_a_failed_staging_cleanup_never_skips_the_rollback(pi, monkeypatch):
    """G14-P3a: the keyfile rename fails and removing its staging file fails
    too; the new intent is still withdrawn, so the prior pair is used."""
    prior = _seed_prior_profile(pi)
    pi.put(artifact())
    pi.fault_at, pi.fault_exc = "keyfile.rename", OSError
    real_unlink = os.unlink
    state = os.path.realpath(pi.state_dir)

    def unlink(path, *, dir_fd=None):
        if (dir_fd is not None and path == KEYFILE_TEMP and "keyfile.rename" in pi.points
                and os.readlink(f"/proc/self/fd/{dir_fd}") == state):
            raise OSError(5, "injected staging cleanup failure")
        return real_unlink(path, dir_fd=dir_fd)

    with monkeypatch.context() as m:
        m.setattr(wo.os, "unlink", unlink)
        assert pi.run_import() == 0
    _assert_prior_kept(pi, prior)
    assert (pi.import_status["outcome"], pi.import_status["reason"]) == ("refused", "commit_failed")
    assert pi.radio_status["state"] == "country_verified"
    assert not (pi.state_dir / PENDING).exists()


@pytest.mark.parametrize("operation", ["dir_fsync", "syncfs"])
def test_a_scrub_whose_sync_fails_is_failed_and_keeps_its_journal(pi, monkeypatch, operation):
    """G14-P1: pathname absence in the page cache does not acknowledge a
    failed FAT directory fsync or syncfs (§17.1, S1)."""
    pi.put(artifact())
    real_fsync = os.fsync
    fat_identity = (pi.boot.stat().st_dev, pi.boot.stat().st_ino)

    def fsync(fd):
        info = os.fstat(fd)
        if operation == "dir_fsync" and (info.st_dev, info.st_ino) == fat_identity:
            raise OSError(5, "FAT directory sync failed")
        return real_fsync(fd)

    def syncfs(fd):
        raise OSError(5, "FAT filesystem sync failed")

    with monkeypatch.context() as m:
        m.setattr(wo.os, "fsync", fsync)
        if operation == "syncfs":
            m.setattr(pi, "syncfs", syncfs)
        assert pi.run_import() == 0
    imported = pi.keyfile.read_bytes()
    assert pi.fat_names() == []  # the unlink worked; the sync is the only fault
    assert pi.import_status["scrub"] == "failed"
    assert (pi.state_dir / "journal").exists()
    pi.reboot(BOOT_B)
    assert pi.run_import() == 0
    assert (pi.import_status["scrub"], pi.import_status["boot_id"]) == ("resumed", BOOT_A)
    assert not (pi.state_dir / "journal").exists()
    assert pi.keyfile.read_bytes() == imported
    assert pi.soft() == "1" and pi.nm_may_start()


# The pair guard itself (new in D4.5.2 I1).

def test_the_pair_guard_is_the_pending_intent_in_the_state_directory():
    assert wo.PENDING_COUNTRY_NAME == PENDING
    assert PENDING not in "".join(wo.STATE_TEMPS), "I0 never deletes the guard"
    assert issubclass(wo.TransactionUnresolved, Exception)
    assert not issubclass(wo.TransactionUnresolved, (wo.OwnerError, OSError)), "never a classified refusal"


def test_the_guard_is_durable_before_the_keyfile_changes_and_cleared_only_after(pi):
    seen = {}
    pi.hooks["keyfile.rename"] = lambda: seen.update(at_rename=_pair(pi), guard=(pi.state_dir / PENDING).read_bytes())
    pi.hooks["intent_commit.rename"] = lambda: seen.update(at_commit=pi.keyfile.read_bytes())
    prior = _seed_prior_profile(pi)
    pi.put(artifact())
    assert pi.run_import() == 0
    assert seen["at_rename"] == (prior, PRIOR_INTENT), "the committed intent is untouched until T5c"
    assert seen["guard"] == NEW_INTENT
    assert seen["at_commit"] == NEW_KEYFILE
    order = [p for p in pi.points if p.startswith(("intent", "keyfile"))]
    assert order == ["keyfile.create", "keyfile.write", "keyfile.fsync", "intent.create", "intent.write",
                     "intent.fsync", "intent.rename", "intent.dirsync", "keyfile.rename", "keyfile.dirsync",
                     "keyfile_staging.dirsync", "intent_commit.rename", "intent_commit.dirsync"]


@pytest.mark.parametrize("plant", ["file", "directory", "symlink", "garbage"])
def test_any_guard_blocks_wifi_and_keeps_ethernet(pi, plant):
    _seed_prior_profile(pi)
    guard = pi.state_dir / PENDING
    if plant == "file":
        guard.write_bytes(NEW_INTENT)
    elif plant == "directory":
        guard.mkdir()
    elif plant == "symlink":
        guard.symlink_to(pi.state_dir / "country")
    else:
        guard.write_bytes(b"\x00\xff")
    assert pi.run_import() == 0
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_missing"), "I3"
    pi.nm_started = pi.nm_may_start()
    pi.radio_on_unit()
    assert pi.nm_started and not pi.radio_on and pi.soft() == "1"
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_missing")
    assert os.path.lexists(guard), "only a completed commit clears it"


def test_radio_on_never_enables_beside_a_guard(pi):
    _seed_prior_profile(pi)
    assert pi.run_import() == 0
    assert pi.radio_status["state"] == "country_verified"
    (pi.state_dir / PENDING).write_bytes(NEW_INTENT)
    pi.radio_on_unit()
    assert not pi.radio_on and pi.soft() == "1"
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_missing")
    assert ["radio", "wifi", "on"] not in pi.commands(pi.sources.nmcli)


@pytest.mark.parametrize("point", ["keyfile.create", "intent.rename", "keyfile.rename"])
def test_a_redo_whose_commit_fails_keeps_an_earlier_guard_and_the_artifact(pi, point):
    """An earlier boot's guard is not this attempt's to withdraw: its keyfile
    rename may have happened. The artifact stays as the redo input."""
    prior = _seed_prior_profile(pi)
    pi.put(artifact())
    pi.fault_at = "keyfile.dirsync"
    with pytest.raises(PowerLoss):
        pi.run_import()
    pi.reboot(BOOT_B)
    pi.fault_at, pi.fault_exc = point, OSError
    assert pi.boot_transaction() == wo.EXIT_INTERNAL
    assert (pi.state_dir / PENDING).exists() and _artifact_kept(pi)
    assert pi.nm_started and not pi.radio_on and pi.soft() == "1"
    assert pi.keyfile.read_bytes() in (prior, NEW_KEYFILE)
    pi.reboot(BOOT_C)
    assert pi.boot_transaction() == 0
    _assert_recovered(pi)


def test_without_any_artifact_a_guard_is_retried_and_reported_every_boot(pi):
    prior = _seed_prior_profile(pi)
    pi.put(artifact())
    pi.fault_at = "keyfile.rename"
    with pytest.raises(PowerLoss):
        pi.run_import()
    (pi.boot / ARTIFACT).unlink()  # the owner removed it elsewhere
    for boot in (BOOT_B, BOOT_C):
        pi.reboot(boot)
        assert pi.run_import() == 0
        assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_missing"), "I3"
        assert _boot_checked(pi, prior) == 0
        assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_missing")
        assert pi.nm_started and not pi.radio_on
        assert not (pi.state_dir / "import-status").exists()
        assert _pair(pi)[0] == prior


@pytest.mark.parametrize("case", sorted(UNRESOLVED))
def test_an_unresolved_commit_leaves_no_record_that_reads_as_this_boots_success(pi, monkeypatch, case):
    """An earlier boot's ``imported`` record stays, under its own boot_id,
    and is never this boot's success (§16.3 I4, §16.7)."""
    point, exc, extra = UNRESOLVED[case]
    _seed_prior_profile(pi)
    pi.put(artifact(country="NL"))
    assert pi.boot_transaction() == 0 and pi.radio_status["state"] == "enabled"
    prior, earlier = pi.keyfile.read_bytes(), (pi.state_dir / "import-status").read_bytes()
    assert _pair(pi) == (prior, PRIOR_INTENT)
    assert pi.radio_off_unit() == 0
    pi.reboot(BOOT_B)
    pi.put(artifact())
    pi.points.clear()
    pi.calls.clear()
    pi.fault_at, pi.fault_exc = point, exc
    with monkeypatch.context() as m:
        if extra is not None:
            extra(pi, m)
        assert pi.boot_transaction() == wo.EXIT_INTERNAL
    assert (pi.state_dir / "import-status").read_bytes() == earlier
    assert pi.import_status["boot_id"] == BOOT_A != pi.boot_id_file.read_text().strip()
    assert not (pi.run_dir / "radio-status").exists()
    assert pi.nm_started and not pi.radio_on and pi.soft() == "1"
    assert ["radio", "wifi", "on"] not in pi.commands(pi.sources.nmcli)
    pi.reboot(BOOT_C)
    _fat(pi, "unmounted")
    assert _boot_checked(pi, prior) == 0
    # No FAT names, no new record: boot A's "imported" stays beside this
    # boot's own radio verdict, told apart by boot_id.
    assert (pi.state_dir / "import-status").read_bytes() == earlier
    assert pi.radio_status["boot_id"] == BOOT_C
    if (pi.state_dir / PENDING).exists():
        assert pi.radio_status["reason"] == "country_missing"
    _fat_restored(pi)
    pi.reboot(BOOT_D)
    assert pi.boot_transaction() == 0
    _assert_recovered(pi)


@pytest.mark.parametrize("plant", ["file", "garbage", "symlink", "directory"])
def test_a_damaged_guard_beside_a_valid_artifact_is_redone_or_fails_closed(pi, plant):
    """A guard's content is never read. The redo renames over it; one it
    cannot replace fails closed, the artifact kept and Ethernet on."""
    prior = _seed_prior_profile(pi)
    guard = pi.state_dir / PENDING
    if plant == "file":
        guard.write_bytes(PRIOR_INTENT)
    elif plant == "garbage":
        guard.write_bytes(b"\x00\xff")
    elif plant == "symlink":
        guard.symlink_to(pi.state_dir / "country")
    else:
        guard.mkdir()
    pi.put(artifact())
    rc = _boot_checked(pi, prior)
    if plant != "directory":
        assert rc == 0
        _assert_recovered(pi)
        return
    assert rc == wo.EXIT_INTERNAL
    assert guard.is_dir() and _artifact_kept(pi)
    assert not (pi.state_dir / "import-status").exists()
    assert not (pi.run_dir / "radio-status").exists()
    assert not pi.radio_on and pi.soft() == "1"
    assert _pair(pi) == (prior, PRIOR_INTENT)


def test_a_guard_that_cannot_be_examined_blocks_wifi_and_keeps_ethernet(pi, monkeypatch):
    prior = _seed_prior_profile(pi)
    real_lstat = os.lstat

    def lstat(path, *args, **kwargs):
        if path == PENDING:
            raise OSError(5, "injected lstat failure")
        return real_lstat(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(wo.os, "lstat", lstat)
        assert _boot_checked(pi, prior) == 0
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_missing")
    assert not pi.radio_on and pi.soft() == "1"
    pi.reboot(BOOT_B)
    assert pi.boot_transaction() == 0 and pi.radio_status["state"] == "enabled"


def _redo_attempt(pi: Machine, m, point: str, *, first: str = "keyfile.dirsync",
                  first_keep: dict[str, int] | None = None, exc=PowerLoss):
    """A cut at ``first`` inside T5, losing whatever of its unsynced
    metadata ``first_keep`` says; the next boot's redo then stops at
    ``point`` with ``exc``, under the disk model. Returns both attempts'
    disks, the prior keyfile, the redo's exit code (``None`` if cut) and
    whether the redo found an earlier boot's guard."""
    prior = _seed_prior_profile(pi)
    pi.put(artifact())
    first_disk = Disk(pi)
    first_disk.install(m)
    pi.fault_at = first
    with pytest.raises(PowerLoss):
        pi.run_import()
    if first_keep is not None:
        first_disk.crash(first_keep)
    pi.reboot(BOOT_B)
    inherited = os.path.lexists(pi.state_dir / PENDING)
    pi.fault_at, pi.fault_exc = point, exc
    disk = Disk(pi)
    disk.install(m)
    try:
        rc = _boot_checked(pi, prior)
    except PowerLoss:
        rc = None
    return first_disk, disk, prior, rc, inherited


@pytest.mark.parametrize("point", IMPORT_POINTS)
def test_a_redo_cut_again_at_any_step_never_uses_a_mixed_pair(tmp_path, monkeypatch, point):
    """Repeated crashes and partial recovery: the redo is itself cut, losing
    any of its unsynced metadata; the next boot, without its FAT, stays off
    with Ethernet on; the FAT's return recovers."""
    with monkeypatch.context() as m:
        _, probe, _, _, _ = _redo_attempt(Machine(tmp_path / "probe"), m, point)
    for index, keep in enumerate(probe.choices()):
        pi = Machine(tmp_path / f"crash{index}")
        with monkeypatch.context() as m:
            _, disk, prior, _, _ = _redo_attempt(pi, m, point)
        assert (disk.shape(), disk.synced) == (probe.shape(), probe.synced), "deterministic"
        disk.crash(keep)
        assert pi.keyfile.read_bytes() in (prior, NEW_KEYFILE)
        pi.reboot(BOOT_C)
        _fat(pi, "unmounted")
        assert _boot_checked(pi, prior) == 0
        _fat_restored(pi)
        pi.reboot(BOOT_D)
        assert pi.boot_transaction() == 0
        _assert_recovered(pi)


# R-K2: the first cut lands before the keyfile rename. D4.5.2a-3 had by then
# committed the new country beside the prior keyfile, and only the artifact
# on the FAT could redo the pair. The redo is cut again or fails with an I/O
# error; T5 is where an I/O error leaves something to resolve.
RK2_FIRST_CUTS = ["intent.dirsync", "keyfile.rename"]
T5_POINTS = IMPORT_POINTS[:IMPORT_POINTS.index("intent_commit.dirsync") + 1]
RK2_REDOS = ([(point, PowerLoss) for point in IMPORT_POINTS]
             + [(point, OSError) for point in T5_POINTS])


def _assert_a_mixed_pair_is_guarded_and_off(pi: Machine, prior: bytes):
    guard = os.path.lexists(pi.state_dir / PENDING)
    if _pair(pi) not in ((prior, PRIOR_INTENT), (NEW_KEYFILE, NEW_INTENT)):
        assert guard, "a mixed profile/country pair always has its guard"
    if guard:
        assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_missing")
        assert not pi.radio_on and pi.soft() == "1"
        assert ["radio", "wifi", "on"] not in pi.commands(pi.sources.nmcli)


@pytest.mark.parametrize("fat", ["present", "unmounted", "unhardened"])
@pytest.mark.parametrize("first", RK2_FIRST_CUTS)
@pytest.mark.parametrize("point,exc", RK2_REDOS, ids=[f"{p}-{e.__name__}" for p, e in RK2_REDOS])
def test_a_redo_after_a_cut_before_the_keyfile_rename_never_uses_a_mixed_pair(
    tmp_path, monkeypatch, point, exc, first, fat,
):
    """R-K2 and D14 across two attempts: whatever either cut keeps of its
    unsynced metadata, no boot, with or without its FAT, verifies or
    enables a mixed pair; Ethernet always starts; a failed redo is exit 1
    with its redo input kept; the FAT's return, or a new artifact if a
    classified refusal consumed it, recovers the new pair."""
    with monkeypatch.context() as m:
        first_probe, _, _, _, _ = _redo_attempt(Machine(tmp_path / "probe"), m, point, first=first, exc=exc)
    for i, first_keep in enumerate(first_probe.choices()):
        with monkeypatch.context() as m:
            _, probe, _, _, _ = _redo_attempt(Machine(tmp_path / f"probe{i}"), m, point,
                                              first=first, first_keep=first_keep, exc=exc)
        for j, keep in enumerate(probe.choices()):
            pi = Machine(tmp_path / f"crash{i}-{j}")
            with monkeypatch.context() as m:
                _, disk, prior, rc, inherited = _redo_attempt(pi, m, point, first=first,
                                                               first_keep=first_keep, exc=exc)
            assert (disk.shape(), disk.synced) == (probe.shape(), probe.synced), "deterministic"
            # The redo boot itself (BOOT_B, FAT present).
            assert rc in ((None,) if exc is PowerLoss else (0, wo.EXIT_INTERNAL))
            if exc is OSError and inherited and rc == 0:
                # Only a fault the commit tolerates (keyfile_staging.dirsync)
                # lets it finish; an earlier boot's guard is never withdrawn.
                assert _pair(pi) == (NEW_KEYFILE, NEW_INTENT), "an earlier boot's guard is never withdrawn"
                assert not os.path.lexists(pi.state_dir / PENDING)
                assert pi.import_status["outcome"] == "imported"
            if rc == wo.EXIT_INTERNAL:
                assert _artifact_kept(pi), "the artifact stays the redo input"
                assert not (pi.run_dir / "radio-status").exists()
                assert not (pi.state_dir / "import-status").exists()
                assert pi.nm_started and not pi.radio_on and pi.soft() == "1"
            elif rc == 0:
                _assert_a_mixed_pair_is_guarded_and_off(pi, prior)
            # Power is cut after the redo.
            disk.crash(keep)
            assert pi.keyfile.read_bytes() in (prior, NEW_KEYFILE), "never a torn keyfile"
            kept = _artifact_kept(pi)
            pi.reboot(BOOT_C)
            _fat(pi, fat)
            assert _boot_checked(pi, prior) == 0
            _assert_a_mixed_pair_is_guarded_and_off(pi, prior)
            if fat == "present" and kept:
                _assert_recovered(pi)
            elif fat != "present":
                assert _artifact_kept(pi) == kept, "a FAT that is not hardened is never touched"
            _fat_restored(pi)
            if not _artifact_kept(pi) and _pair(pi) != (NEW_KEYFILE, NEW_INTENT):
                pi.put(artifact())  # the owner provisions again (§14.3)
            pi.reboot(BOOT_D)
            assert pi.boot_transaction() == 0
            _assert_recovered(pi)


@pytest.mark.parametrize("where", ["fat", "root"])
def test_a_sync_that_keeps_failing_is_never_reported_as_success(pi, monkeypatch, capfd, where):
    """D4.5.2 I1 decision D1d: on every boot it lasts, a failing FAT sync stays
    ``scrub=failed`` with its journal, and a failing keyfile directory sync
    stays exit 1 with guard and artifact. Diagnostics are reason codes only."""
    prior = _seed_prior_profile(pi)
    pi.put(artifact())
    target = pi.boot if where == "fat" else pi.connections
    identity = (target.stat().st_dev, target.stat().st_ino)
    real_fsync = os.fsync

    def fsync(fd):
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino) == identity:
            raise OSError(5, "injected sync failure")
        return real_fsync(fd)

    with monkeypatch.context() as m:
        m.setattr(wo.os, "fsync", fsync)
        for boot in (BOOT_A, BOOT_B, BOOT_C):
            pi.reboot(boot)
            rc = _boot_checked(pi, prior)
            if where == "fat":
                assert rc == 0
                assert (pi.import_status["boot_id"], pi.import_status["scrub"]) == (BOOT_A, "failed")
                assert (pi.state_dir / "journal").exists()
            else:
                assert rc == wo.EXIT_INTERNAL
                assert _artifact_kept(pi) and (pi.state_dir / PENDING).exists()
                assert not (pi.state_dir / "import-status").exists()
                assert not pi.radio_on and pi.soft() == "1"
    _, err = capfd.readouterr()
    for line in err.splitlines():
        assert re.fullmatch(r"nodegarden-wifi: [a-z_=. :;,0-9-]+", line), line
    for secret in SECRETS:
        assert secret.decode("latin-1") not in err
    for path, data in pi.all_bytes():
        if path != pi.keyfile and pi.boot not in path.parents:
            assert not any(secret in data for secret in SECRETS), path
    if where == "root":
        assert err.count("import unresolved reason=keyfile_durability_unknown") == 3
    pi.reboot(BOOT_D)
    assert pi.boot_transaction() == 0
    if where == "fat":
        assert (pi.import_status["boot_id"], pi.import_status["scrub"]) == (BOOT_A, "resumed")
        assert not (pi.state_dir / "journal").exists()
    else:
        _assert_recovered(pi)


# §16.5 "Committed country not verifiable on a later boot", in every form
# the regulatory query can fail (G15 prequalification, product gaps).

@pytest.mark.parametrize("failure", ["reg_set_fails", "reg_get_fails", "reg_get_unparseable",
                                     "only_phy_reports_intent"])
def test_any_unverifiable_committed_country_fails_closed_keeps_the_pair_and_recovers(pi, failure):
    pi.put(artifact(country="DE"))
    assert pi.boot_transaction() == 0 and pi.radio_on
    assert pi.radio_off_unit() == 0
    keyfile, intent = pi.keyfile.read_bytes(), pi.intent
    pi.reboot(BOOT_B)
    pi.calls.clear()
    real, s = pi.run, pi.sources

    def run(argv, timeout):
        if failure == "reg_set_fails" and argv[:3] == [s.iw, "reg", "set"]:
            pi.calls.append(list(argv))
            return 1, b""
        if argv == [s.iw, "reg", "get"]:
            if failure == "reg_get_fails":
                pi.calls.append(list(argv))
                return 1, b""
            if failure == "reg_get_unparseable":
                pi.calls.append(list(argv))
                return 0, b"garbage\n"
            if failure == "only_phy_reports_intent":
                pi.calls.append(list(argv))
                return 0, (b"global\ncountry 00: DFS-UNSET\n\t(2402 - 2472 @ 40), (N/A, 20), (N/A)\n\n"
                           b"phy#0 (self-managed)\ncountry DE: DFS-ETSI\n\t(2400 - 2483 @ 40), (N/A, 20), (N/A)\n")
        return real(argv, timeout)

    if failure == "reg_set_fails":
        pi.global_cc = "DE"  # a domain that already reads DE verifies nothing
    pi.run = run
    assert pi.boot_transaction() == 0
    assert pi.nm_started
    assert (pi.radio_status["state"], pi.radio_status["reason"]) == ("blocked", "country_unverified")
    assert not pi.radio_on and pi.soft() == "1"
    assert ["radio", "wifi", "on"] not in pi.commands(pi.sources.nmcli)
    assert (pi.keyfile.read_bytes(), pi.intent) == (keyfile, intent)
    pi.run = real
    pi.reboot(BOOT_C)
    assert pi.boot_transaction() == 0
    assert (pi.radio_status["state"], pi.radio_status["boot_id"]) == ("enabled", BOOT_C)
    assert pi.radio_on and pi.soft() == "0"


# ── units and dependency graph (§16.2) ─────────────────────────


def _directives(path: Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    section = ""
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            section = line
            continue
        key, _, value = line.partition("=")
        out.setdefault(f"{section}{key}", []).append(value)
    return out


def test_import_unit_has_exactly_the_selected_directives():
    d = _directives(IMPORT_UNIT)
    assert d["[Unit]After"] == ["local-fs.target boot-firmware.mount systemd-rfkill.service"]
    assert d["[Unit]Before"] == ["network-pre.target NetworkManager.service nodegarden-wifi-radio.service"]
    assert d["[Unit]Wants"] == ["network-pre.target"]
    assert d["[Service]Type"] == ["oneshot"]
    assert d["[Service]RemainAfterExit"] == ["yes"]
    assert d["[Service]TimeoutStartSec"] == ["90s"]
    assert d["[Service]Restart"] == ["no"]
    assert d["[Service]UMask"] == ["0077"]
    assert d["[Service]LimitCORE"] == ["0"]
    assert d["[Service]StandardInput"] == ["null"]
    assert d["[Service]ExecStart"] == [
        "/usr/bin/python3 -I -B /usr/lib/nodegarden-appliance/wifi/wifi_owner.py import"
    ]
    assert d["[Install]WantedBy"] == ["NetworkManager.service multi-user.target"]
    for key in d:
        name = key.split("]", 1)[1]
        assert name not in ("Requires", "BindsTo", "Requisite", "RequiresMountsFor", "OnFailure",
                            "DefaultDependencies", "PartOf"), key
        assert not name.startswith(("Condition", "Assert")), key
        assert not name.startswith(("Protect", "Private", "ReadWrite", "ReadOnly", "Inaccessible",
                                    "Temporary", "Bind", "RootDirectory", "RootImage")), key


def test_radio_unit_has_exactly_the_selected_directives():
    d = _directives(RADIO_UNIT)
    assert d["[Unit]After"] == ["NetworkManager.service nodegarden-wifi-import.service"]
    assert d["[Unit]Requisite"] == ["NetworkManager.service"]
    assert d["[Unit]PartOf"] == ["NetworkManager.service"]
    assert d["[Service]Type"] == ["oneshot"]
    assert d["[Service]RemainAfterExit"] == ["yes"]
    assert d["[Service]TimeoutStartSec"] == ["30s"]
    assert d["[Service]Restart"] == ["no"]
    assert d["[Service]StandardInput"] == ["null"]
    assert d["[Service]ExecStart"] == [
        "/usr/bin/python3 -I -B /usr/lib/nodegarden-appliance/wifi/wifi_owner.py radio-on"
    ]
    assert d["[Service]ExecStop"] == [
        "/usr/bin/python3 -I -B /usr/lib/nodegarden-appliance/wifi/wifi_owner.py radio-off"
    ]
    assert d["[Install]WantedBy"] == ["NetworkManager.service"]
    assert "[Unit]Requires" not in d and "[Unit]BindsTo" not in d


def test_networkmanager_gate_dropin_has_exactly_its_two_conditions():
    run = f"{wo.RUN_PARENT}/{wo.OWNER_DIR}"
    assert _directives(GATE_DROPIN) == {
        "[Unit]ConditionPathExists": [f"{run}/{wo.NM_PERMIT_NAME}", f"!{run}/{wo.NM_HOLD_NAME}"],
    }
    # Read when NetworkManager's start job runs: after the importer's job,
    # which every transaction that starts NetworkManager contains.
    importer = _directives(IMPORT_UNIT)
    assert "NetworkManager.service" in importer["[Unit]Before"][0].split()
    assert "NetworkManager.service" in importer["[Install]WantedBy"][0].split()
    # The importer's own exit status never gates NetworkManager.
    assert not any(key.split("]", 1)[1] in ("Requires", "BindsTo", "Requisite", "RequiredBy")
                   for key in importer)


def test_no_unit_edge_to_or_from_convergence():
    for unit in (IMPORT_UNIT, RADIO_UNIT, GATE_DROPIN, SAVED_DROPIN):
        assert "nodegarden-appliance-converge" not in unit.read_text()
    converge = REPO_ROOT / "scripts/appliance/firstboot"
    for path in converge.iterdir():
        assert "nodegarden-wifi" not in path.read_text(), path


def test_unit_graph_verifies_with_systemd_analyze(tmp_path):
    """Static graph check with the real systemd: both units, NetworkManager
    (a stub, since the host has none) and their enablement links, plus a
    whole multi-user.target transaction, must load with no ordering cycle."""
    if not shutil.which("systemd-analyze"):
        pytest.skip("systemd-analyze not installed")
    for unit in (IMPORT_UNIT, RADIO_UNIT):
        (tmp_path / unit.name).write_text(unit.read_text().replace(
            "/usr/lib/nodegarden-appliance/wifi/wifi_owner.py", str(OWNER_PATH)))
    (tmp_path / "NetworkManager.service").write_text(
        "[Unit]\nDescription=stub\nAfter=network-pre.target\nBefore=network.target\n"
        "[Service]\nType=simple\nExecStart=/bin/true\n"
    )
    (tmp_path / "NetworkManager.service.d").mkdir()
    (tmp_path / "NetworkManager.service.d" / GATE_DROPIN.name).write_text(GATE_DROPIN.read_text())
    for wants, units in (
        ("NetworkManager.service.wants", ("nodegarden-wifi-import.service", "nodegarden-wifi-radio.service")),
        ("multi-user.target.wants", ("nodegarden-wifi-import.service", "NetworkManager.service")),
    ):
        (tmp_path / wants).mkdir()
        for unit in units:
            (tmp_path / wants / unit).symlink_to(tmp_path / unit)
    env = {**os.environ, "SYSTEMD_UNIT_PATH": f"{tmp_path}:"}
    for args in (
        [str(tmp_path / "NetworkManager.service"), str(tmp_path / IMPORT_UNIT.name),
         str(tmp_path / RADIO_UNIT.name)],
        ["multi-user.target"],
    ):
        result = subprocess.run(["systemd-analyze", "verify", "--man=no", *args],
                                text=True, capture_output=True, env=env)
        assert result.returncode == 0, result.stderr
        assert "cycle" not in result.stderr.lower(), result.stderr


def _systemd_says_nm_may_start(pi: Machine, units: Path) -> bool:
    """The real systemd's verdict on NetworkManager's start conditions: the
    shipped drop-in, its /run paths moved onto this Pi, on a stub unit."""
    (units / "NetworkManager.service.d").mkdir(parents=True, exist_ok=True)
    (units / "NetworkManager.service").write_text(
        "[Unit]\nDescription=stub\n[Service]\nExecStart=/bin/true\n")
    (units / "NetworkManager.service.d" / GATE_DROPIN.name).write_text(
        GATE_DROPIN.read_text().replace(f"{wo.RUN_PARENT}/", f"{pi.root}{wo.RUN_PARENT}/"))
    result = subprocess.run(["systemd-analyze", "condition", "--unit=NetworkManager.service"],
                            text=True, capture_output=True,
                            env={**os.environ, "SYSTEMD_UNIT_PATH": f"{units}:"})
    output = result.stdout + result.stderr
    assert result.returncode in (0, 1), output
    # systemd reports each condition it evaluates and stops at the first that
    # fails; a start needs both, evaluated on this Pi's paths.
    evaluated = re.findall(r"ConditionPathExists=!?(\S+) (succeeded|failed)\.", output)
    assert evaluated and all(path.startswith(f"{pi.root}{wo.RUN_PARENT}/") for path, _ in evaluated), output
    if result.returncode == 0:
        assert [verdict for _, verdict in evaluated] == ["succeeded", "succeeded"], output
    else:
        assert evaluated[-1][1] == "failed", output
    return result.returncode == 0


def _killed_at(point: str):
    def setup(pi: Machine):
        pi.nm_state.write_bytes(b"[main]\nWirelessEnabled=true\n")
        pi.put(artifact())
        pi.fault_at = point
    return setup


SYSTEMD_SCENARIOS = {
    # Wi-Fi provisioning outcomes: NetworkManager, and Ethernet, start.
    "imported": (lambda pi: pi.put(artifact()), True),
    **{case: (setup, True) for case, setup in ORDINARY_FAILURES.items()},
    "killed_after_the_gate": (_killed_at("keyfile.create"), True),
    # Network-owner invariant failures: NetworkManager does not start.
    "nm_query_failed": (lambda pi: setattr(pi, "systemctl_rc", 1), False),
    "nm_query_unrunnable": (lambda pi: setattr(pi, "systemctl_rc", 127), False),
    "nm_state_maintenance": (lambda pi: setattr(pi, "nm_unit", "maintenance"), False),
    "nm_already_active": (lambda pi: setattr(pi, "nm_unit", "active"), False),
    "nm_state_file_unfenceable": (lambda pi: pi.nm_state.write_bytes(b"[main\nWirelessEnabled=true\n"), False),
    "killed_before_the_gate": (_killed_at("nm_state.rename"), False),
}


def test_networkmanager_starts_exactly_when_the_real_systemd_says_so(tmp_path):
    """Every scenario through the real importer, then the real systemd's
    condition check of the shipped drop-in; the fixture's evaluator agrees."""
    if not shutil.which("systemd-analyze"):
        pytest.skip("systemd-analyze not installed")
    for name, (setup, expected) in SYSTEMD_SCENARIOS.items():
        pi = Machine(tmp_path / name)
        _seed_prior_profile(pi)
        setup(pi)
        try:
            pi.run_import()
        except PowerLoss:
            pass
        assert _systemd_says_nm_may_start(pi, tmp_path / name / "units") is expected, name
        assert pi.nm_may_start() is expected, name

    # Within one boot: held once, held for good, whatever the query says next.
    pi = Machine(tmp_path / "sticky")
    pi.put(artifact())
    pi.systemctl_rc = 1
    pi.run_import()
    pi.systemctl_rc = 0
    pi.run_import()
    assert not _systemd_says_nm_may_start(pi, tmp_path / "sticky" / "units")
    assert pi.fat_names() == [ARTIFACT]
    # A rerun against a NetworkManager that is already running shuts the gate
    # for any later start.
    pi = Machine(tmp_path / "rerun_active")
    pi.run_import()
    assert _systemd_says_nm_may_start(pi, tmp_path / "rerun_active" / "units")
    pi.nm_unit = "active"
    pi.run_import()
    assert not _systemd_says_nm_may_start(pi, tmp_path / "rerun_active" / "units")
    # No importer run at all: no permit.
    pi = Machine(tmp_path / "never_ran")
    assert not _systemd_says_nm_may_start(pi, tmp_path / "never_ran" / "units")


# ── saved wlan rfkill state (§16.2.4) ──────────────────────────


WLAN = "platform-fe300000.mmcnr:wlan"
USB_WLAN = "platform-fd500000.pcie-pci-0000:01:00.0-usb-0:1.3:1.0:wlan"
BLUETOOTH = "platform-fe201000.serial-serial0-serial0-0:bluetooth"
EXEC_START_PRE = "/usr/bin/python3 -I -B /usr/lib/nodegarden-appliance/wifi/wifi_owner.py rfkill-saved-block"


def _saved_dir(tmp_path: Path, entries: dict[str, str]) -> tuple[Path, "wo.Sources"]:
    saved = tmp_path / "var/lib/systemd/rfkill"
    saved.mkdir(parents=True)
    saved.chmod(0o755)
    for name, value in entries.items():
        (saved / name).write_text(value)
        (saved / name).chmod(0o644)
    sources = wo.Sources(saved_rfkill=str(saved), owner_uid=os.geteuid(), owner_gid=os.getegid())
    return saved, sources


def _blocked_file(path: Path) -> bool:
    info = os.lstat(path)
    return (stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o644 and info.st_nlink == 1
            and path.read_bytes() == b"1\n")


def test_every_saved_wlan_value_other_than_blocked_is_replaced_by_blocked(tmp_path):
    saved, sources = _saved_dir(tmp_path, {
        WLAN: "0\n", USB_WLAN: "1\n", BLUETOOTH: "0\n",
        # systemd 257 names a device without an ID_PATH plain "wlan".
        "wlan": "0\n",
        # parse_boolean() spellings, garbage, empty and oversize: never kept.
        "yes:wlan": "yes\n", "odd:wlan": "maybe\n", "empty:wlan": "", "big:wlan": "1\n" + "x" * 200,
        "spaced:wlan": " 1\n",
        # systemd's own atomic-write temporary: not a name it restores from.
        ".#platform-fe300000.mmcnr:wlanAbCdEf": "0\n",
    })
    (saved / "loose:wlan").write_text("1\n")
    (saved / "loose:wlan").chmod(0o666)  # writable by others: replaced
    os.link(saved / "big:wlan", saved / "twin:wlan")  # hard-linked: replaced
    kept_inode = (saved / USB_WLAN).stat().st_ino

    assert wo.run_rfkill_saved_block(sources, wo.System()) == wo.EXIT_OK

    wlan_names = [WLAN, USB_WLAN, "wlan", "yes:wlan", "odd:wlan", "empty:wlan", "big:wlan",
                  "spaced:wlan", "loose:wlan", "twin:wlan"]
    for name in wlan_names:
        assert _blocked_file(saved / name), name
    # Already exactly blocked: kept, not rewritten.
    assert (saved / USB_WLAN).stat().st_ino == kept_inode
    # Other radio types and systemd's temporaries: untouched. No temp left.
    assert (saved / BLUETOOTH).read_text() == "0\n"
    assert (saved / ".#platform-fe300000.mmcnr:wlanAbCdEf").read_text() == "0\n"
    assert sorted(p.name for p in saved.iterdir()) == sorted(
        wlan_names + [BLUETOOTH, ".#platform-fe300000.mmcnr:wlanAbCdEf"])
    # Idempotent: the next start finds everything blocked and writes nothing.
    assert wo.block_saved_wlan_states(sources, wo.System()) == (len(wlan_names), 0)


def test_a_saved_blocked_wlan_state_stays_safe_and_untouched(tmp_path):
    saved, sources = _saved_dir(tmp_path, {WLAN: "1\n", BLUETOOTH: "1\n"})
    before = {p.name: (p.stat().st_ino, p.stat().st_mtime_ns) for p in saved.iterdir()}
    assert wo.run_rfkill_saved_block(sources, wo.System()) == wo.EXIT_OK
    assert {p.name: (p.stat().st_ino, p.stat().st_mtime_ns) for p in saved.iterdir()} == before
    assert wo.block_saved_wlan_states(sources, wo.System()) == (1, 0)


def test_no_saved_directory_holds_nothing_to_restore_and_is_not_created(tmp_path):
    sources = wo.Sources(saved_rfkill=str(tmp_path / "var/lib/systemd/rfkill"),
                         owner_uid=os.geteuid(), owner_gid=os.getegid())
    assert wo.run_rfkill_saved_block(sources, wo.System()) == wo.EXIT_OK
    assert not (tmp_path / "var").exists()


@pytest.mark.parametrize("plant", ["symlink", "dangling", "directory", "fifo"])
def test_a_wlan_entry_that_is_not_a_regular_file_refuses_and_nothing_is_written(tmp_path, plant, capsys):
    saved, sources = _saved_dir(tmp_path, {WLAN: "0\n", "a:wlan": "0\n"})
    outside = tmp_path / "outside"
    outside.write_text("0\n")
    odd = saved / "odd:wlan"
    if plant == "symlink":
        odd.symlink_to(outside)
    elif plant == "dangling":
        odd.symlink_to(tmp_path / "nowhere")
    elif plant == "directory":
        odd.mkdir()
    else:
        os.mkfifo(odd)

    assert wo.run_rfkill_saved_block(sources, wo.System()) != wo.EXIT_OK
    assert "REFUSED saved wlan rfkill state not proven blocked: saved_state_not_regular" in capsys.readouterr().err
    # Refused before any write: neither followed nor repaired, and the other
    # entries are not half-done.
    assert (saved / WLAN).read_text() == "0\n" and (saved / "a:wlan").read_text() == "0\n"
    assert outside.read_text() == "0\n"
    assert not (tmp_path / "nowhere").exists()
    assert odd.is_symlink() or odd.is_dir() or stat.S_ISFIFO(odd.lstat().st_mode)


@pytest.mark.parametrize("plant", ["mode_0777", "mode_0775", "symlink", "file", "foreign_owner"])
def test_an_untrusted_saved_directory_refuses(tmp_path, plant):
    saved, sources = _saved_dir(tmp_path, {WLAN: "0\n"})
    if plant.startswith("mode_"):
        saved.chmod(int(plant[5:], 8))
    elif plant == "symlink":
        real = tmp_path / "real"
        saved.rename(real)
        saved.symlink_to(real)
    elif plant == "file":
        shutil.rmtree(saved)
        saved.write_text("0\n")
    else:
        sources = dataclasses.replace(sources, owner_uid=os.geteuid() + 1)
    assert wo.run_rfkill_saved_block(sources, wo.System()) != wo.EXIT_OK
    target = tmp_path / "real" / WLAN if plant == "symlink" else saved / WLAN
    if plant != "file":
        assert target.read_text() == "0\n"


@pytest.mark.parametrize("point", [
    "saved_rfkill.create", "saved_rfkill.write", "saved_rfkill.fsync", "saved_rfkill.rename",
    "saved_rfkill.dirsync", "saved_rfkill.verify",
])
def test_any_io_or_atomic_replace_failure_exits_non_zero(tmp_path, point):
    saved, sources = _saved_dir(tmp_path, {WLAN: "0\n"})

    def fault(at: str):
        if at == point:
            raise OSError(5, "EIO")

    assert wo.run_rfkill_saved_block(sources, wo.System(fault=fault)) != wo.EXIT_OK
    # Before the rename the old value stands; from it on, the new one. Either
    # way the start failed, and no temporary is left behind.
    expected = "0\n" if point in ("saved_rfkill.create", "saved_rfkill.write", "saved_rfkill.fsync",
                                  "saved_rfkill.rename") else "1\n"
    assert (saved / WLAN).read_text() == expected
    assert sorted(p.name for p in saved.iterdir()) == [WLAN]


def test_an_unexpected_exception_exits_non_zero(tmp_path):
    saved, sources = _saved_dir(tmp_path, {WLAN: "0\n"})

    def fault(at: str):
        raise RuntimeError(at)

    assert wo.run_rfkill_saved_block(sources, wo.System(fault=fault)) != wo.EXIT_OK


def test_a_value_changed_after_the_replace_is_caught_by_the_final_proof(tmp_path, capsys):
    saved, sources = _saved_dir(tmp_path, {WLAN: "0\n"})

    def fault(at: str):
        if at == "saved_rfkill.verify":
            (saved / "late:wlan").write_text("0\n")

    assert wo.run_rfkill_saved_block(sources, wo.System(fault=fault)) != wo.EXIT_OK
    assert "saved_state_unverified" in capsys.readouterr().err


@pytest.mark.parametrize("point", ["saved_rfkill.create", "saved_rfkill.fsync", "saved_rfkill.rename",
                                   "saved_rfkill.dirsync"])
def test_power_loss_while_blocking_leaves_old_or_new_and_the_next_boot_finishes(tmp_path, point):
    saved, sources = _saved_dir(tmp_path, {WLAN: "0\n"})

    def fault(at: str):
        if at == point:
            raise PowerLoss(at)

    with pytest.raises(PowerLoss):
        wo.block_saved_wlan_states(sources, wo.System(fault=fault))
    assert (saved / WLAN).read_text() in ("0\n", "1\n")
    # The next boot's first systemd-rfkill start runs the step again first.
    assert wo.run_rfkill_saved_block(sources, wo.System()) == wo.EXIT_OK
    assert _blocked_file(saved / WLAN)
    assert sorted(p.name for p in saved.iterdir()) == [WLAN]


def test_the_command_word_is_the_drop_ins_and_nothing_else_reaches_it():
    assert wo.COMMANDS["rfkill-saved-block"] is wo.run_rfkill_saved_block
    assert wo.main(["wifi_owner.py", "rfkill-saved-block", "extra"]) == wo.EXIT_USAGE


def _systemd_rfkill_start(pi: Machine, sources: "wo.Sources", saved: Path, *, hardened: bool) -> bool:
    """One systemd-rfkill start as systemd 257 runs it on the image: the
    drop-in's ExecStartPre= first; only if it exits 0 does ExecStart run and,
    at the wlan device's ADD, restore the saved value (``load_state``)."""
    if hardened and wo.run_rfkill_saved_block(sources, wo.System()) != wo.EXIT_OK:
        return False  # the start failed: ExecStart never ran, nothing restored
    entry = saved / WLAN
    if entry.exists():
        value = entry.read_text().split("\n", 1)[0]
        if value in ("0", "1"):
            pi.set_soft(value)
    return True


@pytest.mark.parametrize("saved_value", ["0\n", "1\n", None, "symlink"])
def test_no_saved_state_lifts_the_kernel_block_before_the_importer(tmp_path, saved_value):
    """§16.2.4 end to end on the fixture Pi: the kernel registers wlan blocked
    (default_state=0); systemd-rfkill starts and may restore; only then does
    the importer run. After a Wi-Fi-enabled shutdown or a power cut the saved
    value is "0" (§9.3 Q4)."""
    pi = Machine(tmp_path)
    saved = pi.root / "var/lib/systemd/rfkill"
    saved.mkdir(parents=True)
    saved.chmod(0o755)
    sources = dataclasses.replace(pi.sources, saved_rfkill=str(saved))

    def boot(hardened: bool) -> tuple[bool, str, str]:
        for entry in saved.iterdir():
            entry.unlink()
        if saved_value == "symlink":
            (saved / WLAN).symlink_to(pi.root / "zero")
            (pi.root / "zero").write_text("0\n")
        elif saved_value is not None:
            (saved / WLAN).write_text(saved_value)
        pi.reboot(BOOT_B if hardened else BOOT_C)
        assert pi.soft() == "1"  # rfkill default_state=0
        ran = _systemd_rfkill_start(pi, sources, saved, hardened=hardened)
        before_importer = pi.soft()
        assert pi.run_import() == 0
        return ran, before_importer, pi.soft()

    ran, before_importer, after = boot(hardened=True)
    # The kernel's block is never lifted before the importer, whatever was
    # saved; a refused proof only stops systemd-rfkill.
    assert (before_importer, after) == ("1", "1")
    assert ran is (saved_value != "symlink")
    # The importer, NetworkManager's permit (Ethernet) and the fail-closed
    # radio state do not depend on systemd-rfkill having run.
    assert (pi.run_dir / "nm-permit").exists() and not (pi.run_dir / "nm-hold").exists()
    assert pi.radio_status["state"] == "blocked"
    if saved_value == "0\n":
        # Without the drop-in, RF was unblocked from the restore to the fence.
        assert boot(hardened=False)[1:] == ("0", "1")


def test_systemd_rfkill_dropin_is_exactly_one_execstartpre_and_its_ordering():
    assert _directives(SAVED_DROPIN) == {
        "[Unit]After": ["systemd-remount-fs.service"],
        "[Service]ExecStartPre": [EXEC_START_PRE],
    }
    # No "-" (failure ignored) or "+"/"!" (privilege) prefix; it neither
    # resets nor replaces ExecStart=, start limits or failure actions, and
    # adds no dependency on or from anything.
    text = SAVED_DROPIN.read_text()
    assert "[Install]" not in text
    for forbidden in ("ExecStart=", "Wants=", "Requires=", "Requisite=", "BindsTo=", "PartOf=",
                      "OnFailure=", "FailureAction=", "StartLimit", "Restart=", "Before="):
        assert not re.search(rf"^{forbidden}", text, re.M), forbidden


def test_no_separate_saved_rfkill_unit_is_shipped():
    assert not (WIFI_DIR / "nodegarden-wifi-rfkill-saved.service").exists()
    assert sorted(p.name for p in WIFI_DIR.iterdir() if p.suffix in (".service", ".conf")) == [
        "nodegarden-wifi-gate.conf", "nodegarden-wifi-import.service", "nodegarden-wifi-radio.service",
        "nodegarden-wifi-rfkill-saved.conf"]


_HARD_DEPENDENCIES = ("Requires", "Requisite", "BindsTo", "PartOf", "Upholds", "PropagatesStopTo",
                      "OnSuccess", "OnFailure", "RequiredBy", "UpheldBy")


def test_no_shipped_unit_depends_on_systemd_rfkill_so_its_failure_stops_nothing():
    """A failed ExecStartPre= fails systemd-rfkill.service (and, at its start
    limit, the socket). Only ordering ever names it, so the importer,
    NetworkManager, Ethernet and boot are not held."""
    for path in (IMPORT_UNIT, RADIO_UNIT, GATE_DROPIN, SAVED_DROPIN):
        for key, values in _directives(path).items():
            if key.split("]", 1)[1] in _HARD_DEPENDENCIES + ("Wants", "WantedBy"):
                assert not any("rfkill" in v for v in values), (path.name, key)
    assert "systemd-rfkill.service" in _directives(IMPORT_UNIT)["[Unit]After"][0]


def _order_edges() -> set[tuple[str, str]]:
    """``(earlier, later)`` from every shipped unit's After=/Before=, with the
    systemd-rfkill drop-in applied to systemd-rfkill.service."""
    edges = set()
    for path, unit in ((IMPORT_UNIT, IMPORT_UNIT.name), (RADIO_UNIT, RADIO_UNIT.name),
                       (SAVED_DROPIN, "systemd-rfkill.service")):
        d = _directives(path)
        for value in d.get("[Unit]After", []):
            edges |= {(other, unit) for other in value.split()}
        for value in d.get("[Unit]Before", []):
            edges |= {(unit, other) for other in value.split()}
    return edges


def _reaches(edges: set[tuple[str, str]], a: str, b: str) -> bool:
    seen, todo = set(), [a]
    while todo:
        node = todo.pop()
        if node == b:
            return True
        if node not in seen:
            seen.add(node)
            todo += [later for earlier, later in edges if earlier == node]
    return False


def test_every_boot_component_that_can_unblock_wlan_runs_in_the_frozen_order():
    """systemd-rfkill (its ExecStartPre= proof, then any restore) -> importer
    (fence, country) -> NetworkManager (gated) -> radio owner (only enable)."""
    edges = _order_edges()
    chain = ["systemd-rfkill.service", IMPORT_UNIT.name, "NetworkManager.service", RADIO_UNIT.name]
    for earlier, later in zip(chain, chain[1:]):
        assert (earlier, later) in edges, (earlier, later)
    for i, a in enumerate(chain):
        for b in chain[:i]:
            assert not _reaches(edges, a, b), f"{a} is ordered before {b}"


# systemd 257.x (Debian/Raspberry Pi OS trixie), verbatim but for comments.
SYSTEMD_RFKILL_SERVICE = (
    "[Unit]\nDescription=Load/Save RF Kill Switch Status\nDocumentation=man:systemd-rfkill.service(8)\n"
    "ConditionPathExists=!/etc/initrd-release\n\nDefaultDependencies=no\n"
    "BindsTo=sys-devices-virtual-misc-rfkill.device\nConflicts=shutdown.target\n"
    "After=sys-devices-virtual-misc-rfkill.device\nBefore=shutdown.target\n\n"
    "[Service]\nExecStart=/usr/lib/systemd/systemd-rfkill\nNoNewPrivileges=yes\n"
    "StateDirectory=systemd/rfkill\nTimeoutSec=90s\nType=notify\n")
SYSTEMD_RFKILL_SOCKET = (
    "[Unit]\nDescription=Load/Save RF Kill Switch Status /dev/rfkill Watch\n"
    "Documentation=man:systemd-rfkill.socket(8)\nConditionPathExists=!/etc/initrd-release\n\n"
    "DefaultDependencies=no\nBindsTo=sys-devices-virtual-misc-rfkill.device\n"
    "After=sys-devices-virtual-misc-rfkill.device systemd-remount-fs.service\n"
    "Conflicts=shutdown.target\nBefore=shutdown.target\nRequiresMountsFor=/var/lib/systemd/rfkill\n\n"
    "[Socket]\nListenSpecial=/dev/rfkill\nWritable=yes\n")


def _check_trixie_rfkill_units(unit_dir: Path):
    os_release = platform.freedesktop_os_release()
    if (os_release.get("ID") not in ("debian", "raspbian")
            or os_release.get("VERSION_CODENAME") != "trixie"):
        pytest.skip("vendor-unit integration check requires Debian/Raspberry Pi OS Trixie")
    # Gate on the OS, never on the systemd version, file availability or
    # matching content: missing or changed units on Trixie must fail.
    strip = lambda t: "\n".join(l for l in t.splitlines() if not l.startswith("#")).strip()
    for name, pinned in (("systemd-rfkill.service", SYSTEMD_RFKILL_SERVICE),
                         ("systemd-rfkill.socket", SYSTEMD_RFKILL_SOCKET)):
        assert strip((unit_dir / name).read_text()) == pinned.strip(), name


def test_the_host_systemd_rfkill_units_match_the_pinned_trixie_text():
    """On Trixie, enforce the complete vendor text the ExecStartPre= design
    relies on: Type=notify, StateDirectory= before ExecStartPre=, no sandbox
    hiding saved state and no failure action. Other distributions' units
    are irrelevant; the pinned graph below is verified on every CI host."""
    _check_trixie_rfkill_units(Path("/usr/lib/systemd/system"))


@pytest.fixture
def trixie_rfkill_units(tmp_path):
    for name, pinned in (("systemd-rfkill.service", SYSTEMD_RFKILL_SERVICE),
                         ("systemd-rfkill.socket", SYSTEMD_RFKILL_SOCKET)):
        (tmp_path / name).write_text("# vendor comment\n" + pinned)
    return tmp_path


@pytest.mark.parametrize("os_release", [
    {"ID": "ubuntu", "VERSION_CODENAME": "noble"},
    {"ID": "ubuntu", "VERSION_CODENAME": "trixie"},
    {"ID": "debian", "VERSION_CODENAME": "bookworm"},
    {"ID": "raspbian", "VERSION_CODENAME": "bookworm"},
    {},
])
def test_rfkill_vendor_check_ignores_non_trixie_units(monkeypatch, tmp_path, os_release):
    monkeypatch.setattr(platform, "freedesktop_os_release", lambda: os_release)
    # Reproduce Ubuntu's timeout mismatch, with no socket at all. Neither
    # vendor unit may be read on a host outside the pinned distribution.
    (tmp_path / "systemd-rfkill.service").write_text(
        SYSTEMD_RFKILL_SERVICE.replace("TimeoutSec=90s", "TimeoutSec=30s"))
    with pytest.raises(pytest.skip.Exception, match="requires Debian/Raspberry Pi OS Trixie"):
        _check_trixie_rfkill_units(tmp_path)


@pytest.mark.parametrize("os_id", ["debian", "raspbian"])
def test_rfkill_vendor_check_accepts_pinned_trixie_units(monkeypatch, trixie_rfkill_units, os_id):
    monkeypatch.setattr(platform, "freedesktop_os_release",
                        lambda: {"ID": os_id, "VERSION_CODENAME": "trixie"})
    _check_trixie_rfkill_units(trixie_rfkill_units)


@pytest.mark.parametrize("os_id", ["debian", "raspbian"])
@pytest.mark.parametrize("name, before, after", [
    ("systemd-rfkill.service", "TimeoutSec=90s", "TimeoutSec=30s"),
    ("systemd-rfkill.service", "Type=notify", "Type=simple"),
    ("systemd-rfkill.service", "StateDirectory=systemd/rfkill\n", ""),
    ("systemd-rfkill.service", "Type=notify", "Type=notify\nRootDirectory=/other-root"),
    ("systemd-rfkill.service", "Type=notify", "Type=notify\nFailureAction=reboot"),
    ("systemd-rfkill.socket", "Writable=yes", "Writable=no"),
    ("systemd-rfkill.socket", "ListenSpecial=/dev/rfkill", "ListenSpecial=/dev/null"),
])
def test_rfkill_vendor_check_rejects_trixie_unit_drift(
        monkeypatch, trixie_rfkill_units, os_id, name, before, after):
    monkeypatch.setattr(platform, "freedesktop_os_release",
                        lambda: {"ID": os_id, "VERSION_CODENAME": "trixie"})
    unit = trixie_rfkill_units / name
    unit.write_text(unit.read_text().replace(before, after))
    with pytest.raises(AssertionError, match=name):
        _check_trixie_rfkill_units(trixie_rfkill_units)


@pytest.mark.parametrize("os_id", ["debian", "raspbian"])
@pytest.mark.parametrize("name", ["systemd-rfkill.service", "systemd-rfkill.socket"])
def test_rfkill_vendor_check_rejects_missing_trixie_units(
        monkeypatch, trixie_rfkill_units, os_id, name):
    monkeypatch.setattr(platform, "freedesktop_os_release",
                        lambda: {"ID": os_id, "VERSION_CODENAME": "trixie"})
    (trixie_rfkill_units / name).unlink()
    with pytest.raises(FileNotFoundError):
        _check_trixie_rfkill_units(trixie_rfkill_units)


def test_unit_graph_with_systemd_rfkill_verifies_with_systemd_analyze(tmp_path):
    """The real systemd loads systemd-rfkill (pinned trixie text) with the
    shipped drop-in, its socket, the importer and the radio unit, with no
    cycle and with the drop-in's ExecStartPre= executable resolvable."""
    if not shutil.which("systemd-analyze"):
        pytest.skip("systemd-analyze not installed")
    for unit in (IMPORT_UNIT, RADIO_UNIT):
        (tmp_path / unit.name).write_text(unit.read_text().replace(
            "/usr/lib/nodegarden-appliance/wifi/wifi_owner.py", str(OWNER_PATH)))
    (tmp_path / "systemd-rfkill.service").write_text(SYSTEMD_RFKILL_SERVICE.replace(
        "/usr/lib/systemd/systemd-rfkill", "/bin/true"))
    (tmp_path / "systemd-rfkill.socket").write_text(SYSTEMD_RFKILL_SOCKET)
    (tmp_path / "NetworkManager.service").write_text(
        "[Unit]\nDescription=stub\nAfter=network-pre.target\nBefore=network.target\n"
        "[Service]\nType=simple\nExecStart=/bin/true\n")
    (tmp_path / "systemd-rfkill.service.d").mkdir()
    (tmp_path / "systemd-rfkill.service.d" / SAVED_DROPIN.name).write_text(SAVED_DROPIN.read_text().replace(
        "/usr/lib/nodegarden-appliance/wifi/wifi_owner.py", str(OWNER_PATH)))
    (tmp_path / "NetworkManager.service.d").mkdir()
    (tmp_path / "NetworkManager.service.d" / GATE_DROPIN.name).write_text(GATE_DROPIN.read_text())
    env = {**os.environ, "SYSTEMD_UNIT_PATH": f"{tmp_path}:"}
    result = subprocess.run(
        ["systemd-analyze", "verify", "--man=no",
         *(str(tmp_path / name) for name in ("systemd-rfkill.socket", "systemd-rfkill.service", IMPORT_UNIT.name,
                                             "NetworkManager.service", RADIO_UNIT.name))],
        text=True, capture_output=True, env=env)
    assert result.returncode == 0, result.stderr
    assert "cycle" not in result.stderr.lower(), result.stderr


# ── entry point ────────────────────────────────────────────────


@pytest.mark.parametrize("argv", [
    ["wifi_owner.py"], ["wifi_owner.py", "import", "x"], ["wifi_owner.py", "--help"],
    ["wifi_owner.py", "/boot/firmware/nodegarden-wifi-provision"],
])
def test_main_refuses_anything_but_one_fixed_word(argv):
    assert wo.main(argv) == 2


def test_the_module_reads_no_environment_and_uses_no_shell():
    source = OWNER_PATH.read_text()
    assert "os.environ" not in source and "getenv" not in source
    assert "shell=True" not in source
    assert "nmcli" in source and "connection" not in re.findall(r"\[sources\.nmcli, ([^\]]*)\]", source).__str__()
    # The codec is used, never re-implemented: no base64 decoding here.
    assert "b64decode" not in source and "import base64" not in source
