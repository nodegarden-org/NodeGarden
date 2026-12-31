"""D3.5 golden-image sanitation and negative qualification contracts."""

from __future__ import annotations

import hashlib
import os
import shlex
import subprocess
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
LIB = APPLIANCE / "lib.sh"
HYGIENE = APPLIANCE / "hygiene.sh"
STAGES = APPLIANCE / "stages.sh"
BUILDER = APPLIANCE / "build-appliance-image.sh"
QUALIFIER = APPLIANCE / "qualify-appliance-image.sh"


def _run_hygiene(root: Path, boot: Path, command: str = "check") -> subprocess.CompletedProcess:
    function = "appliance_hygiene_check" if command == "check" else "appliance_hygiene_sanitize"
    script = (
        f"source {shlex.quote(str(LIB))}\n"
        f"source {shlex.quote(str(HYGIENE))}\n"
        f"{function} {shlex.quote(str(root))} {shlex.quote(str(boot))}\n"
    )
    return subprocess.run(
        ["bash", "-c", script],
        text=True,
        capture_output=True,
        env={**os.environ, "APPLIANCE_HYGIENE_EXPECTED_UID": str(os.getuid()),
             "APPLIANCE_HYGIENE_EXPECTED_GID": str(os.getgid())},
    )


BOOT_MARKER = REPO_ROOT / "scripts/appliance/provisioning/nodegarden-boot.id"
KERNELS = ("6.18.34+rpt-rpi-v8", "6.18.34+rpt-rpi-2712")
SSH_PRESET = REPO_ROOT / "scripts/appliance/ssh/00-nodegarden-ssh.preset"
SSH_GENERATOR_MASK = "etc/systemd/system-generators/systemd-ssh-generator"
SSH_PRESET_PATH = "etc/systemd/system-preset/00-nodegarden-ssh.preset"

# The OpenSSH and systemd units of the pinned Trixie base, reduced to the
# lines systemd's install logic and dependency graph read (openssh-server
# 1:10.0p1-7+deb13u4, systemd 257.13-1~deb13u1, cloud-init's network stage).
SSH_UNITS = {
    "ssh.service": "[Unit]\nDescription=OpenBSD Secure Shell server\n"
                   "[Service]\nExecStart=/usr/sbin/sshd -D\n"
                   "[Install]\nWantedBy=multi-user.target\nAlias=sshd.service\n",
    "ssh.socket": "[Unit]\nBefore=sockets.target\n[Socket]\nListenStream=22\nAccept=no\n"
                  "[Install]\nWantedBy=sockets.target\n",
    "sshd@.service": "[Service]\nExecStart=-/usr/sbin/sshd -i\nStandardInput=socket\n",
    "sshd-keygen.service": "[Unit]\nConditionFirstBoot=yes\nBefore=ssh.service sshd.service\n"
                           "[Service]\nType=oneshot\nExecStart=ssh-keygen -A\n"
                           "[Install]\nWantedBy=ssh.service sshd.service sshd@.service ssh.socket\n",
    "rescue-ssh.target": "[Unit]\nRequires=network-online.target ssh.service\n"
                         "After=network-online.target ssh.service\nAllowIsolate=yes\n",
    "cloud-init-network.service": "[Unit]\nWants=sshd-keygen.service\nWants=sshd.service\n"
                                  "[Service]\nExecStart=/usr/bin/cloud-init init\n",
    "sshswitch.service": "[Unit]\nDescription=Turn on SSH if /boot/firmware/ssh is present\n"
                         "[Service]\nType=oneshot\nExecStart=/usr/lib/raspberrypi-sys-mods/sshswitch\n"
                         "[Install]\nWantedBy=multi-user.target\n",
    "multi-user.target": "[Unit]\nDescription=Multi-User System\n",
    "sockets.target": "[Unit]\nDescription=Sockets\n",
    "network-online.target": "[Unit]\nDescription=Network is Online\n",
}
# Debian's vendor presets carry no catch-all rule.
DEBIAN_PRESET = "enable getty@.service\nenable remote-fs.target\ndisable debug-shell.service\n"


def _ssh_layout(root: Path) -> None:
    """Executable sshd and generator, Debian's units and presets, the
    D3.4 cloud-init mask, the enabled marker consumer, and the G1 policy
    exactly as the sanitizer installs it."""
    units = root / "usr/lib/systemd/system"
    for name, text in SSH_UNITS.items():
        (units / name).write_text(text)
    for rel in ("usr/sbin/sshd", "usr/lib/systemd/system-generators/systemd-ssh-generator"):
        _plant(root / rel, "#!/bin/sh\n")
        (root / rel).chmod(0o755)
    _plant(root / "usr/lib/systemd/system-preset/90-systemd.preset", DEBIAN_PRESET)
    (root / "etc/systemd/system/cloud-init-network.service").symlink_to("/dev/null")
    (root / "etc/systemd/system/multi-user.target.wants/sshswitch.service").symlink_to(
        "/usr/lib/systemd/system/sshswitch.service")
    (root / SSH_GENERATOR_MASK).parent.mkdir(parents=True)
    (root / SSH_GENERATOR_MASK).symlink_to("/dev/null")
    (root / SSH_PRESET_PATH).parent.mkdir(parents=True)
    (root / SSH_PRESET_PATH).write_bytes(SSH_PRESET.read_bytes())
    (root / SSH_PRESET_PATH).chmod(0o644)


def _relink_marker(boot: Path) -> None:
    real = boot / "elsewhere.id"
    (boot / "nodegarden-boot.id").rename(real)
    (boot / "nodegarden-boot.id").symlink_to(real.name)


def _plant(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _relink_dir(path: Path) -> None:
    """Replace a directory by a symlink to an equally moded real one."""
    real = path.parent / ".real-system-connections"
    real.mkdir(mode=0o700)
    real.chmod(0o700)
    path.rmdir()
    path.symlink_to(real)


def _mask_rfkill_default(root: Path) -> None:
    """Move the option to /usr/lib and mask that name from /etc."""
    vendor = root / "usr/lib/modprobe.d"
    vendor.mkdir(parents=True)
    (root / "etc/modprobe.d/rfkill_default.conf").rename(vendor / "rfkill_default.conf")
    (root / "etc/modprobe.d/rfkill_default.conf").symlink_to("/dev/null")


EXCLUDED_FIRMWARE = (
    "BCM2033-FW.bin", "BCM2033-MD.hex",
    "STLC2500_R4_00_03.ptc",
    "STLC2500_R4_00_06.ssf",
    "STLC2500_R4_02_02_WLAN.ssf",
    "STLC2500_R4_02_04.ptc",
)


def _golden_root(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "root"
    boot = tmp_path / "boot"
    for rel in (
        "etc/ssh",
        "etc/NetworkManager/system-connections",
        "etc/wpa_supplicant",
        # The D4.5.0 physical manifest showed this present and empty.
        "etc/netplan",
        "etc/cloud",
        "etc/modprobe.d",
        "etc/systemd/system/multi-user.target.wants",
        "usr/lib/systemd/system",
        "usr/lib/nodegarden-appliance",
        "usr/bin",
        "usr/sbin",
        "root",
        "home/pi",
        "var/lib/dbus",
        "var/lib/systemd",
        "var/lib/NetworkManager",
        "var/lib/dhcp",
        "var/lib/dhcpcd5",
        "var/lib/cloud",
        "var/lib/avahi-autoipd",
        "var/log/journal",
        "var/cache/apt/archives",
        "tmp",
        "var/tmp",
        "run",
        "dev",
    ):
        (root / rel).mkdir(parents=True, exist_ok=True)
    boot.mkdir()

    (root / "etc/machine-id").write_text("uninitialized\n")
    (root / "etc/passwd").write_text(
        "root:x:0:0:root:/root:/bin/bash\n"
        "pi:x:1000:1000::/home/pi:/usr/sbin/nologin\n"
    )
    (root / "etc/shadow").write_text("root:*:0:0:99999:7:::\npi:!:0:0:99999:7:::\n")
    (root / "etc/cloud/cloud-init.disabled").write_text("")
    (root / "dev/null").write_text("")
    (root / "usr/lib/systemd/system/chrony.service").write_text("[Unit]\n")
    (root / "etc/systemd/system/multi-user.target.wants/chrony.service").symlink_to(
        "/usr/lib/systemd/system/chrony.service"
    )
    (root / "usr/lib/nodegarden-appliance/image-profile").write_text("hygiene-v1\n")
    # Upstream radio-off facts, byte for byte as the D4.4.2 manifest shows them.
    (root / "var/lib/NetworkManager/NetworkManager.state").write_text("[main]\nWirelessEnabled=false\n")
    (root / "etc/modprobe.d/rfkill_default.conf").write_text("options rfkill default_state=0\n")
    # §16.2.4: that option only applies if rfkill is a module, in both of the
    # image's kernels (CONFIG_RFKILL=m in the Pi defconfigs), under merged /usr.
    for kernel in KERNELS:
        _plant(root / f"usr/lib/modules/{kernel}/kernel/net/rfkill/rfkill.ko.xz", "module")
        (root / f"usr/lib/modules/{kernel}/modules.builtin").write_text(
            "kernel/net/unix/unix.ko\nkernel/net/ipv4/tcp_cubic.ko\n")
    (root / "lib").symlink_to("usr/lib")
    (boot / "cmdline.txt").write_text(
        "console=serial0,115200 console=tty1 root=PARTUUID=01234567-02 rootfstype=ext4 fsck.repair=yes rootwait\n")
    # D4.5.2a-3: the builder makes NetworkManager's keyfile directory root-only.
    (root / "etc/NetworkManager/system-connections").chmod(0o700)
    # D4.5.2a-4: the boot-FAT capability marker, byte for byte.
    (boot / "nodegarden-boot.id").write_bytes(BOOT_MARKER.read_bytes())
    # G1: SSH off by default, recoverable by choice.
    brcm = root / "usr/lib/firmware/brcm"
    brcm.mkdir(parents=True)
    (brcm / "BCM4345C0.hcd").write_bytes(b"radio")
    (brcm / "BCM4345C0.raspberrypi,4-model-b.hcd").symlink_to("BCM4345C0.hcd")
    policy = root / "etc/dpkg/dpkg.cfg.d/90nodegarden-bcm2033"
    policy.parent.mkdir(parents=True, exist_ok=True)
    policy.write_text("".join(f"path-exclude={prefix}{name}\n"
                              for prefix in ("/usr/lib/firmware/", "/lib/firmware/")
                              for name in EXCLUDED_FIRMWARE))
    _ssh_layout(root)
    return root, boot


def _failed_keys(result: subprocess.CompletedProcess) -> set[str]:
    return {
        fields[1]
        for line in result.stdout.splitlines()
        if len(fields := line.split("\t", 2)) == 3 and fields[0] == "FAIL"
    }


def test_clean_fixture_passes_the_shared_hygiene_contract(tmp_path: Path):
    root, boot = _golden_root(tmp_path)
    (root / "etc/system-paths").write_text("/home/node/app /home/ng/images.tar\n")
    result = _run_hygiene(root, boot)
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(result.stdout.splitlines()) >= 30


@pytest.mark.parametrize("rel,account,pin", [
    ("etc/bash_completion.d/000_bash_completion_compat.bash", "foo",
     "ffe73ddfefc93936eae2a8aac8a3f749da8ed160485717393a272e84f9c754e2"),
    ("etc/apparmor.d/tunables/alias", "mysql",
     "e7b8b278db3f7aca74e0176f22cbd3adc3c89212cc9e66a90a2787b3ceee8030"),
])
def test_vendor_example_requires_exact_path_and_contents(tmp_path, monkeypatch, rel, account, pin):
    root, boot = _golden_root(tmp_path)
    path = root / rel
    sample = f"# Example /home/{account}/\n"
    _plant(path, sample)
    assert _failed_keys(_run_hygiene(root, boot)) == {"developer-paths"}

    # Pin a small synthetic fixture in a temporary copy. Production has no
    # override for pins and the tests do not redistribute vendor sources.
    script = tmp_path / "fixture-hygiene.sh"
    text = HYGIENE.read_text()
    assert text.count(pin) == 1
    script.write_text(text.replace(pin, hashlib.sha256(path.read_bytes()).hexdigest()))
    monkeypatch.setitem(globals(), "HYGIENE", script)
    assert _run_hygiene(root, boot).returncode == 0

    # A digest printed before a read error must never qualify a file.
    shim = tmp_path / "sha256sum"
    shim.write_text('#!/bin/sh\n/usr/bin/sha256sum "$@"\nexit 1\n')
    shim.chmod(0o755)
    with monkeypatch.context() as patch:
        patch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
        assert _failed_keys(_run_hygiene(root, boot)) == {"developer-paths"}

    other = root / "etc" / ("copy\n" + path.name)
    other.write_text(sample)
    assert _failed_keys(_run_hygiene(root, boot)) == {"developer-paths"}
    other.unlink()
    path.write_text(sample + "# /home/node-builder/project\n")
    assert _failed_keys(_run_hygiene(root, boot)) == {"developer-paths"}


def test_developer_path_scan_errors_fail_closed(tmp_path, monkeypatch):
    root, boot = _golden_root(tmp_path)
    shim = tmp_path / "grep"
    shim.write_text('#!/bin/sh\ncase "$1" in *P*) exit 2;; esac\nexec /usr/bin/grep "$@"\n')
    shim.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    assert _failed_keys(_run_hygiene(root, boot)) == {"developer-paths"}


@pytest.mark.parametrize(
    "expected_key,mutate",
    [
        ("machine-id", lambda r, b: (r / "etc/machine-id").write_text("0123456789abcdef0123456789abcdef\n")),
        ("dbus-machine-id", lambda r, b: (r / "var/lib/dbus/machine-id").write_text("shared\n")),
        ("random-seed", lambda r, b: (r / "var/lib/systemd/random-seed").write_bytes(b"shared-seed")),
        ("ssh-host-keys", lambda r, b: (r / "etc/ssh/ssh_host_ed25519_key").write_text("PRIVATE")),
        ("authorized-keys", lambda r, b: (r / "root/authorized_keys").write_text("ssh-ed25519 shared")),
        ("ssh-marker", lambda r, b: (b / "ssh").write_text("")),
        ("root-login", lambda r, b: (r / "etc/shadow").write_text("root:$6$shared:0:0:99999:7:::\npi:!:0:0:99999:7:::\n")),
        ("network-profiles", lambda r, b: (r / "etc/NetworkManager/system-connections/home.nmconnection").write_text("psk=shared\n")),
        ("dhcp-leases", lambda r, b: (r / "var/lib/NetworkManager/lease-eth0").write_text("address=192.0.2.2\n")),
        ("nodegarden-runtime", lambda r, b: (r / "var/lib/nodegarden-appliance/bootstrap-complete").parent.mkdir(parents=True, exist_ok=True) or (r / "var/lib/nodegarden-appliance/bootstrap-complete").write_text("done\n")),
        ("container-runtime", lambda r, b: (r / "var/lib/docker/containers/shared").mkdir(parents=True)),
        ("developer-paths", lambda r, b: (r / "etc/build-path").write_text("/home/node-builder/project\n")),
        ("timesyncd-residue", lambda r, b: (r / "etc/systemd/system/sysinit.target.wants").mkdir(parents=True, exist_ok=True) or (r / "etc/systemd/system/sysinit.target.wants/systemd-timesyncd.service").symlink_to("/usr/lib/systemd/system/systemd-timesyncd.service")),
        ("world-writable-managed", lambda r, b: (r / "usr/lib/nodegarden-appliance/image-profile").chmod(0o666)),
        # D4.5.2a-3: NetworkManager's start gate is managed content too.
        ("world-writable-managed", lambda r, b: _plant(
            r / "usr/lib/systemd/system/NetworkManager.service.d/nodegarden-wifi-gate.conf", "[Unit]\n"
        ) or (r / "usr/lib/systemd/system/NetworkManager.service.d/nodegarden-wifi-gate.conf").chmod(0o666)),
        ("logs", lambda r, b: (r / "var/log/dpkg.log").write_text("builder history\n")),
        ("private-credential-files", lambda r, b: (r / "root/api-token.pem").write_text("secret\n")),
        # A locked, nologin `pi` is the whole reason the upstream ssh marker
        # cannot become a universal login. Prove the assertion actually fires.
        ("dormant-pi", lambda r, b: (r / "etc/shadow").write_text("root:*:0:0:99999:7:::\npi:$6$unlocked:0:0:99999:7:::\n")),
        ("wifi-credentials", lambda r, b: (r / "etc/wpa_supplicant/wpa_supplicant.conf").write_text('network={\n ssid="home"\n psk="shared"\n}\n')),
        # D4.5.1 — netplan is the third place a network identity can persist.
        ("netplan-credentials", lambda r, b: (r / "etc/netplan/50-wifi.yaml").write_text(
            "network:\n  version: 2\n  wifis:\n    wlan0:\n"
            "      access-points:\n        \"Home WiFi\":\n"
            "          password: \"sup3rsecret\"\n"
        )),
        ("netplan-config", lambda r, b: (r / "etc/netplan/90-static.yaml").write_text(
            "network:\n  version: 2\n  ethernets:\n    eth0:\n"
            "      addresses: [192.168.1.20/24]\n"
        )),
        ("ssh-disabled", lambda r, b: [(r / "usr/lib/systemd/system/ssh.service").write_text("[Unit]\n"), (r / "etc/systemd/system/multi-user.target.wants/ssh.service").symlink_to("/usr/lib/systemd/system/ssh.service")]),
        ("cloud-state", lambda r, b: (r / "var/lib/cloud/seed/nocloud-net").mkdir(parents=True) or (r / "var/lib/cloud/seed/nocloud-net/user-data").write_text("#cloud-config\n")),
        ("qemu-residue", lambda r, b: (r / "usr/bin/qemu-aarch64-static").write_bytes(b"\x7fELF")),
        ("build-policy-residue", lambda r, b: (r / "usr/sbin/policy-rc.d").write_text("exit 101\n")),
        ("broken-unit-links", lambda r, b: (r / "etc/systemd/system/multi-user.target.wants/ghost.service").symlink_to("/usr/lib/systemd/system/ghost.service")),
        ("hygiene-profile", lambda r, b: (r / "usr/lib/nodegarden-appliance/image-profile").unlink()),
        ("temp-state", lambda r, b: (r / "var/tmp/build-leftover").write_text("transient\n")),
        ("apt-cache", lambda r, b: (r / "var/cache/apt/archives/downloaded.deb").write_bytes(b"deb")),
        ("shell-history", lambda r, b: (r / "root/.bash_history").write_text("docker load -i hub.tar\n")),
        # D4.5.2a-3 — Wi-Fi provisioning is per device and runtime-only.
        ("wifi-provisioning-artifact", lambda r, b: (b / "nodegarden-wifi-provision").write_text("schema=nodegarden-wifi-provision/1\n")),
        ("wifi-provisioning-artifact", lambda r, b: (b / "nodegarden-wifi-provision.partial").write_text("half\n")),
        ("wifi-provisioning-artifact", lambda r, b: (b / "._nodegarden-wifi-provision").write_bytes(b"\x00\x05\x16\x07")),
        ("wifi-provisioning-artifact", lambda r, b: (b / "nodegarden-wifi-provision").symlink_to("/nowhere")),
        ("wifi-owner-state", lambda r, b: (r / "etc/NetworkManager/system-connections/nodegarden-wifi.nmconnection").write_text("psk=x\n")),
        ("wifi-owner-state", lambda r, b: _plant(r / "var/lib/nodegarden-appliance/wifi/.nodegarden-wifi.nmconnection.tmp", "psk=x\n")),
        # D4.5.2a-4: the capability marker is exact, a plain file, and present.
        ("boot-fat-marker", lambda r, b: (b / "nodegarden-boot.id").unlink()),
        ("boot-fat-marker", lambda r, b: (b / "nodegarden-boot.id").write_bytes(
            BOOT_MARKER.read_bytes().replace(b"/1\n", b"/2\n"))),
        ("boot-fat-marker", lambda r, b: (b / "nodegarden-boot.id").write_bytes(
            BOOT_MARKER.read_bytes().replace(b"\n", b"\r\n"))),
        ("boot-fat-marker", lambda r, b: (b / "nodegarden-boot.id").write_bytes(
            BOOT_MARKER.read_bytes() + b"serial=0001\n")),
        ("boot-fat-marker", lambda r, b: _relink_marker(b)),
        ("wifi-owner-state", lambda r, b: (r / "var/lib/nodegarden-appliance/wifi").mkdir(parents=True)),
        ("wifi-owner-state", lambda r, b: (r / "run/nodegarden-appliance/wifi").mkdir(parents=True)),
        ("nm-connections-dir", lambda r, b: (r / "etc/NetworkManager/system-connections").chmod(0o755)),
        ("nm-connections-dir", lambda r, b: (r / "etc/NetworkManager/system-connections").chmod(0o750)),
        ("nm-connections-dir", lambda r, b: (r / "etc/NetworkManager/system-connections").chmod(0o711)),
        ("nm-connections-dir", lambda r, b: (r / "etc/NetworkManager/system-connections").rmdir()),
        ("nm-connections-dir", lambda r, b: _relink_dir(r / "etc/NetworkManager/system-connections")),
        ("nm-wireless-disabled", lambda r, b: (r / "var/lib/NetworkManager/NetworkManager.state").write_text("[main]\nWirelessEnabled=true\n")),
        ("nm-wireless-disabled", lambda r, b: (r / "var/lib/NetworkManager/NetworkManager.state").unlink()),
        ("nm-wireless-disabled", lambda r, b: (r / "var/lib/NetworkManager/NetworkManager.state").write_text("[main]\nWirelessEnabled=false\n[main]\nWirelessEnabled=true\n")),
        ("nm-wireless-disabled", lambda r, b: (r / "var/lib/NetworkManager/NetworkManager.state").write_text("[other]\nWirelessEnabled=false\n")),
        ("rfkill-default-blocked", lambda r, b: (r / "etc/modprobe.d/rfkill_default.conf").write_text("options rfkill default_state=1\n")),
        ("rfkill-default-blocked", lambda r, b: (r / "etc/modprobe.d/rfkill_default.conf").write_text("# options rfkill default_state=0\n")),
        # §16.2.4: the default must be the one kmod and the kernel apply.
        # Built in, rfkill never sees a modprobe.d option.
        ("rfkill-default-blocked", lambda r, b: (r / f"usr/lib/modules/{KERNELS[1]}/modules.builtin").write_text(
            "kernel/net/unix/unix.ko\nkernel/net/rfkill/rfkill.ko\n")),
        ("rfkill-default-blocked", lambda r, b: (r / f"usr/lib/modules/{KERNELS[0]}/kernel/net/rfkill/rfkill.ko.xz").unlink()),
        ("rfkill-default-blocked", lambda r, b: [(r / f"usr/lib/modules/{k}/modules.builtin").unlink() or
                                                  (r / f"usr/lib/modules/{k}/kernel/net/rfkill/rfkill.ko.xz").unlink() or
                                                  (r / f"usr/lib/modules/{k}/kernel/net/rfkill").rmdir() or
                                                  (r / f"usr/lib/modules/{k}/kernel/net").rmdir() or
                                                  (r / f"usr/lib/modules/{k}/kernel").rmdir() or
                                                  (r / f"usr/lib/modules/{k}").rmdir() for k in KERNELS]),
        # kmod reads *.conf only.
        ("rfkill-default-blocked", lambda r, b: (r / "etc/modprobe.d/rfkill_default.conf").rename(
            r / "etc/modprobe.d/rfkill_default")),
        # A later or lower-priority file may not say anything else.
        ("rfkill-default-blocked", lambda r, b: _plant(r / "usr/lib/modprobe.d/zz-radio.conf", "options rfkill default_state=1\n")),
        ("rfkill-default-blocked", lambda r, b: _plant(r / "etc/modprobe.d/zz-radio.conf", "options rfkill master_switch_mode=2 default_state=1\n")),
        ("rfkill-default-blocked", lambda r, b: _plant(r / "etc/modprobe.d/zz-radio.conf", "options rfkill \\\n  default_state=1\n")),
        ("rfkill-default-blocked", lambda r, b: _plant(r / "etc/modprobe.d/zz-radio.conf", "install rfkill /sbin/modprobe --ignore-install rfkill\n")),
        # A same-named /etc entry shadows /usr/lib; a /dev/null link masks it.
        ("rfkill-default-blocked", lambda r, b: _plant(r / "usr/lib/modprobe.d/radio.conf", "options rfkill default_state=0\n")
            or (r / "etc/modprobe.d/rfkill_default.conf").unlink() or _plant(r / "etc/modprobe.d/radio.conf", "# local\n")),
        ("rfkill-default-blocked", lambda r, b: _mask_rfkill_default(r)),
        ("rfkill-default-blocked", lambda r, b: (b / "cmdline.txt").write_text(
            "console=tty1 root=PARTUUID=01234567-02 rfkill.default_state=1 rootwait\n")),
        # The §16.2.4 systemd-rfkill drop-in is managed content too.
        ("world-writable-managed", lambda r, b: _plant(
            r / "usr/lib/systemd/system/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf", "[Unit]\n"
        ) or (r / "usr/lib/systemd/system/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf").chmod(0o666)),
    ],
)
def test_hygiene_contract_rejects_mutated_golden_image(
    tmp_path: Path, expected_key: str, mutate
):
    root, boot = _golden_root(tmp_path)
    mutate(root, boot)
    result = _run_hygiene(root, boot)
    assert result.returncode != 0
    assert expected_key in _failed_keys(result), result.stdout + result.stderr


@pytest.mark.parametrize(
    "mutate",
    [
        # Upstream's own file may move to the vendor directory.
        lambda r, b: _plant(r / "usr/lib/modprobe.d/rfkill_default.conf", "options rfkill default_state=0\n")
            or (r / "etc/modprobe.d/rfkill_default.conf").unlink(),
        lambda r, b: (r / "etc/modprobe.d/rfkill_default.conf").write_text(
            "# Raspberry Pi OS radio-off default\noptions rfkill \\\n    default_state=0\n"),
        lambda r, b: _plant(r / "etc/modprobe.d/zz-other.conf", "options cfg80211 ieee80211_regdom=DE\n"),
        # A masked name is not read, whatever it says.
        lambda r, b: _plant(r / "usr/lib/modprobe.d/zz-radio.conf", "options rfkill default_state=1\n")
            or (r / "etc/modprobe.d/zz-radio.conf").symlink_to("/dev/null"),
        lambda r, b: (b / "cmdline.txt").write_text("console=tty1 rfkill.default_state=0 rootwait\n"),
        lambda r, b: (b / "cmdline.txt").unlink(),
    ],
)
def test_effective_rfkill_default_accepts_equivalent_upstream_layouts(tmp_path: Path, mutate):
    root, boot = _golden_root(tmp_path)
    mutate(root, boot)
    result = _run_hygiene(root, boot)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS\trfkill-default-blocked\toptions rfkill default_state=0; rfkill modular in 2 kernel(s)" \
        in result.stdout


def test_unmerged_lib_modules_trees_are_checked_too(tmp_path: Path):
    root, boot = _golden_root(tmp_path)
    (root / "lib").unlink()
    _plant(root / "lib/modules/6.1.0-legacy/modules.builtin", "kernel/net/rfkill/rfkill.ko\n")
    result = _run_hygiene(root, boot)
    assert "rfkill-default-blocked" in _failed_keys(result), result.stdout
    assert "rfkill is built into /lib/modules/6.1.0-legacy/" in result.stdout


def test_absent_etc_netplan_is_as_acceptable_as_an_empty_one(tmp_path: Path):
    """The invariant is "no persisted configuration", not "directory exists"."""
    root, boot = _golden_root(tmp_path)
    (root / "etc/netplan").rmdir()
    result = _run_hygiene(root, boot)
    assert result.returncode == 0, result.stdout + result.stderr
    passed = {
        fields[1]
        for line in result.stdout.splitlines()
        if len(fields := line.split("\t", 2)) == 3 and fields[0] == "PASS"
    }
    assert {"netplan-config", "netplan-credentials"} <= passed


def test_upstream_netplan_renderer_material_is_not_rejected(tmp_path: Path):
    """Only writable /etc/netplan is the target.

    The pinned base image ships a package-owned renderer stub under
    /usr/lib/netplan. Rejecting that would fail every correctly built image,
    so the check must be scoped to the directory an operator or a build
    mistake can actually write network identity into.
    """
    root, boot = _golden_root(tmp_path)
    (root / "usr/lib/netplan").mkdir(parents=True)
    (root / "usr/lib/netplan/00-network-manager-all.yaml").write_text(
        "network:\n  version: 2\n  renderer: NetworkManager\n"
    )
    # Even AP-shaped keys under /usr/lib are upstream's business, not ours.
    (root / "usr/lib/netplan/99-upstream.yaml").write_text(
        "network:\n  wifis:\n    wlan0:\n      access-points: {}\n"
    )
    result = _run_hygiene(root, boot)
    assert result.returncode == 0, result.stdout + result.stderr


def test_netplan_wifi_credentials_are_named_by_their_own_contract_key(tmp_path: Path):
    """Both netplan keys are load-bearing, and independently so.

    The empty-directory rule catches any file at all. The credential rule is
    kept separate so that relaxing the first one later cannot silently
    reopen the leak the second one exists to catch.
    """
    root, boot = _golden_root(tmp_path)
    (root / "etc/netplan/50-cloud-init.yaml").write_text(
        "network:\n  version: 2\n  wifis:\n    wlan0:\n"
        "      access-points:\n        \"Garden WiFi\":\n"
        "          password: \"sup3rsecret\"\n"
    )
    failed = _failed_keys(_run_hygiene(root, boot))
    assert {"netplan-config", "netplan-credentials"} <= failed


def test_sanitizer_resets_only_golden_image_state_then_contract_passes(tmp_path: Path):
    root, boot = _golden_root(tmp_path)
    (root / "etc/machine-id").write_text("generated-machine-id\n")
    (root / "var/lib/dbus/machine-id").write_text("generated-machine-id\n")
    (root / "var/lib/systemd/random-seed").write_bytes(b"shared random seed")
    (root / "var/lib/systemd/credential.secret").write_bytes(b"shared credential key")
    (root / "etc/ssh/ssh_host_ed25519_key").write_text("PRIVATE")
    (boot / "ssh.txt").write_text("")
    (root / "var/log/dpkg.log").write_text("package install history\n")
    (root / "var/log/journal/system.journal").write_bytes(b"journal")
    (root / "tmp/build.tmp").write_text("temporary\n")
    (root / "var/cache/apt/archives/package.deb").write_bytes(b"deb")
    (root / "var/lib/NetworkManager/lease-eth0").write_text("lease\n")
    timesync_wants = root / "etc/systemd/system/sysinit.target.wants"
    timesync_wants.mkdir(parents=True)
    (timesync_wants / "systemd-timesyncd.service").symlink_to(
        "/usr/lib/systemd/system/systemd-timesyncd.service"
    )
    (root / "etc/systemd/system/dbus-org.freedesktop.timesync1.service").symlink_to(
        "/usr/lib/systemd/system/systemd-timesyncd.service"
    )

    sanitized = _run_hygiene(root, boot, "sanitize")
    assert sanitized.returncode == 0, sanitized.stderr
    checked = _run_hygiene(root, boot)
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert (root / "etc/machine-id").read_bytes() == b"uninitialized\n"
    assert (root / "var/log/dpkg.log").read_bytes() == b""


def test_managed_ownership_assertion_is_not_vacuous(tmp_path: Path):
    """The ownership rule must fail when a managed path has an unexpected owner.

    The fixture cannot chown as a normal user, so the contract's expected UID
    is moved instead — which exercises the same comparison.
    """
    root, boot = _golden_root(tmp_path)
    script = (
        f"source {shlex.quote(str(LIB))}\n"
        f"source {shlex.quote(str(HYGIENE))}\n"
        f"appliance_hygiene_check {shlex.quote(str(root))} {shlex.quote(str(boot))}\n"
    )
    result = subprocess.run(
        ["bash", "-c", script],
        text=True,
        capture_output=True,
        env={**os.environ, "APPLIANCE_HYGIENE_EXPECTED_UID": str(os.getuid() + 1)},
    )
    assert result.returncode != 0
    assert "managed-ownership" in _failed_keys(result), result.stdout + result.stderr


def test_d3_5_profile_requires_the_frozen_d3_4_profile(tmp_path: Path):
    result = subprocess.run(
        [str(BUILDER), "--hygiene", "--dry-run"],
        text=True,
        capture_output=True,
        env={**os.environ, "NODEGARDEN_APPLIANCE_DIR": str(tmp_path / "cache")},
    )
    assert result.returncode != 0
    assert "--hygiene requires --firstboot" in result.stderr


def test_builder_and_qualifier_expose_four_strictly_layered_contracts():
    builder = BUILDER.read_text()
    qualifier = QUALIFIER.read_text()
    assert 'd3.2-${TARGET}-prepared-' in builder
    assert 'd3.3-${TARGET}-payload-' in builder
    assert 'd3.4-${TARGET}-firstboot-' in builder
    assert 'd3.5-${TARGET}-hygiene-' in builder
    assert "auto|prepared|payload|firstboot|hygiene" in qualifier
    main = builder[builder.index("main() {") :]
    assert main.index("stage_install_firstboot") < main.index("stage_final_hygiene")
    assert main.index("stage_chroot_teardown") < main.index("stage_final_hygiene")
    assert main.index("stage_final_hygiene") < main.index("stage_finalize")


def test_random_seed_policy_asserts_both_halves(tmp_path: Path):
    """Absence of the builder seed is only half the policy.

    Deleting /var/lib/systemd/random-seed is correct only if each device can
    still save its own. If the generator were dropped too, the shared
    contract would still pass, so the qualifier asserts the unit survives.
    """
    root, boot = _golden_root(tmp_path)
    (root / "var/lib/systemd/random-seed").write_bytes(b"builder seed")
    assert "random-seed" in _failed_keys(_run_hygiene(root, boot))

    qualifier = QUALIFIER.read_text()
    start = qualifier.index("D3.5 golden-image hygiene")
    block = qualifier[start : qualifier.index("Level 2 — builder residue", start)]
    assert "fresh per-device random seed generator preserved" in block
    assert "sysinit.target.wants/systemd-random-seed.service" in block


def test_timesync_gate_reads_installed_state_not_dpkg_exit_code():
    """Installing chrony REMOVES systemd-timesyncd but does not purge it.

    The package lands in `deinstall ok config-files`, for which `dpkg -s`
    still exits 0. Gating on that exit code failed a correctly sanitized
    image, so the gate reads the Status field and the unit state instead —
    the invariant D3.5 actually owns is that nothing competes with chrony.
    """
    qualifier = QUALIFIER.read_text()
    start = qualifier.index("D3.5 golden-image hygiene")
    block = qualifier[start : qualifier.index("Level 2 — builder residue", start)]
    assert "dpkg-query -W -f='${Status}'" in block
    assert "systemd-timesyncd not installed" in block
    assert "no competing timesyncd unit" in block
    assert "dpkg -s systemd-timesyncd" not in block


def test_only_validated_final_outputs_are_chowned():
    """One build hands over one artifact set, and nothing else.

    D3.6.3 made that set three files rather than two — the image, the
    canonical input manifest and the build evidence. What the handoff must
    still be is narrow: each path is proved to be a regular file, proved not
    to be a symlink, and proved to resolve inside the resolved output
    directory before it is chowned. Nothing recursive, and nothing that was
    not validated."""
    builder = BUILDER.read_text()
    start = builder.index("publish_artifact_set()")
    handoff = builder[start : builder.index("# ── Main", start)]
    assert "chown --" in handoff
    # Exactly the three members of the artifact set, and each is validated
    # before any of them moves.
    for path in ("$OUTPUT_PATH", "$INPUTS_PATH", "$EVIDENCE_PATH"):
        assert path in handoff, path
    assert 'chown -- "${OUTPUT_UID}:${OUTPUT_GID}" "${staged[@]}"' in handoff
    assert '[ -f "$real" ] && [ ! -L "$path" ]' in handoff
    # Every member comes out of this build's own private staging directory,
    # and every destination resolves inside the resolved output directory.
    assert '[ "$(dirname "$real")" = "$staging_real" ]' in handoff
    assert '= "$output_dir_real" ]' in handoff
    assert "chown -R" not in handoff
    assert "chmod 777" not in handoff


def test_nm_state_with_other_keys_and_groups_is_accepted(tmp_path: Path):
    root, boot = _golden_root(tmp_path)
    (root / "var/lib/NetworkManager/NetworkManager.state").write_text(
        "[main]\nNetworkingEnabled=true\nWirelessEnabled = false\nWWANEnabled=true\n\n[x]\nWirelessEnabled=true\n"
    )
    result = _run_hygiene(root, boot)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("name", EXCLUDED_FIRMWARE)
def test_bcm2033_reappearance_fails_qualification(tmp_path, name):
    root, boot = _golden_root(tmp_path)
    (root / "usr/lib/firmware" / name).write_bytes(b"unexpected")
    assert "bcm2033" in _failed_keys(_run_hygiene(root, boot))
    assert _run_hygiene(root, boot, "sanitize").returncode != 0
    assert (root / "usr/lib/firmware" / name).read_bytes() == b"unexpected"


@pytest.mark.parametrize("rel", [
    "etc/dpkg/dpkg.cfg.d/90nodegarden-bcm2033",
    "usr/lib/firmware/brcm/BCM4345C0.hcd",
    "usr/lib/firmware/brcm/BCM4345C0.raspberrypi,4-model-b.hcd",
])
def test_bcm2033_guard_preserves_pi_radio_and_dpkg_exclusions(tmp_path, rel):
    root, boot = _golden_root(tmp_path)
    (root / rel).unlink()
    assert "bcm2033" in _failed_keys(_run_hygiene(root, boot))


def test_bcm2033_refuses_links(tmp_path):
    root, boot = _golden_root(tmp_path)
    radio = root / "usr/lib/firmware/brcm/BCM4345C0.hcd"
    (root / "usr/lib/firmware/BCM2033-MD.hex").symlink_to(radio)
    assert _run_hygiene(root, boot, "sanitize").returncode != 0
    assert radio.read_bytes() == b"radio"
