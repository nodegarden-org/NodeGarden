"""Factory flash bundle — target model, manifest, plan, three-executor parity.

The bug this file locks down: flashing erased the whole chip and then wrote
only the application and the NVS image. An erased ESP32 has no bootloader, no
partition table and no otadata, so that node never booted. A factory flash is
complete or it is nothing:

    erase entire chip
    + write the target's canonical manifest
    + write this device's nvs
    = bootable NodeGarden node

Nothing here needs an ESP32 attached. The invariants are about which bytes go
to which offsets, which is decided entirely on the hub.

Secret hygiene: provisioning images are compared as booleans and digests, so a
failure never prints credential material.
"""

import csv
import hashlib
import io
import json
import shutil
import sqlite3
import zipfile
from pathlib import Path

import pytest
from fastapi import FastAPI

import nodegarden.flash.api as flash_api
from nodegarden.api.deps import get_db
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.flash.api import router as flash_router
from nodegarden.flash.nvs_image import NVS_PARTITION_OFFSET, NVS_PARTITION_SIZE
from nodegarden.flash.package import build_download_package
from nodegarden.flash.plan import (
    FlashPlanError,
    build_flash_plan,
    plan_identity,
)
from nodegarden.flash.targets import (
    REQUIRED_ROLES,
    ROLE_APPLICATION,
    ROLE_BOOTLOADER,
    ROLE_NVS,
    ROLE_OTA_DATA,
    ROLE_PARTITION_TABLE,
    FirmwareTarget,
    FirmwareTargetError,
    FirmwareTargetRegistry,
    load_target,
    resolve_board_firmware_target,
)
from nodegarden.init import migrate
from nodegarden.init.credentials import bootstrap_credentials
from nodegarden.init.seed import BOARD_PROFILES, run_seed
from test_journal_api import ASGITestClient
from test_nvs_provisioning import (
    _StubFirmwareStore,
    _post_binary,
    requires_mosquitto_passwd,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PARTITIONS_CSV = REPO_ROOT / "firmware" / "partitions.csv"
PLATFORMIO_INI = REPO_ROOT / "firmware" / "platformio.ini"
BUNDLED_TARGETS = Path(__file__).resolve().parents[1] / "firmware_targets"

TARGET_ID = "esp32"
BOARD_PROFILE_ID = "bp_devkit38"

# Every role a classic-ESP32 node needs on a chip erased to factory state.
# Losing any one of them is the defect this file exists for.
FACTORY_ROLES = {
    ROLE_BOOTLOADER,
    ROLE_PARTITION_TABLE,
    ROLE_OTA_DATA,
    ROLE_APPLICATION,
    ROLE_NVS,
}


# ── Fixtures ───────────────────────────────────────────────────


@pytest.fixture
def registry() -> FirmwareTargetRegistry:
    return FirmwareTargetRegistry()


@pytest.fixture
def target(registry) -> FirmwareTarget:
    return registry.get(TARGET_ID)


@pytest.fixture
def store(tmp_path) -> _StubFirmwareStore:
    return _StubFirmwareStore(tmp_path / "firmware.bin")


def _bootstrapped_db(tmp_path: Path) -> str:
    db_path = str(tmp_path / "flash.db")
    migrate.run_migrations(db_path)
    run_seed(db_path)
    bootstrap_credentials(db_path)
    return db_path


def _app(db: SQLiteManager, tmp_path: Path) -> FastAPI:
    app = FastAPI()
    app.include_router(flash_router)
    app.dependency_overrides[get_db] = lambda: db
    app.state.firmware_store = _StubFirmwareStore(tmp_path / "firmware.bin")
    app.state.settings = {}
    return app


def _get_binary(client, path: str):
    """GET returning (status, lowercased headers, raw bytes).

    ASGITestClient decodes bodies as UTF-8; flash artifacts are binary.
    """
    from urllib.error import HTTPError
    from urllib.request import urlopen

    try:
        with urlopen(f"http://127.0.0.1:{client.port}{path}", timeout=30) as response:
            headers = {k.lower(): v for k, v in response.headers.items()}
            return response.status, headers, response.read()
    except HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def _nvs_payload() -> dict:
    return {
        "board_profile_id": BOARD_PROFILE_ID,
        "wifi_ssid": "test-ssid",
        "wifi_password": "test-wifi-pw",
    }


def _plan(target, store, **kwargs):
    return build_flash_plan(
        target=target,
        firmware_store=store,
        nvs_image=bytes(NVS_PARTITION_SIZE),
        **kwargs,
    )


def _mutable_bundle(tmp_path: Path) -> Path:
    """A writable copy of the released bundle, for damage tests."""
    root = tmp_path / "targets"
    shutil.copytree(BUNDLED_TARGETS, root)
    return root


def _rewrite_manifest(root: Path, mutate) -> None:
    path = root / TARGET_ID / "target.json"
    manifest = json.loads(path.read_text())
    mutate(manifest)
    path.write_text(json.dumps(manifest, indent=2) + "\n")


_PT_TYPES = {"app": 0x00, "data": 0x01}
_PT_SUBTYPES = {"factory": 0x00, "ota_0": 0x10, "ota_1": 0x11, "test": 0x20,
                "ota": 0x00, "phy": 0x01, "nvs": 0x02, "coredump": 0x03,
                "nvs_keys": 0x04, "spiffs": 0x82}


def _partition_table_bin(partitions) -> bytes:
    """gen_esp32part's output for these entries: 32-byte entries, the MD5
    entry, then 0xFF up to the 0xC00-byte table."""
    import struct
    body = b"".join(
        struct.pack("<HBBII", 0x50AA, _PT_TYPES[p["type"]], _PT_SUBTYPES[p["subtype"]],
                    p["offset"], p["size"]) + p["name"].encode().ljust(16, b"\0")
        + struct.pack("<I", 0)
        for p in partitions)
    body += struct.pack("<H", 0xEBEB) + b"\xff" * 14 + hashlib.md5(body).digest()
    return body.ljust(0xC00, b"\xff")


def _rewrite_layout(root: Path, mutate, *, binary_too: bool = True) -> None:
    """Change the manifest, then (binary_too) rebuild partition-table.bin from
    its partitions so the two agree again, as export_release.py would."""
    _rewrite_manifest(root, mutate)
    if not binary_too:
        return
    path = root / TARGET_ID / "target.json"
    manifest = json.loads(path.read_text())
    blob = _partition_table_bin(manifest["partitions"])
    (root / TARGET_ID / "partition-table.bin").write_bytes(blob)
    for artifact in manifest["artifacts"]:
        if artifact["role"] == ROLE_PARTITION_TABLE:
            artifact["size"] = len(blob)
            artifact["sha256"] = hashlib.sha256(blob).hexdigest()
    path.write_text(json.dumps(manifest, indent=2) + "\n")


# ── Artifact discovery (§37) ───────────────────────────────────


def test_released_bundle_is_installed(registry):
    """The hub ships a target bundle; it does not build firmware at runtime."""
    assert TARGET_ID in registry.target_ids(), (
        f"no released firmware target bundle at {registry.root} — a Pi hub "
        "cannot compile firmware, so the artifacts must ship with it"
    )


def test_export_script_does_not_declare_the_bundle_as_a_build_target():
    """The released bundle must survive a clean and a debug build.

    SCons deletes a declared file target before running its action, so
    exporting through env.Command let `pio run -t clean` — and any build of an
    env that inherits the script but skips the export — wipe the bundle the
    hub flashes from. A phony alias has no file to delete.
    """
    script = (REPO_ROOT / "firmware" / "scripts" / "export_release.py").read_text()
    assert "env.Alias(" in script, "the export must hang off a phony alias"
    assert "env.Command(" not in script, (
        "declaring the bundle as a SCons file target lets clean delete it"
    )


def test_target_resolves_every_required_artifact(target):
    roles = [artifact.role for artifact in target.artifacts]
    for role in REQUIRED_ROLES:
        assert role in roles, f"target '{TARGET_ID}' is missing role '{role}'"
    assert len(roles) == len(set(roles)), f"duplicate artifact roles: {roles}"


def test_bundled_artifact_bytes_are_present_and_checksummed(target):
    """Every bundled artifact exists on disk and matches its manifest entry."""
    for artifact in target.artifacts:
        if not artifact.is_bundled:
            continue
        path = Path(artifact.path)
        assert path.is_file(), f"{artifact.role}: {artifact.filename} missing"
        assert path.stat().st_size == artifact.size
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == artifact.sha256, (
            f"{artifact.role} artifact does not match its manifest checksum"
        )


def test_offsets_are_plausible_and_ordered(target):
    offsets = [artifact.offset for artifact in target.artifacts]
    assert offsets == sorted(offsets), "artifacts must be ordered by offset"
    assert all(offset >= 0 for offset in offsets)
    assert len(offsets) == len(set(offsets)), "two artifacts share an offset"


def test_application_artifact_is_identifiable(target):
    """The app is the OTA unit: declared by the target, supplied by the store."""
    app = target.artifact(ROLE_APPLICATION)
    assert app.source == "firmware_store", (
        "the application must come from the firmware store, so there is one "
        "authority for which application is current"
    )
    assert app.filename is None, "the app has no bundled file; the store holds it"
    assert target.app_partition.offset == app.offset


def test_bundle_carries_no_application_bytes():
    """Factory bundle and OTA artifact stay conceptually separate."""
    shipped = {p.name for p in (BUNDLED_TARGETS / TARGET_ID).iterdir()}
    assert "firmware.bin" not in shipped, (
        "the application is the OTA unit and lives in the firmware store; "
        "shipping a second copy here would create a rival authority"
    )


# ── Build authority (§29) ──────────────────────────────────────


def test_manifest_names_the_platformio_environment_it_came_from(target):
    """The target is coupled to a real build env, not to a string heuristic.

    That env is the distributable release env specifically. A factory bundle
    and the application it pairs with are released together, and only
    esp32-node-release may export either — a development build exports
    nothing. See docs/RELEASE_SECURITY_CONTRACT.md.
    """
    assert target.pio_environment == "esp32-node-release"
    assert f"[env:{target.pio_environment}]" in PLATFORMIO_INI.read_text(), (
        f"target '{TARGET_ID}' claims to be built by PlatformIO env "
        f"'{target.pio_environment}', which does not exist"
    )


def test_manifest_records_the_mcu_family(target):
    assert target.mcu_family == "esp32"
    assert target.chip == "esp32"


# ── Partition table cross-check (§28, §40) ─────────────────────


def _csv_partitions() -> dict:
    partitions = {}
    with open(PARTITIONS_CSV, newline="") as handle:
        for row in csv.reader(handle):
            if not row or row[0].strip().startswith("#"):
                continue
            name, ptype, subtype, offset, size = (c.strip() for c in row[:5])
            partitions[name] = {
                "type": ptype, "subtype": subtype,
                "offset": int(offset, 16), "size": int(size, 16),
            }
    return partitions


def test_manifest_partitions_match_the_firmware_partition_csv(target):
    """The built table and firmware/partitions.csv may never drift apart."""
    expected = _csv_partitions()
    actual = {p.name: p for p in target.partitions}
    assert set(actual) == set(expected), (
        f"partition names differ: manifest {sorted(actual)} vs "
        f"csv {sorted(expected)}"
    )
    for name, csv_entry in expected.items():
        assert actual[name].offset == csv_entry["offset"], f"{name} offset"
        assert actual[name].size == csv_entry["size"], f"{name} size"
        assert actual[name].subtype == csv_entry["subtype"], f"{name} subtype"


def test_nvs_partition_matches_the_provisioning_generator(target):
    """The generated image is sized for exactly this partition."""
    nvs = target.nvs_partition
    assert nvs.offset == NVS_PARTITION_OFFSET
    assert nvs.size == NVS_PARTITION_SIZE


def test_nvs_step_must_fill_the_partition(target, store):
    """A short or oversized provisioning image is refused before any erase."""
    with pytest.raises(FlashPlanError):
        build_flash_plan(target=target, firmware_store=store,
                         nvs_image=bytes(NVS_PARTITION_SIZE - 1))
    with pytest.raises(FlashPlanError):
        build_flash_plan(target=target, firmware_store=store,
                         nvs_image=bytes(NVS_PARTITION_SIZE + 1))


def test_plan_places_nvs_at_the_partition_offset(target, store):
    step = _plan(target, store).step(ROLE_NVS)
    assert step.offset == target.nvs_partition.offset
    assert step.size == target.nvs_partition.size


# ── Manifest completeness (§38) ────────────────────────────────


@pytest.mark.parametrize("role", [ROLE_BOOTLOADER, ROLE_PARTITION_TABLE,
                                  ROLE_OTA_DATA, ROLE_APPLICATION])
def test_manifest_missing_a_required_role_is_rejected(tmp_path, role):
    assert role in REQUIRED_ROLES
    root = _mutable_bundle(tmp_path)
    _rewrite_manifest(root, lambda m: m.__setitem__(
        "artifacts", [a for a in m["artifacts"] if a["role"] != role]))

    with pytest.raises(FirmwareTargetError) as exc:
        load_target(root, TARGET_ID)
    assert role in str(exc.value)


def test_manifest_missing_a_declared_system_artifact_is_rejected(tmp_path):
    """A manifest entry whose file is not shipped must fail at load."""
    root = _mutable_bundle(tmp_path)
    (root / TARGET_ID / "ota_data_initial.bin").unlink()

    with pytest.raises(FirmwareTargetError) as exc:
        load_target(root, TARGET_ID)
    assert "ota_data_initial.bin" in str(exc.value)


def test_truncated_artifact_is_rejected(tmp_path):
    root = _mutable_bundle(tmp_path)
    bootloader = root / TARGET_ID / "bootloader.bin"
    bootloader.write_bytes(bootloader.read_bytes()[:512])

    with pytest.raises(FirmwareTargetError):
        load_target(root, TARGET_ID)


def test_tampered_artifact_is_rejected(tmp_path):
    root = _mutable_bundle(tmp_path)
    path = root / TARGET_ID / "bootloader.bin"
    data = bytearray(path.read_bytes())
    data[-1] ^= 0xFF
    path.write_bytes(bytes(data))

    with pytest.raises(FirmwareTargetError) as exc:
        load_target(root, TARGET_ID)
    assert "checksum" in str(exc.value)


def test_duplicate_role_is_rejected(tmp_path):
    root = _mutable_bundle(tmp_path)

    def _duplicate(manifest):
        first = manifest["artifacts"][0]
        manifest["artifacts"] = manifest["artifacts"] + [dict(first)]

    _rewrite_manifest(root, _duplicate)
    with pytest.raises(FirmwareTargetError) as exc:
        load_target(root, TARGET_ID)
    assert "twice" in str(exc.value)


def test_manifest_disagreeing_with_the_nvs_layout_is_rejected(tmp_path):
    """A partition table the provisioning generator cannot serve is fatal."""
    root = _mutable_bundle(tmp_path)

    def _move_nvs(manifest):
        for partition in manifest["partitions"]:
            if partition["name"] == "nvs":
                partition["size"] = partition["size"] * 2

    _rewrite_manifest(root, _move_nvs)
    with pytest.raises(FirmwareTargetError) as exc:
        load_target(root, TARGET_ID)
    assert "nvs" in str(exc.value)


def test_unknown_manifest_schema_is_rejected(tmp_path):
    root = _mutable_bundle(tmp_path)
    _rewrite_manifest(root, lambda m: m.__setitem__("schema_version", 99))
    with pytest.raises(FirmwareTargetError):
        load_target(root, TARGET_ID)


def test_missing_target_is_rejected(tmp_path):
    with pytest.raises(FirmwareTargetError):
        load_target(tmp_path, "esp32c6")


# ── Application validation (§17) ───────────────────────────────


def test_plan_requires_an_uploaded_application(target):
    class _Empty:
        def has_firmware(self):
            return False

    with pytest.raises(FlashPlanError):
        _plan(target, _Empty())
    with pytest.raises(FlashPlanError):
        _plan(target, None)


def test_plan_rejects_an_application_that_is_not_an_esp_image(target, tmp_path):
    # A consistent, correctly-checksummed artifact that simply is not an ESP32
    # image: integrity passing is precisely what makes this test about the
    # magic-byte check rather than about the hash.
    store = _StubFirmwareStore(
        tmp_path / "bogus.bin", payload=b"\x00not-an-esp-image" * 8,
        version="1.0.0", build_hash="abc1234")

    with pytest.raises(FlashPlanError) as exc:
        _plan(target, store)
    assert "valid ESP32" in str(exc.value)


def test_plan_rejects_an_application_larger_than_its_partition(target, tmp_path):
    store = _StubFirmwareStore(
        tmp_path / "huge.bin",
        payload=b"\xe9" + b"\x00" * target.app_partition.size,
        version="1.0.0", build_hash="abc1234")

    with pytest.raises(FlashPlanError) as exc:
        _plan(target, store)
    assert "does not fit" in str(exc.value)


def test_plan_requires_a_known_application_version(target, tmp_path):
    store = _StubFirmwareStore(
        tmp_path / "fw.bin", payload=b"\xe9" + b"payload" * 64,
        version=None, build_hash=None)

    with pytest.raises(FlashPlanError):
        _plan(target, store)


# ── Range overlap (§39) ────────────────────────────────────────


def test_plan_ranges_do_not_overlap(target, store):
    steps = sorted(_plan(target, store).steps, key=lambda s: s.offset)
    for earlier, later in zip(steps, steps[1:]):
        assert earlier.end <= later.offset, (
            f"'{earlier.role}' ({hex(earlier.offset)}..{hex(earlier.end)}) "
            f"overlaps '{later.role}' at {hex(later.offset)}"
        )


def test_overlapping_manifest_is_rejected(tmp_path, store):
    """A layout where two writes collide must never reach a board."""
    root = _mutable_bundle(tmp_path)

    def _collide(manifest):
        for artifact in manifest["artifacts"]:
            if artifact["role"] == ROLE_PARTITION_TABLE:
                # Slide the partition table up into the nvs partition.
                artifact["offset"] = NVS_PARTITION_OFFSET

    _rewrite_manifest(root, _collide)
    # Refused when the bundle loads (R4 F6): the bootloader reads the table
    # at 0x8000 only, so no plan is ever built from this manifest.
    with pytest.raises(FirmwareTargetError) as exc:
        load_target(root, TARGET_ID)
    assert "partition table at 0x9000" in str(exc.value)


def test_plan_stays_inside_the_flash(target, store):
    capacity = target.flash_size_bytes
    assert capacity, "target must declare a parsable flash size"
    for step in _plan(target, store).steps:
        assert step.end <= capacity


# ── Factory completeness regression (§43) ──────────────────────


def test_full_erase_plan_contains_every_boot_artifact(target, store):
    """THE regression test for the shipped defect.

    The old behaviour — erase_flash, then write only the application and the
    NVS image — leaves a chip with no bootloader, no partition table and no
    otadata. It cannot boot. A plan that erases must replace all of it.
    """
    plan = _plan(target, store, erase_before_write=True)
    assert plan.erase_before_write

    assert set(plan.roles) == FACTORY_ROLES, (
        "a full-erase flash plan must write every artifact an erased chip "
        f"needs. Missing: {sorted(FACTORY_ROLES - set(plan.roles))}"
    )
    assert set(plan.roles) != {ROLE_APPLICATION, ROLE_NVS}, (
        "application + nvs alone is exactly the unbootable flash this test "
        "exists to prevent"
    )


def test_bootloader_is_written_at_the_offset_the_rom_loader_reads(target, store):
    """The ROM loader looks for the bootloader at a fixed offset.

    The value comes from PlatformIO's own upload plan via the manifest — this
    test states what would break if that ever changed silently.
    """
    plan = _plan(target, store)
    assert plan.step(ROLE_BOOTLOADER).offset == 0x1000
    assert plan.step(ROLE_PARTITION_TABLE).offset == 0x8000


def test_otadata_is_written_erased_over_the_whole_partition(target, store):
    """This layout has no factory partition, so otadata is always written —
    and written ERASED (issue #48).

    The bootloader then takes its initial-contents path: it tries ota_0 and,
    after loading it, records {seq 1, VALID} itself. PlatformIO's
    boot_app0.bin instead holds a selectable {seq 1, UNDEFINED} record under
    which VALID is never written, so a USB-installed node could never be
    admitted to an OTA baseline. Every NodeGarden path writes the same erased
    partition, over its whole extent.
    """
    assert not [p for p in target.partitions if p.subtype == "factory"]
    step = _plan(target, store).step(ROLE_OTA_DATA)
    part = target.partition("otadata")
    assert (step.offset, step.size) == (part.offset, part.size) == (0xE000, 0x2000)
    assert step.read() == ERASED_OTADATA
    assert step.sha256 == ERASED_OTADATA_SHA256
    assert step.filename == "ota_data_initial.bin"


# The erased otadata partition and the historical seed (issue #48).
ERASED_OTADATA = b"\xff" * 0x2000
ERASED_OTADATA_SHA256 = (
    "7d2c7ac4888bfd75cd5f56e8d61f69595121183afc81556c876732fd3782c62f")
HISTORICAL_SEED = (Path(__file__).resolve().parent / "fixtures" / "otadata"
                   / "boot_app0-seq1-undefined.bin")


def _replace_otadata(root: Path, data: bytes, **fields) -> None:
    (root / TARGET_ID / "ota_data_initial.bin").write_bytes(data)

    def mutate(manifest):
        for artifact in manifest["artifacts"]:
            if artifact["role"] == ROLE_OTA_DATA:
                artifact.update(size=len(data),
                                sha256=hashlib.sha256(data).hexdigest(), **fields)
    _rewrite_manifest(root, mutate)


def test_the_historical_boot_app0_seed_is_refused(tmp_path):
    """A bundle carrying the shipped seed — checksummed and consistent, just
    wrong — must not load: it is exactly the 0.2.0 / 0.2.1 defect."""
    root = _mutable_bundle(tmp_path)
    _replace_otadata(root, HISTORICAL_SEED.read_bytes())
    with pytest.raises(FirmwareTargetError, match="is not erased"):
        load_target(root, TARGET_ID)


def test_one_programmed_byte_in_either_sector_is_refused(tmp_path):
    for position in (0, 0x1000 + 24, 0x1FFF):
        root = _mutable_bundle(tmp_path / str(position))
        data = bytearray(ERASED_OTADATA)
        data[position] = 0x00
        _replace_otadata(root, bytes(data))
        with pytest.raises(FirmwareTargetError, match="is not erased"):
            load_target(root, TARGET_ID)


@pytest.mark.parametrize("data, fields, message", [
    (b"\xff" * 0x1000, {}, "otadata at 0xe000 \\(4096 bytes\\)"),
    (ERASED_OTADATA, {"offset": 0xF000}, "at 0xf000"),
])
def test_initial_otadata_must_cover_exactly_the_partition(tmp_path, data, fields, message):
    root = _mutable_bundle(tmp_path)
    _replace_otadata(root, data, **fields)
    with pytest.raises(FirmwareTargetError, match=message):
        load_target(root, TARGET_ID)


def test_initial_otadata_needs_exactly_one_two_sector_partition(tmp_path):
    # Binary and manifest changed together, so the otadata rule itself is
    # what refuses (a manifest-only change is refused as a contradiction of
    # partition-table.bin: test_manifest_must_match_the_binary_partition_table).
    root = _mutable_bundle(tmp_path / "none")
    _rewrite_layout(root, lambda m: m.__setitem__(
        "partitions", [p for p in m["partitions"] if p["name"] != "otadata"]))
    with pytest.raises(FirmwareTargetError, match="0 otadata partitions"):
        load_target(root, TARGET_ID)

    root = _mutable_bundle(tmp_path / "small")
    _rewrite_layout(root, lambda m: [p.update(size=0x1000) for p in m["partitions"]
                                     if p["name"] == "otadata"])
    with pytest.raises(FirmwareTargetError, match="reads exactly 8192"):
        load_target(root, TARGET_ID)


def test_the_shipped_bundle_loads_with_the_erased_otadata():
    """No fixture in between: the shipped bundle itself is loadable and its
    initial otadata is the erased partition (the bundle mutant's guard)."""
    try:
        target = load_target(BUNDLED_TARGETS, TARGET_ID)
    except FirmwareTargetError as exc:
        pytest.fail(f"the shipped bundle does not load: {exc}")
    artifact = target.artifact(ROLE_OTA_DATA)
    assert Path(artifact.path).read_bytes() == ERASED_OTADATA
    assert (artifact.offset, artifact.size, artifact.sha256) == (0xE000, 0x2000, ERASED_OTADATA_SHA256)


# ── Binary partition table authority (issue #48, R4 F6) ───────


def test_shipped_partition_table_is_what_its_manifest_describes():
    """The test encoder reproduces the shipped binary bit for bit from the
    manifest's partitions, so the F6 fixtures below are realistic tables."""
    manifest = json.loads((BUNDLED_TARGETS / TARGET_ID / "target.json").read_text())
    shipped = (BUNDLED_TARGETS / TARGET_ID / "partition-table.bin").read_bytes()
    assert _partition_table_bin(manifest["partitions"]) == shipped
    from nodegarden.flash import partition_table
    parsed = partition_table.parse(shipped, 4 * 1024 * 1024)
    assert [(e["name"], e["offset"]) for e in parsed] == [
        (p["name"], p["offset"]) for p in manifest["partitions"]]


def test_manifest_must_match_the_binary_partition_table(tmp_path):
    """Codex R4 F6: both JSON otadata offsets (the partition entry and the
    artifact) agree with each other but contradict partition-table.bin."""
    root = _mutable_bundle(tmp_path)

    def _move_otadata(manifest):
        for p in manifest["partitions"]:
            if p["name"] == "otadata":
                p["offset"] = 0xF000
        for a in manifest["artifacts"]:
            if a["role"] == ROLE_OTA_DATA:
                a["offset"] = 0xF000

    _rewrite_layout(root, _move_otadata, binary_too=False)
    with pytest.raises(FirmwareTargetError, match="do not match its partition-table.bin"):
        load_target(root, TARGET_ID)


def test_application_must_be_where_erased_otadata_boots(tmp_path):
    """An app partition is not enough: from erased otadata the bootloader
    loads ota_0 (no factory app), so writing ota_1 would leave a node that
    boots nothing the plan wrote."""
    root = _mutable_bundle(tmp_path)
    _rewrite_manifest(root, lambda m: [a.update(offset=0x150000) for a in m["artifacts"]
                                       if a["role"] == ROLE_APPLICATION])
    with pytest.raises(FirmwareTargetError, match="boots 'app0' at 0x10000"):
        load_target(root, TARGET_ID)


def _flip_entry_byte(blob: bytes) -> bytes:
    """One bit of the first entry's offset: the stored MD5 no longer covers it."""
    return blob[:8] + bytes([blob[8] ^ 0x10]) + blob[9:]


def _drop_md5(blob: bytes) -> bytes:
    """The first two entries only, then the end marker: no MD5 entry."""
    return blob[:0x40] + b"\xff" * (len(blob) - 0x40)


@pytest.mark.parametrize("damage, match", [
    (_flip_entry_byte, "MD5 mismatch"),
    (_drop_md5, "no MD5 entry"),
    (lambda blob: b"\xff" * len(blob), "no MD5 entry"),
])
def test_a_damaged_binary_partition_table_is_refused(tmp_path, damage, match):
    root = _mutable_bundle(tmp_path)
    path = root / TARGET_ID / "partition-table.bin"
    blob = damage(path.read_bytes())
    path.write_bytes(blob)
    _rewrite_manifest(root, lambda m: [a.update(sha256=hashlib.sha256(blob).hexdigest())
                                       for a in m["artifacts"]
                                       if a["role"] == ROLE_PARTITION_TABLE])
    with pytest.raises(FirmwareTargetError, match="not a valid partition table: .*" + match):
        load_target(root, TARGET_ID)


@pytest.mark.parametrize("role, offset, match", [
    (ROLE_BOOTLOADER, 0x0, "is not at 0x1000"),
    (ROLE_PARTITION_TABLE, 0x9000, "partition table at 0x9000"),
])
def test_boot_artifacts_must_be_where_the_rom_and_bootloader_read(tmp_path, role, offset, match):
    root = _mutable_bundle(tmp_path)
    _rewrite_manifest(root, lambda m: [a.update(offset=offset) for a in m["artifacts"]
                                       if a["role"] == role])
    with pytest.raises(FirmwareTargetError, match=match):
        load_target(root, TARGET_ID)


def test_a_consistent_rebuild_of_the_same_layout_still_loads(tmp_path, store):
    """The supported path is unchanged: a manifest and binary that agree (the
    exporter's output) load and plan exactly as the shipped bundle."""
    root = _mutable_bundle(tmp_path)
    _rewrite_layout(root, lambda m: None)
    rebuilt = load_target(root, TARGET_ID)
    shipped = load_target(BUNDLED_TARGETS, TARGET_ID)
    assert [(s.role, s.offset, s.size, s.sha256) for s in _plan(rebuilt, store).steps] == \
        [(s.role, s.offset, s.size, s.sha256) for s in _plan(shipped, store).steps]


def test_hub_direct_and_package_write_the_erased_otadata(target, store, tmp_path):
    """The actual bytes two executors take from the plan (Web Serial: below,
    with the API)."""
    from nodegarden.flash.executor import FlashWorker
    from nodegarden.flash.session import FlashSession, FlashSessionStore

    plan = _plan(target, store, erase_before_write=True)
    worker = FlashWorker(
        FlashSession(session_id="fs_otadata", port="/dev/ttyUSB9",
                     board_profile_id="bp_devkit30",
                     firmware_target=target.target_id),
        plan, FlashSessionStore())
    workdir = tmp_path / "stage"
    workdir.mkdir()
    job = json.loads(Path(worker._stage(str(workdir))).read_text())
    staged = next(s for s in job["steps"] if s["role"] == ROLE_OTA_DATA)
    assert staged["offset"] == 0xE000
    assert Path(staged["path"]).read_bytes() == ERASED_OTADATA

    package = build_download_package(plan, board_profile_id=BOARD_PROFILE_ID)
    with zipfile.ZipFile(io.BytesIO(package)) as zf:
        document = json.loads(zf.read("flash-plan.json"))
        entry = next(s for s in document["steps"] if s["role"] == ROLE_OTA_DATA)
        assert (entry["file"], entry["offset"], entry["size"]) == \
            ("ota_data_initial.bin", 0xE000, 0x2000)
        assert zf.read(entry["file"]) == ERASED_OTADATA
        assert "boot_app0.bin" not in zf.namelist()


def _simulate_install(flash: bytearray, plan) -> None:
    """esptool / esptool-js semantics: an optional whole-chip erase, then for
    every file the 4 KiB sectors it covers are erased and programmed."""
    if plan.erase_before_write:
        flash[:] = b"\xff" * len(flash)
    for step in plan.steps:
        data = step.read()
        start = step.offset - step.offset % 0x1000
        end = -(-(step.offset + len(data)) // 0x1000) * 0x1000
        flash[start:end] = b"\xff" * (end - start)
        flash[step.offset:step.offset + len(data)] = data


@pytest.mark.parametrize("erase", [True, False])
@pytest.mark.parametrize("previous", ["historical_seed", "ota_1_valid", "pending_trial"])
def test_a_reinstall_establishes_erased_otadata_over_any_previous_records(
        target, store, erase, previous):
    """Guided reinstall and full install use the same plan. Whatever a
    previous install or OTA left in otadata, the installed partition is the
    erased one — with or without the whole-chip erase — and the pinned
    bootloader model then predicts ota_0 / VALID (simulation, not hardware)."""
    import runpy
    otadata = runpy.run_path(str(REPO_ROOT / "firmware" / "scripts" / "otadata.py"))
    records = {"historical_seed": None,
               "ota_1_valid": [(1, "valid"), (2, "valid")],
               "pending_trial": [(1, "valid"), (2, "pending_verify")]}[previous]
    old = HISTORICAL_SEED.read_bytes() if records is None else otadata["build"](records)
    flash = bytearray(b"\x5a" * 0x400000)
    flash[0xE000:0x10000] = old

    _simulate_install(flash, _plan(target, store, erase_before_write=erase))

    assert bytes(flash[0xE000:0x10000]) == ERASED_OTADATA
    nxt = otadata["decode"](bytes(flash[0xE000:0x10000]))["next_boot"]
    assert (nxt["slot"], nxt["initial_contents"]) == ("ota_0", True)
    assert nxt["after_load_writes"] == {"sector": 0, "seq": 1, "state": "valid"}


def test_hub_direct_writes_every_plan_step(target, store, tmp_path):
    """The executor stages the whole plan, at the plan's own offsets.

    Behavioural, not structural: the job the worker hands the flashing tool is
    inspected directly, so this stays true however the staging code is
    written — and would still catch an executor that quietly wrote a subset.
    """
    from nodegarden.flash.executor import FlashWorker
    from nodegarden.flash.session import FlashSession, FlashSessionStore

    plan = _plan(target, store, erase_before_write=True)
    session = FlashSession(
        session_id="fs_test", port="/dev/ttyUSB9",
        board_profile_id="bp_devkit30", firmware_target=target.target_id)
    worker = FlashWorker(session, plan, FlashSessionStore())

    workdir = tmp_path / "stage"
    workdir.mkdir()
    job_path = worker._stage(str(workdir))
    job = json.loads(Path(job_path).read_text())

    staged = {(s["role"], s["offset"]) for s in job["steps"]}
    expected = {(s.role, s.offset) for s in plan.steps}
    assert staged == expected, (
        "hub-direct must write every step of the plan, not a chosen subset")

    # Erasing is the plan's decision, and the bytes staged are the plan's own.
    assert job["erase_before_write"] is plan.erase_before_write
    for step in plan.steps:
        entry = next(e for e in job["steps"] if e["role"] == step.role)
        assert Path(entry["path"]).read_bytes() == step.read()


# ── Artifact-role semantics (issue #48, R4c F6) ───────────────


def test_the_provisioning_partition_must_be_data_nvs(tmp_path):
    """Codex R4b: a self-consistent manifest and binary describing the
    partition named nvs as data/phy loaded, and the provisioning image would
    have been written where the NVS library never looks."""
    root = _mutable_bundle(tmp_path)

    def phy(m):
        next(p for p in m["partitions"] if p["name"] == "nvs")["subtype"] = "phy"

    _rewrite_layout(root, phy)
    with pytest.raises(FirmwareTargetError, match="data/nvs"):
        load_target(root, TARGET_ID)


def _bundled_application(m, root):
    blob = b"\xff" * 8192  # Codex R4b: an all-erased "application" from the bundle
    (root / TARGET_ID / "application.bin").write_bytes(blob)
    app = next(a for a in m["artifacts"] if a["role"] == ROLE_APPLICATION)
    app.update(source="bundle", file="application.bin", size=len(blob), sha256=hashlib.sha256(blob).hexdigest())


def test_the_application_must_come_from_the_firmware_store(tmp_path):
    root = _mutable_bundle(tmp_path)
    _rewrite_manifest(root, lambda m: _bundled_application(m, root))
    with pytest.raises(FirmwareTargetError, match="must come from 'firmware_store'"):
        load_target(root, TARGET_ID)


@pytest.mark.parametrize("role, source", [(ROLE_BOOTLOADER, "firmware_store"), (ROLE_OTA_DATA, "firmware_store")])
def test_release_artifacts_must_ship_in_the_bundle(tmp_path, role, source):
    root = _mutable_bundle(tmp_path)

    def move(m):
        next(a for a in m["artifacts"] if a["role"] == role)["source"] = source

    _rewrite_manifest(root, move)
    with pytest.raises(FirmwareTargetError):
        load_target(root, TARGET_ID)


@pytest.mark.parametrize("role", [ROLE_NVS, "extra"])
def test_a_role_no_plan_writes_is_refused(tmp_path, role):
    root = _mutable_bundle(tmp_path)

    def add(m):
        m["artifacts"].append({"role": role, "file": "ota_data_initial.bin", "offset": 0x300000, "source": "bundle"})

    _rewrite_manifest(root, add)
    with pytest.raises(FirmwareTargetError, match="which no flash plan writes"):
        load_target(root, TARGET_ID)


def test_the_plan_builder_never_takes_the_application_from_a_bundle(target, tmp_path):
    """Codex R4b: build_flash_plan dispatched on the artifact's source, so a
    target carrying a bundled application produced an all-erased application
    step without ever calling the firmware store (its admission skipped)."""
    import dataclasses
    blob = tmp_path / "application.bin"
    blob.write_bytes(b"\xff" * 8192)
    bundled = tuple(
        dataclasses.replace(a, source="bundle", path=str(blob), filename="application.bin", size=8192,
                            sha256=hashlib.sha256(b"\xff" * 8192).hexdigest())
        if a.role == ROLE_APPLICATION else a for a in target.artifacts)
    forged = dataclasses.replace(target, artifacts=bundled)

    class Store(_StubFirmwareStore):
        reads = 0

        def read_for_flash(self):
            Store.reads += 1
            return super().read_for_flash()

    with pytest.raises(FlashPlanError, match="cannot come from 'bundle'"):
        _plan(forged, Store(tmp_path / "firmware.bin"))
    assert _plan(target, Store(tmp_path / "firmware2.bin")).step(ROLE_APPLICATION).size > 0
    assert Store.reads == 1, "the supported target's application goes through the store's admission"


# ── Board profile → firmware target (§41) ──────────────────────


def test_every_seeded_board_profile_maps_to_exactly_one_target(tmp_path):
    db_path = str(tmp_path / "profiles.db")
    migrate.run_migrations(db_path)
    run_seed(db_path)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT board_profile_id, firmware_target FROM board_profiles"
        ).fetchall()
        assert rows, "no board profiles seeded"
        for row in rows:
            assert row["firmware_target"], (
                f"board profile '{row['board_profile_id']}' has no firmware "
                "target and could not be flashed"
            )
            resolved = resolve_board_firmware_target(conn, row["board_profile_id"])
            assert resolved == row["firmware_target"]
            assert resolved == TARGET_ID
    finally:
        conn.close()


def test_seed_states_a_firmware_target_for_every_profile():
    """No profile may inherit a target by default — a wrong MCU family bricks."""
    for profile in BOARD_PROFILES:
        assert profile.get("firmware_target"), (
            f"{profile['board_profile_id']} must state its firmware target "
            "explicitly, never inherit one"
        )


def test_an_unmapped_board_profile_cannot_be_flashed(tmp_path):
    db_path = str(tmp_path / "unmapped.db")
    migrate.run_migrations(db_path)
    run_seed(db_path)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(
            "UPDATE board_profiles SET firmware_target = NULL "
            "WHERE board_profile_id = ?", (BOARD_PROFILE_ID,))
        with pytest.raises(FirmwareTargetError):
            resolve_board_firmware_target(conn, BOARD_PROFILE_ID)
        with pytest.raises(FirmwareTargetError):
            resolve_board_firmware_target(conn, "bp_does_not_exist")
    finally:
        conn.close()


def test_target_is_never_guessed_from_a_name(tmp_path):
    """Resolution reads the column; it does not pattern-match identifiers."""
    db_path = str(tmp_path / "renamed.db")
    migrate.run_migrations(db_path)
    run_seed(db_path)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(
            "UPDATE board_profiles SET display_name = 'ESP32-C6 Something', "
            "firmware_target = 'esp32' WHERE board_profile_id = ?",
            (BOARD_PROFILE_ID,))
        assert resolve_board_firmware_target(conn, BOARD_PROFILE_ID) == "esp32"
    finally:
        conn.close()


# ── Three-executor equivalence (§25, §42) ──────────────────────


@requires_mosquitto_passwd
def test_three_flash_paths_produce_the_same_node_state(tmp_path):
    """Hub-direct, Web Serial and the download package agree exactly.

    Same roles, same offsets, same bytes. Only the medium differs.
    """
    db_path = _bootstrapped_db(tmp_path)
    app = _app(SQLiteManager(db_path), tmp_path)

    # Path A — hub-direct: the plan its worker executes.
    class _Request:
        def __init__(self, application):
            self.app = application

    hub_plan = flash_api._build_plan(
        _Request(app),
        SQLiteManager(db_path),
        flash_api.NvsImageRequest(**_nvs_payload()),
    )
    hub_identity = plan_identity(hub_plan)

    # Path B — download package: what an offline flasher would write.
    package = build_download_package(
        hub_plan, board_profile_id=BOARD_PROFILE_ID,
        firmware_version="0.0.0-test", firmware_build_hash="deadbeef")
    with zipfile.ZipFile(io.BytesIO(package)) as zf:
        document = json.loads(zf.read("flash-plan.json"))
        package_identity = tuple(
            (step["role"], step["offset"],
             hashlib.sha256(zf.read(step["file"])).hexdigest())
            for step in sorted(document["steps"], key=lambda s: s["offset"])
        )

    # Path C — Web Serial: the published plan plus the artifacts it fetches.
    with ASGITestClient(app) as client:
        published = client.get(
            f"/api/flash/plan?board_profile_id={BOARD_PROFILE_ID}").json()
        fetched = {}
        for step in published["steps"]:
            if step["origin"] == "static":
                _s, _h, body = _get_binary(client, step["url"])
                fetched[step["role"]] = body
    _status, _headers, nvs_bytes = _post_binary(
        app, "/api/flash/nvs-image", _nvs_payload())
    fetched[ROLE_NVS] = nvs_bytes

    web_identity = tuple(
        (step["role"], step["offset"],
         hashlib.sha256(fetched[step["role"]]).hexdigest())
        for step in sorted(published["steps"], key=lambda s: s["offset"])
    )

    assert hub_identity == package_identity, (
        "hub-direct and the download package must flash the same node state"
    )
    assert hub_identity == web_identity, (
        "hub-direct and Web Serial must flash the same node state"
    )


@requires_mosquitto_passwd
def test_every_usb_path_writes_the_erased_otadata(tmp_path):
    """Issue #48: the actual otadata bytes of the published Web Serial plan,
    the download package served by the API and hub-direct's plan."""
    db_path = _bootstrapped_db(tmp_path)
    app = _app(SQLiteManager(db_path), tmp_path)

    class _Request:
        def __init__(self, application):
            self.app = application

    hub_plan = flash_api._build_plan(
        _Request(app), SQLiteManager(db_path),
        flash_api.NvsImageRequest(**_nvs_payload()))
    assert hub_plan.step(ROLE_OTA_DATA).read() == ERASED_OTADATA

    with ASGITestClient(app) as client:
        published = client.get(
            f"/api/flash/plan?board_profile_id={BOARD_PROFILE_ID}").json()
        step = next(s for s in published["steps"] if s["role"] == ROLE_OTA_DATA)
        assert (step["offset"], step["size"], step["sha256"], step["filename"]) == \
            (0xE000, 0x2000, ERASED_OTADATA_SHA256, "ota_data_initial.bin")
        status, _headers, body = _get_binary(client, step["url"])
    assert status == 200 and body == ERASED_OTADATA

    status, _headers, raw = _post_binary(app, "/api/flash/download-package",
                                         _nvs_payload())
    assert status == 200
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        document = json.loads(zf.read("flash-plan.json"))
        entry = next(s for s in document["steps"] if s["role"] == ROLE_OTA_DATA)
        assert entry["offset"] == 0xE000
        assert zf.read(entry["file"]) == ERASED_OTADATA


# ── Digest-bound static artifacts (issue #48, R4 F1) ──────────
#
# The historical hub (8f2bdf1 flash/api.py) served every static artifact at
# a role-only URL with "Cache-Control: public, max-age=3600", and the
# otadata role there held the UNDEFINED seed (f94c5d78…). A browser that
# fetched it keeps a fresh entry for that URL for an hour, served without
# asking the hub (HTTP caching, RFC 9111 §4.2).

HISTORICAL_OTADATA_URL = f"/api/flash/targets/{TARGET_ID}/artifacts/{ROLE_OTA_DATA}"
HISTORICAL_OTADATA_HEADERS = {
    "cache-control": "public, max-age=3600",
    "etag": '"f94c5d786a7a8fab06ac5d10e33bf37711a6697636dc037559ea19cc410a17f0"',
}


class _BrowserCache:
    """A private HTTP cache keyed by the exact request URL: a fresh entry
    (max-age not yet elapsed) is returned without contacting the hub."""

    def __init__(self):
        self.entries: dict[str, tuple[dict, bytes]] = {}

    def store(self, url: str, headers: dict, body: bytes) -> None:
        cc = headers.get("cache-control", "")
        if "no-store" not in cc:
            self.entries[url] = (headers, body)

    def fresh(self, url: str) -> bytes | None:
        entry = self.entries.get(url)
        if entry is None:
            return None
        cc = entry[0].get("cache-control", "")
        if "no-cache" in cc or "max-age=" not in cc:
            return None  # must revalidate with the hub first
        return entry[1]

    def fetch(self, client, url: str) -> bytes:
        cached = self.fresh(url)
        if cached is not None:
            return cached
        status, headers, body = _get_binary(client, url)
        assert status == 200, (url, status)
        self.store(url, headers, body)
        return body


@requires_mosquitto_passwd
def test_a_cached_historical_seed_cannot_reach_a_corrected_plan(tmp_path):
    """Codex R4 F1: populated browser cache from the historical hub, then the
    upgrade. Every static URL of the corrected plan is bound to its digest,
    so the historical entry is never consulted, and each byte fetched is the
    plan's."""
    seed = HISTORICAL_SEED.read_bytes()
    cache = _BrowserCache()
    cache.store(HISTORICAL_OTADATA_URL, HISTORICAL_OTADATA_HEADERS, seed)
    assert cache.fresh(HISTORICAL_OTADATA_URL) == seed  # the pre-upgrade state

    db_path = _bootstrapped_db(tmp_path)
    with ASGITestClient(_app(SQLiteManager(db_path), tmp_path)) as client:
        plan = client.get(f"/api/flash/plan?board_profile_id={BOARD_PROFILE_ID}").json()
        fetched = {}
        for step in plan["steps"]:
            if step["origin"] != "static":
                continue
            assert step["sha256"] and step["url"].endswith(f"?sha256={step['sha256']}"), step
            assert cache.fresh(step["url"]) is None, f"{step['role']}: served from an old cache entry"
            body = cache.fetch(client, step["url"])
            assert len(body) == step["size"] and hashlib.sha256(body).hexdigest() == step["sha256"]
            fetched[step["role"]] = body
            status, headers, _ = _get_binary(client, step["url"])
            assert "immutable" in headers["cache-control"], (step["role"], headers)
        # The role-only URL is still answered, but never stays fresh.
        status, headers, body = _get_binary(client, HISTORICAL_OTADATA_URL)
        assert status == 200 and body == ERASED_OTADATA
        assert headers["cache-control"] == "no-cache"

    assert fetched[ROLE_OTA_DATA] == ERASED_OTADATA
    assert fetched[ROLE_OTA_DATA] != seed
    assert HISTORICAL_OTADATA_URL not in {s["url"] for s in plan["steps"]}


@requires_mosquitto_passwd
def test_a_digest_bound_url_never_serves_other_bytes(tmp_path):
    """The hub verifies the requested digest identifies the bytes it serves."""
    seed_digest = hashlib.sha256(HISTORICAL_SEED.read_bytes()).hexdigest()
    db_path = _bootstrapped_db(tmp_path)
    with ASGITestClient(_app(SQLiteManager(db_path), tmp_path)) as client:
        base = f"/api/flash/targets/{TARGET_ID}/artifacts/{ROLE_OTA_DATA}"
        # A URL bound to the historical seed (or to anything else): no bytes.
        for digest in (seed_digest, "0" * 64, ERASED_OTADATA_SHA256.upper(), "abc"):
            status, _headers, body = _get_binary(client, f"{base}?sha256={digest}")
            assert status == 404 and body != HISTORICAL_SEED.read_bytes(), digest
        status, _headers, body = _get_binary(client, f"{base}?sha256={ERASED_OTADATA_SHA256}")
        assert status == 200 and body == ERASED_OTADATA


@requires_mosquitto_passwd
def test_a_bundle_artifact_replaced_after_load_is_refused_everywhere(tmp_path):
    """Artifact replacement on disk after the target was loaded and planned:
    the digest-bound URL, hub-direct staging and the package all refuse."""
    from nodegarden.flash.executor import FlashWorker
    from nodegarden.flash.session import FlashSession, FlashSessionStore

    root = _mutable_bundle(tmp_path)
    db_path = _bootstrapped_db(tmp_path)
    app = _app(SQLiteManager(db_path), tmp_path)
    app.state.firmware_targets = FirmwareTargetRegistry(root)
    target = app.state.firmware_targets.get(TARGET_ID)
    store = app.state.firmware_store
    plan = _plan(target, store)
    # Tampered: the historical seed's bytes, then a truncated erased image.
    for tampered in (HISTORICAL_SEED.read_bytes(), ERASED_OTADATA[:-1]):
        (root / TARGET_ID / "ota_data_initial.bin").write_bytes(tampered)
        with ASGITestClient(app) as client:
            status, _headers, body = _get_binary(
                client, f"/api/flash/targets/{TARGET_ID}/artifacts/{ROLE_OTA_DATA}"
                        f"?sha256={ERASED_OTADATA_SHA256}")
        assert status == 500 and body != tampered
        with pytest.raises(FlashPlanError, match="no longer matches"):
            plan.step(ROLE_OTA_DATA).read()
        worker = FlashWorker(
            FlashSession(session_id="fs_tamper", port="/dev/ttyUSB9",
                         board_profile_id="bp_devkit30", firmware_target=TARGET_ID),
            plan, FlashSessionStore())
        workdir = tmp_path / f"stage{len(tampered)}"
        workdir.mkdir()
        with pytest.raises(FlashPlanError):
            worker._stage(str(workdir))
        status, _headers, _raw = _post_binary(app, "/api/flash/download-package", _nvs_payload())
        assert status == 500


@requires_mosquitto_passwd
def test_web_serial_plan_declares_a_full_erase(tmp_path):
    """Web Serial performs the same factory flash as the other two paths."""
    db_path = _bootstrapped_db(tmp_path)
    with ASGITestClient(_app(SQLiteManager(db_path), tmp_path)) as client:
        published = client.get(
            f"/api/flash/plan?board_profile_id={BOARD_PROFILE_ID}").json()

    assert published["erase_before_write"] is True
    assert {step["role"] for step in published["steps"]} == FACTORY_ROLES


# ── Download package self-containment (§22, §23) ───────────────


@requires_mosquitto_passwd
def test_download_package_is_self_contained(tmp_path):
    db_path = _bootstrapped_db(tmp_path)
    status, _headers, raw = _post_binary(
        _app(SQLiteManager(db_path), tmp_path),
        "/api/flash/download-package", _nvs_payload())
    assert status == 200

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = set(zf.namelist())
        document = json.loads(zf.read("flash-plan.json"))
        flasher = zf.read("flash.py").decode()
        readme = zf.read("README.txt").decode()

    for step in document["steps"]:
        assert step["file"] in names, (
            f"packaged plan references {step['file']}, which is not in the ZIP"
        )
    assert {step["role"] for step in document["steps"]} == FACTORY_ROLES, (
        "an offline package must be able to flash a blank chip"
    )

    # Nothing may point back at a build tree, a checkout or a developer box.
    for text, label in ((flasher, "flash.py"), (readme, "README.txt"),
                        (json.dumps(document), "flash-plan.json")):
        for needle in (".pio", "platformio", str(REPO_ROOT), "/home/",
                       "/data/firmware"):
            assert needle not in text, (
                f"{label} leaks a host-side path ({needle}); the package must "
                "work on a machine that has never seen this repository"
            )


@requires_mosquitto_passwd
def test_download_package_response_is_not_cacheable(tmp_path):
    db_path = _bootstrapped_db(tmp_path)
    _status, headers, _raw = _post_binary(
        _app(SQLiteManager(db_path), tmp_path),
        "/api/flash/download-package", _nvs_payload())
    assert "no-store" in headers.get("cache-control", ""), (
        "the package embeds this node's credentials and must not be cached"
    )


def test_packaged_plan_carries_no_credential_material(target, store):
    """The plan document is layout only; secrets live solely in nvs.bin."""
    secret = b"\xde\xad\xbe\xef" * (NVS_PARTITION_SIZE // 4)
    plan = build_flash_plan(target=target, firmware_store=store,
                            nvs_image=secret)
    package = build_download_package(plan, board_profile_id=BOARD_PROFILE_ID)

    with zipfile.ZipFile(io.BytesIO(package)) as zf:
        document = zf.read("flash-plan.json")
        assert zf.read("nvs.bin") == secret

    assert secret[:16] not in document
    nvs_entry = next(s for s in json.loads(document)["steps"]
                     if s["role"] == ROLE_NVS)
    assert nvs_entry["sha256"] is None, (
        "a digest of the provisioning image fingerprints the credentials in it"
    )


# ── API surface (§32, §33, §34) ────────────────────────────────


def test_flash_context_publishes_targets_without_host_paths(tmp_path):
    db_path = _bootstrapped_db(tmp_path)
    with ASGITestClient(_app(SQLiteManager(db_path), tmp_path)) as client:
        context = client.get("/api/flash").json()

    targets = {t["target_id"]: t for t in context["firmware_targets"]}
    assert TARGET_ID in targets
    assert targets[TARGET_ID]["available"] is True
    assert {a["role"] for a in targets[TARGET_ID]["artifacts"]} == (
        FACTORY_ROLES - {ROLE_NVS})

    for profile in context["board_profiles"]:
        assert profile["firmware_target"] == TARGET_ID

    blob = json.dumps(context)
    for needle in ("/app/", str(REPO_ROOT), "/data/", ".pio", "/home/"):
        assert needle not in blob, f"flash context leaks a host path ({needle})"


def test_static_artifacts_are_served_binary_and_cacheable(tmp_path):
    db_path = _bootstrapped_db(tmp_path)
    with ASGITestClient(_app(SQLiteManager(db_path), tmp_path)) as client:
        status, headers, body = _get_binary(
            client, f"/api/flash/targets/{TARGET_ID}/artifacts/{ROLE_BOOTLOADER}")

    assert status == 200
    assert headers["content-type"] == "application/octet-stream"
    assert "no-store" not in headers.get("cache-control", ""), (
        "release artifacts are not secret; Web Serial may cache them"
    )
    assert body[:1] == b"\xe9", "bootloader must be an ESP image"
    assert body == (BUNDLED_TARGETS / TARGET_ID / "bootloader.bin").read_bytes()


def test_unknown_target_or_role_is_a_404(tmp_path):
    db_path = _bootstrapped_db(tmp_path)
    with ASGITestClient(_app(SQLiteManager(db_path), tmp_path)) as client:
        assert _get_binary(
            client, f"/api/flash/targets/esp32c6/artifacts/{ROLE_BOOTLOADER}"
        )[0] == 404
        assert _get_binary(
            client, f"/api/flash/targets/{TARGET_ID}/artifacts/nvs")[0] == 404


def test_nvs_is_never_served_as_a_static_target_artifact(target):
    """The per-device image must not be reachable through the cached route."""
    with pytest.raises(FirmwareTargetError):
        target.artifact(ROLE_NVS)


def test_target_id_cannot_escape_the_bundle_root(tmp_path):
    with pytest.raises(FirmwareTargetError):
        load_target(tmp_path, "../../etc")


# ── Future MCU families (§30) ──────────────────────────────────


def test_a_second_target_needs_only_a_bundle_and_a_mapping(tmp_path, store):
    """Adding esp32c6 later must not require touching the flash machinery.

    Simulated by installing the esp32 bundle under a second target id: the
    registry, the plan builder and every executor path work unchanged, so the
    real work is a PlatformIO build, an exported bundle, and board profiles
    pointing at it.
    """
    root = tmp_path / "targets"
    shutil.copytree(BUNDLED_TARGETS / TARGET_ID, root / "esp32c6")
    _rewrite_manifest_for(root / "esp32c6" / "target.json", "esp32c6")

    second = FirmwareTargetRegistry(root).get("esp32c6")
    assert second.target_id == "esp32c6"

    plan = _plan(second, store)
    assert set(plan.roles) == FACTORY_ROLES
    assert plan.target_id == "esp32c6"


def _rewrite_manifest_for(path: Path, target_id: str) -> None:
    manifest = json.loads(path.read_text())
    manifest["target_id"] = target_id
    path.write_text(json.dumps(manifest, indent=2) + "\n")


# ── Deployment wiring (§20 — found by hardware acceptance) ─────


def test_every_env_var_the_hub_reads_is_provided_by_compose():
    """A setting the hub reads but the container never receives is unusable.

    Found on real hardware: HUB_ADDRESS is written into every node's factory
    NVS image, but docker-compose.yml did not pass it in. Every Docker hub
    therefore baked the built-in default "nodegarden.local" into its nodes,
    with no supported way to override it — so a hub whose hostname is not
    "nodegarden" produced nodes that flashed and booted fine but could never
    resolve their broker.
    """
    import re

    compose = (REPO_ROOT / "docker-compose.yml").read_text()
    fastapi_env = compose.split("\n  fastapi:", 1)[1].split("\n    volumes:", 1)[0]
    provided = set(re.findall(r"^\s{6}([A-Z][A-Z0-9_]+):", fastapi_env, re.M))

    read: set[str] = set()
    for source in (REPO_ROOT / "hub" / "nodegarden").rglob("*.py"):
        if "__pycache__" in str(source):
            continue
        read |= set(re.findall(r'os\.environ\.get\(\s*"([A-Z][A-Z0-9_]+)"',
                               source.read_text()))

    # Read from the process environment by the init container or set by the
    # image itself rather than by the fastapi service block.
    exempt = {"MOSQUITTO_PASSWORD_FILE", "FIRMWARE_TARGETS_PATH"}

    missing = sorted(read - provided - exempt)
    assert not missing, (
        "docker-compose.yml never passes these to the hub, so they can only "
        f"ever take their built-in default: {missing}"
    )


def test_hub_address_is_overridable_and_documented():
    """The flash path's broker address must be settable per deployment."""
    compose = (REPO_ROOT / "docker-compose.yml").read_text()
    assert "HUB_ADDRESS: ${HUB_ADDRESS:-" in compose, (
        "HUB_ADDRESS must be overridable from .env, not hardcoded"
    )
    assert "HUB_ADDRESS=" in (REPO_ROOT / ".env.example").read_text(), (
        "an operator cannot set what is not documented in .env.example"
    )
