"""The artifact a clean install flashes with.

Before this, a fresh NodeGarden could not flash anything. The firmware store
started empty, so /api/flash offered no firmware, and the only way to get one
was to install PlatformIO and build it — which is not a step a normal user
takes, and not one the product should contain.

These tests pin the two halves of the fix: the release the hub ships is
described honestly by its own manifest, and adopting it never overwrites an
artifact somebody chose on purpose.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from nodegarden.flash.release import (
    BundledReleaseError,
    load_bundled_release,
    seed_firmware_store,
)
from nodegarden.ota.firmware_store import FirmwareStore

REPO_ROOT = Path(__file__).resolve().parents[2]
SHIPPED_TARGETS = REPO_ROOT / "hub" / "firmware_targets"

APP = b"\xe9" + b"released-application-bytes" * 64


def _release(root: Path, target="esp32", payload=APP, **overrides):
    """Write a bundled release the way export_release.py does."""
    directory = root / target / "release"
    directory.mkdir(parents=True)
    (directory / "firmware.bin").write_bytes(payload)
    manifest = {
        "schema_version": 1,
        "firmware_target": target,
        "version": "0.1.0",
        "build_hash": "abc1234",
        "sha256": hashlib.sha256(payload).hexdigest(),
        "file_size": len(payload),
        "git_dirty": False,
        "pio_environment": "esp32-node-release",
        # Credential provenance. A release is compiled against the tracked
        # example placeholders; the hub refuses to adopt anything else.
        # See tests/test_release_security.py and
        # docs/RELEASE_SECURITY_CONTRACT.md.
        "secret_source": "example",
        "file": "firmware.bin",
    }
    manifest.update(overrides)
    (directory / "firmware.json").write_text(json.dumps(manifest))
    return directory


# ── Loading ────────────────────────────────────────────────────

def test_a_release_describes_its_own_bytes(tmp_path):
    _release(tmp_path)
    release = load_bundled_release("esp32", root=tmp_path)

    assert release is not None
    assert release.version == "0.1.0"
    assert release.build_hash == "abc1234"
    assert release.file_size == len(APP)
    assert release.sha256 == hashlib.sha256(APP).hexdigest()


def test_no_release_is_not_an_error(tmp_path):
    """A source checkout that never built firmware still starts."""
    assert load_bundled_release("esp32", root=tmp_path) is None


def test_a_release_that_does_not_match_its_manifest_is_refused(tmp_path):
    directory = _release(tmp_path)
    (directory / "firmware.bin").write_bytes(b"\xe9" + b"different" * 100)

    with pytest.raises(BundledReleaseError) as exc:
        load_bundled_release("esp32", root=tmp_path)
    assert "checksum" in str(exc.value)


def test_a_release_built_for_another_target_is_refused(tmp_path):
    _release(tmp_path, firmware_target="esp32s3")
    with pytest.raises(BundledReleaseError) as exc:
        load_bundled_release("esp32", root=tmp_path)
    assert "esp32s3" in str(exc.value)


def test_a_half_present_release_is_refused(tmp_path):
    directory = _release(tmp_path)
    (directory / "firmware.json").unlink()
    with pytest.raises(BundledReleaseError):
        load_bundled_release("esp32", root=tmp_path)


def test_an_unknown_schema_is_refused(tmp_path):
    _release(tmp_path, schema_version=99)
    with pytest.raises(BundledReleaseError):
        load_bundled_release("esp32", root=tmp_path)


# ── Seeding precedence (§7) ────────────────────────────────────

def test_an_empty_store_adopts_the_release(tmp_path):
    _release(tmp_path)
    store = FirmwareStore(str(tmp_path / "store"))
    assert not store.has_firmware()

    manifest = seed_firmware_store(store, "esp32", root=tmp_path)

    assert manifest is not None
    assert store.has_firmware()
    assert store.get_manifest()["version"] == "0.1.0"
    assert store.get_manifest()["build_hash"] == "abc1234"
    assert Path(store.binary_path).read_bytes() == APP


def test_an_existing_artifact_is_never_overwritten(tmp_path):
    """An operator's own build must survive restarts and image rebuilds."""
    _release(tmp_path)
    store = FirmwareStore(str(tmp_path / "store"))
    operator_build = b"\xe9" + b"operator-chosen" * 100
    store.store(operator_build, "9.9.9", "operator")

    assert seed_firmware_store(store, "esp32", root=tmp_path) is None
    assert store.get_manifest()["version"] == "9.9.9"
    assert Path(store.binary_path).read_bytes() == operator_build


def test_seeding_is_idempotent_across_restarts(tmp_path):
    _release(tmp_path)
    store = FirmwareStore(str(tmp_path / "store"))

    first = seed_firmware_store(store, "esp32", root=tmp_path)
    uploaded_at = store.get_manifest()["uploaded_at"]
    second = seed_firmware_store(store, "esp32", root=tmp_path)

    assert first is not None and second is None
    assert store.get_manifest()["uploaded_at"] == uploaded_at, (
        "a routine restart must not re-stamp the stored artifact")


def test_a_corrupt_release_leaves_the_store_alone_and_does_not_crash(tmp_path):
    directory = _release(tmp_path)
    (directory / "firmware.bin").write_bytes(b"\xe9corrupt")
    store = FirmwareStore(str(tmp_path / "store"))

    assert seed_firmware_store(store, "esp32", root=tmp_path) is None
    assert not store.has_firmware(), (
        "a release that fails its own checksum must not be adopted")


def test_no_release_leaves_an_empty_store_empty(tmp_path):
    store = FirmwareStore(str(tmp_path / "store"))
    assert seed_firmware_store(store, "esp32", root=tmp_path) is None
    assert not store.has_firmware()


# ── What this checkout actually ships (§9) ─────────────────────

@pytest.mark.skipif(
    not (SHIPPED_TARGETS / "esp32" / "release" / "firmware.json").exists(),
    reason="no firmware release built in this checkout")
def test_the_shipped_release_is_loadable_and_matches_its_manifest():
    """The hard Alpha criterion: this build can flash a node out of the box."""
    release = load_bundled_release("esp32", root=SHIPPED_TARGETS)

    assert release is not None
    assert release.version, "a shipped release must name its version"
    assert release.build_hash, "a shipped release must name its build"
    assert release.file_size > 100_000, (
        "the NodeGarden application is ~1 MB; anything tiny is not it")
    assert release.read()[0] == 0xE9, "must be an ESP32 application image"


@pytest.mark.skipif(
    not (SHIPPED_TARGETS / "esp32" / "release" / "firmware.json").exists(),
    reason="no firmware release built in this checkout")
def test_the_shipped_release_fits_the_target_it_declares():
    from nodegarden.flash.targets import FirmwareTargetRegistry

    release = load_bundled_release("esp32", root=SHIPPED_TARGETS)
    target = FirmwareTargetRegistry(SHIPPED_TARGETS).get(release.target_id)

    assert release.file_size <= target.app_partition.size, (
        "the shipped release must fit the partition it is flashed into")
