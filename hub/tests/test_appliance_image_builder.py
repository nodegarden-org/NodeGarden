"""The Appliance image builder's own contracts.

The D3.2 builder is the highest-risk tooling in this repository: it runs as
root and it drives losetup, sfdisk, mount, chroot and resize2fs. Two kinds of
property are worth testing, and neither of them needs a three-gigabyte image:

* the SAFETY rules — that it refuses to touch host storage, refuses a loop
  device it did not attach, refuses an image outside its own workspace, and
  releases exactly what it created and nothing else;
* the ARCHITECTURAL rule — that the image builder prepares the machine and
  install.sh --mode=appliance installs NodeGarden. The builder asserts that
  boundary at build time; these tests assert that the assertion works, by
  planting NodeGarden state in a fake rootfs and requiring the build to fail.

Actually generating an appliance image is a separate, deliberate act
(scripts/appliance/build-appliance-image.sh) and is not run here. D3.6 owns
image generation in CI.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import runpy
import shlex
import subprocess
import textwrap
from pathlib import Path

import pytest

import appliance_evidence_double as evidence_double
import appliance_manifest_double as manifest_double


REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
LIB = APPLIANCE / "lib.sh"
STAGES = APPLIANCE / "stages.sh"
BUILDER = APPLIANCE / "build-appliance-image.sh"
BASE_CONF = APPLIANCE / "base-images" / "rpi4-arm64.conf"


def _bash(body: str, *, check: bool = True, env: dict | None = None, timeout: int = 60):
    """Run a snippet with the builder library sourced, as the builder does."""
    script = f"source {shlex.quote(str(LIB))}\n{body}"
    run_env = dict(os.environ)
    run_env.update(env or {})
    return subprocess.run(
        ["bash", "-c", script],
        text=True, capture_output=True, check=check, timeout=timeout, env=run_env,
    )


def _bash_stages(body: str, *, check: bool = True, env: dict | None = None, timeout: int = 60):
    script = f"source {shlex.quote(str(LIB))}\nsource {shlex.quote(str(STAGES))}\n{body}"
    run_env = dict(os.environ)
    run_env.update(env or {})
    return subprocess.run(
        ["bash", "-c", script],
        text=True, capture_output=True, check=check, timeout=timeout, env=run_env,
    )


# ══ Boot-FAT runtime access boundary (D4.5.2a-1) ══════════════

BOOT_FAT_OPTIONS = "defaults,uid=0,gid=0,fmask=0177,dmask=0077"
BOOT_FAT_UPSTREAM = "PARTUUID=a1b2c3d4-01 /boot/firmware vfat defaults 0 2\n"


def _boot_fat_root(tmp_path: Path, content: str) -> Path:
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    (root / "etc/fstab").write_bytes(content.encode())
    return root


def _boot_fat(root: Path, mode: str, partuuid: str = "a1b2c3d4-01"):
    return _bash_stages(
        f"ROOT_MNT={shlex.quote(str(root))}\n"
        f"BOOT_PARTUUID={shlex.quote(partuuid)}\n"
        f"appliance_boot_fat_fstab {shlex.quote(mode)}\n",
        check=False,
    )


@pytest.mark.parametrize("partuuid", [
    "a1b2c3d4-01", "9876ABCD-01", "12345678-1234-5678-abcd-0123456789ab",
])
def test_boot_fat_hardening_preserves_the_actual_partition_identity(tmp_path, partuuid):
    before = f"PARTUUID={partuuid} /boot/firmware vfat defaults 0 2\n"
    root = _boot_fat_root(tmp_path, before)
    fstab = root / "etc/fstab"
    fstab.chmod(0o640)
    metadata = fstab.stat()
    result = _boot_fat(root, "check", partuuid)
    assert result.returncode == 0, result.stdout + result.stderr
    assert fstab.read_text() == before
    result = _boot_fat(root, "harden", partuuid)
    assert result.returncode == 0, result.stdout + result.stderr
    assert fstab.read_text() == (
        f"PARTUUID={partuuid} /boot/firmware vfat {BOOT_FAT_OPTIONS} 0 2\n"
    )
    assert (fstab.stat().st_mode, fstab.stat().st_uid, fstab.stat().st_gid) == (
        metadata.st_mode, metadata.st_uid, metadata.st_gid,
    )
    assert _boot_fat(root, "verify", partuuid).returncode == 0
    # The split is explicit: umask=0077 alone would leave file execute bits.
    options = fstab.read_text().split()[3].split(",")
    assert options == ["defaults", "uid=0", "gid=0", "fmask=0177", "dmask=0077"]


@pytest.mark.parametrize("entry", [
    "",
    "# " + BOOT_FAT_UPSTREAM,
    BOOT_FAT_UPSTREAM.replace("/boot/firmware", "/boot"),
    BOOT_FAT_UPSTREAM * 2,
    BOOT_FAT_UPSTREAM + "PARTUUID=12345678-01 /boot/firmware ext4 defaults 0 2\n",
    BOOT_FAT_UPSTREAM.replace("vfat", "ext4"),
    *[BOOT_FAT_UPSTREAM.replace("defaults", options) for options in (
        "defaults,ro", "defaults,uid=0", "umask=0077", BOOT_FAT_OPTIONS,
        "defaults,uid=0,gid=0,umask=0077",
    )],
    BOOT_FAT_UPSTREAM.replace("0 2", "1 2"),
    BOOT_FAT_UPSTREAM.replace("0 2", "0 0"),
    BOOT_FAT_UPSTREAM.replace("0 2", "0 1"),
    BOOT_FAT_UPSTREAM.replace("0 2", "00 2"),
    BOOT_FAT_UPSTREAM.replace("0 2", "0"),
    BOOT_FAT_UPSTREAM.replace("0 2", "0 2 extra"),
    "PARTUUID=a1b2c3d4-01 /boot/firmware\n",
    BOOT_FAT_UPSTREAM + "PARTUUID=a1b2c3d4-01 /boot/firmware\n",
    *[BOOT_FAT_UPSTREAM.replace("PARTUUID=a1b2c3d4-01", source) for source in (
        "/dev/mmcblk0p1", "UUID=1234-5678", "LABEL=bootfs", "PARTUUID=broken",
        "PARTUUID=12345678-01", "PARTUUID=a1b2c3d4-02",
    )],
])
@pytest.mark.parametrize("mode", ["check", "harden"])
def test_boot_fat_unexpected_prestate_fails_without_writing(tmp_path, entry, mode):
    content = "proc /proc proc defaults 0 0\n" + entry
    root = _boot_fat_root(tmp_path, content)
    result = _boot_fat(root, mode)
    assert result.returncode != 0
    assert "Boot-FAT fstab contract" in result.stderr
    assert (root / "etc/fstab").read_bytes() == content.encode()


@pytest.mark.parametrize("partuuid", ["", "broken", "a1b2c3d4", "a1b2c3d4-0x"])
def test_boot_fat_refuses_an_invalid_measured_identifier(tmp_path, partuuid):
    before = BOOT_FAT_UPSTREAM.replace("a1b2c3d4-01", partuuid)
    root = _boot_fat_root(tmp_path, before)
    result = _boot_fat(root, "harden", partuuid)
    assert result.returncode != 0
    assert "invalid measured boot PARTUUID" in result.stderr
    assert (root / "etc/fstab").read_text() == before


@pytest.mark.parametrize("ending", ["\n", "\r\n", ""])
def test_boot_fat_preserves_comments_whitespace_and_unrelated_bytes(tmp_path, ending):
    prefix = (
        "# untouched boot template\n  # " + BOOT_FAT_UPSTREAM
        + "\nproc /proc proc defaults 0 0\n"
        "PARTUUID=a1b2c3d4-02\t/\text4\tdefaults,noatime\t0 1\n"
        "UUID=1234-5678 /media/other vfat defaults 0 2\n"
    )
    row = " \tPARTUUID=a1b2c3d4-01\t/boot/firmware  vfat\tdefaults \t0  2"
    suffix = "  # preserve this comment: defaults /boot/firmware" + ending
    root = _boot_fat_root(tmp_path, prefix + row + suffix)
    result = _boot_fat(root, "harden")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (root / "etc/fstab").read_bytes() == (
        prefix + row.replace("defaults", BOOT_FAT_OPTIONS) + suffix
    ).encode()


@pytest.mark.parametrize("change", [
    lambda row: "",
    lambda row: row * 2,
    lambda row: row.replace("a1b2c3d4-01", "12345678-01"),
    lambda row: row.replace("/boot/firmware", "/boot"),
    lambda row: row.replace("vfat", "ext4"),
    lambda row: row.replace(BOOT_FAT_OPTIONS, "defaults"),
    lambda row: row.replace("fmask=0177,dmask=0077", "umask=0077"),
    lambda row: row.replace("uid=0", "uid=1000"),
    lambda row: row.replace("gid=0", "gid=1000"),
    lambda row: row.replace("0 2", "1 2"),
    lambda row: row.replace("0 2", "0 1"),
    lambda row: row.replace("0 2", "0 2 extra"),
])
def test_boot_fat_postcondition_rejects_every_changed_field(tmp_path, change):
    content = change(BOOT_FAT_UPSTREAM.replace("defaults", BOOT_FAT_OPTIONS))
    root = _boot_fat_root(tmp_path, content)
    result = _boot_fat(root, "verify")
    assert result.returncode != 0
    assert (root / "etc/fstab").read_bytes() == content.encode()


@pytest.mark.parametrize("damage", [
    lambda data: data.replace(b"uid=0", b"uid=1000"),
    lambda data: data.replace(b"a1b2c3d4-01", b"12345678-01"),
    lambda data: data + data,
    lambda data: data + b"# unexpected unrelated write\n",
])
def test_boot_fat_hardening_checks_the_written_bytes(tmp_path, monkeypatch, damage):
    root = _boot_fat_root(tmp_path, BOOT_FAT_UPSTREAM)
    helper = runpy.run_path(str(APPLIANCE / "boot-fat.py"))
    write_bytes = Path.write_bytes

    def damaged_write(path, data):
        return write_bytes(path, damage(data))

    monkeypatch.setattr(Path, "write_bytes", damaged_write)
    with pytest.raises(ValueError):
        helper["apply"]("harden", root / "etc/fstab", "a1b2c3d4-01")


@pytest.mark.parametrize("valid", [True, False])
def test_boot_fat_mount_stage_enforces_the_real_helper_before_boot_mount(tmp_path, valid):
    before = BOOT_FAT_UPSTREAM if valid else BOOT_FAT_UPSTREAM.replace("defaults", "defaults,ro")
    root = _boot_fat_root(tmp_path, before)
    result = _bash_stages(
        f"""
        set -euo pipefail
        ROOT_MNT={shlex.quote(str(root))}
        ROOT_PART=/dev/fake-root BOOT_PART=/dev/fake-boot
        BOOT_PARTUUID=a1b2c3d4-01 LOOP_DEV=/dev/fake WORK_IMG=unused
        appliance_assert_loop_backs() {{ :; }}
        appliance_mount() {{ echo "mount:$1:$2"; }}
        df() {{ printf 'Size Used Avail\n100 20 80\n'; }}
        stage_mount_image
        """,
        check=False,
    )
    assert (result.returncode == 0) == valid, result.stdout + result.stderr
    assert (f"mount:/dev/fake-boot:{root}/boot/firmware" in result.stdout) == valid
    assert (root / "etc/fstab").read_text() == (
        before.replace("defaults", BOOT_FAT_OPTIONS) if valid else before
    )


@pytest.mark.parametrize("valid", [True, False])
def test_boot_fat_finalize_rechecks_before_teardown_or_compression(tmp_path, valid):
    row = BOOT_FAT_UPSTREAM.replace("defaults", BOOT_FAT_OPTIONS) if valid else BOOT_FAT_UPSTREAM
    root = _boot_fat_root(tmp_path, row)
    result = _bash_stages(
        f"""
        ROOT_MNT={shlex.quote(str(root))}
        BOOT_PARTUUID=a1b2c3d4-01
        stage_chroot_teardown() {{ echo reached-teardown; exit 0; }}
        stage_finalize
        """,
        check=False,
    )
    assert (result.returncode == 0) == valid, result.stdout + result.stderr
    assert ("reached-teardown" in result.stdout) == valid


def test_boot_fat_preflight_precedes_image_mutation():
    stages = STAGES.read_text()
    inspect = stages.split("stage_inspect_layout() {")[1].split("\n}\n")[0]
    assert inspect.index('appliance_mount "$ROOT_PART" "$ROOT_MNT" -o ro') < inspect.index(
        "appliance_boot_fat_fstab check"
    ) < inspect.index('appliance_unmount "$ROOT_MNT"')
    builder = BUILDER.read_text().split("# ── Main")[1]
    assert builder.index("stage_inspect_layout") < builder.index("stage_expand_rootfs")
    assert builder.index("stage_expand_rootfs") < builder.index("stage_mount_image")


# ══ The pin ════════════════════════════════════════════════════

def test_base_definition_loads_and_pins_an_exact_artifact():
    out = _bash(
        f'appliance_load_base {shlex.quote(str(BASE_CONF))}\n'
        'echo "$BASE_TARGET|$BASE_ARCH|$BASE_DEBIAN_VERSION|$BASE_DEBIAN_CODENAME|$BASE_SHA256|$BASE_URL"'
    ).stdout.strip()
    target, arch, debver, codename, sha, url = out.split("|")
    assert target == "rpi4-arm64"
    assert arch == "arm64"
    assert debver == "13"
    assert codename == "trixie"
    assert len(sha) == 64 and sha == sha.lower()
    assert url.startswith("https://downloads.raspberrypi.com/")
    # The pinned artifact must be named in the URL, not resolved by a
    # "latest" redirect at build time.
    assert "latest" not in url


# The base-image SHA256 may appear in exactly two kinds of place, and they
# are different kinds of statement:
#
#   rpi4-arm64.conf         THE PIN — "build from this image". An instruction.
#   rpi4-arm64.inputs.json  THE BINDING — "these packages were resolved
#                           against that image". A record of a past fact,
#                           which D3.6.1 requires so that a lock cannot be
#                           silently reused against a different base whose
#                           packages are at different versions.
#
# A second copy is only safe because something checks the two agree. The
# build does, in stage_dependency_lock, and refuses to proceed otherwise; so
# does test_the_lock_is_bound_to_the_pinned_base_image. The original rule
# still holds for every OTHER file: a pin that exists twice UNCHECKED is a
# pin that can disagree with itself.
CHECKSUM_MAY_APPEAR_IN = {
    "scripts/appliance/base-images/rpi4-arm64.conf",
    "scripts/appliance/deps/rpi4-arm64.inputs.json",
}
# The G1 preflight cites the inspected image's identity. Only its exact archive
# path is exempt. The former root path and all other reports stay in scope.
CHECKSUM_HISTORICAL_RECORDS = {
    "docs/evidence/distribution/d452/D452_G1_SSH_PREFLIGHT_REPORT.md",
}


def test_the_checksum_exists_in_exactly_one_place():
    """One pin, and one binding that the build checks against it."""
    sha = _bash(
        f'appliance_load_base {shlex.quote(str(BASE_CONF))}; printf "%s" "$BASE_SHA256"'
    ).stdout.strip()
    hits = subprocess.run(
        ["git", "grep", "-l", sha], cwd=REPO_ROOT, text=True, capture_output=True
    ).stdout.splitlines()
    # Untracked-during-development files are not in git grep; check the tree too.
    tracked = set(hits)
    on_disk = {
        p.relative_to(REPO_ROOT).as_posix()
        for p in APPLIANCE.rglob("*")
        if p.is_file() and sha in p.read_text(errors="ignore")
    }
    unexpected = (tracked | on_disk) - CHECKSUM_MAY_APPEAR_IN - CHECKSUM_HISTORICAL_RECORDS
    assert not unexpected, (
        f"the base-image SHA256 appears somewhere that does not check it: "
        f"{unexpected}"
    )
    assert "scripts/appliance/base-images/rpi4-arm64.conf" in (tracked | on_disk)


@pytest.mark.parametrize("extra,tracked,allowed", [
    ("docs/evidence/distribution/d452/D452_G1_SSH_PREFLIGHT_REPORT.md", True, True),
    ("D452_G1_SSH_PREFLIGHT_REPORT.md", True, False),
    ("docs/evidence/distribution/d452/D452_I2C2_FINAL_REVIEW.md", True, False),
    ("docs/evidence/distribution/d452/D452_OTHER_REPORT.md", True, False),
    ("D452_OTHER_REPORT.md", True, False),
    ("scripts/appliance/D452_G1_SSH_PREFLIGHT_REPORT.md", False, False),
    ("scripts/appliance/duplicate/rpi4-arm64.conf", False, False),
    ("scripts/duplicate-pin.sh", True, False),
])
def test_checksum_scope_distinguishes_history_from_duplicate_pins(tmp_path, monkeypatch, extra, tracked, allowed):
    """Exercise both tracked-file and untracked appliance-file discovery."""
    from types import SimpleNamespace

    sha = "a" * 64  # synthetic; no new copy of the real base-image pin
    pin = "scripts/appliance/base-images/rpi4-arm64.conf"
    for rel in (pin, extra):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(sha)
    monkeypatch.setitem(globals(), "REPO_ROOT", tmp_path)
    monkeypatch.setitem(globals(), "APPLIANCE", tmp_path / "scripts/appliance")
    monkeypatch.setitem(globals(), "_bash", lambda *a, **kw: SimpleNamespace(stdout=sha))
    hits = [pin] + ([extra] if tracked else [])
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout="\n".join(hits)))
    if allowed:
        test_the_checksum_exists_in_exactly_one_place()
    else:
        with pytest.raises(AssertionError, match="appears somewhere"):
            test_the_checksum_exists_in_exactly_one_place()


def test_the_dependency_lock_binding_agrees_with_the_pin():
    """The binding above is only safe while it is checked. This is the check."""
    sha = _bash(
        f'appliance_load_base {shlex.quote(str(BASE_CONF))}; printf "%s" "$BASE_SHA256"'
    ).stdout.strip()
    lock = json.loads((APPLIANCE / "deps" / "rpi4-arm64.inputs.json").read_text())
    assert lock["base"]["sha256_compressed"] == sha


@pytest.mark.parametrize(
    "body,because",
    [
        ("SHA256=not-a-digest\n", "a digest that cannot be a digest would verify nothing"),
        ("SHA256=" + "a" * 63 + "\n", "a truncated digest must not be accepted"),
        ("TYPO_KEY=x\n", "an unknown key may hide a misspelled SHA256="),
        ("this is not key=value at all\n", "a malformed line must not be skipped"),
    ],
)
def test_a_broken_definition_fails_closed(tmp_path: Path, body: str, because: str):
    conf = tmp_path / "broken.conf"
    good = BASE_CONF.read_text()
    if body.startswith("SHA256="):
        good = "\n".join(
            line for line in good.splitlines() if not line.startswith("SHA256=")
        )
    conf.write_text(good + "\n" + body)
    result = _bash(f'appliance_load_base {shlex.quote(str(conf))}', check=False)
    assert result.returncode != 0, because


def test_a_definition_missing_a_required_key_fails_closed(tmp_path: Path):
    conf = tmp_path / "nosha.conf"
    conf.write_text(
        "\n".join(
            line for line in BASE_CONF.read_text().splitlines()
            if not line.startswith("SHA256=")
        )
    )
    result = _bash(f'appliance_load_base {shlex.quote(str(conf))}', check=False)
    assert result.returncode != 0
    assert "SHA256" in result.stderr


def test_a_definition_cannot_execute_anything(tmp_path: Path):
    """The definition is data. `source` would make it code."""
    marker = tmp_path / "executed"
    conf = tmp_path / "evil.conf"
    conf.write_text(BASE_CONF.read_text() + f"\ntouch {marker}\n")
    _bash(f'appliance_load_base {shlex.quote(str(conf))}', check=False)
    assert not marker.exists(), "the base-image definition was executed, not parsed"


def test_a_plain_http_url_is_refused(tmp_path: Path):
    conf = tmp_path / "http.conf"
    conf.write_text(
        BASE_CONF.read_text().replace("URL=https://", "URL=http://")
    )
    result = _bash(f'appliance_load_base {shlex.quote(str(conf))}', check=False)
    assert result.returncode != 0


# ══ Checksum verification ══════════════════════════════════════

def test_checksum_verification_accepts_only_the_exact_bytes(tmp_path: Path):
    payload = tmp_path / "artifact"
    payload.write_bytes(b"nodegarden")
    good = subprocess.run(
        ["sha256sum", str(payload)], text=True, capture_output=True
    ).stdout.split()[0]
    assert _bash_stages(
        f'appliance_verify_sha256 {shlex.quote(str(payload))} {good}', check=False
    ).returncode == 0
    assert _bash_stages(
        f'appliance_verify_sha256 {shlex.quote(str(payload))} {"0" * 64}', check=False
    ).returncode != 0


# ══ The acquisition boundary ═══════════════════════════════════
#
# A RELEASE BUILD ACQUIRES NOTHING.
#
# It consumes inputs that were frozen by a separate, explicitly invoked act.
# Until D3.6.4 the base-image stage did not honour that: a cache miss
# downloaded Raspberry Pi OS, and an entry that failed the pin was renamed
# aside and re-downloaded. Both are acquisition, and both happened inside the
# transformation — which meant "what this image was built from" could be
# decided by whatever the network served during the build.
#
# These tests are load-bearing rather than descriptive: every one of them
# runs the real stage with recording stubs for `curl` and `wget` ahead of
# everything on PATH. Restoring an automatic fetch does not merely change a
# message — it invokes a stub, the witness file gains a line, and the test
# fails.

def _no_network_path(tmp_path: Path) -> tuple[dict, Path]:
    """PATH whose curl/wget record every invocation and then fail."""
    bindir = tmp_path / "nonet-bin"
    bindir.mkdir()
    witness = tmp_path / "network-attempts.txt"
    for tool in ("curl", "wget"):
        stub = bindir / tool
        stub.write_text(
            "#!/bin/sh\n"
            f'echo "{tool} $*" >> {shlex.quote(str(witness))}\n'
            "exit 7\n"
        )
        stub.chmod(0o755)
    env = {"PATH": f"{bindir}:{os.environ.get('PATH', '')}"}
    return env, witness


def _attempts(witness: Path) -> list[str]:
    return witness.read_text().splitlines() if witness.exists() else []


def _run_cache_stage(tmp_path: Path, cache: Path, env: dict):
    return _bash_stages(
        textwrap.dedent(f"""
            appliance_load_base {shlex.quote(str(BASE_CONF))}
            CACHE_DIR={shlex.quote(str(cache))}
            stage_cache_upstream
        """),
        check=False, timeout=120, env=env,
    )


def test_a_missing_cache_entry_refuses_and_downloads_nothing(tmp_path: Path):
    """Missing frozen input → fail closed, and name the acquisition command.

    The build must not quietly become an acquisition because a file it needed
    was absent.
    """
    env, witness = _no_network_path(tmp_path)
    cache = tmp_path / "cache"
    cache.mkdir()

    result = _run_cache_stage(tmp_path, cache, env)

    assert result.returncode != 0, "a missing base image produced a successful stage"
    assert _attempts(witness) == [], (
        f"the build reached for the network: {_attempts(witness)}")
    assert "not in the cache" in result.stderr
    assert "--acquire-base" in result.stderr, \
        "the refusal must name the explicit acquisition command"
    # And it wrote nothing into the cache it was told to read.
    assert list(cache.iterdir()) == [], "the build wrote into the base cache"


def test_a_corrupt_cache_entry_refuses_and_is_left_exactly_as_it_is(tmp_path: Path):
    """Corrupt frozen input → fail closed, WITHOUT touching persistent content.

    This test previously asserted the opposite: that the build renamed the
    entry aside and re-fetched. That was the defect. Quarantining is a
    mutation of IMMUTABLE_CONTENT and it belongs to the acquisition path,
    which is the only thing that can replace what it moves.
    """
    env, witness = _no_network_path(tmp_path)
    cache = tmp_path / "cache"
    cache.mkdir()
    cached = cache / "2026-06-18-raspios-trixie-arm64-lite.img.xz"
    cached.write_bytes(b"this is not the pinned image")
    before = cached.stat()

    result = _run_cache_stage(tmp_path, cache, env)

    assert result.returncode != 0, "a corrupt cache entry must not produce a successful build"
    assert _attempts(witness) == [], (
        f"the build reached for the network: {_attempts(witness)}")
    assert cached.exists(), "the build moved a persistent cache object"
    assert cached.read_bytes() == b"this is not the pinned image"
    assert cached.stat().st_ino == before.st_ino, "the cache entry was replaced"
    assert list(cache.glob("*.corrupt-*")) == [], \
        "the build quarantined persistent content; that is acquisition's job"
    assert "does not match the pin" in result.stderr
    assert "--acquire-base" in result.stderr


def test_a_valid_cache_entry_is_consumed_with_no_download(tmp_path: Path):
    """The path a real build takes: verify the frozen bytes, and consume them."""
    env, witness = _no_network_path(tmp_path)
    cache = tmp_path / "cache"
    cache.mkdir()
    body = b"pretend upstream image"
    conf = tmp_path / "probe.conf"
    conf.write_text(
        "\n".join(
            line if not line.startswith("SHA256=")
            else f"SHA256={hashlib.sha256(body).hexdigest()}"
            for line in BASE_CONF.read_text().splitlines()
        )
    )
    (cache / "2026-06-18-raspios-trixie-arm64-lite.img.xz").write_bytes(body)

    result = _bash_stages(
        textwrap.dedent(f"""
            appliance_load_base {shlex.quote(str(conf))}
            CACHE_DIR={shlex.quote(str(cache))}
            stage_cache_upstream
            echo "STATE=$UPSTREAM_CACHE_STATE"
            echo "MEASURED=$UPSTREAM_VERIFIED_SHA256"
        """),
        check=False, timeout=120, env=env,
    )

    assert result.returncode == 0, result.stderr
    assert _attempts(witness) == [], "a valid cache entry still triggered a fetch"
    assert "STATE=hit-verified" in result.stdout
    assert f"MEASURED={hashlib.sha256(body).hexdigest()}" in result.stdout


def test_the_build_carries_no_base_image_fetch_at_all(tmp_path: Path):
    """Structural, so the property cannot be restored by accident.

    The manifest records BASE_URL as provenance — that is a string in a
    document, not a fetch. What must not exist anywhere the build can reach
    is a transfer program pointed at it.
    """
    for path in (STAGES, BUILDER):
        for line in path.read_text().splitlines():
            code = line.split("#", 1)[0]
            assert "curl" not in code and "wget" not in code, \
                f"{path.name} names a transfer program: {line.strip()}"

    # It is not merely unused: it is not even required any more, so a build
    # runs on a host that has no way to fetch anything.
    tools = BUILDER.read_text().split("REQUIRED_TOOLS=(", 1)[1].split(")", 1)[0]
    assert "curl" not in tools and "wget" not in tools

    # The refusal still names the acquisition command — guidance, not a call.
    assert "--acquire-base" in STAGES.read_text()


# ── The other side of the boundary ─────────────────────────────

def test_the_acquisition_path_publishes_only_verified_bytes(tmp_path: Path):
    """Explicit acquisition: temp sibling → verify → atomic publish → 0444.

    Driven end to end through the real command, in a copied tree so the pin
    and URL can be synthetic without touching the repository.
    """
    import shutil
    tree = tmp_path / "tree" / "scripts" / "appliance"
    tree.parent.mkdir(parents=True)
    shutil.copytree(APPLIANCE, tree, ignore=shutil.ignore_patterns("__pycache__"))

    body = b"the pinned upstream bytes"
    conf = tree / "base-images" / "rpi4-arm64.conf"
    conf.write_text(
        "\n".join(
            line if not line.startswith("SHA256=")
            else f"SHA256={hashlib.sha256(body).hexdigest()}"
            for line in conf.read_text().splitlines()
        )
    )

    bindir = tmp_path / "bin"
    bindir.mkdir()
    payload = tmp_path / "served"
    payload.write_bytes(body)
    # A curl that serves whatever `served` currently holds, into -o's target.
    (bindir / "curl").write_text(
        "#!/bin/sh\n"
        "out=''\n"
        "while [ $# -gt 0 ]; do [ \"$1\" = '-o' ] && { shift; out=$1; }; shift; done\n"
        f"cat {shlex.quote(str(payload))} > \"$out\"\n"
    )
    (bindir / "curl").chmod(0o755)

    root = tmp_path / "root"
    env = dict(os.environ)
    env.update({
        "PATH": f"{bindir}:{os.environ.get('PATH','')}",
        "NODEGARDEN_APPLIANCE_DIR": str(root),
        "HOME": str(tmp_path / "home"),
    })
    acquire = tree / "acquire-appliance-dependencies.sh"

    # 1. Missing cache → downloads, verifies, publishes read-only.
    ok = subprocess.run([str(acquire), "--acquire-base"], text=True,
                        capture_output=True, env=env, timeout=120)
    assert ok.returncode == 0, ok.stderr
    entry = root / "cache" / "2026-06-18-raspios-trixie-arm64-lite.img.xz"
    assert entry.read_bytes() == body
    assert oct(entry.stat().st_mode)[-3:] == "444", "the published object is writable"
    assert not list((root / "cache").glob(".download.*")), "a temporary was left behind"

    # 2. Already correct → no-op, no republication.
    inode = entry.stat().st_ino
    again = subprocess.run([str(acquire), "--acquire-base"], text=True,
                           capture_output=True, env=env, timeout=120)
    assert again.returncode == 0, again.stderr
    assert "Already cached" in again.stdout
    assert entry.stat().st_ino == inode, "a matching entry was needlessly replaced"

    # 3. Upstream serves the wrong bytes → nothing is published.
    payload.write_bytes(b"upstream republished something else")
    entry.chmod(0o644)
    entry.unlink()
    bad = subprocess.run([str(acquire), "--acquire-base"], text=True,
                         capture_output=True, env=env, timeout=120)
    assert bad.returncode != 0
    assert not entry.exists(), "a partial/wrong download became the cache object"
    assert not list((root / "cache").glob(".download.*")), "the temporary was left behind"
    assert "does not match the pinned SHA256" in bad.stderr


def test_the_acquisition_path_quarantines_a_corrupt_entry(tmp_path: Path):
    """Replacing persistent content happens HERE, and only here."""
    import shutil
    tree = tmp_path / "tree" / "scripts" / "appliance"
    tree.parent.mkdir(parents=True)
    shutil.copytree(APPLIANCE, tree, ignore=shutil.ignore_patterns("__pycache__"))

    body = b"the pinned upstream bytes"
    conf = tree / "base-images" / "rpi4-arm64.conf"
    conf.write_text(
        "\n".join(
            line if not line.startswith("SHA256=")
            else f"SHA256={hashlib.sha256(body).hexdigest()}"
            for line in conf.read_text().splitlines()
        )
    )
    bindir = tmp_path / "bin"; bindir.mkdir()
    served = tmp_path / "served"; served.write_bytes(body)
    (bindir / "curl").write_text(
        "#!/bin/sh\n"
        "out=''\n"
        "while [ $# -gt 0 ]; do [ \"$1\" = '-o' ] && { shift; out=$1; }; shift; done\n"
        f"cat {shlex.quote(str(served))} > \"$out\"\n"
    )
    (bindir / "curl").chmod(0o755)

    root = tmp_path / "root"
    (root / "cache").mkdir(parents=True)
    entry = root / "cache" / "2026-06-18-raspios-trixie-arm64-lite.img.xz"
    entry.write_bytes(b"a corrupt cache object")

    env = dict(os.environ)
    env.update({
        "PATH": f"{bindir}:{os.environ.get('PATH','')}",
        "NODEGARDEN_APPLIANCE_DIR": str(root),
        "HOME": str(tmp_path / "home"),
    })
    result = subprocess.run(
        [str(tree / "acquire-appliance-dependencies.sh"), "--acquire-base"],
        text=True, capture_output=True, env=env, timeout=120)

    assert result.returncode == 0, result.stderr
    quarantined = list((root / "cache").glob("*.corrupt-*"))
    assert quarantined, "the corrupt entry was deleted rather than kept for inspection"
    assert quarantined[0].read_bytes() == b"a corrupt cache object"
    assert entry.read_bytes() == body, "the pinned bytes were not published"


# ══ Disk safety ════════════════════════════════════════════════

@pytest.mark.parametrize(
    "device",
    ["/dev/sda", "/dev/sda1", "/dev/nvme0n1", "/dev/nvme1n1p2", "/dev/mmcblk0",
     "/dev/mmcblk0p1", "/dev/vda", "/dev/dm-0"],
)
def test_host_storage_is_refused_by_name(device: str):
    result = _bash(f'appliance_reject_physical_device {shlex.quote(device)}', check=False)
    assert result.returncode != 0, f"{device} is host storage and must be refused"
    assert "Refusing to operate on" in result.stderr


@pytest.mark.parametrize("device", ["/dev/sda", "/dev/nvme0n1", "sda", "loop0", "/dev/loop"])
def test_only_a_loop_device_may_be_partitioned(device: str):
    result = _bash(f'appliance_assert_loop_device {shlex.quote(device)}', check=False)
    assert result.returncode != 0


def test_an_image_outside_the_workspace_is_refused(tmp_path: Path):
    work = tmp_path / "work"
    work.mkdir()
    outside = tmp_path / "somebodys-file.img"
    outside.write_bytes(b"\0" * 1024)
    result = _bash(
        f'appliance_assert_owned_image {shlex.quote(str(outside))} {shlex.quote(str(work))}',
        check=False,
    )
    assert result.returncode != 0
    assert "outside the builder workspace" in result.stderr

    inside = work / "prepared-working.img"
    inside.write_bytes(b"\0" * 1024)
    assert _bash(
        f'appliance_assert_owned_image {shlex.quote(str(inside))} {shlex.quote(str(work))}',
        check=False,
    ).returncode == 0


def test_a_symlink_out_of_the_workspace_is_refused(tmp_path: Path):
    """The workspace check resolves the path; a symlink must not smuggle a
    target past it."""
    work = tmp_path / "work"
    work.mkdir()
    real = tmp_path / "elsewhere.img"
    real.write_bytes(b"\0" * 1024)
    (work / "prepared-working.img").symlink_to(real)
    result = _bash(
        f'appliance_assert_owned_image {shlex.quote(str(work / "prepared-working.img"))} '
        f'{shlex.quote(str(work))}',
        check=False,
    )
    assert result.returncode != 0


def test_a_directory_or_device_is_not_an_image(tmp_path: Path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "adir").mkdir()
    assert _bash(
        f'appliance_assert_owned_image {shlex.quote(str(work / "adir"))} {shlex.quote(str(work))}',
        check=False,
    ).returncode != 0


# Every shell script under scripts/appliance/, at any depth. The scan was
# once a flat glob of the top-level directory, which quietly stopped covering
# this tooling the moment payload/ was added — and payload/ is where the
# Docker cleanup lives, so it is exactly where a prune would be reached for.
def _appliance_shell_scripts() -> list[Path]:
    return sorted(APPLIANCE.rglob("*.sh"))


def _uncommented(script: Path) -> str:
    """A script's code with whole-line comments dropped.

    The builder explains in prose exactly which broad cleanups it refuses to
    use. That explanation is not a use of them."""
    return "\n".join(
        line for line in script.read_text().splitlines()
        if not line.lstrip().startswith("#")
    )


# `docker system prune`, and every sibling that reaches past what the caller
# created. Written as a pattern rather than a list of literals so that a
# newly invented noun — `docker builder prune` — is caught by the same rule.
BROAD_DOCKER_CLEANUP = re.compile(
    r"docker\s+(?:-\S+\s+)*(?:system|volume|image|images|network|container|builder)\s+prune"
)

BROAD_HOST_CLEANUP = (
    "losetup -D", "losetup --detach-all", "umount -a", "killall", "pkill",
)


def test_the_builder_contains_no_broad_cleanup():
    """`losetup -D`, `umount -a`, `killall` and `docker * prune` release
    resources this builder did not create. On a developer machine that is
    somebody else's mounted volume, or their 1,000 unrelated Docker volumes.

    A leak in this tooling is fixed by removing what it created, by name —
    never by reaching for a prune."""
    for script in _appliance_shell_scripts():
        text = _uncommented(script)
        rel = script.relative_to(REPO_ROOT)
        for forbidden in BROAD_HOST_CLEANUP:
            assert forbidden not in text, f"{rel} uses broad cleanup: {forbidden}"
        hit = BROAD_DOCKER_CLEANUP.search(text)
        assert hit is None, f"{rel} uses broad cleanup: {hit.group(0) if hit else ''}"


def test_the_broad_cleanup_scan_reaches_the_payload_tooling():
    """Non-vacuity, and the specific regression that motivated rglob.

    The payload scripts are the ones that talk to Docker. A scan that does
    not include them tests nothing about the code most able to do damage."""
    scanned = {p.relative_to(APPLIANCE).as_posix() for p in _appliance_shell_scripts()}
    for required in (
        "payload/build-payload.sh",
        "payload/prove-offline-load.sh",
        "payload/verify-payload.sh",
    ):
        assert required in scanned, (
            f"{required} is not covered by the broad-cleanup scan; "
            f"scanned: {sorted(scanned)}"
        )


def test_the_scan_detects_a_prune_if_one_is_ever_introduced():
    """The guard above is only worth having if it would actually fire."""
    for line in (
        "  docker volume prune -f",
        "docker system prune --all",
        "\tdocker image prune -a",
        "docker network prune",
    ):
        assert BROAD_DOCKER_CLEANUP.search(line), f"a prune slipped past: {line}"


def test_removing_an_owned_container_with_its_volume_stays_allowed():
    """The correct fix must not be collateral damage of the guard.

    `docker rm -f -v <name>` is scoped cleanup: it removes one named
    container and the anonymous volumes that container owns. The payload
    tooling depends on it, so the guard must let it through."""
    assert BROAD_DOCKER_CLEANUP.search("docker rm -f -v ng-payload-staging-42") is None
    users = [
        p.relative_to(APPLIANCE).as_posix()
        for p in _appliance_shell_scripts()
        if "docker rm -f -v " in _uncommented(p)
    ]
    assert "payload/build-payload.sh" in users, (
        "build-payload.sh no longer removes its staging container with its "
        f"anonymous volume; scoped removals found in: {users}"
    )
    assert "payload/prove-offline-load.sh" in users


# ══ Cleanup bookkeeping ════════════════════════════════════════

def test_cleanup_releases_only_what_was_tracked_and_is_idempotent(tmp_path: Path):
    result = _bash(
        textwrap.dedent("""
            appliance_track_mount /nodegarden-test/a
            appliance_track_mount /nodegarden-test/b
            appliance_track_mount /nodegarden-test/c
            appliance_untrack_mount /nodegarden-test/b
            echo "MOUNTS:${APPLIANCE_MOUNTS[*]}"
            appliance_cleanup
            echo "AFTER:${APPLIANCE_MOUNTS[*]:-empty}"
            appliance_cleanup
            echo "SECOND_CALL_OK"
        """)
    ).stdout
    assert "MOUNTS:/nodegarden-test/a /nodegarden-test/c" in result
    assert "AFTER:empty" in result
    assert "SECOND_CALL_OK" in result


def test_cleanup_survives_having_tracked_nothing():
    out = _bash("appliance_cleanup; echo CLEAN_OK").stdout
    assert "CLEAN_OK" in out


# ── Loop ownership: tracked before it is validated ─────────────
# losetup allocates the device the moment it prints a name. Everything after
# that point — the loop-device assertion, the backing-file and inode checks —
# runs against a device the builder already owns, whether or not it knows it.
# These tests pin the ownership window shut, without loosening one assertion.

def _attach_returning(tmp_path: Path, fake_dev: str):
    """Run appliance_loop_attach with losetup faked to allocate `fake_dev`.

    The EXIT trap is how the real builder observes this: appliance_cleanup
    runs on exit and can only release what APPLIANCE_LOOPS names. No real
    loop device is allocated, and nothing is detached.
    """
    work = tmp_path / "work"
    work.mkdir()
    img = work / "appliance.img"
    img.write_bytes(b"\0" * 4096)
    body = textwrap.dedent(f"""
        trap 'echo "TRACKED:${{APPLIANCE_LOOPS[*]:-none}}"' EXIT
        losetup() {{ printf '%s\\n' {shlex.quote(fake_dev)}; }}
        appliance_loop_attach {shlex.quote(str(img))} {shlex.quote(str(work))}
        echo "REACHED_THE_END"
    """)
    return _bash(body, check=False)


def test_a_loop_device_that_fails_validation_is_still_owned_by_cleanup(tmp_path: Path):
    """The F-2 window: allocation succeeds, validation then rejects.

    /dev/loop999999 has the right shape and is not a block device, so it is
    allocated and then refused — the exact sequence in which the builder used
    to end up holding a loop device that cleanup had never been told about.
    """
    result = _attach_returning(tmp_path, "/dev/loop999999")

    assert result.returncode != 0, "validation must still reject it"
    assert "REACHED_THE_END" not in result.stdout, "the build continued past a refusal"
    combined = result.stdout + result.stderr
    assert "not a block device" in combined, (
        f"validation was weakened rather than reordered:\n{combined}"
    )
    assert "TRACKED:/dev/loop999999" in result.stdout, (
        "the allocated device was refused before it was tracked, so cleanup "
        f"cannot release it:\n{combined}"
    )


def test_a_loop_device_that_passes_validation_is_tracked_exactly_once(tmp_path: Path):
    """Reordering must not have turned one registration into two.

    A device tracked twice would be detached twice, and the second detach
    could land on a loop device the kernel has since handed to somebody else.
    """
    result = _attach_returning(tmp_path, "/dev/loop999999")
    tracked = [
        line[len("TRACKED:"):].split()
        for line in result.stdout.splitlines() if line.startswith("TRACKED:")
    ]
    assert tracked, result.stdout + result.stderr
    assert tracked[-1] == ["/dev/loop999999"], f"tracked: {tracked[-1]}"


def test_tracking_early_cannot_make_cleanup_detach_something_else():
    """Why tracking before validating is safe.

    appliance_cleanup detaches a tracked name only if it is still a real,
    attached loop device. So a name recorded a moment before it was refused
    costs nothing: cleanup looks, finds nothing to release, and moves on.
    """
    result = _bash(
        textwrap.dedent("""
            losetup() { echo "LOSETUP_CALLED:$*"; return 0; }
            appliance_track_loop /dev/loop999999
            appliance_track_loop /nodegarden-test/not-a-device
            appliance_cleanup
            echo "AFTER:${APPLIANCE_LOOPS[*]:-empty}"
        """),
        check=False,
    )
    combined = result.stdout + result.stderr
    assert "LOSETUP_CALLED" not in combined, (
        f"cleanup reached for a device that is not attached:\n{combined}"
    )
    assert "Could not detach" not in combined
    assert "AFTER:empty" in result.stdout


# ══ Artifact identity ══════════════════════════════════════════

def _builder(*args: str, env: dict | None = None, timeout: int = 120):
    run_env = dict(os.environ)
    run_env.update(env or {})
    return subprocess.run(
        [str(BUILDER), *args], text=True, capture_output=True, timeout=timeout, env=run_env
    )


def test_the_artifact_is_named_as_an_internal_d3_2_build(tmp_path: Path):
    """D3.1 source is newer than v0.1.0-alpha.2. An artifact whose name looked
    like an official alpha.2 appliance release would be a lie."""
    result = _builder(
        "--dry-run",
        env={"NODEGARDEN_APPLIANCE_DIR": str(tmp_path / "root")},
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    out = result.stdout
    artifact = [ln for ln in out.splitlines() if ln.strip().startswith("artifact:")][0]

    assert "d3.2-rpi4-arm64-prepared-" in artifact
    assert artifact.strip().endswith(".img.xz")
    # It must not be mistakable for a NodeGarden release artifact.
    version = (REPO_ROOT / "VERSION").read_text().strip()
    assert version not in artifact
    assert "nodegarden-appliance" not in artifact
    # And the build says so out loud.
    assert "PREPARED OS, not an installed NodeGarden" in out


def test_dry_run_touches_nothing(tmp_path: Path):
    root = tmp_path / "root"
    result = _builder(
        "--dry-run", env={"NODEGARDEN_APPLIANCE_DIR": str(root)}, timeout=60
    )
    assert result.returncode == 0
    assert not (root / "work").exists()
    assert not (root / "output").exists()


def test_an_existing_artifact_is_never_silently_overwritten(tmp_path: Path):
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    head = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
        text=True, capture_output=True,
    ).stdout.strip()
    dirty = bool(
        subprocess.run(
            ["git", "-C", str(REPO_ROOT), "status", "--porcelain"],
            text=True, capture_output=True,
        ).stdout.strip()
    )
    name = f"d3.2-rpi4-arm64-prepared-{head}{'-dirty' if dirty else ''}.img.xz"
    (out_dir / name).write_bytes(b"a previous successful build")

    result = _builder(
        f"--output-dir={out_dir}",
        env={"NODEGARDEN_APPLIANCE_DIR": str(tmp_path / "root")},
        timeout=60,
    )
    assert result.returncode != 0
    assert "already exists" in result.stderr
    assert (out_dir / name).read_bytes() == b"a previous successful build"


def test_force_is_required_to_replace_an_artifact(tmp_path: Path):
    """--force gets past the overwrite gate. It must be explicit; the build
    then proceeds to real work, which is out of scope here."""
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    for stale in out_dir.glob("*.img.xz"):
        stale.unlink()
    head = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
        text=True, capture_output=True,
    ).stdout.strip()
    dirty = bool(
        subprocess.run(
            ["git", "-C", str(REPO_ROOT), "status", "--porcelain"],
            text=True, capture_output=True,
        ).stdout.strip()
    )
    name = f"d3.2-rpi4-arm64-prepared-{head}{'-dirty' if dirty else ''}.img.xz"
    (out_dir / name).write_bytes(b"a previous successful build")
    result = _builder(
        f"--output-dir={out_dir}", "--force", "--native",
        env={"NODEGARDEN_APPLIANCE_DIR": str(tmp_path / "root")},
        timeout=60,
    )
    # --native without root stops at the privilege gate, not at the artifact
    # gate: proof that --force cleared the overwrite policy.
    assert "already exists" not in result.stderr
    assert "must run as root" in result.stderr


def test_an_unknown_target_is_refused(tmp_path: Path):
    result = _builder(
        "--target=orange-pi-5",
        env={"NODEGARDEN_APPLIANCE_DIR": str(tmp_path / "root")},
        timeout=60,
    )
    assert result.returncode != 0
    assert "base-images" in result.stderr.lower() or "not readable" in result.stderr.lower()


@pytest.mark.parametrize("bad", ["../../etc/passwd", "RPI4", "rpi4 arm64", "/absolute"])
def test_a_target_name_cannot_escape_the_definitions_directory(bad: str, tmp_path: Path):
    result = _builder(
        f"--target={bad}",
        env={"NODEGARDEN_APPLIANCE_DIR": str(tmp_path / "root")},
        timeout=60,
    )
    assert result.returncode != 0
    assert "Invalid --target" in result.stderr


# ══ Prepared, not installed ════════════════════════════════════

def _fake_rootfs(tmp_path: Path) -> Path:
    """The minimum of a Raspberry Pi OS *Trixie* rootfs the assertion stage
    reads.

    Trixie expands the root filesystem on first boot with rpi-resize.service
    (ConditionFirstBoot=yes) pulling in systemd-growfs-root, armed by the
    `resize` token on the kernel command line. ConditionFirstBoot is true only
    while /etc/machine-id reads "uninitialized" — so machine-id is the
    one-shot marker, and the fixture carries it.
    """
    root = tmp_path / "root"
    for d in ("etc", "etc/systemd/system/sysinit.target.wants", "usr/lib/systemd/system",
              "lib/systemd", "boot/firmware", "var/lib/docker/containers",
              "var/lib/docker/image", "usr/lib/raspberrypi-sys-mods"):
        (root / d).mkdir(parents=True, exist_ok=True)
    (root / "etc/passwd").write_text(
        "root:x:0:0:root:/root:/bin/bash\npi:x:1000:1000::/home/pi:/bin/bash\n"
    )
    (root / "etc/group").write_text("root:x:0:\npi:x:1000:\n")
    (root / "etc/hostname").write_text("raspberrypi\n")
    (root / "etc/machine-id").write_text("uninitialized\n")
    (root / "boot/firmware/cmdline.txt").write_text(
        "console=serial0,115200 console=tty1 root=PARTUUID=041bba91-02 "
        "rootfstype=ext4 fsck.repair=yes rootwait resize\n"
    )
    (root / "boot/firmware/initramfs8").write_bytes(b"pretend initramfs")
    for unit in ("rpi-resize.service", "systemd-growfs-root.service"):
        (root / "usr/lib/systemd/system" / unit).write_text(
            "[Unit]\nConditionFirstBoot=yes\n[Install]\nWantedBy=sysinit.target\n"
        )
    (root / "etc/systemd/system/sysinit.target.wants/rpi-resize.service").symlink_to(
        "/usr/lib/systemd/system/rpi-resize.service"
    )
    return root


def _run_assertions(tmp_path: Path, root: Path, mutate: str = ""):
    """Take the expansion fingerprint, optionally damage the image, then run
    the builder's own prepared-not-installed stage over the result.

    The fingerprint is taken inside the same shell, before `mutate` runs, so
    the before/after comparison is the real one the builder performs.
    """
    return _bash_stages(
        textwrap.dedent(f"""
            ROOT_MNT={shlex.quote(str(root))}
            BOOT_MNT={shlex.quote(str(root / "boot/firmware"))}
            CMDLINE_PATH="${{BOOT_MNT}}/cmdline.txt"
            CMDLINE_TEXT="$(tr -d '\\n' < "$CMDLINE_PATH")"
            appliance_detect_root_expansion
            EXPANSION_FINGERPRINT_BEFORE="$(appliance_expansion_fingerprint)"
            {mutate}
            stage_assert_prepared_not_installed
        """),
        check=False,
    )


def test_a_clean_prepared_rootfs_passes_the_assertions(tmp_path: Path):
    root = _fake_rootfs(tmp_path)
    result = _run_assertions(tmp_path, root)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "All prepared-not-installed assertions pass" in result.stdout


@pytest.mark.parametrize(
    "relpath,kind,label",
    [
        ("opt/nodegarden", "dir", "the install root"),
        ("opt/nodegarden/.env", "file", "NodeGarden configuration"),
        ("opt/nodegarden/.uninstall-state", "file", "installer state"),
        ("opt/nodegarden/install.log", "file", "an install log"),
        ("opt/nodegarden/config/mosquitto/password_file", "file", "MQTT credentials"),
        ("opt/nodegarden/release", "dir", "a staged release bundle"),
        ("var/lib/nodegarden", "dir", "a staged container payload"),
        ("etc/avahi/services/nodegarden.service", "file", "NodeGarden Avahi configuration"),
        ("etc/chrony/conf.d/nodegarden.conf", "file", "a NodeGarden Chrony drop-in"),
        ("etc/systemd/system/nodegarden.service", "file", "a NodeGarden boot unit"),
        ("root/.docker/config.json", "file", "registry credentials"),
    ],
)
def test_nodegarden_installation_state_fails_the_build(tmp_path: Path, relpath, kind, label):
    """If the image builder ever starts recreating installation logic, D3 has
    failed architecturally. This is what notices."""
    root = _fake_rootfs(tmp_path)
    target = root / relpath
    if kind == "dir":
        target.mkdir(parents=True, exist_ok=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("planted by the test\n")
    result = _run_assertions(tmp_path, root)
    assert result.returncode != 0, f"{label} ({relpath}) must fail the build"
    assert "NodeGarden installation state" in result.stderr


def test_a_nodegarden_runtime_account_fails_the_build(tmp_path: Path):
    root = _fake_rootfs(tmp_path)
    (root / "etc/passwd").write_text(
        "root:x:0:0:root:/root:/bin/bash\nnodegarden:x:998:998::/nonexistent:/usr/sbin/nologin\n"
    )
    assert _run_assertions(tmp_path, root).returncode != 0


def test_a_preset_nodegarden_hostname_fails_the_build(tmp_path: Path):
    root = _fake_rootfs(tmp_path)
    (root / "etc/hostname").write_text("nodegarden\n")
    result = _run_assertions(tmp_path, root)
    assert result.returncode != 0, "install.sh --mode=appliance owns the hostname, not the builder"


# ── D4.1b: the bootstrap surface belongs to the first-boot profiles ──

QUALIFIER = APPLIANCE / "qualify-appliance-image.sh"
D41B_INVENTORY = (
    "usr/lib/systemd/system/nodegarden-appliance-identity.service",
    "usr/lib/systemd/system/nodegarden-appliance-bootstrap.service",
    "etc/systemd/system/multi-user.target.wants/nodegarden-appliance-identity.service",
    "etc/systemd/system/multi-user.target.wants/nodegarden-appliance-bootstrap.service",
    "usr/lib/nodegarden-appliance/bootstrap/service.py",
    "usr/lib/nodegarden-appliance/bootstrap/evidence.py",
    "usr/lib/nodegarden-appliance/bootstrap/network.py",
    "usr/lib/nodegarden-appliance/bootstrap/retry_action.py",
    "usr/lib/nodegarden-appliance/bootstrap/growth.css",
    "usr/lib/nodegarden-appliance/status/status.py",
    "usr/lib/nodegarden-appliance/status/lib.sh",
    "usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf",
)
# D4.3.1: the static retry-convergence unit and its helper. Never linked.
D431_INVENTORY = (
    "usr/lib/systemd/system/nodegarden-appliance-retry-convergence.service",
    "usr/lib/nodegarden-appliance/recovery/retry_convergence.py",
)
# D4.4.2.1: the enabled retry bridge, its account config and its polkit rule.
D442_INVENTORY = (
    "usr/lib/systemd/system/nodegarden-appliance-retry-bridge.service",
    "etc/systemd/system/multi-user.target.wants/nodegarden-appliance-retry-bridge.service",
    "usr/lib/nodegarden-appliance/bridge/retry_bridge.py",
    "usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf",
    "usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules",
)
# D4.5.2a-3: the Wi-Fi owner, its codec, both units and their enablement.
D452_INVENTORY = (
    "usr/lib/nodegarden-appliance/wifi/wifi_owner.py",
    "usr/lib/nodegarden-appliance/provisioning/wifi_provision.py",
    "usr/lib/systemd/system/nodegarden-wifi-import.service",
    "usr/lib/systemd/system/nodegarden-wifi-radio.service",
    "usr/lib/systemd/system/NetworkManager.service.d/nodegarden-wifi-gate.conf",
    # §16.2.4: systemd-rfkill's ExecStartPre= drop-in.
    "usr/lib/systemd/system/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf",
    "etc/systemd/system/NetworkManager.service.wants/nodegarden-wifi-import.service",
    "etc/systemd/system/NetworkManager.service.wants/nodegarden-wifi-radio.service",
    "etc/systemd/system/multi-user.target.wants/nodegarden-wifi-import.service",
    # D4.5.2a-4: the boot-FAT capability marker (§19.3).
    "boot/firmware/nodegarden-boot.id",
)
BOOT_MARKER = APPLIANCE / "provisioning/nodegarden-boot.id"
_PAYLOAD_STAGED = (
    "PAYLOAD_STAGED=yes\n"
    'mkdir -p "${ROOT_MNT}${PAYLOAD_IMAGE_ROOT}"\n'
    ': > "${ROOT_MNT}${PAYLOAD_IMAGE_ROOT}/${PAYLOAD_MANIFEST_NAME}"\n'
)
PROFILE_SETUP = {
    "prepared": "",
    "payload": _PAYLOAD_STAGED,
    "firstboot": _PAYLOAD_STAGED + "FIRSTBOOT_INSTALLED=yes\n",
}


def _firstboot_inventory(root: Path) -> Path:
    """What stage 89.5 leaves in a D3.4/D3.5 rootfs, D4.1b included."""
    units = root / "usr/lib/systemd/system"
    for name in ("nodegarden-appliance-converge.service", "nodegarden-appliance-converge.timer"):
        (units / name).write_text("[Unit]\n")
    links = {
        "etc/systemd/system/timers.target.wants/nodegarden-appliance-converge.timer":
            "/usr/lib/systemd/system/nodegarden-appliance-converge.timer",
    }
    for rel in (*D41B_INVENTORY, *D431_INVENTORY, *D442_INVENTORY, *D452_INVENTORY):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if ".target.wants/" in rel or ".service.wants/" in rel:
            links[rel] = f"/usr/lib/systemd/system/{path.name}"
        else:
            if rel == "usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf":
                path.write_bytes(
                    (APPLIANCE / "bootstrap/nodegarden-appliance-bootstrap.sysusers").read_bytes()
                )
            elif rel == "boot/firmware/nodegarden-boot.id":
                path.write_bytes(BOOT_MARKER.read_bytes())
            else:
                path.write_text("installed by stage 89.5\n")
    for rel, target in links.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).symlink_to(target)
    with (root / "etc/passwd").open("a") as stream:
        stream.write(
            "nodegarden-bootstrap:x:998:998:NodeGarden appliance bootstrap status service:/:/usr/sbin/nologin\n"
            "nodegarden-retry-bridge:x:997:997:NodeGarden appliance retry bridge:/:/usr/sbin/nologin\n"
        )
    with (root / "etc/group").open("a") as stream:
        stream.write("nodegarden-bootstrap:x:998:\nnodegarden-retry-bridge:x:997:\n")
    return root


def _uncommented_lines(path: Path) -> str:
    return "\n".join(
        line for line in path.read_text().splitlines() if not line.lstrip().startswith("#")
    )


def _qualifier_writer_unit_scan_rows(root: Path) -> list[str]:
    """Every row the scan prints, in order, duplicates kept.

    Each directory handed to ``find``, and every path the scan tests, reads or
    reads a link from, is recorded and must resolve inside the fixture root,
    so no case can pass, or fail, by touching the host's own units."""
    body = QUALIFIER.read_text()
    function = re.search(
        r"^d42_find_independent_status_writer_units\(\) \{\n.*?^\}\n",
        body, re.S | re.M,
    )
    assert function is not None
    find_log = root.parent / f"{root.name}.find-starts"
    find_log.write_bytes(b"")
    read_log = root.parent / f"{root.name}.reads"
    read_log.write_bytes(b"")
    result = subprocess.run(
        [
            "bash", "-c",
            "set -euo pipefail\n"
            "D42_FIND_LOG=\"$2\"\n"
            "find() {\n"
            "  local arg\n"
            "  for arg in \"$@\"; do\n"
            "    case \"$arg\" in /*) printf '%s\\0' \"$arg\" >> \"$D42_FIND_LOG\" ;; esac\n"
            "  done\n"
            "  command find \"$@\"\n"
            "}\n"
            "D42_READ_LOG=\"$3\"\n"
            "d42_read() { printf '%s\\0%s\\0' \"$1\" \"$2\" >> \"$D42_READ_LOG\"; }\n"
            "grep() { d42_read F \"${@: -1}\"; command grep \"$@\"; }\n"
            "sed() { d42_read F \"${@: -1}\"; command sed \"$@\"; }\n"
            "readlink() { d42_read L \"${@: -1}\"; command readlink \"$@\"; }\n"
            "[() {\n"
            "  case \"$1\" in -L|-h) d42_read L \"$2\" ;; -e|-f|-d|-r|-s) d42_read F \"$2\" ;; esac\n"
            "  builtin [ \"$@\"\n"
            "}\n"
            + function.group(0)
            + "\nd42_find_independent_status_writer_units \"$1\"",
            "d42-writer-unit-scan", str(root), str(find_log), str(read_log),
        ],
        text=True, capture_output=True, check=True,
    )
    fixture = os.path.realpath(root)
    starts = [s for s in find_log.read_bytes().split(b"\0") if s]
    assert starts, "the writer scan ran no find over the image root"
    for start in starts:
        resolved = os.path.realpath(start.decode())
        assert resolved == fixture or resolved.startswith(fixture + os.sep), (
            f"the writer scan left the image root: {start.decode()} -> {resolved}"
        )
    fields = read_log.read_bytes().split(b"\0")[:-1]
    assert fields, "the writer scan read nothing under the image root"
    for kind, path in zip(fields[0::2], fields[1::2]):
        path = path.decode()
        # A link is read with lstat: only its directory is followed.
        resolved = (
            os.path.realpath(path) if kind == b"F"
            else os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
        )
        assert resolved == fixture or resolved.startswith(fixture + os.sep), (
            f"the writer scan read outside the image root: {path} -> {resolved}"
        )
    return result.stdout.splitlines()


def _qualifier_writer_unit_scan(root: Path) -> set[str]:
    return set(_qualifier_writer_unit_scan_rows(root))


def test_a_d41b_first_boot_rootfs_passes_the_assertions(tmp_path: Path):
    root = _firstboot_inventory(_fake_rootfs(tmp_path))
    result = _run_assertions(tmp_path, root, PROFILE_SETUP["firstboot"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "All prepared-not-installed assertions pass" in result.stdout


@pytest.mark.parametrize("relpath", (*D41B_INVENTORY, *D431_INVENTORY, *D442_INVENTORY, *D452_INVENTORY))
def test_a_first_boot_rootfs_missing_d41b_inventory_fails_the_build(tmp_path: Path, relpath):
    root = _firstboot_inventory(_fake_rootfs(tmp_path))
    (root / relpath).unlink()
    result = _run_assertions(tmp_path, root, PROFILE_SETUP["firstboot"])
    assert result.returncode != 0, f"{relpath} is required in a first-boot image"
    assert "ABSENT" in result.stdout + result.stderr


@pytest.mark.parametrize(
    "link",
    [
        "etc/systemd/system/multi-user.target.wants/nodegarden-appliance-retry-convergence.service",
        "etc/systemd/system/timers.target.wants/nodegarden-appliance-retry-convergence.service",
        "etc/systemd/system/nodegarden-appliance-retry-convergence.service",
    ],
)
def test_a_first_boot_rootfs_with_a_linked_retry_unit_fails_the_build(tmp_path: Path, link: str):
    root = _firstboot_inventory(_fake_rootfs(tmp_path))
    (root / link).parent.mkdir(parents=True, exist_ok=True)
    (root / link).symlink_to("/usr/lib/systemd/system/nodegarden-appliance-retry-convergence.service")
    result = _run_assertions(tmp_path, root, PROFILE_SETUP["firstboot"])
    assert result.returncode != 0, f"{link} would enable or rewire the static retry unit"
    assert "retry-convergence unit" in result.stdout + result.stderr


def test_a_first_boot_rootfs_missing_the_static_account_fails_the_build(tmp_path: Path):
    root = _firstboot_inventory(_fake_rootfs(tmp_path))
    (root / "etc/passwd").write_text(
        "\n".join(
            line for line in (root / "etc/passwd").read_text().splitlines()
            if not line.startswith("nodegarden-bootstrap:")
        ) + "\n"
    )
    result = _run_assertions(tmp_path, root, PROFILE_SETUP["firstboot"])
    assert result.returncode != 0
    assert "sysusers config or static account" in result.stdout + result.stderr


def test_a_d41b_first_boot_rootfs_still_refuses_a_preset_hostname(tmp_path: Path):
    root = _firstboot_inventory(_fake_rootfs(tmp_path))
    (root / "etc/hostname").write_text("nodegarden\n")
    result = _run_assertions(tmp_path, root, PROFILE_SETUP["firstboot"])
    assert result.returncode != 0, "the identity unit names the device at runtime; the image never does"
    assert "hostname 'nodegarden'" in result.stdout + result.stderr


def test_a_d41b_first_boot_rootfs_still_refuses_a_consumed_first_boot_marker(tmp_path: Path):
    root = _firstboot_inventory(_fake_rootfs(tmp_path))
    result = _run_assertions(
        tmp_path, root,
        PROFILE_SETUP["firstboot"]
        + 'printf "0123456789abcdef0123456789abcdef\\n" > "${ROOT_MNT}/etc/machine-id"\n',
    )
    assert result.returncode != 0


def test_a_clean_payload_rootfs_passes_the_assertions(tmp_path: Path):
    root = _fake_rootfs(tmp_path)
    result = _run_assertions(tmp_path, root, PROFILE_SETUP["payload"])
    assert result.returncode == 0, result.stdout + result.stderr


D41B_PLANTS = {
    "bootstrap-runtime": ("usr/lib/nodegarden-appliance/bootstrap/service.py", "file"),
    "status-reader": ("usr/lib/nodegarden-appliance/status/status.py", "file"),
    "status-writer": ("usr/lib/nodegarden-appliance/status/lib.sh", "file"),
    "bootstrap-unit": ("usr/lib/systemd/system/nodegarden-appliance-bootstrap.service", "file"),
    "identity-unit": ("usr/lib/systemd/system/nodegarden-appliance-identity.service", "file"),
    "identity-enablement": (
        "etc/systemd/system/multi-user.target.wants/nodegarden-appliance-identity.service", "link",
    ),
    "sysusers-config": ("usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf", "file"),
    "bootstrap-account": ("etc/passwd", "account"),
    "retry-helper": ("usr/lib/nodegarden-appliance/recovery/retry_convergence.py", "file"),
    "retry-unit": ("usr/lib/systemd/system/nodegarden-appliance-retry-convergence.service", "file"),
    "retry-bridge": ("usr/lib/nodegarden-appliance/bridge/retry_bridge.py", "file"),
    "retry-bridge-unit": ("usr/lib/systemd/system/nodegarden-appliance-retry-bridge.service", "file"),
    "retry-bridge-sysusers": ("usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf", "file"),
    "retry-bridge-rule": ("usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules", "file"),
    "retry-bridge-account": ("etc/passwd", "bridge-account"),
    "wifi-owner": ("usr/lib/nodegarden-appliance/wifi/wifi_owner.py", "file"),
    "wifi-codec": ("usr/lib/nodegarden-appliance/provisioning/wifi_provision.py", "file"),
    "wifi-import-unit": ("usr/lib/systemd/system/nodegarden-wifi-import.service", "file"),
    "wifi-nm-gate": ("usr/lib/systemd/system/NetworkManager.service.d/nodegarden-wifi-gate.conf", "file"),
    "wifi-rfkill-dropin": (
        "usr/lib/systemd/system/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf", "file",
    ),
    # Even the exact marker: nothing on a D3.2/D3.3 FAT would import an artifact.
    "boot-fat-marker": ("boot/firmware/nodegarden-boot.id", "marker"),
    "wifi-radio-enablement": (
        "etc/systemd/system/NetworkManager.service.wants/nodegarden-wifi-radio.service", "link",
    ),
}


@pytest.mark.parametrize("profile", ["prepared", "payload"])
@pytest.mark.parametrize("plant", list(D41B_PLANTS))
def test_d41b_assets_fail_a_d3_2_or_d3_3_build(tmp_path: Path, profile, plant):
    root = _fake_rootfs(tmp_path)
    relpath, kind = D41B_PLANTS[plant]
    target = root / relpath
    target.parent.mkdir(parents=True, exist_ok=True)
    if kind == "link":
        target.symlink_to(f"/usr/lib/systemd/system/{target.name}")
    elif kind == "bridge-account":
        with target.open("a") as stream:
            stream.write("nodegarden-retry-bridge:x:997:997::/:/usr/sbin/nologin\n")
    elif kind == "marker":
        target.write_bytes(BOOT_MARKER.read_bytes())
    elif kind == "account":
        with target.open("a") as stream:
            stream.write(
                "nodegarden-bootstrap:x:998:998:NodeGarden appliance bootstrap status service:/:/usr/sbin/nologin\n"
            )
        with (root / "etc/group").open("a") as stream:
            stream.write("nodegarden-bootstrap:x:998:\n")
    else:
        target.write_text("planted by the test\n")
    result = _run_assertions(tmp_path, root, PROFILE_SETUP[profile])
    assert result.returncode != 0, f"{plant} must not appear in a {profile} image"
    assert "NodeGarden installation state" in result.stderr


def test_the_builder_materializes_d41b_with_the_target_tool_and_one_config():
    code = _uncommented_lines(STAGES)
    assert 'local bootstrap_source="${APPLIANCE_DIR}/bootstrap"' in code
    assert 'local status_source="${APPLIANCE_DIR}/status/status.py"' in code
    assert 'local status_writer_source="${APPLIANCE_DIR}/status/lib.sh"' in code
    assert 'local sysusers_source="${bootstrap_source}/nodegarden-appliance-bootstrap.sysusers"' in code
    assert 'local sysusers_image_path="/usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf"' in code
    assert 'local sysusers_target="${ROOT_MNT}/usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf"' in code
    assert [
        line.strip() for line in code.splitlines()
        if line.strip().startswith('appliance_chroot /usr/bin/systemd-sysusers ')
    ] == [
        'appliance_chroot /usr/bin/systemd-sysusers "$sysusers_image_path" || app_fail \\',
        'appliance_chroot /usr/bin/systemd-sysusers "$bridge_sysusers_image_path" || app_fail \\',
    ]
    assert 'local bridge_sysusers_image_path="/usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf"' in code
    assert "systemd-sysusers --root=" not in code
    assert 'if [ -x "${ROOT_MNT}/usr/bin/systemd-sysusers" ]; then' in code
    assert 'install -o 0 -g 0 -m 0644 "$status_writer_source" "${library_root}/status/lib.sh"' in code
    assert "ng_status_publish" not in code
    assert 'ln -s "/usr/lib/systemd/system/${unit}" "${multi_user_wants}/${unit}"' in code
    assert "systemctl enable nodegarden" not in code
    assert "set-hostname" not in code
    assert not re.search(r">>?\s*\"?\$\{ROOT_MNT\}/etc/hostname", code)


def test_target_sysusers_compatibility_gate_fails_without_the_target_binary(tmp_path: Path):
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    (root / "usr/lib/systemd").mkdir(parents=True)
    (root / "etc/os-release").write_text(
        'ID=debian\nVERSION_ID="13"\nVERSION_CODENAME=trixie\nPRETTY_NAME="Test Trixie"\n'
    )
    result = _bash_stages(
        f"""
ROOT_MNT={shlex.quote(str(root))}
BASE_DEBIAN_VERSION=13
BASE_DEBIAN_CODENAME=trixie
BASE_ARCH=arm64
appliance_chroot() {{
  if [ "$1" = /usr/bin/dpkg ] && [ "${{2-}}" = --print-architecture ]; then
    echo arm64
  elif [ "$1" = /usr/bin/systemctl ] && [ "${{2-}}" = --version ]; then
    echo 'systemd 257'
  fi
  return 0
}}
stage_compat_gate
""",
        check=False,
    )
    assert result.returncode != 0
    output = result.stdout + result.stderr
    assert "missing tooling" in output
    assert "systemd-sysusers" in output


def test_factory_runner_needs_no_host_sysusers_or_systemd_package():
    builder = BUILDER.read_text()
    required = builder[builder.index("REQUIRED_TOOLS=("):builder.index("\n)\n", builder.index("REQUIRED_TOOLS=("))]
    assert "systemd-sysusers" not in required

    dockerfile = (APPLIANCE / "runner/Dockerfile").read_text()
    install_block = dockerfile[dockerfile.index("RUN apt-get update"):]
    assert not re.search(r"(?:^|\\s)systemd(?:-sysusers)?(?:\\s|\\\\|$)", install_block)

    reconstruction = json.loads(
        (APPLIANCE / "builder/appliance-builder.reconstruct.json").read_text()
    )
    requested = {item["package"] for item in reconstruction["transaction"]["requested"]}
    assert "systemd" not in requested
    assert "systemd-sysusers" not in requested


def test_the_qualifier_binds_d41b_content_to_canonical_source_hashes():
    q = _uncommented_lines(QUALIFIER)
    for installed, source in (
        ("${D41B_LIB}/bootstrap/service.py", "${SCRIPT_DIR}/bootstrap/service.py"),
        ("${D41B_LIB}/bootstrap/evidence.py", "${SCRIPT_DIR}/bootstrap/evidence.py"),
        ("${D41B_LIB}/bootstrap/network.py", "${SCRIPT_DIR}/bootstrap/network.py"),
        ("${D41B_LIB}/bootstrap/retry_action.py", "${SCRIPT_DIR}/bootstrap/retry_action.py"),
        ("${D41B_LIB}/bootstrap/growth.css", "${SCRIPT_DIR}/bootstrap/growth.css"),
        ("${D41B_LIB}/status/status.py", "${SCRIPT_DIR}/status/status.py"),
        ("${D41B_LIB}/status/lib.sh", "${SCRIPT_DIR}/status/lib.sh"),
        ("${IDENTITY_UNIT}", "${SCRIPT_DIR}/bootstrap/nodegarden-appliance-identity.service"),
        ("${BOOTSTRAP_UNIT}", "${SCRIPT_DIR}/bootstrap/nodegarden-appliance-bootstrap.service"),
        ("${D41B_SYSUSERS}", "${SCRIPT_DIR}/bootstrap/nodegarden-appliance-bootstrap.sysusers"),
    ):
        assert f'"{installed}|{source}"' in q, installed
    assert 'sha256sum "${ROOT_MNT}${d41b_installed}"' in q
    assert 'sha256sum "$d41b_source"' in q
    assert "= 0:0:644 ]" in q
    assert "= 0:0:755 ]" in q
    assert '"evidence.py growth.css network.py retry_action.py service.py"' in q
    assert '"lib.sh status.py"' in q
    assert "d42_find_independent_status_writer_units" in q
    assert "no independent appliance status writer service or timer" in q
    assert 'bootstrap passwd identity is unique' in q
    assert 'bootstrap group identity is unique' in q
    assert 'bootstrap UID is allocated, non-root and in the image system range' in q
    assert 'bootstrap primary GID is allocated in the image system range' in q
    assert 'bootstrap account has no supplementary or privileged group assignment' in q


def test_the_qualifier_writer_scan_accepts_normal_convergence_authority(tmp_path: Path):
    root = tmp_path / "root"
    units = root / "usr/lib/systemd/system"
    units.mkdir(parents=True)
    (units / "nodegarden-appliance-converge.service").write_bytes(
        (APPLIANCE / "firstboot/nodegarden-appliance-converge.service").read_bytes()
    )
    (units / "nodegarden-appliance-converge.timer").write_bytes(
        (APPLIANCE / "firstboot/nodegarden-appliance-converge.timer").read_bytes()
    )
    assert _qualifier_writer_unit_scan(root) == set()


@pytest.mark.parametrize("segment", ["work[1]", "work*dir", "work?dir"])
def test_the_qualifier_writer_scan_accepts_convergence_under_a_glob_mount_path(
    tmp_path: Path, segment: str,
):
    """The mount prefix is stripped as a literal, never as a glob pattern.

    ``NG_APPLIANCE_RUN_DIR`` is operator-overridable, so a workspace path holding
    a glob metacharacter must not leave the prefix in place and thereby report the
    project's own canonical units as independent writers.
    """
    root = tmp_path / segment / "root"
    units = root / "usr/lib/systemd/system"
    units.mkdir(parents=True)
    (units / "nodegarden-appliance-converge.service").write_bytes(
        (APPLIANCE / "firstboot/nodegarden-appliance-converge.service").read_bytes()
    )
    (units / "nodegarden-appliance-converge.timer").write_bytes(
        (APPLIANCE / "firstboot/nodegarden-appliance-converge.timer").read_bytes()
    )
    assert _qualifier_writer_unit_scan(root) == set()


@pytest.mark.parametrize(
    ("name", "exec_start"),
    [
        (
            "evil-status-writer.service",
            "/bin/bash -c 'source /usr/lib/nodegarden-appliance/status/lib.sh'",
        ),
        (
            "arbitrary-publisher.service",
            "/bin/bash -c 'ng_status_publish /run/status /var/lib/status'",
        ),
        (
            "duplicate-convergence.service",
            "/usr/lib/nodegarden-appliance/runtime/nodegarden-appliance-converge",
        ),
    ],
)
def test_the_qualifier_writer_scan_rejects_any_direct_writer_service(
    tmp_path: Path, name: str, exec_start: str,
):
    root = tmp_path / "root"
    units = root / "usr/lib/systemd/system"
    units.mkdir(parents=True)
    (units / name).write_text(f"[Service]\nExecStart={exec_start}\n")
    assert _qualifier_writer_unit_scan(root) == {f"/usr/lib/systemd/system/{name}"}


def test_the_qualifier_writer_scan_rejects_differently_named_timer(tmp_path: Path):
    root = tmp_path / "root"
    units = root / "usr/lib/systemd/system"
    units.mkdir(parents=True)
    (units / "nodegarden-appliance-converge.service").write_bytes(
        (APPLIANCE / "firstboot/nodegarden-appliance-converge.service").read_bytes()
    )
    (units / "quiet-maintenance.timer").write_text(
        "[Timer]\nOnBootSec=1\nUnit=nodegarden-appliance-converge.service\n"
    )
    assert _qualifier_writer_unit_scan(root) == {
        "/usr/lib/systemd/system/quiet-maintenance.timer",
    }


def test_the_qualifier_writer_scan_rejects_writer_service_alias(tmp_path: Path):
    root = tmp_path / "root"
    units = root / "usr/lib/systemd/system"
    units.mkdir(parents=True)
    (units / "nodegarden-appliance-converge.service").write_bytes(
        (APPLIANCE / "firstboot/nodegarden-appliance-converge.service").read_bytes()
    )
    (units / "evil-status-writer.service").symlink_to(
        "nodegarden-appliance-converge.service"
    )
    assert _qualifier_writer_unit_scan(root) == {
        "/usr/lib/systemd/system/evil-status-writer.service",
    }


def test_the_qualifier_writer_scan_rejects_canonical_name_direct_writer(tmp_path: Path):
    root = tmp_path / "root"
    units = root / "usr/lib/systemd/system"
    units.mkdir(parents=True)
    (units / "nodegarden-appliance-converge.service").write_text(
        "[Service]\n"
        "ExecStart=/bin/bash -c 'source /usr/lib/nodegarden-appliance/status/lib.sh'\n"
    )
    assert _qualifier_writer_unit_scan(root) == {
        "/usr/lib/systemd/system/nodegarden-appliance-converge.service",
    }


def test_the_qualifier_writer_scan_rejects_canonical_timer_for_other_writer(
    tmp_path: Path,
):
    root = tmp_path / "root"
    units = root / "usr/lib/systemd/system"
    units.mkdir(parents=True)
    (units / "evil-status-writer.service").write_text(
        "[Service]\nExecStart=/bin/bash -c 'ng_status_publish /run/x /var/lib/x'\n"
    )
    (units / "nodegarden-appliance-converge.timer").write_text(
        "[Timer]\nOnBootSec=1\nUnit=evil-status-writer.service\n"
    )
    assert _qualifier_writer_unit_scan(root) == {
        "/usr/lib/systemd/system/evil-status-writer.service",
        "/usr/lib/systemd/system/nodegarden-appliance-converge.timer",
    }


# Raspberry Pi OS is merged-/usr: /lib is the relative link usr/lib, so
# /lib/systemd/system is /usr/lib/systemd/system under a second name. The
# absolute form is covered too; the scan helper proves neither form is followed
# out of the fixture into the host's /usr/lib.
MERGED_USR_LIB_TARGETS = ("usr/lib", "/usr/lib")


def _merged_usr_root(tmp_path: Path, lib_target: str) -> Path:
    root = tmp_path / "root"
    units = root / "usr/lib/systemd/system"
    units.mkdir(parents=True)
    (root / "etc/systemd/system").mkdir(parents=True)
    (root / "lib").symlink_to(lib_target)
    return root


def _install_canonical_convergence(root: Path) -> None:
    units = root / "usr/lib/systemd/system"
    for name in ("nodegarden-appliance-converge.service", "nodegarden-appliance-converge.timer"):
        (units / name).write_bytes((APPLIANCE / "firstboot" / name).read_bytes())


@pytest.mark.parametrize("lib_target", MERGED_USR_LIB_TARGETS)
def test_the_qualifier_writer_scan_accepts_convergence_on_merged_usr(
    tmp_path: Path, lib_target: str,
):
    root = _merged_usr_root(tmp_path, lib_target)
    _install_canonical_convergence(root)
    (root / "etc/systemd/system/timers.target.wants").mkdir()
    (root / "etc/systemd/system/timers.target.wants/nodegarden-appliance-converge.timer").symlink_to(
        "/usr/lib/systemd/system/nodegarden-appliance-converge.timer"
    )
    assert _qualifier_writer_unit_scan_rows(root) == []


@pytest.mark.parametrize("lib_target", MERGED_USR_LIB_TARGETS)
def test_the_qualifier_writer_scan_reports_another_writer_once_on_merged_usr(
    tmp_path: Path, lib_target: str,
):
    root = _merged_usr_root(tmp_path, lib_target)
    _install_canonical_convergence(root)
    units = root / "usr/lib/systemd/system"
    (units / "evil-status-writer.service").write_text(
        "[Service]\nExecStart=/bin/bash -c 'ng_status_publish /run/x /var/lib/x'\n"
    )
    (units / "evil-status-writer.timer").write_text("[Timer]\nOnBootSec=1\n")
    assert sorted(_qualifier_writer_unit_scan_rows(root)) == [
        "/usr/lib/systemd/system/evil-status-writer.service",
        "/usr/lib/systemd/system/evil-status-writer.timer",
    ]


@pytest.mark.parametrize("lib_target", MERGED_USR_LIB_TARGETS)
def test_the_qualifier_writer_scan_rejects_canonical_name_direct_writer_on_merged_usr(
    tmp_path: Path, lib_target: str,
):
    root = _merged_usr_root(tmp_path, lib_target)
    (root / "usr/lib/systemd/system/nodegarden-appliance-converge.service").write_text(
        "[Service]\n"
        "ExecStart=/bin/bash -c 'source /usr/lib/nodegarden-appliance/status/lib.sh'\n"
    )
    assert _qualifier_writer_unit_scan_rows(root) == [
        "/usr/lib/systemd/system/nodegarden-appliance-converge.service",
    ]


@pytest.mark.parametrize("lib_target", MERGED_USR_LIB_TARGETS)
@pytest.mark.parametrize(
    ("alias", "alias_target"),
    [
        ("usr/lib/systemd/system/evil-status-writer.service",
         "nodegarden-appliance-converge.service"),
        ("etc/systemd/system/evil-status-writer.service",
         "/lib/systemd/system/nodegarden-appliance-converge.service"),
    ],
)
def test_the_qualifier_writer_scan_rejects_writer_alias_on_merged_usr(
    tmp_path: Path, lib_target: str, alias: str, alias_target: str,
):
    root = _merged_usr_root(tmp_path, lib_target)
    _install_canonical_convergence(root)
    (root / alias).symlink_to(alias_target)
    assert _qualifier_writer_unit_scan_rows(root) == [f"/{alias}"]


@pytest.mark.parametrize("lib_target", MERGED_USR_LIB_TARGETS)
@pytest.mark.parametrize(
    ("alias", "links"),
    [
        # a relative link that walks up and back down through /lib
        ("etc/systemd/system/evil-status-writer.service",
         [("etc/systemd/system/evil-status-writer.service",
           "../../../lib/systemd/system/nodegarden-appliance-converge.service")]),
        # '..' past the image root stays at the image root, as it does in the image
        ("etc/systemd/system/evil-status-writer.service",
         [("etc/systemd/system/evil-status-writer.service",
           "../../../../../../../lib/systemd/system/nodegarden-appliance-converge.service")]),
        # a chain whose second hop is an absolute /lib path
        ("usr/lib/systemd/system/evil-status-writer.service",
         [("usr/lib/systemd/system/evil-status-writer.service", "evil-hop.service"),
          ("usr/lib/systemd/system/evil-hop.service",
           "/lib/systemd/system/nodegarden-appliance-converge.service")]),
    ],
)
def test_the_qualifier_writer_scan_follows_writer_links_inside_merged_usr_image(
    tmp_path: Path, lib_target: str, alias: str, links: list[tuple[str, str]],
):
    root = _merged_usr_root(tmp_path, lib_target)
    _install_canonical_convergence(root)
    for link, target in links:
        (root / link).symlink_to(target)
    rows = _qualifier_writer_unit_scan_rows(root)
    assert f"/{alias}" in rows
    assert "/usr/lib/systemd/system/nodegarden-appliance-converge.service" not in rows
    assert "/usr/lib/systemd/system/nodegarden-appliance-converge.timer" not in rows


@pytest.mark.parametrize("lib_target", MERGED_USR_LIB_TARGETS)
def test_the_qualifier_writer_scan_survives_a_unit_link_loop_on_merged_usr(
    tmp_path: Path, lib_target: str,
):
    root = _merged_usr_root(tmp_path, lib_target)
    _install_canonical_convergence(root)
    units = root / "usr/lib/systemd/system"
    (units / "loop-a.service").symlink_to("/lib/systemd/system/loop-b.service")
    (units / "loop-b.service").symlink_to("../../../lib/systemd/system/loop-a.service")
    assert _qualifier_writer_unit_scan_rows(root) == []


def test_the_qualifier_writer_scan_still_scans_a_real_lib_directory(tmp_path: Path):
    root = tmp_path / "root"
    (root / "usr/lib/systemd/system").mkdir(parents=True)
    _install_canonical_convergence(root)
    legacy = root / "lib/systemd/system"
    legacy.mkdir(parents=True)
    (legacy / "evil-status-writer.service").write_text(
        "[Service]\nExecStart=/bin/bash -c 'source /usr/lib/nodegarden-appliance/status/lib.sh'\n"
    )
    assert _qualifier_writer_unit_scan_rows(root) == [
        "/lib/systemd/system/evil-status-writer.service",
    ]


def test_the_qualifier_writer_scan_still_scans_lib_linked_anywhere_else(tmp_path: Path):
    root = tmp_path / "root"
    (root / "usr/lib/systemd/system").mkdir(parents=True)
    _install_canonical_convergence(root)
    (root / "usr/lib64/systemd/system").mkdir(parents=True)
    (root / "usr/lib64/systemd/system/evil-status-writer.service").write_text(
        "[Service]\nExecStart=/bin/bash -c 'ng_status_write /run/x'\n"
    )
    (root / "lib").symlink_to("usr/lib64")
    assert _qualifier_writer_unit_scan_rows(root) == [
        "/lib/systemd/system/evil-status-writer.service",
    ]


def test_the_qualifier_requires_exact_offline_enablement_ordering_and_avahi():
    q = _uncommented_lines(QUALIFIER)
    assert "D41B_WANTS=/etc/systemd/system/multi-user.target.wants" in q
    assert (
        "for d41b_unit in nodegarden-appliance-identity.service "
        "nodegarden-appliance-bootstrap.service; do"
    ) in q
    assert '"$(readlink "$d41b_link")" = "${D41B_UNITS}/${d41b_unit}"' in q
    assert 'systemctl is-enabled "$d41b_unit"' in q
    assert "systemctl is-enabled avahi-daemon.service" in q
    verify = re.search(r"systemd-analyze verify(.*?)>/dev/null", q, re.S)
    assert verify is not None
    assert set(verify.group(1).replace("\\", " ").split()) == {
        "nodegarden-appliance-identity.service",
        "nodegarden-appliance-bootstrap.service",
        "nodegarden-appliance-converge.service",
        "nodegarden-appliance-converge.timer",
        "nodegarden-appliance-retry-convergence.service",
        "nodegarden-appliance-retry-bridge.service",
        "nodegarden-wifi-import.service",
        "nodegarden-wifi-radio.service",
        "systemd-rfkill.service",
    }
    for directive in (
        "'ExecStart=/usr/bin/hostnamectl set-hostname nodegarden'",
        "'Before=avahi-daemon.service nodegarden-appliance-bootstrap.service'",
        "'Wants=nodegarden-appliance-identity.service'",
        "'After=network.target nodegarden-appliance-identity.service systemd-sysusers.service'",
        "'User=nodegarden-bootstrap'",
        "'Group=nodegarden-bootstrap'",
        "'Before=docker.service nodegarden-appliance-converge.service'",
        "'REQUEST_TIMEOUT_SECONDS = 3'",
        "'BIND_HOST = \"0.0.0.0\"'",
        "'BIND_PORT = 8090'",
    ):
        assert directive in q, directive


def test_the_qualifier_binds_d431_content_and_holds_the_unit_static():
    q = _uncommented_lines(QUALIFIER)
    assert 'D431_LIB=/usr/lib/nodegarden-appliance/recovery' in q
    assert '"${D431_HELPER}|${SCRIPT_DIR}/recovery/retry_convergence.py"' in q
    assert '"${D431_UNIT}|${SCRIPT_DIR}/recovery/nodegarden-appliance-retry-convergence.service"' in q
    assert 'sha256sum "${ROOT_MNT}${d431_installed}"' in q
    assert 'sha256sum "$d431_source"' in q
    assert '"retry_convergence.py"' in q
    assert 'q_expect "retry-convergence unit is static under offline systemctl" "$D431_STATE" static' in q
    assert "-type l -name 'nodegarden-appliance-retry-convergence.service'" in q
    for directive in (
        "'Type=oneshot'",
        "'ExecStart=/usr/bin/python3 -I -B /usr/lib/nodegarden-appliance/recovery/retry_convergence.py'",
        # The manual-action limiter is the helper's own per-boot monotonic
        # cooldown in /run, not systemd's start limiter: the qualifier holds
        # the unit to turning systemd's off and owning the cooldown directory.
        "'StartLimitIntervalSec=0'",
        "'RuntimeDirectory=nodegarden-appliance-recovery'",
        "'RuntimeDirectoryMode=0700'",
        "'RuntimeDirectoryPreserve=yes'",
        "'Restart=no'",
        "'CapabilityBoundingSet='",
        "'ProtectSystem=strict'",
        "'PrivateNetwork=yes'",
    ):
        assert directive in q, directive
    assert "'StartLimitBurst=1'" not in q, "the disqualified limiter is not asserted"
    assert "^StartLimit(Burst|Action)=" in q, "and its absence is"
    assert 'RUNTIME_DIR = "/run/nodegarden-appliance-recovery"' in q
    assert "^(State|Cache|Logs|Configuration)Directory=" in q, "no persistent directory"
    # Scoped to the first-boot contracts, like D4.1b.
    body = QUALIFIER.read_text()
    block = body.index('app_step "Level 2 — D4.3.1 local retry-convergence control plane"')
    guard = body.rindex("\nif ", 0, block)
    assert body[guard:block].startswith(
        '\nif [ "$CONTRACT" = "firstboot" ] || [ "$CONTRACT" = hygiene ]; then'
    )
    units = body.index('q_true "no NodeGarden systemd unit"')
    else_branch = body[units:body.index("\nfi\n", units)]
    assert 'q_absent "D4.3.1 retry-convergence helper" /usr/lib/nodegarden-appliance/recovery' in else_branch


def test_the_qualifier_writer_scan_accepts_the_retry_unit(tmp_path: Path):
    root = tmp_path / "root"
    units = root / "usr/lib/systemd/system"
    units.mkdir(parents=True)
    for name in ("nodegarden-appliance-converge.service", "nodegarden-appliance-converge.timer"):
        (units / name).write_bytes((APPLIANCE / "firstboot" / name).read_bytes())
    (units / "nodegarden-appliance-retry-convergence.service").write_bytes(
        (APPLIANCE / "recovery/nodegarden-appliance-retry-convergence.service").read_bytes()
    )
    assert _qualifier_writer_unit_scan(root) == set()


def test_the_qualifier_scopes_d41b_to_the_first_boot_contracts():
    q = QUALIFIER.read_text()
    block = q.index('app_step "Level 2 — D4.1b bootstrap status and early identity"')
    guard = q.rindex("\nif ", 0, block)
    assert q[guard:block].startswith(
        '\nif [ "$CONTRACT" = "firstboot" ] || [ "$CONTRACT" = hygiene ]; then'
    )
    units = q.index('q_true "no NodeGarden systemd unit"')
    else_branch = q[units:q.index("\nfi\n", units)]
    assert 'q_absent "D4.1b bootstrap runtime" /usr/lib/nodegarden-appliance/bootstrap' in else_branch
    assert 'q_absent "D4.1b D4.0 status reader" /usr/lib/nodegarden-appliance/status' in else_branch
    assert 'q_absent "D4.1b bootstrap sysusers configuration" /usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf' in else_branch
    assert 'q_expect "no D4.1b bootstrap account" "$D41B_EARLY_PASSWD" "0"' in else_branch
    # The D3 identity gates stand unchanged beside it.
    assert "hostname not preset to 'nodegarden'" in q
    assert "first-boot marker still armed" in q
    assert 'q_absent "baked persistent D4.0 status or evidence" /var/lib/nodegarden-appliance' in q


def test_a_populated_docker_store_fails_the_build(tmp_path: Path):
    """D3.2 installs Docker. D3.3 stages the payload. An image that already
    carries containers is a builder that has drifted into D3.3."""
    root = _fake_rootfs(tmp_path)
    (root / "var/lib/docker/containers/deadbeef").mkdir(parents=True)
    assert _run_assertions(tmp_path, root).returncode != 0


def test_an_empty_structural_docker_directory_is_not_a_failure(tmp_path: Path):
    """Package installation creates /var/lib/docker. That alone is fine."""
    root = _fake_rootfs(tmp_path)
    (root / "var/lib/docker/overlay2").mkdir(parents=True, exist_ok=True)
    assert _run_assertions(tmp_path, root).returncode == 0


def test_removing_the_first_boot_init_hook_fails_the_build(tmp_path: Path):
    """A prepared image that cannot expand its root filesystem wastes every SD
    card bigger than the image."""
    root = _fake_rootfs(tmp_path)
    result = _run_assertions(
        tmp_path, root,
        mutate='printf "console=tty1 root=PARTUUID=041bba91-02 rootfstype=ext4\\n" > "$CMDLINE_PATH"',
    )
    assert result.returncode != 0


def test_disabling_the_resize_unit_fails_the_build(tmp_path: Path):
    root = _fake_rootfs(tmp_path)
    result = _run_assertions(
        tmp_path, root,
        mutate='rm -f "${ROOT_MNT}/etc/systemd/system/sysinit.target.wants/rpi-resize.service"',
    )
    assert result.returncode != 0


def test_consuming_the_first_boot_marker_fails_the_build(tmp_path: Path):
    """THE Trixie-specific trap. rpi-resize.service is gated on
    ConditionFirstBoot=yes, which is true only while /etc/machine-id reads
    "uninitialized". A chroot whose package postinsts initialise machine-id
    produces an image that never expands its root filesystem — silently, on
    every card ever flashed from it."""
    root = _fake_rootfs(tmp_path)
    result = _run_assertions(
        tmp_path, root,
        mutate='printf "d0a1f3c29b1e4a7f8c6b5d4e3f2a1b09\\n" > "${ROOT_MNT}/etc/machine-id"',
    )
    assert result.returncode != 0, (
        "an initialised machine-id disables first-boot root expansion and must fail the build"
    )
    assert "root-expansion mechanism was modified" in (result.stdout + result.stderr).lower()


def test_a_dbus_machine_id_created_by_the_build_fails_the_build(tmp_path: Path):
    root = _fake_rootfs(tmp_path)
    result = _run_assertions(
        tmp_path, root,
        mutate=(
            'mkdir -p "${ROOT_MNT}/var/lib/dbus" && '
            'printf "d0a1f3c29b1e4a7f8c6b5d4e3f2a1b09\\n" > "${ROOT_MNT}/var/lib/dbus/machine-id"'
        ),
    )
    assert result.returncode != 0


def test_the_first_boot_marker_is_restored_when_a_postinst_consumes_it(tmp_path: Path):
    """stage_preserve_first_boot exists precisely because apt WILL initialise
    machine-id inside the chroot. It must put the upstream marker back."""
    root = _fake_rootfs(tmp_path)
    result = _bash_stages(
        textwrap.dedent(f"""
            ROOT_MNT={shlex.quote(str(root))}
            BOOT_MNT={shlex.quote(str(root / "boot/firmware"))}
            CMDLINE_PATH="${{BOOT_MNT}}/cmdline.txt"
            CMDLINE_TEXT="$(tr -d '\\n' < "$CMDLINE_PATH")"
            WORK_DIR={shlex.quote(str(tmp_path / "work"))}
            mkdir -p "$WORK_DIR"
            appliance_detect_root_expansion
            EXPANSION_FINGERPRINT_BEFORE="$(appliance_expansion_fingerprint)"
            MACHINE_ID_BACKUP="${{WORK_DIR}}/machine-id.upstream"
            cp -a "${{ROOT_MNT}}/etc/machine-id" "$MACHINE_ID_BACKUP"

            # What a package postinst does inside the chroot:
            printf 'd0a1f3c29b1e4a7f8c6b5d4e3f2a1b09\\n' > "${{ROOT_MNT}}/etc/machine-id"
            mkdir -p "${{ROOT_MNT}}/var/lib/dbus"
            printf 'd0a1f3c29b1e4a7f8c6b5d4e3f2a1b09\\n' > "${{ROOT_MNT}}/var/lib/dbus/machine-id"

            stage_preserve_first_boot
            stage_assert_prepared_not_installed
        """),
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (root / "etc/machine-id").read_text().strip() == "uninitialized"
    assert not (root / "var/lib/dbus/machine-id").exists()


# ══ Architecture boundary ══════════════════════════════════════

# Ways a shell script actually runs another script. Naming install.sh in an
# error message is how the builder EXPLAINS the boundary; these patterns are
# how it would BREAK it.
INSTALLER_INVOCATIONS = [
    r"^\s*[^\s\"'#]*install\.sh\b",   # install.sh ... at command position
    r"\./install\.sh",                  # ./install.sh
    r"\b(?:ba)?sh\s+\S*install\.sh",   # bash install.sh / sh install.sh
    r"\bexec\s+\S*install\.sh",
    r"\bsource\s+\S*install\.sh",
    r"\bchroot\b[^\n]*install\.sh",
]


def test_the_builder_never_runs_the_shared_installer():
    """IMAGE BUILDER prepares the machine. SHARED INSTALLER installs
    NodeGarden. If the builder ever invokes install.sh, D3 has failed
    architecturally."""
    import re as _re

    for script in sorted(APPLIANCE.glob("*.sh")):
        for lineno, line in enumerate(script.read_text().splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            for pattern in INSTALLER_INVOCATIONS:
                assert not _re.search(pattern, line), (
                    f"{script.name}:{lineno} invokes the shared installer: {line.strip()}"
                )


def test_no_pi_specific_logic_leaked_into_the_shared_installer():
    """Appliance Mode is hardware-independent. A future generic amd64
    appliance must reuse the same Appliance Contract, so the shared installer
    must not be coupled to Raspberry Pi hardware.

    Recognising Raspberry Pi OS as a Debian-family distribution is NOT such a
    coupling — that is the installer being portable, and install.sh does it in
    detect_os_family. What must never appear is logic keyed on Pi hardware,
    Pi boot layout or Pi-only tooling."""
    installer = (REPO_ROOT / "install.sh").read_text().lower()
    for token in (
        "bcm2711",                  # Pi 4 SoC / device tree
        "bcm2712",                  # Pi 5 SoC
        "rpi4",
        "/boot/firmware",           # Pi boot partition layout
        "raspi-config",
        "raspberrypi-sys-mods",
        "rpi-eeprom",
        "vcgencmd",
        "/proc/device-tree/model",
    ):
        assert token not in installer, (
            f"install.sh is coupled to Raspberry Pi hardware via '{token}'; "
            "that belongs in scripts/appliance/, not the shared installer"
        )


# A registry REFERENCE is not a registry CREDENTIAL. D3.2 needed neither, so
# banning the string "ghcr.io" outright was a fair proxy for "this tooling has
# no business talking to a registry". D3.3 embeds images whose Compose
# references are ghcr.io/nodegarden-org/*, so the proxy would now forbid the
# product from naming its own images. What must stay forbidden is the ability
# to AUTHENTICATE, and that is what these tests say instead.
#
# The second lesson is one this repository has already learned once, in
# scripts/release/scan-artifacts.py: a detector must not flag its own
# vocabulary. The image qualifier asserts that /root/.docker/config.json is
# ABSENT, and the payload verifier hunts for `ghp_` — both have to contain the
# strings they hunt for. So the exemption is enumerated file by file, exactly
# as the artifact scanner's is, and a test below proves it stays narrow.

# Two different questions, kept apart because they have different answers.
#
#   INVOCATION — a command that would actually authenticate. There is no
#   legitimate reason for any of these to appear anywhere in this tree, in
#   any file, so they are banned outright with no exemption at all.
#
#   VOCABULARY — the shape of a secret, e.g. "ghp_". A detector has to spell
#   out what it hunts for, so these may appear, but only in the files that
#   are detectors. Enumerated file by file, exactly as
#   scripts/release/scan-artifacts.py enumerates its own-source exemption:
#   exempting a directory would hide a real leak in some future script.

CREDENTIAL_INVOCATIONS = (
    "docker login", "--password-stdin", "--registry-token",
    "$GITHUB_TOKEN", "${GITHUB_TOKEN", "$GHCR_", "${GHCR_",
    "$DOCKER_AUTH", "${DOCKER_AUTH", "Authorization:",
    ".docker/config.json:", "/root/.docker:", "docker-credential",
)

CREDENTIAL_VOCABULARY = ("ghp_", "github_pat_", '"auths"', "dockercfg",
                         "docker/config.json")

CREDENTIAL_DETECTORS = {
    "hygiene.sh",                  # shared D3.5 credential absence scanner
    "qualify-appliance-image.sh",   # q_absent /root/.docker/config.json
    "stages.sh",                    # _absent  /root/.docker/config.json
    "verify-payload.sh",            # PAYLOAD_LEAK_PATTERNS
}


def _appliance_files():
    return [p for p in sorted(APPLIANCE.rglob("*")) if p.is_file()]


def test_the_appliance_tooling_never_authenticates_to_a_registry():
    """No login, no token expansion, no credential mount — anywhere, in any
    file, with no exemption.

    Hub and Frontend come from a local OCI layout of the published release
    objects, and the two third-party images are public. Nothing in this tree
    has a reason to authenticate, so nothing in it may.
    """
    for script in _appliance_files():
        for lineno, line in enumerate(script.read_text(errors="ignore").splitlines(), 1):
            if line.strip().startswith("#"):
                continue
            for forbidden in CREDENTIAL_INVOCATIONS:
                assert forbidden not in line, (
                    f"{script.name}:{lineno} authenticates with {forbidden}: {line.strip()}"
                )


def test_secret_vocabulary_appears_only_in_the_detectors():
    """A token prefix in a script that is not a detector is either a real
    secret or a step towards one."""
    for script in _appliance_files():
        if script.name in CREDENTIAL_DETECTORS:
            continue
        for lineno, line in enumerate(script.read_text(errors="ignore").splitlines(), 1):
            if line.strip().startswith("#"):
                continue
            for forbidden in CREDENTIAL_VOCABULARY:
                assert forbidden not in line, (
                    f"{script.name}:{lineno} names {forbidden} and is not a detector"
                )


def test_the_detector_exemption_stays_narrow():
    """The narrowness IS the property. Every exempted file must really be a
    detector — one that asserts a credential is absent, or scans for one."""
    for name in CREDENTIAL_DETECTORS:
        matches = [p for p in APPLIANCE.rglob(name)]
        assert matches, f"{name} is exempted but does not exist"
        text = matches[0].read_text()
        assert any(m in text for m in ("q_absent", "_absent", "LEAK_PATTERNS", "private-credential-files")), \
            f"{name} is exempted as a detector but asserts nothing"
    assert len(CREDENTIAL_DETECTORS) <= 4, \
        "the exemption list is growing; each addition must really be a detector"


def test_the_privileged_builder_mounts_no_credential_directory():
    """The stage that runs as root with the future Appliance rootfs mounted
    must not be handed the developer's Docker, SSH or git configuration."""
    for lineno, line in enumerate(BUILDER.read_text().splitlines(), 1):
        if line.strip().startswith("#"):
            continue          # the comment recording what is deliberately absent
        for forbidden in ("~/.docker", "${HOME}/.docker", "$HOME/.docker",
                          "~/.ssh", "${HOME}/.ssh", "$HOME/.ssh", "~/.gitconfig"):
            assert forbidden not in line, f"the builder mounts {forbidden} (line {lineno})"


def test_ghcr_appears_only_as_an_image_reference():
    """Where ghcr.io does appear, it is a name, never an endpoint being
    authenticated to or pulled from. Checked line by line, so a future
    `docker pull ghcr.io/...` cannot hide behind this test having been
    relaxed once."""
    reference = re.compile(r"ghcr\.io/[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*")
    seen = 0
    for script in sorted(APPLIANCE.rglob("*")):
        if not script.is_file():
            continue
        for lineno, line in enumerate(script.read_text(errors="ignore").splitlines(), 1):
            if "ghcr.io" not in line:
                continue
            if line.strip().startswith("#"):
                continue          # prose about the reference, not a use of it
            seen += 1
            assert reference.search(line), (
                f"{script.name}:{lineno} names ghcr.io outside an image reference"
            )
            assert not any(word in line for word in ("login", "token", "auth", "pull ")), (
                f"{script.name}:{lineno} uses ghcr.io as something other than a name"
            )
    assert seen, "the payload pins should name the Hub and Frontend images"


def test_generated_build_products_are_not_committed():
    tracked = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files"], text=True, capture_output=True
    ).stdout.split()
    for path in tracked:
        assert not path.endswith((".img", ".img.xz")), f"{path} is a build product"


# ══ ARM64 execution gate ═══════════════════════════════════════
# The image builder's half of the ARM64 substrate: that it asks the one
# shared helper, that it proves emulation by executing the image's own
# userspace, and that it stages nothing of its own into the image.
#
# The host half — which emulator, registered how, recorded against which
# boot — belongs to D3.6.2B and is tested in test_appliance_binfmt_host.py.


def _code(path: Path) -> str:
    """Source with full-line comments removed. The builder explains in prose
    exactly which anti-patterns it avoids; naming one is not using it."""
    return "\n".join(
        line for line in path.read_text().splitlines()
        if not line.lstrip().startswith("#")
    )


def test_the_arm64_gate_is_not_a_command_v_check():
    """The defect this avoids is the one D3.1 fixed for avahi-utils: a gate
    guarded on a tool being present, which passes by being absent."""
    assert "command -v qemu" not in _code(STAGES)
    # The proof is executing the image's OWN userspace through the chroot.
    assert "dpkg --print-architecture" in STAGES.read_text()


def test_the_gate_delegates_the_host_question_to_the_shared_helper():
    """The build does not read the binfmt table itself. It asks the helper
    that also demands a same-boot setup record, so the image build, the
    dependency acquisition and the offline proof cannot answer 'may this host
    emulate ARM64' three different ways."""
    for script in (STAGES, BUILDER, APPLIANCE / "acquire-appliance-dependencies.sh"):
        assert "appliance_binfmt_require_verified_host" in _code(script), script


def test_the_missing_handler_message_names_the_fix():
    """And names the explicit setup command, not a bare `docker run` a
    developer would paste — the point of D3.6.2B is that preparing the host
    is one recorded act, not an incantation."""
    stages = STAGES.read_text()
    assert "setup-builder-host.sh" in stages
    assert "tonistiigi/binfmt --install" not in _code(STAGES)


def test_the_builder_never_stages_a_qemu_binary_into_the_image():
    """The removed non-F fallback. It used to copy the interpreter the
    handler named into the rootfs — which inside the runner resolves to the
    runner's OWN qemu-user-static, a different emulator than the host was set
    up with. A build that can silently swap its emulator cannot say what it
    built through."""
    code = _code(STAGES)
    assert 'cp "$interp"' not in code
    assert "QEMU_COPIED_INTO_IMAGE=\"no\"" in code
    # And nothing assigns it anything else.
    assignments = [
        ln.strip() for ln in code.splitlines()
        if ln.strip().startswith("QEMU_COPIED_INTO_IMAGE=")
    ]
    assert assignments == ['QEMU_COPIED_INTO_IMAGE="no"'], assignments


def test_no_appliance_script_registers_binfmt():
    """Exactly one file in the repository may mutate the kernel's binfmt
    table, and it is not one a build ever calls."""
    for script in sorted(APPLIANCE.glob("*.sh")) + sorted(APPLIANCE.glob("*/*.sh")):
        if script.name == "setup-builder-host.sh":
            continue
        code = _code(script)
        assert "--install arm64" not in code, script
        assert "--uninstall" not in code, script
        assert "binfmt_misc/register" not in code, script


# ══ Builder reproducibility ════════════════════════════════════

def test_the_runner_image_is_pinned_by_digest():
    """A builder whose own toolchain changes underneath it cannot explain its
    own output."""
    dockerfile = (APPLIANCE / "runner" / "Dockerfile").read_text()
    from_lines = [ln for ln in dockerfile.splitlines() if ln.startswith("FROM ")]
    assert len(from_lines) == 1
    assert "@sha256:" in from_lines[0], "the runner base image must be pinned by digest"


def test_the_builder_installs_docker_from_frozen_signed_provenance():
    """Not `curl … | sh`, and since D3.6.1 not a live repository either.

    D3.2 through D3.5 added Docker's apt source inside the image and resolved
    against download.docker.com on every build, after fetching Docker's
    signing key live. D3.6.1 moved all of that into a deliberate acquisition
    step: the build installs exact .deb objects whose hashes came from signed
    Docker metadata, and the key is a reviewed file in this repository.

    So the property is unchanged — Docker packages are authorized by Docker's
    own signature — but it is now established once, on purpose, instead of
    re-established from whatever the network served at build time.
    """
    code = _code(STAGES)
    for piped in ("get.docker.com", "| sh", "|sh"):
        assert piped not in code, f"the builder pipes a script to a shell: {piped}"
    assert "download.docker.com" not in code, (
        "the build must not contact Docker's repository; acquisition does that"
    )

    acquire = _code(APPLIANCE / "acquire-appliance-dependencies.sh")
    deps_lib = _code(APPLIANCE / "deps" / "lib.sh")
    assert "signed-by=" in acquire, "acquisition must use a signed apt source"
    assert "download.docker.com/linux/debian" in deps_lib

    lock = json.loads((APPLIANCE / "deps" / "rpi4-arm64.inputs.json").read_text())
    docker_repo = next(r for r in lock["apt"]["repositories"] if r["id"].startswith("docker"))
    assert docker_repo["signed_by"] == "docker-release-ce-deb"
    docker_objects = [o for o in lock["apt"]["transaction"]["objects"]
                      if o["repository"] == docker_repo["id"]]
    assert {o["name"] for o in docker_objects} >= {
        "docker-ce", "docker-ce-cli", "containerd.io", "docker-compose-plugin"}


def test_buildx_is_not_installed_into_the_appliance():
    """The release factory needs buildx. A runtime does not."""
    assert "docker-buildx-plugin" not in _code(STAGES)


# ══ pipefail hazards ═══════════════════════════════════════════

def test_no_find_pipelines_that_abort_under_pipefail():
    """`find X | wc -l` and `find X | head -N` are traps in a `set -euo
    pipefail` script.

    When X does not exist, find exits non-zero and the pipeline inherits that
    failure even though `wc` printed a perfectly good "0" — so asking "how
    many containers are in /var/lib/docker" aborts the run instead of
    answering "none", and /var/lib/docker genuinely does not exist until the
    Docker daemon first starts. `find | head -N` fails the other way: find
    dies of SIGPIPE once head has enough lines.

    Both answers are legitimate, so both go through helpers that say so.
    """
    import re as _re

    hazard = _re.compile(r"\bfind\b[^\n|]*\|\s*(wc\b|head\b)")
    for script in sorted(APPLIANCE.glob("*.sh")):
        for lineno, line in enumerate(script.read_text().splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            assert not hazard.search(line), (
                f"{script.name}:{lineno} pipes find into wc/head directly; "
                f"use appliance_count_matches / appliance_find_some: {line.strip()}"
            )


def test_counting_an_absent_directory_answers_zero(tmp_path: Path):
    result = _bash(
        f'set -euo pipefail\n'
        f'appliance_count_matches {shlex.quote(str(tmp_path / "does-not-exist"))} -maxdepth 1',
        check=False,
    )
    assert result.returncode == 0, "an absent directory must count as zero, not abort"
    assert result.stdout.strip() == "0"


def test_sampling_more_matches_than_requested_does_not_abort(tmp_path: Path):
    """head closing the pipe early must not be reported as a failure."""
    many = tmp_path / "many"
    many.mkdir()
    for i in range(200):
        (many / f"file{i}").write_text("x")
    result = _bash(
        f'set -euo pipefail\n'
        f'appliance_find_some 3 {shlex.quote(str(many))} -type f',
        check=False,
    )
    assert result.returncode == 0
    assert len(result.stdout.strip().splitlines()) == 3


# ══ Build evidence identifies content, not the build host ══════
#
# A build-evidence sidecar (`*.build.json`, written beside the image by
# stage_write_evidence) exists to be READ BY SOMEBODY WHO DID NOT RUN THE
# BUILD. That is exactly why it must not describe the machine that did.
#
# D3.3 shipped a draft that recorded the payload's SOURCE DIRECTORY — an
# absolute path on the builder's own filesystem, so a sidecar handed to
# anyone said `/home/<developer>/.cache/nodegarden/appliance/payload`. It
# leaked the developer's username and their disk layout while proving
# nothing: candidate_id, sums_sha256, installer_sha256 and the source commit
# already pin the payload exactly. The field was removed rather than
# sanitised, because a redacted pathname is still a pathname and still not
# evidence.
#
#     BUILD EVIDENCE MUST IDENTIFY CONTENT,
#     NOT THE BUILD HOST'S FILESYSTEM LAYOUT.
#
# These tests drive the REAL generator — stage_write_evidence, sourced from
# stages.sh — under a fake HOME and a synthetic developer root, so they prove
# the property generically rather than grepping for one developer's name.

# Every variable the evidence writer reads, at a plausible value. Kept
# complete deliberately: a harness that let an unset variable through would
# be testing `set -u` rather than the evidence contract.
_EVIDENCE_VARS = {
    "BASE_TARGET": "rpi4-arm64",
    "BUILD_SECONDS": "780",
    "SOURCE_HEAD": "0123456789abcdef0123456789abcdef01234567",
    "SOURCE_SHORT": "0123456",
    "SOURCE_DIRTY": "true",
    "SOURCE_VERSION": "0.1.0-alpha.2",
    "BASE_OS_NAME": "Raspberry Pi OS Lite",
    "BASE_OS_RELEASE": "2026-06-18",
    "BASE_DEBIAN_VERSION": "13",
    "BASE_DEBIAN_CODENAME": "trixie",
    "BASE_ARCH": "arm64",
    "BASE_IMAGE_FILE": "2026-06-18-raspios-trixie-arm64-lite.img.xz",
    "BASE_URL": "https://downloads.raspberrypi.com/raspios_lite_arm64/x.img.xz",
    "BASE_SHA256": "ac" * 32,
    "UPSTREAM_CACHE_STATE": "hit-verified",
    "UPSTREAM_DECOMPRESSED_BYTES": "2831155200",
    "FINAL_IMAGE_BYTES": "5368709120",
    "OUTPUT_BYTES": "1234567890",
    "ROOT_FS_FREE_BEFORE": "1000",
    "ROOT_FS_FREE_AFTER_EXPAND": "2000",
    "ROOT_FS_FREE_AFTER_INSTALL": "3000",
    "ROOT_FS_FREE_AFTER_PAYLOAD": "1374203904",
    "APPLIANCE_TARGET_FREE_MB": "2048",
    "EXPANSION_REQUIRED": "yes",
    "BINFMT_ENTRY": "qemu-aarch64",
    "BINFMT_FLAGS": "OCF",
    "BINFMT_INTERP": "/usr/bin/qemu-aarch64",
    "QEMU_COPIED_INTO_IMAGE": "no",
    "ARM64_EXEC_PROOF": "aarch64",
    "EXPANSION_MECHANISM": "machine-id",
    "EXPANSION_PRESERVED": "yes",
    "FIRSTBOOT_MARKER": "uninitialized",
    "FIRSTBOOT_MARKER_RESTORED": "yes",
    "PART_TABLE": "dos",
    "PART_COUNT": "2",
    "BOOT_PART_DESC": "vfat 512M",
    "ROOT_PART_DESC": "ext4 4.5G",
    "ROOT_PART_BYTES_BEFORE": "2600000000",
    "ROOT_PART_BYTES_AFTER": "4800000000",
    "DOCKER_STORE_STATE": "empty",
    "DOCKER_CONTAINERS_PRESENT": "0",
    "DOCKER_IMAGES_PRESENT": "0",
    "DOCKER_ENABLED": "yes",
    "CONTAINERD_ENABLED": "yes",
    "PAYLOAD_STAGED": "yes",
    "PAYLOAD_FILE_COUNT": "15",
    "PAYLOAD_STAGED_BYTES": "403714048",
    "MF_CANDIDATE_ID": "d3.3-0123456-dirty",
    "MF_CLASSIFICATION": "internal-development",
    "MF_OFFICIAL_RELEASE": "false",
    "MF_SUMS_SHA256": "e1" * 32,
    "MF_BUNDLE_VERSION": "0.1.0-alpha.2",
    "MF_BUNDLE_RELEASE_STATE": "candidate",
    "MF_BUNDLE_INSTALLER_SHA256": "ae" * 32,
    "MF_IMAGES": "hub frontend influxdb mosquitto",
    "MF_LOAD_BYTES": "1064954927",
    "IMAGE_MACHINE_ID": "uninitialized",
    "IMAGE_SSH_HOSTKEYS": "0",
    "IMAGE_AUTHORIZED_KEYS": "0",
    "IMAGE_NM_PROFILES": "0",
    "UPSTREAM_USERS": "pi (locked)",
    "UPSTREAM_SSH_ENABLED": "no",
    "UPSTREAM_WPA_SUPPLICANT": "absent",
    "TIMESYNCD_STATE": "after-chrony",
    "PEAK_WORKSPACE_BYTES": "6603277010",
    "BOOT_KERNELS": "kernel8.img",
    "PI4_DTB": "bcm2711-rpi-4-b.dtb",
    "BOOT_FIRMWARE": "start4.elf",
    "ROOT_FSCK_RESULT": "clean",
    "IMAGE_SHA256": "bb" * 32,
    "OUTPUT_SHA256": "cc" * 32,
    "IMAGE_HOSTNAME": "nodegarden",
    "PACKAGE_VERSIONS": "docker-ce 5:27.3.1-1~debian.13~trixie",
    "KERNEL_PACKAGES": "linux-image-rpi-v8 1:6.12.25-1+rpt1",
    # D3.6.1 — the frozen dependency inputs the image was built from. The
    # lock path is deliberately an absolute one here: the evidence writer
    # records only its BASENAME, and these tests exist to prove that a
    # developer's filesystem layout never reaches the sidecar.
    "DEPS_LOCK_FILE": "/home/exampledeveloper/project/scripts/appliance/deps/rpi4-arm64.inputs.json",
    "DEPS_LOCK_DIGEST": "dd" * 32,
    "DEPS_OBJECT_COUNT": "13",
    "DEPS_OBJECT_BYTES": "66131100",
    "BASE_PACKAGE_STATE_SHA256": "ee" * 32,
    "BASE_PACKAGE_COUNT": "632",
    "FINAL_PACKAGE_STATE_SHA256": "ff" * 32,
    "FINAL_PACKAGE_COUNT": "642",
    "UPSTREAM_DECOMPRESSED_SHA256": "ab" * 32,
    "PAYLOAD_IDENTITY_SHA256": "ba" * 32,
    "PAYLOAD_IDENTITY_STATE": "pinned",
}


def _write_evidence(build_root: Path, payload_src: Path, home: Path,
                    toolchain: dict | None = ...) -> dict:
    """Run the real stage_write_evidence and return the JSON it produced.

    Everything the builder would touch lives under ``build_root``, and HOME
    points at a directory this test invented, so any absolute path that
    reaches the sidecar is one the generator put there.

    D3.6.2D: the writer refuses to produce a sidecar without the toolchain
    evidence the build's own gates captured, so one is supplied. It is a
    double — nothing here verifies a builder, an emulator or a host — and it
    is deliberately full of values unlike this machine's, for the same reason
    everything else in this harness is.
    """
    out_dir = build_root / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = build_root / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    upstream = cache_dir / _EVIDENCE_VARS["BASE_IMAGE_FILE"]
    upstream.write_bytes(b"x" * 64)
    output_path = out_dir / "d3.3-rpi4-arm64-payload-0123456-dirty.img.xz"
    output_path.write_bytes(b"y" * 32)

    assignments = "\n".join(
        f"{key}={shlex.quote(value)}" for key, value in _EVIDENCE_VARS.items())
    # The host-shaped variables, set to paths under the fake roots. If the
    # writer reaches for any of them again, the assertions below will say so.
    assignments += "\n" + "\n".join(f"{key}={shlex.quote(value)}" for key, value in {
        "OUTPUT_PATH": str(output_path),
        "UPSTREAM_CACHED": str(upstream),
        "PAYLOAD_SRC": str(payload_src),
        "CACHE_DIR": str(cache_dir),
        "WORK_DIR": str(build_root / "work"),
        "ROOT_MNT": str(build_root / "work" / "root"),
        "APPLIANCE_ROOT": str(build_root),
        "SCRIPT_PATH": str(payload_src / "build-appliance-image.sh"),
    }.items())

    # D3.6.3: the writer COPIES the manifest the admission stage froze and
    # binds the sidecar to its bytes. It never builds one, so the harness
    # supplies a frozen document exactly as stage_admit_inputs would have —
    # canonical bytes, and a digest taken over the file rather than asserted.
    frozen = build_root / "state" / "inputs" / "inputs.json"
    frozen.parent.mkdir(parents=True, exist_ok=True)
    frozen.write_bytes(manifest_double.canonical_bytes(manifest_double.manifest()))
    frozen_sha256 = hashlib.sha256(frozen.read_bytes()).hexdigest()
    assignments += "\n" + "\n".join(f"{key}={shlex.quote(value)}" for key, value in {
        "INPUTS_MANIFEST_FROZEN": str(frozen),
        "INPUTS_SHA256": frozen_sha256,
    }.items())

    env = {"HOME": str(home), "NODEGARDEN_APPLIANCE_DIR": str(build_root)}
    if toolchain is not None:
        captured = build_root / "state" / "toolchain" / "evidence.json"
        evidence_double.write(
            captured, evidence_double.toolchain() if toolchain is ... else toolchain)
        env["NG_APPLIANCE_TOOLCHAIN_EVIDENCE"] = str(captured)

    result = _bash_stages(
        f"set -u\n{assignments}\nstage_write_evidence\n", env=env,
    )
    assert result.returncode == 0, result.stderr

    sidecar = output_path.with_suffix("").with_suffix(".build.json")
    assert sidecar.exists(), f"no sidecar written; stdout={result.stdout}"
    return json.loads(sidecar.read_text()), sidecar


@pytest.fixture
def evidence(tmp_path: Path):
    """A sidecar generated with a fake HOME, a fake cache and a fake workspace."""
    home = tmp_path / "fakehome"
    build_root = home / ".cache" / "nodegarden" / "appliance"
    payload_src = build_root / "payload"
    payload_src.mkdir(parents=True)
    return _write_evidence(build_root, payload_src, home)


def test_evidence_does_not_contain_the_builders_cache_path(evidence):
    """A. The cache root the payload was read from is the builder's disk."""
    document, sidecar = evidence
    cache_root = str(sidecar.parents[1])
    assert cache_root not in json.dumps(document), (
        f"build evidence names the builder's cache path {cache_root}")


def test_evidence_does_not_contain_the_workspace_path(evidence):
    """B. Nor the workspace the image was assembled in."""
    document, sidecar = evidence
    workspace = str(sidecar.parents[1] / "work")
    assert workspace not in json.dumps(document)
    assert str(REPO_ROOT) not in json.dumps(document), \
        "build evidence names the checkout it was built from"


def test_evidence_does_not_contain_the_invoking_users_home(evidence):
    """C. HOME is the developer's identity written as a path."""
    document, sidecar = evidence
    home = str(sidecar.parents[4])
    assert home not in json.dumps(document), \
        f"build evidence names the invoking user's HOME {home}"
    assert os.path.expanduser("~") not in json.dumps(document)


def test_a_synthetic_developer_path_does_not_survive_into_evidence(tmp_path: Path):
    """D. The generic property, stated without reference to any real machine.

    The payload is read from a directory whose name is a developer's home on
    a machine that does not exist. Nothing about it may reach the sidecar.
    """
    home = tmp_path / "home" / "exampledeveloper"
    build_root = home / "project" / "build"
    payload_src = home / "project" / "payload"
    payload_src.mkdir(parents=True)
    document, _ = _write_evidence(build_root, payload_src, home)

    serialised = json.dumps(document)
    for fragment in ("exampledeveloper", str(payload_src), str(home)):
        assert fragment not in serialised, \
            f"build evidence carries the developer path fragment {fragment!r}"


def test_evidence_keeps_the_stable_identity_that_replaced_the_path(evidence):
    """E. Removing the field is only correct if what remains still identifies
    the payload. These are the fields that do."""
    document, _ = evidence

    payload = document["payload"]
    assert "source" not in payload, \
        "the payload source-directory field is the leak; it must stay removed"
    assert payload["candidate_id"] == "d3.3-0123456-dirty"
    assert payload["sums_sha256"] == "e1" * 32
    assert payload["installer_sha256"] == "ae" * 32
    assert payload["root"] == "/usr/lib/nodegarden-appliance/payload", \
        "the in-IMAGE path describes the artifact and belongs in evidence"
    assert payload["files"] == 15
    assert payload["embedded"] == "yes"

    assert document["source"]["head"] == "0123456789abcdef0123456789abcdef01234567"
    assert document["source"]["dirty"] is True
    assert document["source"]["version_file"] == "0.1.0-alpha.2"


def test_generated_evidence_passes_the_artifact_scanner(evidence, tmp_path: Path):
    """The property the release gate actually enforces, end to end: the real
    generator's output, through the real scanner, under --evidence."""
    _, sidecar = evidence
    result = subprocess.run(
        ["python3", str(REPO_ROOT / "scripts" / "release" / "scan-artifacts.py"),
         "--evidence", str(sidecar)],
        text=True, capture_output=True, timeout=120,
    )
    assert result.returncode == 0, \
        f"the scanner rejects freshly generated evidence:\n{result.stdout}\n{result.stderr}"


# ── The passport and the manifest travel in the same sidecar ──
# The build's three gates run before the image is touched, and two of them run
# outside the container the image is built in. What they verified is captured
# there and written HERE, into the same file that already names the source,
# the packages and the upstream bytes. One artifact, one sidecar, one passport.
#
# D3.6.3 added the other half: the sidecar also names the canonical input
# manifest the build was admitted under, by the digest of its exact bytes.

def test_the_sidecar_declares_its_schema_and_carries_the_toolchain(evidence):
    document, _ = evidence
    assert document["schema"] == "nodegarden/appliance-build-evidence/v2"
    toolchain = document["toolchain"]
    assert toolchain["schema"] == "nodegarden/appliance-build-toolchain/v1"
    assert toolchain["dispatch"] == "privileged-runner"
    assert toolchain["builder"]["verified"]["config_digest"].startswith("sha256:")
    assert toolchain["arm64_emulation"]["verified"]["qemu_sha256"]
    assert toolchain["host"]["result"] == "pass"


def test_the_sidecar_names_the_input_manifest_beside_it(evidence):
    """The other half of the artifact set, bound by digest rather than name."""
    document, sidecar = evidence
    reference = document["inputs"]
    assert reference["schema"] == "nodegarden/appliance-build-inputs/v1"
    assert reference["document"] == sidecar.name.replace(".build.json",
                                                         ".inputs.json")
    manifest = sidecar.parent / reference["document"]
    assert manifest.exists(), "the sidecar names a manifest that is not there"
    assert hashlib.sha256(manifest.read_bytes()).hexdigest() == reference["sha256"]


def test_the_written_manifest_is_the_frozen_bytes_and_not_a_rebuild(tmp_path: Path):
    """The writer COPIES. A manifest regenerated after the image existed would
    describe the outcome rather than the admission that gated it, and the two
    could differ for reasons nobody would ever see."""
    home = tmp_path / "fakehome"
    build_root = home / ".cache" / "nodegarden" / "appliance"
    payload_src = build_root / "payload"
    payload_src.mkdir(parents=True)
    _, sidecar = _write_evidence(build_root, payload_src, home)

    frozen = (build_root / "state" / "inputs" / "inputs.json").read_bytes()
    delivered = (sidecar.parent /
                 sidecar.name.replace(".build.json", ".inputs.json")).read_bytes()
    assert delivered == frozen, "the delivered manifest is not the frozen bytes"


def _refused_sidecar(tmp_path: Path, toolchain) -> str:
    """Drive the real writer with unusable evidence; return what it said."""
    home = tmp_path / "fakehome"
    build_root = home / ".cache" / "nodegarden" / "appliance"
    payload_src = build_root / "payload"
    payload_src.mkdir(parents=True)
    with pytest.raises(subprocess.CalledProcessError) as refusal:
        _write_evidence(build_root, payload_src, home, toolchain=toolchain)
    assert not list((build_root / "output").glob("*.build.json")), \
        "a sidecar was written despite the refusal"
    return refusal.value.stderr


def test_the_writer_refuses_to_produce_a_sidecar_with_no_passport(tmp_path: Path):
    """A build that reached the writer without its gates having been captured
    was dispatched by something that did not perform them. It gets no sidecar:
    half a passport beside a finished image looks like a whole one."""
    assert "no toolchain evidence" in _refused_sidecar(tmp_path, None)


def test_the_writer_refuses_a_passport_that_does_not_hold_together(tmp_path: Path):
    """Specifically: a host contract result that did not pass. The build was
    already refused in that case; an artifact claiming otherwise must not be
    writable by any other route."""
    stderr = _refused_sidecar(tmp_path, evidence_double.toolchain(
        host=evidence_double.host_block(result="fail")))
    assert "not 'pass'" in stderr


def test_the_evidence_writer_never_reads_the_payload_source_directory():
    """The fix at the source, not merely in its output. A future edit that
    reaches for $PAYLOAD_SRC inside the evidence writer reintroduces the leak
    even if today's sidecar happens to look clean."""
    text = STAGES.read_text()
    start = text.index("stage_write_evidence()")
    body = text[start:text.index("\n}\n", start)]
    code = "\n".join(line for line in body.splitlines()
                     if not line.lstrip().startswith("#"))
    for forbidden in ("PAYLOAD_SRC", "CACHE_DIR", "WORK_DIR", "APPLIANCE_ROOT"):
        assert forbidden not in code, (
            f"stage_write_evidence reads ${forbidden}, a path on the build host; "
            "build evidence identifies content, not the builder's filesystem"
        )


# ── D4.4.2.1: the qualifier holds the retry bridge ─────────────

D442_BLOCK_START = 'app_step "Level 2 — D4.4.2.1 retry bridge"'
D442_SOURCES = {
    "usr/lib/nodegarden-appliance/bridge/retry_bridge.py": APPLIANCE / "recovery/retry_bridge.py",
    "usr/lib/systemd/system/nodegarden-appliance-retry-bridge.service":
        APPLIANCE / "recovery/nodegarden-appliance-retry-bridge.service",
    "usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf":
        APPLIANCE / "recovery/nodegarden-appliance-retry-bridge.sysusers",
    "usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules":
        APPLIANCE / "recovery/60-nodegarden-appliance-retry-bridge.rules",
}
D442_WANTS = "etc/systemd/system/multi-user.target.wants/nodegarden-appliance-retry-bridge.service"


def _d442_block() -> str:
    body = QUALIFIER.read_text()
    start = body.index(D442_BLOCK_START)
    guard = body.rindex("\nif ", 0, start)
    end = body.index("\nfi\n", start)
    return body[guard + 1:end + 4]


def _d442_root(tmp_path: Path) -> Path:
    """What stage 89.5 leaves for the bridge, from canonical source."""
    root = tmp_path / "root"
    for rel, source in D442_SOURCES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source.read_bytes())
        path.chmod(0o644)
    for directory in ("usr/lib/nodegarden-appliance/bridge", "usr/share/polkit-1/rules.d"):
        (root / directory).chmod(0o755)
    (root / D442_WANTS).parent.mkdir(parents=True)
    (root / D442_WANTS).symlink_to("/usr/lib/systemd/system/nodegarden-appliance-retry-bridge.service")
    (root / "etc/passwd").write_text(
        "root:x:0:0:root:/root:/bin/bash\n"
        "nodegarden-bootstrap:x:998:998:NodeGarden appliance bootstrap status service:/:/usr/sbin/nologin\n"
        "nodegarden-retry-bridge:x:997:997:NodeGarden appliance retry bridge:/:/usr/sbin/nologin\n"
    )
    (root / "etc/group").write_text(
        "root:x:0:\nnodegarden-bootstrap:x:998:\nnodegarden-retry-bridge:x:997:\n"
    )
    (root / "etc/shadow").write_text("root:*:1::::::\nnodegarden-retry-bridge:!*:::::::\n")
    (root / "etc/gshadow").write_text("root:*::\nnodegarden-retry-bridge:!*::\n")
    return root


# The shell options the qualifier runs under. The D4.4.2.1 level is exercised
# under exactly these: a fixture run without -e once hid a pipeline that
# aborted the real qualifier on the EXPECTED answer.
QUALIFIER_SHELL_OPTIONS = "set -euo pipefail"
# The D4.4.2.1 level emits exactly this many rows on every path, pass or fail.
# With the 5 D4.4.2.1 rows outside it, that is the 31 rows D4.4.2.1 adds to
# the 273 of a D4.4.1 hygiene run: 304.
D442_BLOCK_ROWS = 26
D442_BLOCK_DONE = "D442_BLOCK_COMPLETE"


def _run_d442_block_rows(root: Path, *, polkitd: str = "install ok installed",
                         enabled: str = "enabled") -> list[tuple[str, str, str]]:
    """Run the qualifier's D4.4.2.1 level over ``root``: (verdict, label, detail) rows.

    Only the image-external parts are modelled: the chroot (dpkg-query and
    systemctl answers), and root ownership, which an unprivileged test cannot
    create, so ``stat`` reports this test's own uid/gid as 0/root. The level
    must run to its end under the qualifier's own shell options and emit every
    one of its rows, whatever they say."""
    uid, gid = os.getuid(), os.getgid()
    import pwd, grp  # noqa: E401
    user, group = pwd.getpwuid(uid).pw_name, grp.getgrgid(gid).gr_name
    script = f"""
{QUALIFIER_SHELL_OPTIONS}
source {shlex.quote(str(APPLIANCE / 'lib.sh'))}
q_result() {{ printf '%s\\t%s\\t%s\\n' "$1" "$2" "${{3:-}}"; }}
q_expect() {{ if [ "$2" = "$3" ]; then q_result PASS "$1" "$2"; else q_result FAIL "$1" "$2"; fi; }}
q_true() {{ if [ "$3" = "0" ]; then q_result PASS "$1" "$2"; else q_result FAIL "$1" "$2"; fi; }}
in_chroot() {{
  case "$*" in
    *dpkg-query*polkitd*) printf '%s' {shlex.quote(polkitd)} ;;
    *"systemctl is-enabled nodegarden-appliance-retry-bridge.service"*) echo {shlex.quote(enabled)} ;;
    *) return 1 ;;
  esac
}}
stat() {{
  command stat "$@" | sed -E -e 's/^{uid}:{gid}:/0:0:/' -e 's/^{user}:{group} /root:root /' -e 's/^{user}$/root/'
}}
CONTRACT=firstboot
ROOT_MNT={shlex.quote(str(root))}
SCRIPT_DIR={shlex.quote(str(APPLIANCE))}
{_d442_block()}
echo {D442_BLOCK_DONE}
"""
    result = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    lines = result.stdout.splitlines()
    assert lines and lines[-1] == D442_BLOCK_DONE, (
        "the D4.4.2.1 level aborted before its end", result.stdout, result.stderr)
    rows = [tuple(line.split("\t", 2)) for line in lines if "\t" in line]
    assert len(rows) == D442_BLOCK_ROWS, [label for _, label, _ in rows]
    return rows


def _run_d442_block(root: Path, **kwargs) -> dict[str, str]:
    """``label -> PASS|FAIL`` for the D4.4.2.1 level over ``root``."""
    return {label: verdict for verdict, label, _ in _run_d442_block_rows(root, **kwargs)}


def test_the_qualifier_passes_a_bridge_installed_from_canonical_source(tmp_path: Path):
    rows = _run_d442_block(_d442_root(tmp_path))
    assert set(rows.values()) == {"PASS"}, {k: v for k, v in rows.items() if v != "PASS"}
    assert len(rows) >= 25


def _bridge_unit(root: Path) -> Path:
    return root / "usr/lib/systemd/system/nodegarden-appliance-retry-bridge.service"


D442_MUTATIONS = {
    "sandbox dropped": (
        lambda root: _bridge_unit(root).write_text(
            _bridge_unit(root).read_text().replace("ProtectProc=invisible\n", "")
        ),
        "retry bridge carries its complete sandbox",
    ),
    "private network": (
        lambda root: _bridge_unit(root).write_text(
            _bridge_unit(root).read_text().replace("UMask=0077\n", "UMask=0077\nPrivateNetwork=yes\n")
        ),
        "retry bridge keeps its network: IPv4 + system bus, no filter, no private network",
    ),
    "ip filter": (
        lambda root: _bridge_unit(root).write_text(
            _bridge_unit(root).read_text().replace("UMask=0077\n", "UMask=0077\nIPAddressDeny=any\n")
        ),
        "retry bridge keeps its network: IPv4 + system bus, no filter, no private network",
    ),
    "docker dependency": (
        lambda root: _bridge_unit(root).write_text(
            _bridge_unit(root).read_text().replace(
                "StartLimitIntervalSec=0\n", "StartLimitIntervalSec=0\nRequires=docker.service\n"
            )
        ),
        "retry bridge depends on nothing in the NodeGarden stack",
    ),
    "capability": (
        lambda root: _bridge_unit(root).write_text(
            _bridge_unit(root).read_text().replace(
                "AmbientCapabilities=\n", "AmbientCapabilities=CAP_SYS_ADMIN\n"
            )
        ),
        "retry bridge runs as its static account with no privilege",
    ),
    "root user": (
        lambda root: _bridge_unit(root).write_text(
            _bridge_unit(root).read_text().replace("User=nodegarden-retry-bridge\n", "User=root\n")
        ),
        "retry bridge runs as its static account with no privilege",
    ),
    "rule widened": (
        lambda root: (root / "usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules").write_text(
            D442_SOURCES["usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules"]
            .read_text().replace('=== "start"', '!== ""')
        ),
        "/usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules matches its canonical source",
    ),
    "second rule": (
        lambda root: (root / "usr/share/polkit-1/rules.d/10-extra.rules").write_text(
            'polkit.addRule(function(a, s) { if (s.user == "nodegarden-retry-bridge") return polkit.Result.YES; });\n'
        ),
        "no other polkit rule names the bridge account",
    ),
    "rules dir writable": (
        lambda root: (root / "usr/share/polkit-1/rules.d").chmod(0o777),
        "/usr/share/polkit-1/rules.d is a directory only root or polkitd can change",
    ),
    "rule mode": (
        lambda root: (root / "usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules").chmod(0o666),
        "/usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules is a root-owned 0644 regular file",
    ),
    "not enabled": (
        lambda root: (root / D442_WANTS).unlink(),
        "nodegarden-appliance-retry-bridge.service wants-link is exact",
    ),
    "login shell": (
        lambda root: (root / "etc/passwd").write_text(
            (root / "etc/passwd").read_text().replace(
                "retry bridge:/:/usr/sbin/nologin", "retry bridge:/:/bin/bash"
            )
        ),
        "retry bridge account has no home, login shell, password or other group",
    ),
    "docker group": (
        lambda root: (root / "etc/group").write_text(
            (root / "etc/group").read_text() + "docker:x:990:nodegarden-retry-bridge\n"
        ),
        "retry bridge account has no home, login shell, password or other group",
    ),
    "root uid": (
        lambda root: (root / "etc/passwd").write_text(
            (root / "etc/passwd").read_text().replace(
                "nodegarden-retry-bridge:x:997:997", "nodegarden-retry-bridge:x:0:997"
            )
        ),
        "retry bridge UID/GID are allocated, non-root, in the system range and not the bootstrap's",
    ),
    "extra file": (
        lambda root: (root / "usr/lib/nodegarden-appliance/bridge/extra.py").write_text(""),
        "bridge directory holds exactly the retry bridge",
    ),
}


@pytest.mark.parametrize("mutation", list(D442_MUTATIONS))
def test_the_qualifier_fails_a_mutated_bridge(tmp_path: Path, mutation: str):
    root = _d442_root(tmp_path)
    mutate, label = D442_MUTATIONS[mutation]
    mutate(root)
    rows = _run_d442_block(root)
    assert rows.get(label) == "FAIL", (mutation, rows)


@pytest.mark.parametrize(("polkitd", "enabled", "label"), [
    ("deinstall ok config-files", "enabled", "polkitd installed to evaluate the bridge rule"),
    ("", "enabled", "polkitd installed to evaluate the bridge rule"),
    ("install ok installed", "disabled", "retry bridge enabled under offline systemctl"),
])
def test_the_qualifier_requires_polkitd_and_offline_enablement(tmp_path, polkitd, enabled, label):
    rows = _run_d442_block(_d442_root(tmp_path), polkitd=polkitd, enabled=enabled)
    assert rows[label] == "FAIL"


def test_the_qualifier_binds_d442_content_and_scopes_it_to_first_boot():
    q = _uncommented_lines(QUALIFIER)
    for installed, source in (
        ("${D442_BRIDGE}", "${SCRIPT_DIR}/recovery/retry_bridge.py"),
        ("${D442_UNIT}", "${SCRIPT_DIR}/recovery/nodegarden-appliance-retry-bridge.service"),
        ("${D442_SYSUSERS}", "${SCRIPT_DIR}/recovery/nodegarden-appliance-retry-bridge.sysusers"),
        ("${D442_RULE}", "${SCRIPT_DIR}/recovery/60-nodegarden-appliance-retry-bridge.rules"),
    ):
        assert f'"{installed}|{source}"' in q, installed
    body = QUALIFIER.read_text()
    block = body.index(D442_BLOCK_START)
    guard = body.rindex("\nif ", 0, block)
    assert body[guard:block].startswith(
        '\nif [ "$CONTRACT" = "firstboot" ] || [ "$CONTRACT" = hygiene ]; then'
    )
    units = body.index('q_true "no NodeGarden systemd unit"')
    else_branch = body[units:body.index("\nfi\n", units)]
    for absent in (
        'q_absent "D4.4.2.1 retry bridge" /usr/lib/nodegarden-appliance/bridge',
        'q_absent "D4.4.2.1 retry bridge sysusers configuration" /usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf',
        'q_absent "D4.4.2.1 retry bridge polkit rule" /usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules',
        'q_expect "no D4.4.2.1 retry bridge account or group" "$D442_EARLY_ACCOUNTS" "0"',
    ):
        assert absent in else_branch, absent
    # The D4.3.1 level is untouched: its directory still holds only the helper.
    assert '"retry_convergence.py"' in q


def test_the_qualifier_writer_scan_accepts_the_bridge_unit(tmp_path: Path):
    root = tmp_path / "root"
    units = root / "usr/lib/systemd/system"
    units.mkdir(parents=True)
    for name in ("nodegarden-appliance-converge.service", "nodegarden-appliance-converge.timer"):
        (units / name).write_bytes((APPLIANCE / "firstboot" / name).read_bytes())
    (units / "nodegarden-appliance-retry-bridge.service").write_bytes(
        (APPLIANCE / "recovery/nodegarden-appliance-retry-bridge.service").read_bytes()
    )
    assert _qualifier_writer_unit_scan(root) == set()


# ══ D4.4.2 successor qualifier: payload provenance and the empty answer ═══
# The first real D4.4.2 hygiene run stopped at 240 of 304 rows. Row 120 held
# the reused, pinned payload's own SOURCE_HEAD to the image build's HEAD, and
# the empty "no other polkit rule" answer aborted the qualifier under -e.

def test_the_d442_level_runs_under_the_qualifiers_own_shell_options():
    assert f"\n{QUALIFIER_SHELL_OPTIONS}\n" in QUALIFIER.read_text()


OTHER_RULES_ROW = "no other polkit rule names the bridge account"


def test_no_other_polkit_rule_is_a_normal_empty_answer(tmp_path: Path):
    root = _d442_root(tmp_path)
    assert not (root / "etc/polkit-1").exists()
    rows = _run_d442_block_rows(root)
    at = [label for _, label, _ in rows].index(OTHER_RULES_ROW)
    assert rows[at] == ("PASS", OTHER_RULES_ROW, "none")
    # The row itself and the 13 after it are the rows the failed run never
    # reached; every one of them runs, and passes on a canonical bridge.
    assert len(rows) - at == 14
    assert all(verdict == "PASS" for verdict, _, _ in rows), rows


def test_an_unrelated_rule_is_not_another_bridge_rule(tmp_path: Path):
    root = _d442_root(tmp_path)
    for rel in ("etc/polkit-1/rules.d/49-other.rules", "usr/share/polkit-1/rules.d/50-default.rules"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text('polkit.addRule(function(a, s) { return polkit.Result.NOT_HANDLED; });\n')
    rows = _run_d442_block_rows(root)
    assert ("PASS", OTHER_RULES_ROW, "none") in rows


@pytest.mark.parametrize("rel", [
    "usr/share/polkit-1/rules.d/10-extra.rules",
    "etc/polkit-1/rules.d/49-extra.rules",
    "etc/polkit-1/localauthority/50-local.d/bridge.pkla",
])
def test_an_unexpected_rule_naming_the_bridge_account_still_fails(tmp_path: Path, rel: str):
    root = _d442_root(tmp_path)
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(
        'polkit.addRule(function(a, s) { if (s.user == "nodegarden-retry-bridge") return polkit.Result.YES; });\n'
    )
    rows = _run_d442_block_rows(root)
    assert ("FAIL", OTHER_RULES_ROW, f"/{rel}") in rows


def test_the_d442_level_emits_every_row_after_failed_rows(tmp_path: Path):
    root = _d442_root(tmp_path)
    for mutation in ("second rule", "login shell", "not enabled", "sandbox dropped"):
        D442_MUTATIONS[mutation][0](root)
    rows = _run_d442_block_rows(root, polkitd="", enabled="disabled")
    failed = {label for verdict, label, _ in rows if verdict == "FAIL"}
    assert {
        "polkitd installed to evaluate the bridge rule", OTHER_RULES_ROW,
        "retry bridge account has no home, login shell, password or other group",
        "nodegarden-appliance-retry-bridge.service wants-link is exact",
        "retry bridge enabled under offline systemctl",
        "retry bridge carries its complete sandbox",
    } <= failed
    assert rows[-1][1] == "installed bridge starts only the retry-convergence helper unit"


def _qualifier_bookkeeping() -> str:
    body = QUALIFIER.read_text()
    start = body.index("Q_PASS=0; Q_FAIL=0\n")
    return body[start:body.index("\nq_absent() {", start)]


def test_a_failed_row_is_counted_and_the_qualifier_carries_on():
    script = (
        f"{QUALIFIER_SHELL_OPTIONS}\nsource {shlex.quote(str(LIB))}\n{_qualifier_bookkeeping()}\n"
        'q_result FAIL "first"\nq_expect "second" a b\nq_true "third" "" 1\n'
        'q_expect "fourth" a a\nq_true "fifth" "" 0\n'
        'echo "COUNTS $Q_PASS $Q_FAIL"\n'
    )
    result = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == "COUNTS 2 3"


def test_d442_adds_exactly_31_rows_to_a_hygiene_run():
    """26 rows in the D4.4.2.1 level (held by _run_d442_block_rows on every
    path) and 5 outside it: the three inventory rows and the two
    retry_action.py rows of the bootstrap content loop. 273 + 31 = 304."""
    q = _uncommented_lines(QUALIFIER)
    assert len(re.findall(r'^\s*q_present "NodeGarden retry bridge ', q, re.M)) == 3
    assert q.count('"${D41B_LIB}/bootstrap/retry_action.py|${SCRIPT_DIR}/bootstrap/retry_action.py"') == 1
    assert D442_BLOCK_ROWS + 5 == 31


PAYLOAD_ROW = "payload source commit"
PAYLOAD_ORIGIN = "9a981b3d381902a5ec4c07e9a9ba18de55b0fa2e"
PAYLOAD_LIB = APPLIANCE / "payload" / "lib.sh"


def _payload_source_row() -> str:
    body = QUALIFIER.read_text()
    start = body.index('  Q_PAYLOAD_PIN="$(payload_identity_pinned ')
    end = "  unset Q_PAYLOAD_PIN Q_PAYLOAD_IDENTITY\n"
    return body[start:body.index(end, start) + len(end)]


def _build_repo(tmp_path: Path) -> tuple[Path, str]:
    """A checkout whose HEAD is not the payload's origin."""
    repo = tmp_path / "build-repo"
    repo.mkdir()
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True, env=env)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "build"], check=True, env=env)
    head = subprocess.run([*git, "rev-parse", "HEAD"], check=True, env=env,
                          capture_output=True, text=True).stdout.strip()
    assert head != PAYLOAD_ORIGIN
    return repo, head


def _payload(tmp_path: Path, source_head: str = PAYLOAD_ORIGIN, *, pinned: bool = True,
             candidate: str = "d4.4.1-test") -> Path:
    payload = tmp_path / "payload"
    (payload / "bundle").mkdir(parents=True)
    (payload / "APPLIANCE_PAYLOAD").write_text(
        "SCHEMA=nodegarden-appliance-payload/1\nSTAGE=D3.3\n"
        f"CANDIDATE_ID={candidate}\nSOURCE_HEAD={source_head}\nIMAGES=hub\nLOAD_BYTES=1\n"
    )
    (payload / "SHA256SUMS").write_text("0" * 64 + "  bundle/install.sh\n")
    (payload / "bundle/install.sh").write_text("#!/bin/sh\n")
    identity = subprocess.run(
        ["bash", "-c", 'source "$1"; payload_identity "$2"', "_", str(PAYLOAD_LIB), str(payload)],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    assert re.fullmatch(r"[0-9a-f]{64}", identity)
    (tmp_path / "identity.pin").write_text(
        "# test pin\n" + (f"{candidate}  {identity}\n" if pinned else "d3.3-other  " + "1" * 64 + "\n")
    )
    return payload


def _run_payload_source_row(tmp_path: Path, payload: Path, repo: Path) -> tuple[str, str, str]:
    script = f"""
{QUALIFIER_SHELL_OPTIONS}
source {shlex.quote(str(PAYLOAD_LIB))}
PAYLOAD_IDENTITY_PIN_FILE={shlex.quote(str(tmp_path / 'identity.pin'))}
q_result() {{ printf '%s\\t%s\\t%s\\n' "$1" "$2" "${{3:-}}"; }}
q_expect() {{ if [ "$2" = "$3" ]; then q_result PASS "$1" "$2"; else q_result FAIL "$1" "got '${{2}}', expected '${{3}}'"; fi; }}
IMAGE_PAYLOAD_ROOT={shlex.quote(str(payload))}
REPO_ROOT={shlex.quote(str(repo))}
payload_load_manifest "${{IMAGE_PAYLOAD_ROOT}}/${{PAYLOAD_MANIFEST_NAME}}"
{_payload_source_row()}
echo ROW_DONE
"""
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    result = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=60, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    lines = result.stdout.splitlines()
    assert lines[-1] == "ROW_DONE", result.stdout + result.stderr
    rows = [tuple(line.split("\t", 2)) for line in lines if "\t" in line]
    assert len(rows) == 1 and rows[0][1] == PAYLOAD_ROW, rows
    return rows[0]


def test_a_pinned_payload_keeps_its_own_origin_under_another_build_head(tmp_path: Path):
    repo, _ = _build_repo(tmp_path)
    row = _run_payload_source_row(tmp_path, _payload(tmp_path), repo)
    # Exactly the D4.4.1 final run's row: label, PASS, the origin as detail.
    assert row == ("PASS", PAYLOAD_ROW, PAYLOAD_ORIGIN)


@pytest.mark.parametrize("pinned", [True, False])
@pytest.mark.parametrize("source_head", [
    "", "9a981b3", PAYLOAD_ORIGIN[:-1], PAYLOAD_ORIGIN + "0", PAYLOAD_ORIGIN.upper(),
    "g" * 40, "0" * 40, "a" * 64, f"{PAYLOAD_ORIGIN} ", f"v{PAYLOAD_ORIGIN[1:]}",
])
def test_the_payload_origin_must_be_a_full_commit_id(tmp_path: Path, source_head: str, pinned: bool):
    repo, _ = _build_repo(tmp_path)
    verdict, _, detail = _run_payload_source_row(
        tmp_path, _payload(tmp_path, source_head, pinned=pinned), repo)
    assert verdict == "FAIL"
    assert detail.endswith("is not a full commit id")


@pytest.mark.parametrize("tamper", ["bundle byte", "manifest origin", "wrong pin"])
def test_a_pinned_payload_whose_identity_differs_still_fails(tmp_path: Path, tamper: str):
    repo, head = _build_repo(tmp_path)
    payload = _payload(tmp_path)
    if tamper == "bundle byte":
        (payload / "bundle/install.sh").write_text("#!/bin/sh\nexit 0\n")
    elif tamper == "manifest origin":
        # Claiming to come from the build HEAD does not make a payload pinned.
        manifest = payload / "APPLIANCE_PAYLOAD"
        manifest.write_text(manifest.read_text().replace(PAYLOAD_ORIGIN, head))
    else:
        (tmp_path / "identity.pin").write_text("d4.4.1-test  " + "e" * 64 + "\n")
    verdict, _, detail = _run_payload_source_row(tmp_path, payload, repo)
    assert verdict == "FAIL"
    assert "is unanchored: payload identity" in detail


def test_an_unpinned_payload_stays_held_to_the_build_head(tmp_path: Path):
    repo, head = _build_repo(tmp_path)
    assert _run_payload_source_row(tmp_path, _payload(tmp_path, head, pinned=False), repo) == (
        "PASS", PAYLOAD_ROW, head)


def test_an_unpinned_payload_from_another_commit_fails(tmp_path: Path):
    repo, head = _build_repo(tmp_path)
    assert _run_payload_source_row(tmp_path, _payload(tmp_path, pinned=False), repo) == (
        "FAIL", PAYLOAD_ROW, f"got '{PAYLOAD_ORIGIN}', expected '{head}'")


# ── D4.5.2a-3: Wi-Fi provisioning is runtime-only, in every profile ──


@pytest.mark.parametrize("profile", ["prepared", "payload", "firstboot"])
@pytest.mark.parametrize("relpath", [
    "boot/firmware/nodegarden-wifi-provision",
    "boot/firmware/nodegarden-wifi-provision.partial",
    "boot/firmware/._nodegarden-wifi-provision",
    "boot/firmware/._nodegarden-wifi-provision.partial",
    "etc/NetworkManager/system-connections/nodegarden-wifi.nmconnection",
    "var/lib/nodegarden-appliance/wifi/.nodegarden-wifi.nmconnection.tmp",
    "var/lib/nodegarden-appliance/wifi/country",
])
def test_wifi_provisioning_material_fails_every_profile(tmp_path: Path, profile, relpath):
    root = _fake_rootfs(tmp_path)
    if profile == "firstboot":
        _firstboot_inventory(root)
    target = root / relpath
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("planted by the test\n")
    result = _run_assertions(tmp_path, root, PROFILE_SETUP[profile])
    assert result.returncode != 0, f"{relpath} must not ship in a {profile} image"
    assert "NodeGarden installation state" in result.stderr


@pytest.mark.parametrize("marker", [
    b"",
    b"schema=nodegarden-boot-fat-capability/1\nproduct=nodegarden-appliance\n",
    b"schema=nodegarden-boot-fat-capability/1\nproduct=nodegarden-appliance\n"
    b"provisioning=nodegarden-wifi-provision/2\n",
    b"schema=nodegarden-boot-fat-capability/1\r\nproduct=nodegarden-appliance\r\n"
    b"provisioning=nodegarden-wifi-provision/1\r\n",
    b"schema=nodegarden-boot-fat-capability/1\nproduct=nodegarden-appliance\n"
    b"provisioning=nodegarden-wifi-provision/1\nserial=0001\n",
])
def test_a_first_boot_image_with_an_altered_marker_fails_the_build(tmp_path: Path, marker):
    root = _firstboot_inventory(_fake_rootfs(tmp_path))
    (root / "boot/firmware/nodegarden-boot.id").write_bytes(marker)
    result = _run_assertions(tmp_path, root, PROFILE_SETUP["firstboot"])
    assert result.returncode != 0
    assert "boot-FAT capability marker" in result.stdout + result.stderr


def test_a_first_boot_image_with_a_symlinked_marker_fails_the_build(tmp_path: Path):
    root = _firstboot_inventory(_fake_rootfs(tmp_path))
    real = root / "boot/firmware/elsewhere.id"
    (root / "boot/firmware/nodegarden-boot.id").rename(real)
    (root / "boot/firmware/nodegarden-boot.id").symlink_to(real.name)
    result = _run_assertions(tmp_path, root, PROFILE_SETUP["firstboot"])
    assert result.returncode != 0


def test_the_builder_installs_the_wifi_owner_from_canonical_source():
    code = _uncommented_lines(STAGES)
    assert 'local wifi_source="${APPLIANCE_DIR}/wifi"' in code
    assert 'local codec_source="${APPLIANCE_DIR}/provisioning/wifi_provision.py"' in code
    assert 'install -o 0 -g 0 -m 0644 "${wifi_source}/wifi_owner.py" "${library_root}/wifi/wifi_owner.py"' in code
    assert 'install -o 0 -g 0 -m 0644 "$codec_source" "${library_root}/provisioning/wifi_provision.py"' in code
    assert 'ln -s "/usr/lib/systemd/system/${unit}" "${nm_wants}/${unit}"' in code
    assert 'local nm_wants="${etc_units}/NetworkManager.service.wants"' in code
    assert 'install -d -o 0 -g 0 -m 0700 "$nm_connections"' in code
    # NetworkManager's start gate (§16.2 S7): a vendor drop-in from source.
    assert 'local nm_dropins="${unit_root}/NetworkManager.service.d"' in code
    assert 'local nm_gate=nodegarden-wifi-gate.conf' in code
    assert 'install -d -o 0 -g 0 -m 0755 "$nm_dropins"' in code
    assert 'install -o 0 -g 0 -m 0644 "${wifi_source}/${nm_gate}" "${nm_dropins}/${nm_gate}"' in code
    # §16.2.4: systemd-rfkill's ExecStartPre= drop-in; no unit of its own.
    assert 'local rfkill_dropins="${unit_root}/systemd-rfkill.service.d"' in code
    assert 'local rfkill_saved_dropin=nodegarden-wifi-rfkill-saved.conf' in code
    assert 'install -d -o 0 -g 0 -m 0755 "$rfkill_dropins"' in code
    assert ('install -o 0 -g 0 -m 0644 "${wifi_source}/${rfkill_saved_dropin}" '
            '"${rfkill_dropins}/${rfkill_saved_dropin}"') in code
    assert "nodegarden-wifi-rfkill-saved.service" not in code
    assert not re.search(r"ln -s[^\n]*(rfkill_saved|nodegarden-wifi-rfkill-saved)", code)
    # The install stage never creates Wi-Fi state, a profile, an artifact or
    # a marker (the assertion stage names those paths only to refuse them).
    install = re.search(r"^stage_install_firstboot\(\) \{\n.*?^\}\n", STAGES.read_text(), re.S | re.M)
    assert install is not None
    body = _uncommented_text(install.group(0))
    # D4.5.2a-4: the capability marker, byte for byte from its one source.
    assert 'local boot_marker_source="${APPLIANCE_DIR}/provisioning/nodegarden-boot.id"' in code
    assert 'cp -- "$boot_marker_source" "$boot_marker"' in code
    assert 'cmp -s -- "$boot_marker_source" "$boot_marker" || app_fail' in code
    # Radio state is a boot-time fact (§16.2.4, §16.3 I1), never baked: no
    # rfkill operation, saved rfkill state or kernel default is written here.
    for forbidden in ("nodegarden-wifi.nmconnection", "WirelessEnabled",
                      "/var/lib/nodegarden-appliance", "rfkill block", "rfkill unblock",
                      "/var/lib/systemd/rfkill", "default_state", "modprobe",
                      "iw reg", "nodegarden-wifi-provision"):
        assert forbidden not in body, forbidden


def test_the_qualifier_binds_the_wifi_owner_to_canonical_source_hashes():
    q = _uncommented_lines(QUALIFIER)
    for installed, source in (
        ("${D452_LIB}/wifi/wifi_owner.py", "${SCRIPT_DIR}/wifi/wifi_owner.py"),
        ("${D452_LIB}/provisioning/wifi_provision.py", "${SCRIPT_DIR}/provisioning/wifi_provision.py"),
        ("${D452_UNITS}/nodegarden-wifi-import.service", "${SCRIPT_DIR}/wifi/nodegarden-wifi-import.service"),
        ("${D452_UNITS}/nodegarden-wifi-radio.service", "${SCRIPT_DIR}/wifi/nodegarden-wifi-radio.service"),
        ("${D452_UNITS}/NetworkManager.service.d/nodegarden-wifi-gate.conf",
         "${SCRIPT_DIR}/wifi/nodegarden-wifi-gate.conf"),
        ("${D452_UNITS}/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf",
         "${SCRIPT_DIR}/wifi/nodegarden-wifi-rfkill-saved.conf"),
    ):
        assert f'"{installed}|{source}"' in q, installed
    # §16.2.4: nothing else may reset, precede or replace systemd-rfkill's
    # ExecStartPre=, and the merged unit verifies statically.
    assert "nodegarden-wifi-rfkill-saved.service" not in q
    # Its failure fails systemd-rfkill only: nothing hard-depends on it and it
    # carries no failure action.
    assert 'q_true "no unit hard-depends on systemd-rfkill"' in q
    assert "(Requires|Requisite|BindsTo|PartOf|Upholds|PropagatesStopTo|OnSuccess|OnFailure)=.*systemd-rfkill" in q
    assert "-path '*.requires/systemd-rfkill.*' -o -path '*.upholds/systemd-rfkill.*'" in q
    assert 'q_true "systemd-rfkill carries no failure action"' in q
    assert "(FailureAction|SuccessAction|StartLimitAction|OnFailure|OnSuccess)=" in q
    assert 'q_expect "systemd-rfkill\'s only drop-in is NodeGarden\'s"' in q
    assert '"${ROOT_MNT}/etc/systemd/system/systemd-rfkill.service.d"' in q
    assert '"${ROOT_MNT}/usr/lib/systemd/system/systemd-rfkill.service.d"' in q
    assert ('q_absent "D4.5.2 systemd-rfkill drop-in" '
            "/usr/lib/systemd/system/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf") in q
    assert 'sha256sum "${ROOT_MNT}${d452_installed}"' in q
    assert "nodegarden-wifi-import.service nodegarden-wifi-radio.service" in q
    assert '"NetworkManager.service.wants/nodegarden-wifi-radio.service"' in q
    assert 'q_absent "D4.5.2a-3 Wi-Fi owner" /usr/lib/nodegarden-appliance/wifi' in q
    assert ('q_absent "D4.5.2a-3 NetworkManager start gate" '
            "/usr/lib/systemd/system/NetworkManager.service.d/nodegarden-wifi-gate.conf") in q
    # D4.5.2a-4: the marker, by content, and a clean distributable FAT.
    assert 'q_expect "boot-FAT capability marker matches its canonical source"' in q
    assert 'sha256sum "${SCRIPT_DIR}/provisioning/nodegarden-boot.id"' in q
    assert 'q_absent "D4.5.2a-4 boot-FAT capability marker" "${BOOT_REL}/nodegarden-boot.id"' in q
    assert 'q_absent "no Wi-Fi provisioning material on the boot FAT" "${BOOT_REL}/${d452_fat_name}"' in q
    for name in ("nodegarden-wifi-provision", "nodegarden-wifi-provision.partial",
                 "._nodegarden-wifi-provision", "._nodegarden-wifi-provision.partial"):
        assert name in q
    # The keyfile's directory is root-only in the qualified image (§15).
    assert 'q_true "/etc/NetworkManager/system-connections is a root-owned 0700 directory"' in q
    assert '= 0:0:700 ]' in q


def _uncommented_text(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
