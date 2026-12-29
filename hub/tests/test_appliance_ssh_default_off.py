"""G1: SSH is off on a factory-fresh Appliance and stays the owner's to turn on.

Secure by default, unrestricted by choice. The shipped image masks
systemd-ssh-generator, ships a first-boot preset that disables the OpenSSH
daemon and socket, and keeps OpenSSH, its units and the sshswitch marker
consumer installed, unmasked and usable.

Synthetic trees prove the shared builder/qualifier contract. Where the host
has systemd, its own install and generator logic decides what a first boot
would do with the same trees; that is systemd's semantics, not the image's
runtime, which only an authenticated image and a real first boot can show.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from test_appliance_hygiene import (
    HYGIENE,
    LIB,
    QUALIFIER,
    SSH_GENERATOR_MASK,
    SSH_PRESET,
    SSH_PRESET_PATH,
    STAGES,
    _failed_keys,
    _golden_root,
    _plant,
    _run_hygiene,
)

UNITS = "usr/lib/systemd/system"
ETC_UNITS = "etc/systemd/system"
VENDOR_GENERATOR = "usr/lib/systemd/system-generators/systemd-ssh-generator"
SSH_KEYS = {"ssh-disabled", "ssh-generator-masked", "ssh-preset", "ssh-preset-effective",
            "ssh-recovery", "ssh-boot-directives"}


def _link(path: Path, target: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)


def _unpoliced(root: Path) -> None:
    """The tree as P'' left it: no generator mask and no SSH preset."""
    (root / SSH_GENERATOR_MASK).unlink()
    (root / SSH_PRESET_PATH).unlink()


def _bash(script: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", "-c", f"source {shlex.quote(str(LIB))}\nsource {shlex.quote(str(HYGIENE))}\n{script}"],
        text=True, capture_output=True, env={**os.environ, **env},
    )


def _ssh_lines(result: subprocess.CompletedProcess) -> str:
    return "\n".join(line for line in result.stdout.splitlines() if "\tssh-" in line)


# ── the shared contract refuses every way SSH could be on by default ─────────

@pytest.mark.parametrize(
    "expected_key,mutate",
    [
        # The generator: executable sshd plus an unmasked generator arms an
        # AF_UNIX socket every boot, and listeners on request.
        ("ssh-generator-masked", lambda r, b: (r / SSH_GENERATOR_MASK).unlink()),
        ("ssh-generator-masked", lambda r, b: (r / SSH_GENERATOR_MASK).unlink()
            or (r / SSH_GENERATOR_MASK).symlink_to("/usr/bin/true")),
        ("ssh-generator-masked", lambda r, b: (r / SSH_GENERATOR_MASK).unlink()
            or (r / SSH_GENERATOR_MASK).symlink_to("../../../dev/null")),
        ("ssh-generator-masked", lambda r, b: (r / SSH_GENERATOR_MASK).unlink()
            or (r / SSH_GENERATOR_MASK).write_text("")),
        ("ssh-generator-masked", lambda r, b: (r / SSH_GENERATOR_MASK).rename(
            r / "etc/systemd/system-generators/ssh-generator")),
        ("ssh-generator-masked", lambda r, b: _plant(
            r / "run/systemd/system-generators/systemd-ssh-generator", "#!/bin/sh\n")),
        ("ssh-generator-masked", lambda r, b: _plant(
            r / "usr/local/lib/systemd/system-generators/systemd-ssh-generator", "#!/bin/sh\n")),
        ("ssh-generator-masked", lambda r, b: _relink(r / "etc/systemd/system-generators")),
        # The preset file itself.
        ("ssh-preset", lambda r, b: (r / SSH_PRESET_PATH).unlink()),
        ("ssh-preset", lambda r, b: (r / SSH_PRESET_PATH).write_text("enable ssh.service\n")),
        ("ssh-preset", lambda r, b: (r / SSH_PRESET_PATH).write_bytes(
            SSH_PRESET.read_bytes().replace(b"\n", b"\r\n"))),
        ("ssh-preset", lambda r, b: (r / SSH_PRESET_PATH).chmod(0o664)),
        ("ssh-preset", lambda r, b: _relink_file(r / SSH_PRESET_PATH)),
        # What systemd will actually decide on first boot.
        ("ssh-preset-effective", lambda r, b: _plant(
            r / "usr/lib/systemd/system-preset/00-aaa.preset", "enable ssh.socket\n")),
        ("ssh-preset-effective", lambda r, b: _plant(
            r / "etc/systemd/system-preset/00-0-local.preset", "ignore ssh.service\n")),
        ("ssh-preset-effective", lambda r, b: (r / SSH_PRESET_PATH).unlink()
            or (r / SSH_PRESET_PATH).symlink_to("/dev/null")),
        # Resolved inside the image, as the booted device resolves it.
        ("ssh-preset-effective", lambda r, b: _plant(
            r / "usr/lib/systemd/system-preset/zz-real.preset", "enable ssh.service\n")
            or _link(r / "etc/systemd/system-preset/00-0.preset",
                     "/usr/lib/systemd/system-preset/zz-real.preset")),
        ("ssh-preset-effective", lambda r, b: (r / SSH_PRESET_PATH).unlink()),
        # An alternate socket, enabled and with no preset rule of its own.
        ("ssh-preset-effective", lambda r, b: (r / UNITS / "sshd-extra.socket").write_text(
            "[Socket]\nListenStream=2222\nAccept=yes\n[Install]\nWantedBy=sockets.target\n")),
        ("ssh-disabled", lambda r, b: [
            (r / UNITS / "sshd-extra.socket").write_text("[Socket]\nListenStream=2222\nAccept=yes\n"),
            _link(r / ETC_UNITS / "sockets.target.wants/sshd-extra.socket",
                  "/usr/lib/systemd/system/sshd-extra.socket")]),
        ("ssh-disabled", lambda r, b: [
            (r / UNITS / "admin.socket").write_text("[Socket]\nListenStream=8022\nService=ssh.service\n"),
            _link(r / ETC_UNITS / "sockets.target.wants/admin.socket",
                  "/usr/lib/systemd/system/admin.socket")]),
        # Enablement and aliases, wherever they live.
        ("ssh-disabled", lambda r, b: _link(r / ETC_UNITS / "sockets.target.wants/ssh.socket",
                                            "/usr/lib/systemd/system/ssh.socket")),
        ("ssh-disabled", lambda r, b: _link(r / ETC_UNITS / "sshd.service",
                                            "/usr/lib/systemd/system/ssh.service")),
        ("ssh-disabled", lambda r, b: _link(r / UNITS / "multi-user.target.wants/ssh.service",
                                            "../ssh.service")),
        ("ssh-disabled", lambda r, b: _link(r / ETC_UNITS / "sockets.target.requires/ssh.socket",
                                            "/usr/lib/systemd/system/ssh.socket")),
        ("ssh-disabled", lambda r, b: _link(r / ETC_UNITS / "multi-user.target.upholds/sshd.service",
                                            "/usr/lib/systemd/system/ssh.service")),
        ("ssh-disabled", lambda r, b: _link(r / "run/systemd/generator/sockets.target.wants/sshd-unix-local.socket",
                                            "../sshd-unix-local.socket")),
        ("ssh-disabled", lambda r, b: (r / ETC_UNITS / "ssh.service").write_text(SSH_LOCAL_COPY)),
        # Starting dependencies from any unit or drop-in that is not masked.
        ("ssh-disabled", lambda r, b: _plant(r / ETC_UNITS / "multi-user.target.d/ssh.conf",
                                             "[Unit]\nWants=ssh.service\n")),
        ("ssh-disabled", lambda r, b: _plant(r / ETC_UNITS / "service.d/remote.conf",
                                             "[Unit]\nUpholds=ssh.socket\n")),
        ("ssh-disabled", lambda r, b: _plant(r / UNITS / "admin.timer",
                                             "[Timer]\nOnBootSec=1\nUnit=sshd@admin.service\n")),
        ("ssh-disabled", lambda r, b: _plant(r / UNITS / "boot-done.service",
                                             "[Unit]\nOnSuccess=sshd.service\n")),
        # The cloud-init network stage wants sshd.service; only its D3.4 mask
        # keeps that edge inert.
        ("ssh-disabled", lambda r, b: (r / ETC_UNITS / "cloud-init-network.service").unlink()),
        # The isolate-only rescue target may never be a default or a dependency.
        ("ssh-disabled", lambda r, b: _link(r / ETC_UNITS / "default.target",
                                            "/usr/lib/systemd/system/rescue-ssh.target")),
        ("ssh-disabled", lambda r, b: _link(r / ETC_UNITS / "multi-user.target.wants/rescue-ssh.target",
                                            "/usr/lib/systemd/system/rescue-ssh.target")),
        # Boot directives.
        ("ssh-boot-directives", lambda r, b: _cmdline(b, "systemd.ssh_listen=0.0.0.0:22")),
        ("ssh-boot-directives", lambda r, b: _cmdline(b, "systemd.ssh_auto=yes")),
        ("ssh-boot-directives", lambda r, b: _cmdline(b, "systemd.set_credential=ssh.listen:0.0.0.0:22")),
        ("ssh-boot-directives", lambda r, b: _cmdline(
            b, "systemd.set_credential_binary=ssh.authorized_keys.root:c3NoLWVkMjU1MTk=")),
        ("ssh-boot-directives", lambda r, b: _cmdline(b, "systemd.wants=ssh.service")),
        ("ssh-boot-directives", lambda r, b: _cmdline(b, "systemd.unit=rescue-ssh.target")),
        ("ssh-boot-directives", lambda r, b: _plant(r / "etc/credstore/ssh.listen", "0.0.0.0:22\n")),
        # Recovery: OpenSSH and the marker consumer stay usable by choice.
        ("ssh-recovery", lambda r, b: _link(r / ETC_UNITS / "ssh.service", "/dev/null")),
        ("ssh-recovery", lambda r, b: _link(r / ETC_UNITS / "ssh.socket", "/dev/null")),
        ("ssh-recovery", lambda r, b: _link(r / ETC_UNITS / "sshswitch.service", "/dev/null")),
        ("ssh-recovery", lambda r, b: (r / ETC_UNITS / "multi-user.target.wants/sshswitch.service").unlink()),
        ("ssh-recovery", lambda r, b: (r / UNITS / "ssh.service").unlink()),
        ("ssh-recovery", lambda r, b: (r / UNITS / "sshswitch.service").unlink()),
        ("ssh-preset-effective", lambda r, b: _plant(
            r / "usr/lib/systemd/system-preset/00-aaa.preset", "disable sshswitch.service\n")),
        # A broad rule silences the marker consumer along with the daemon.
        ("ssh-preset-effective", lambda r, b: _plant(
            r / "etc/systemd/system-preset/00-0-broad.preset", "disable ssh*\n")),
    ],
)
def test_ssh_default_off_contract_rejects(tmp_path: Path, expected_key: str, mutate):
    root, boot = _golden_root(tmp_path)
    mutate(root, boot)
    result = _run_hygiene(root, boot)
    assert result.returncode != 0, _ssh_lines(result)
    assert expected_key in _failed_keys(result), result.stdout + result.stderr


SSH_LOCAL_COPY = "[Service]\nExecStart=/usr/sbin/sshd -D\n[Install]\nWantedBy=multi-user.target\n"


def _relink(path: Path) -> None:
    real = path.parent / f".real-{path.name}"
    path.rename(real)
    path.symlink_to(real.name)


def _relink_file(path: Path) -> None:
    real = path.parent.parent / "elsewhere.preset"
    path.rename(real)
    path.symlink_to(real)


def _cmdline(boot: Path, word: str) -> None:
    text = (boot / "cmdline.txt").read_text().rstrip("\n")
    (boot / "cmdline.txt").write_text(f"{text} {word}\n")


@pytest.mark.parametrize(
    "mutate",
    [
        # Host-key generation hangs off the SSH units but is not activation.
        lambda r, b: _link(r / ETC_UNITS / "ssh.service.wants/sshd-keygen.service",
                           "/usr/lib/systemd/system/sshd-keygen.service"),
        lambda r, b: _link(r / ETC_UNITS / "ssh.socket.wants/sshd-keygen.service",
                           "/usr/lib/systemd/system/sshd-keygen.service"),
        # Turning the automatic sockets off explicitly is harmless.
        lambda r, b: _cmdline(b, "systemd.ssh_auto=no"),
        # Ordering is not a dependency; listener configuration is not enablement.
        lambda r, b: _plant(r / UNITS / "late.service", "[Unit]\nAfter=ssh.service\nBefore=sshd.service\n"),
        lambda r, b: _plant(r / ETC_UNITS / "ssh.socket.d/port.conf", "[Socket]\nListenStream=\nListenStream=2222\n"),
        # A masked unit's dependencies are inert, wherever the mask lives.
        lambda r, b: _plant(r / UNITS / "legacy.service", "[Unit]\nWants=ssh.service\n")
            or _link(r / "run/systemd/system/legacy.service", "/dev/null"),
        lambda r, b: _plant(r / UNITS / "legacy.service", "[Unit]\nWants=ssh.service\n")
            or _link(r / ETC_UNITS / "multi-user.target.wants/legacy.service", "/usr/lib/systemd/system/legacy.service")
            or _link(r / ETC_UNITS / "legacy.service", "/dev/null"),
        # The vendor generator binary itself stays installed.
        lambda r, b: None,
    ],
)
def test_ssh_default_off_contract_accepts_inert_upstream_shapes(tmp_path: Path, mutate):
    root, boot = _golden_root(tmp_path)
    mutate(root, boot)
    result = _run_hygiene(root, boot)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (root / VENDOR_GENERATOR).is_file()
    assert os.access(root / "usr/sbin/sshd", os.X_OK)


def test_p2_tree_without_the_policy_is_not_accepted_as_ssh_disabled(tmp_path: Path):
    """The P'' gap: nothing enabled yet, so the old three-path check passed,
    while the generator and the first-boot preset were both left armed."""
    root, boot = _golden_root(tmp_path)
    _unpoliced(root)
    failed = _failed_keys(_run_hygiene(root, boot))
    assert {"ssh-generator-masked", "ssh-preset", "ssh-preset-effective"} <= failed
    assert "ssh-disabled" not in failed and "ssh-recovery" not in failed


# ── the sanitizer installs exactly the policy, idempotently, fail-closed ─────

def _tree(root: Path) -> list[tuple[str, str, str]]:
    rows = []
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        if path.is_symlink():
            rows.append((rel, "link", os.readlink(path)))
        elif path.is_file():
            rows.append((rel, oct(path.stat().st_mode & 0o7777), path.read_bytes().hex()))
        else:
            rows.append((rel, "dir", oct(path.stat().st_mode & 0o7777)))
    return rows


def test_sanitizer_installs_the_policy_and_a_rerun_changes_nothing(tmp_path: Path):
    root, boot = _golden_root(tmp_path)
    _unpoliced(root)
    shutil.rmtree(root / "etc/systemd/system-generators")
    shutil.rmtree(root / "etc/systemd/system-preset")

    first = _run_hygiene(root, boot, "sanitize")
    assert first.returncode == 0, first.stderr
    assert os.readlink(root / SSH_GENERATOR_MASK) == "/dev/null"
    assert (root / SSH_PRESET_PATH).read_bytes() == SSH_PRESET.read_bytes()
    assert (root / SSH_PRESET_PATH).stat().st_mode & 0o7777 == 0o644
    after_first = _tree(root), _tree(boot)

    second = _run_hygiene(root, boot, "sanitize")
    assert second.returncode == 0, second.stderr
    assert (_tree(root), _tree(boot)) == after_first
    checked = _run_hygiene(root, boot)
    assert checked.returncode == 0, checked.stdout + checked.stderr
    # The vendor generator, sshd and the OpenSSH units are untouched.
    assert (root / VENDOR_GENERATOR).is_file() and not (root / VENDOR_GENERATOR).is_symlink()
    assert not (root / ETC_UNITS / "ssh.service").exists()
    assert not (root / ETC_UNITS / "ssh.socket").is_symlink()


def _outside(tmp_path: Path) -> Path:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("host file\n")
    return outside


@pytest.mark.parametrize(
    "plant",
    [
        # Directories on the way out of the image root.
        lambda r, o: shutil.rmtree(r / "etc/systemd/system-generators")
            or (r / "etc/systemd/system-generators").symlink_to(o),
        lambda r, o: shutil.rmtree(r / "etc/systemd/system-preset")
            or (r / "etc/systemd/system-preset").symlink_to(o),
        lambda r, o: [(r / "etc/systemd").rename(o / "systemd"),
                      (r / "etc/systemd").symlink_to(o / "systemd")],
        lambda r, o: shutil.rmtree(r / "etc/systemd/system-preset")
            or (r / "etc/systemd/system-preset").write_text("not a directory\n"),
        # Something else already where the mask goes.
        lambda r, o: (r / SSH_GENERATOR_MASK).unlink() or (r / SSH_GENERATOR_MASK).symlink_to(o / "keep"),
        lambda r, o: (r / SSH_GENERATOR_MASK).unlink() or (r / SSH_GENERATOR_MASK).write_text("#!/bin/sh\n"),
        lambda r, o: (r / SSH_GENERATOR_MASK).unlink() or (r / SSH_GENERATOR_MASK).mkdir(),
        lambda r, o: (r / SSH_GENERATOR_MASK).unlink() or (r / SSH_GENERATOR_MASK).symlink_to("/dev/zero"),
        # Something else already where the preset goes.
        lambda r, o: (r / SSH_PRESET_PATH).write_text("enable ssh.service\n"),
        lambda r, o: (r / SSH_PRESET_PATH).unlink() or (r / SSH_PRESET_PATH).symlink_to(o / "keep"),
        lambda r, o: (r / SSH_PRESET_PATH).unlink()
            or (r / SSH_PRESET_PATH).symlink_to(str(SSH_PRESET)),
        lambda r, o: (r / SSH_PRESET_PATH).unlink() or (r / SSH_PRESET_PATH).mkdir(),
    ],
)
def test_sanitizer_refuses_paths_it_does_not_own(tmp_path: Path, plant):
    root, boot = _golden_root(tmp_path)
    outside = _outside(tmp_path)
    plant(root, outside)
    before = _tree(outside)
    planted = {
        rel: (os.readlink(root / rel) if (root / rel).is_symlink() else
              (root / rel).read_bytes() if (root / rel).is_file() else "dir"
              if (root / rel).is_dir() else None)
        for rel in (SSH_GENERATOR_MASK, SSH_PRESET_PATH)
        if os.path.lexists(root / rel)
    }

    result = _run_hygiene(root, boot, "sanitize")
    assert result.returncode != 0
    assert "refusing" in result.stderr
    assert _tree(outside) == before
    for rel, value in planted.items():
        now = (os.readlink(root / rel) if (root / rel).is_symlink() else
               (root / rel).read_bytes() if (root / rel).is_file() else "dir")
        assert now == value, rel
    # The refused tree never passes the contract either.
    assert _failed_keys(_run_hygiene(root, boot)) & SSH_KEYS


@pytest.mark.parametrize("root_arg", ["", "/"])
def test_sanitizer_refuses_a_root_that_is_not_an_image(tmp_path: Path, root_arg: str):
    boot = tmp_path / "boot"
    boot.mkdir()
    result = _bash(f"appliance_hygiene_sanitize {shlex.quote(root_arg)} {shlex.quote(str(boot))}")
    assert result.returncode != 0
    assert "refusing to sanitize" in result.stderr


def test_the_preset_names_only_canonical_units_and_no_wildcard():
    rules = [line.split() for line in SSH_PRESET.read_text().splitlines()
             if line.strip() and not line.lstrip().startswith(("#", ";"))]
    assert rules == [
        ["disable", "ssh.service"],
        ["disable", "ssh.socket"],
        ["disable", "sshd@.service"],
        ["enable", "sshswitch.service"],
    ]
    # An alias (sshd.service) never matches a preset; a glob reaches sshswitch.
    assert not any(set(rule[1]) & set("*?[") for rule in rules)


def test_builder_fails_closed_and_qualifier_asks_the_image_systemd():
    stages = STAGES.read_text()
    assert re.search(r'appliance_hygiene_sanitize "\$ROOT_MNT" "\$BOOT_MNT" \|\| app_fail', stages)
    qualifier = QUALIFIER.read_text()
    assert "is-enabled ssh.socket" in qualifier
    assert "list-unit-files --no-legend --no-pager" in qualifier
    for unit in ("ssh.service", "ssh.socket", "sshswitch.service"):
        assert unit in qualifier
    # The marker consumer path is preserved, not replaced.
    assert "systemctl enable --now --no-block ssh" in qualifier
    assert "SSH daemon disabled by default" in qualifier


# ── real systemd semantics on the same trees ────────────────────────────────

SYSTEMCTL = shutil.which("systemctl")
SYSTEMD_ANALYZE = shutil.which("systemd-analyze")
SYSTEMD_PATH = shutil.which("systemd-path")
HOST_GENERATOR = Path("/usr/lib/systemd/system-generators/systemd-ssh-generator")


def _systemd_major() -> int:
    if not SYSTEMCTL:
        return 0
    out = subprocess.run([SYSTEMCTL, "--version"], text=True, capture_output=True).stdout
    match = re.match(r"systemd (\d+)", out)
    return int(match.group(1)) if match else 0


needs_systemd = pytest.mark.skipif(_systemd_major() < 256,
                                   reason="host systemd >= 256 (SSH generator era) not available")


def _systemctl(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([SYSTEMCTL, f"--root={root}", "--no-pager", *args],
                          text=True, capture_output=True)


def _presets(root: Path, units: list[str]) -> dict[str, str]:
    out = _systemctl(root, "list-unit-files", "--no-legend", *units).stdout
    words = {"enabled": "enable", "disabled": "disable", "ignored": "ignore"}
    return {f[0]: words.get(f[2], f[2]) for line in out.splitlines() if len(f := line.split()) >= 3}


def _shell_presets(root: Path, units: list[str]) -> dict[str, str]:
    script = "".join(
        f'printf "%s %s\\n" {u} "$(appliance_hygiene_preset_of {shlex.quote(str(root))} {u})"\n'
        for u in units)
    result = _bash(script)
    assert result.returncode == 0, result.stderr
    return dict(line.split() for line in result.stdout.splitlines())


PRESET_DIRS = {
    "etc": "etc/systemd/system-preset", "run": "run/systemd/system-preset",
    "local": "usr/local/lib/systemd/system-preset", "usr": "usr/lib/systemd/system-preset",
}


@needs_systemd
@pytest.mark.parametrize(
    "layout",
    [
        {},
        {("usr", "00-aaa.preset"): "enable ssh.socket\n"},
        {("usr", "00-nodegarden-ssh.preset"): "enable ssh.service\nenable ssh.socket\n"},
        {("etc", "00-nodegarden-ssh.preset"): "/dev/null",
         ("usr", "00-nodegarden-ssh.preset"): "enable ssh.socket\n"},
        {("etc", "00-nodegarden-ssh.preset"): ""},
        {("run", "50-x.preset"): "ignore ssh.service\n", ("local", "10-y.preset"): "enable ssh.service\n"},
        {("run", "00-0.preset"): "disable sshswitch.service\n"},
        # (A bare "enable" line is left out: systemd 257.13's systemctl
        # crashes on it, so there is no decision to compare against.)
        {("etc", "00-0.preset"): "# enable ssh.service\n;enable ssh.socket\nbogus ssh.service\n"
                                  "  ignore   ssh.socket  \n"},
        {("etc", "00-0.preset"): "disable ssh*\n"},
        {("etc", "00-0.preset"): "enable ssh.s[eo]*\n"},
        {("etc", "00-0.preset"): "enable sshd-keygen.service\ndisable *\n"},
        {("local", "00-0.preset"): "target.preset", ("local", "target.preset"): "enable ssh.socket\n"},
        # Cross-directory links are relative here: `systemctl --root` resolves
        # an absolute one against the host, while the booted image, the
        # in-chroot qualifier and the shared contract resolve it in the image.
        {("etc", "00-0.preset"): "../../../usr/lib/systemd/system-preset/zz-real.preset",
         ("usr", "zz-real.preset"): "enable ssh.service\n"},
    ],
    ids=lambda layout: ",".join(f"{d}/{n}" for d, n in layout) or "policy-only",
)
def test_preset_evaluation_matches_systemd(tmp_path: Path, layout: dict):
    """The shared contract's preset reading is systemd's own decision."""
    root, _ = _golden_root(tmp_path)
    for (where, name), text in layout.items():
        path = root / PRESET_DIRS[where] / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() or path.is_symlink():
            path.unlink()
        if text == "/dev/null" or text.startswith("/") or text.endswith(".preset") and "\n" not in text:
            path.symlink_to(text)
        else:
            path.write_text(text)
    units = ["ssh.service", "ssh.socket", "sshswitch.service", "sshd-keygen.service"]
    expected = _presets(root, units)
    assert set(expected) == set(units), expected
    assert _shell_presets(root, units) == expected


@needs_systemd
def test_first_boot_presets_leave_ssh_off_and_the_owner_can_turn_it_on(tmp_path: Path):
    """systemd's first boot (machine-id "uninitialized") applies presets in
    enable-only mode; full mode is checked too."""
    root, boot = _golden_root(tmp_path)
    for mode in ("enable-only", "full"):
        applied = _systemctl(root, "preset-all", f"--preset-mode={mode}")
        assert applied.returncode == 0, applied.stderr
        assert _systemctl(root, "is-enabled", "ssh.service").stdout.strip() == "disabled"
        assert _systemctl(root, "is-enabled", "ssh.socket").stdout.strip() == "disabled"
        assert _systemctl(root, "is-enabled", "sshswitch.service").stdout.strip() == "enabled"
        after = _run_hygiene(root, boot)
        assert after.returncode == 0, _ssh_lines(after)

    # Exactly what the sshswitch marker consumer runs, minus --now.
    enabled = _systemctl(root, "enable", "ssh")
    assert enabled.returncode == 0, enabled.stderr
    assert _systemctl(root, "is-enabled", "ssh.service").stdout.strip() == "enabled"
    # A device the owner opened is no longer the factory default.
    assert "ssh-disabled" in _failed_keys(_run_hygiene(root, boot))


@needs_systemd
def test_without_the_preset_first_boot_enables_the_daemon_and_port_22(tmp_path: Path):
    """The red control: Debian's presets and openssh-server's own [Install]
    sections, with nothing else, give a first boot SSH on port 22."""
    root, boot = _golden_root(tmp_path)
    _unpoliced(root)
    assert _presets(root, ["ssh.service", "ssh.socket"]) == {"ssh.service": "enable", "ssh.socket": "enable"}
    applied = _systemctl(root, "preset-all", "--preset-mode=enable-only")
    assert applied.returncode == 0, applied.stderr
    assert _systemctl(root, "is-enabled", "ssh.service").stdout.strip() == "enabled"
    assert _systemctl(root, "is-enabled", "ssh.socket").stdout.strip() == "enabled"
    assert (root / ETC_UNITS / "sockets.target.wants/ssh.socket").is_symlink()
    assert "ssh-disabled" in _failed_keys(_run_hygiene(root, boot))


def _generator_lookup(tmp_path: Path, root: Path) -> subprocess.CompletedProcess:
    """Run the system generator search path, inside root, through systemd's
    own lookup and mask logic, and ask whether the generator's socket exists.

    The user manager hands generators its own PATH, so the executable sshd
    the generator finds here is the host's; the direct run below controls it.
    """
    search = subprocess.run([SYSTEMD_PATH, "systemd-search-system-generator"],
                            text=True, capture_output=True).stdout.strip().split(":")
    assert search[:2] == ["/run/systemd/system-generators", "/etc/systemd/system-generators"], search
    home = tmp_path / "home"
    runtime = tmp_path / "xdg"
    home.mkdir(exist_ok=True)
    runtime.mkdir(mode=0o700, exist_ok=True)
    env = {
        "PATH": f"{root}/usr/sbin",
        "HOME": str(home), "XDG_RUNTIME_DIR": str(runtime),
        "SYSTEMD_GENERATOR_PATH": ":".join(f"{root}{d}" for d in search),
        "SYSTEMD_LOG_LEVEL": "debug", "SYSTEMD_PROC_CMDLINE": "",
    }
    return subprocess.run(
        [SYSTEMD_ANALYZE, "--user", "--generators=yes", "--man=no", "verify", "sshd-unix-local.socket"],
        text=True, capture_output=True, env=env, timeout=120,
    )


@needs_systemd
@pytest.mark.skipif(not (SYSTEMD_ANALYZE and SYSTEMD_PATH and HOST_GENERATOR.is_file()),
                    reason="host systemd-analyze, systemd-path or systemd-ssh-generator missing")
def test_the_generator_mask_is_honoured_by_systemd_lookup(tmp_path: Path):
    root, _ = _golden_root(tmp_path / "image")
    shutil.copy2(HOST_GENERATOR, root / VENDOR_GENERATOR)

    masked = _generator_lookup(tmp_path, root)
    (root / SSH_GENERATOR_MASK).unlink()
    armed = _generator_lookup(tmp_path, root)
    if armed.returncode != 0:
        pytest.skip("systemd-analyze cannot run generators here: "
                    + (armed.stderr.strip().splitlines() or ["?"])[-1])
    # Positive control: executable sshd and an unmasked generator arm a socket.
    assert re.search(r"generator/sshd-unix-local\.socket", armed.stderr), armed.stderr[-2000:]
    assert not re.search(r"generator/sshd-unix-local\.socket", masked.stderr)

    assert masked.returncode != 0
    assert f"File '{root}/{SSH_GENERATOR_MASK}' is a mask." in masked.stderr
    assert f"File '{root}/{VENDOR_GENERATOR}' is masked by previous entry." in masked.stderr

    # A wrong name masks nothing; an executable in /run outranks /etc.
    (root / "etc/systemd/system-generators/ssh-generator").symlink_to("/dev/null")
    assert _generator_lookup(tmp_path, root).returncode == 0
    (root / "etc/systemd/system-generators/ssh-generator").unlink()
    (root / SSH_GENERATOR_MASK).symlink_to("/dev/null")
    run_copy = root / "run/systemd/system-generators/systemd-ssh-generator"
    run_copy.parent.mkdir(parents=True)
    shutil.copy2(HOST_GENERATOR, run_copy)
    assert _generator_lookup(tmp_path, root).returncode == 0
    assert "ssh-generator-masked" in _failed_keys(_run_hygiene(root, root.parent / "boot"))


@needs_systemd
@pytest.mark.skipif(not HOST_GENERATOR.is_file(), reason="host systemd-ssh-generator missing")
def test_a_command_line_switch_is_no_substitute_for_the_mask(tmp_path: Path):
    """systemd.ssh_auto=no stops only the automatic sockets: an explicit
    listener still becomes a TCP socket wanted by sockets.target."""
    sbin = tmp_path / "sbin"
    _plant(sbin / "sshd", "#!/bin/sh\n")
    (sbin / "sshd").chmod(0o755)
    out = [tmp_path / name for name in ("normal", "early", "late")]
    for path in out:
        path.mkdir()
    result = subprocess.run(
        [str(HOST_GENERATOR), *map(str, out)], text=True, capture_output=True,
        env={"PATH": str(sbin), "SYSTEMD_PROC_CMDLINE": "systemd.ssh_auto=no systemd.ssh_listen=0.0.0.0:2222"},
    )
    assert result.returncode == 0, result.stderr
    sockets = list(out[0].glob("sshd-*.socket"))
    assert len(sockets) == 1, sorted(p.name for p in out[0].rglob("*"))
    assert "ListenStream=0.0.0.0:2222" in sockets[0].read_text()
    assert (out[0] / "sockets.target.wants" / sockets[0].name).is_symlink()
