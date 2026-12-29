"""Factory provisioning NVS image — schema, partition safety, flash paths.

The physical bring-up contract this locks down:

    firmware.bin   universal, identical for every node
    nvs.bin        per-device ESP-IDF NVS partition written at the canonical
                   nvs offset, holding exactly the keys the firmware reads

Secret hygiene: these tests never print credential material. Comparisons are
reduced to a boolean before asserting, so a failure reports a message rather
than the secret.
"""

import csv
import hashlib
import re
import inspect
import io
import json
import os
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
from nodegarden.flash.nvs_image import (
    NVS_NAMESPACE,
    NVS_PARTITION_NAME,
    NVS_PARTITION_OFFSET,
    NVS_PARTITION_SIZE,
    NVS_PARTITION_SUBTYPE,
    NVS_PARTITION_TYPE,
    PROVISIONING_SCHEMA,
    NvsGenerationError,
    build_provisioning_nvs,
)
from nodegarden.flash.targets import ROLE_APPLICATION, FirmwareTargetRegistry
from nodegarden.init import migrate
from nodegarden.init.credentials import bootstrap_credentials, secret_key_for_role
from nodegarden.init.seed import run_seed
from nvs_reader import read_nvs
from test_journal_api import ASGITestClient

BOARD_PROFILE_ID = "bp_devkit38"

requires_mosquitto_passwd = pytest.mark.skipif(
    shutil.which("mosquitto_passwd") is None,
    reason="mosquitto_passwd not installed",
)

# Repo root -> firmware/partitions.csv. Present in a source checkout; absent in
# the runtime container, where the hub relies on its own canonical constants.
PARTITIONS_CSV = Path(__file__).resolve().parents[2] / "firmware" / "partitions.csv"


# ── Fixtures ───────────────────────────────────────────────────


def _bootstrapped_db(tmp_path: Path) -> str:
    db_path = str(tmp_path / "provisioning.db")
    migrate.run_migrations(db_path)
    run_seed(db_path)
    bootstrap_credentials(db_path)
    return db_path


def _read_plaintext(db_path: str, role: str = "node_shared") -> str:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT secret_blob FROM hub_secrets WHERE secret_key=? AND status='active'",
            (secret_key_for_role(role),),
        ).fetchone()[0]
    finally:
        conn.close()


def _read_hash(db_path: str, role: str = "node_shared") -> str:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT password_hash FROM broker_credentials WHERE role=? AND status='active'",
            (role,),
        ).fetchone()[0]
    finally:
        conn.close()


from firmware_store_double import StubFirmwareStore as _StubFirmwareStore


def _app(db: SQLiteManager, tmp_path: Path) -> FastAPI:
    app = FastAPI()
    app.include_router(flash_router)
    app.dependency_overrides[get_db] = lambda: db
    app.state.firmware_store = _StubFirmwareStore(tmp_path / "firmware.bin")
    app.state.settings = {}
    return app


def _lower(headers) -> dict:
    """HTTP header names are case-insensitive; normalise for assertions."""
    return {k.lower(): v for k, v in headers.items()}


def _post_binary(app, path: str, payload: dict):
    """POST returning (status, headers, raw bytes). Header keys are lowercased."""
    from urllib.error import HTTPError
    from urllib.request import Request as UrlRequest, urlopen

    with ASGITestClient(app) as client:
        request = UrlRequest(
            f"http://127.0.0.1:{client.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=30) as response:
                return response.status, _lower(response.headers), response.read()
        except HTTPError as exc:
            return exc.code, _lower(exc.headers), exc.read()


def _nvs_request(**overrides) -> dict:
    payload = {
        "board_profile_id": BOARD_PROFILE_ID,
        "wifi_ssid": "test-ssid",
        "wifi_password": "test-wifi-pw",
    }
    payload.update(overrides)
    return payload


def _fetch_nvs_image(app, **overrides):
    status, headers, body = _post_binary(app, "/api/flash/nvs-image", _nvs_request(**overrides))
    assert status == 200, f"nvs-image failed: {status}"
    return headers, body


# ── Round-trip: exact namespace, keys, types, values (§31) ─────


def test_generated_image_decodes_to_the_firmware_schema():
    """Every declared key lands in NVS with the right type and value."""
    image = build_provisioning_nvs(
        wifi_ssid="MyNetwork",
        wifi_password="wifi-secret",
        hub_host="192.168.1.50",
        mqtt_port=1883,
        mqtt_username="nodegarden_nodes",
        mqtt_password="mqtt-secret",
        board_profile_id=BOARD_PROFILE_ID,
    )

    decoded = read_nvs(image)

    assert set(decoded) == {NVS_NAMESPACE}, (
        f"image must contain only the provisioning namespace, got {sorted(decoded)}"
    )
    entries = decoded[NVS_NAMESPACE]
    assert set(entries) == {key for key, _ in PROVISIONING_SCHEMA}, (
        "decoded keys do not match the declared firmware schema"
    )

    expected = {
        "wifi_ssid": ("string", "MyNetwork"),
        "wifi_pass": ("string", "wifi-secret"),
        "hub_host": ("string", "192.168.1.50"),
        "mqtt_port": ("u16", 1883),
        "mqtt_user": ("string", "nodegarden_nodes"),
        "mqtt_pass": ("string", "mqtt-secret"),
        "board_prof": ("string", BOARD_PROFILE_ID),
    }
    for key, (type_name, value) in expected.items():
        assert entries[key].type_name == type_name, f"{key}: wrong NVS type"
        assert entries[key].value == value, f"{key}: wrong value"


def test_declared_schema_matches_the_encodings_used():
    """The schema table itself is the contract — keep it honest."""
    encodings = dict(PROVISIONING_SCHEMA)
    assert encodings["mqtt_port"] == "u16", (
        "mqtt_port must be u16: the firmware reads it with getUShort, and a "
        "string would silently yield the default port"
    )
    assert all(
        encodings[key] == "string"
        for key in ("wifi_ssid", "wifi_pass", "hub_host", "mqtt_user",
                    "mqtt_pass", "board_prof")
    ), "all getString-backed keys must be encoded as string"


def test_port_is_stored_as_an_integer_not_a_string():
    """Regression guard for the 'store everything as string' shortcut."""
    image = build_provisioning_nvs(
        wifi_ssid="n", wifi_password="p", hub_host="h", mqtt_port=8883,
        mqtt_username="u", mqtt_password="s", board_profile_id=BOARD_PROFILE_ID,
    )
    entry = read_nvs(image)[NVS_NAMESPACE]["mqtt_port"]
    assert entry.type_name == "u16"
    assert entry.value == 8883


def test_special_characters_survive_csv_generation():
    """WiFi secrets legitimately contain commas, quotes and backslashes."""
    tricky_ssid = 'Net,"work" \\ ümlaut'
    tricky_pass = "a,b\"c'd;e\\f#g"
    image = build_provisioning_nvs(
        wifi_ssid=tricky_ssid, wifi_password=tricky_pass, hub_host="h",
        mqtt_port=1883, mqtt_username="u", mqtt_password="s",
        board_profile_id=BOARD_PROFILE_ID,
    )
    entries = read_nvs(image)[NVS_NAMESPACE]
    assert entries["wifi_ssid"].value == tricky_ssid
    assert (entries["wifi_pass"].value == tricky_pass), "password was mangled by CSV building"


def test_only_provisioning_namespace_is_written():
    """Factory image must not pre-populate device config or calibration.

    Writing ng_cfg would make the node look already-provisioned and skip the
    real discovery -> onboarding flow.
    """
    image = build_provisioning_nvs(
        wifi_ssid="n", wifi_password="p", hub_host="h", mqtt_port=1883,
        mqtt_username="u", mqtt_password="s", board_profile_id=BOARD_PROFILE_ID,
    )
    decoded = read_nvs(image)
    assert "ng_cfg" not in decoded, "factory image must not fake a provisioned node"
    assert "ng_cal" not in decoded, "factory image must not preload calibration"


# ── Partition safety (§32) ─────────────────────────────────────


def test_image_is_exactly_the_partition_size():
    image = build_provisioning_nvs(
        wifi_ssid="n", wifi_password="p", hub_host="h", mqtt_port=1883,
        mqtt_username="u", mqtt_password="s", board_profile_id=BOARD_PROFILE_ID,
    )
    assert len(image) == NVS_PARTITION_SIZE, (
        f"image is {len(image)} bytes, partition is {NVS_PARTITION_SIZE}"
    )


@pytest.mark.skipif(not PARTITIONS_CSV.exists(), reason="firmware checkout not present")
def test_canonical_layout_matches_firmware_partition_table():
    """Binds the hub's constants to firmware/partitions.csv.

    If the partition table moves or resizes, this fails instead of letting a
    stale magic offset live on in the flash paths.
    """
    row = None
    with open(PARTITIONS_CSV, newline="", encoding="utf-8") as handle:
        for fields in csv.reader(handle):
            cleaned = [f.strip() for f in fields if f.strip() != ""]
            if not cleaned or cleaned[0].startswith("#"):
                continue
            if cleaned[0] == NVS_PARTITION_NAME:
                row = cleaned
                break

    assert row is not None, f"no '{NVS_PARTITION_NAME}' row in {PARTITIONS_CSV}"
    name, ptype, subtype, offset, size = row[0], row[1], row[2], row[3], row[4]

    assert ptype == NVS_PARTITION_TYPE, f"partition type drifted: {ptype}"
    assert subtype == NVS_PARTITION_SUBTYPE, f"partition subtype drifted: {subtype}"
    assert int(offset, 16) == NVS_PARTITION_OFFSET, (
        f"partition offset {offset} != hub constant {hex(NVS_PARTITION_OFFSET)}"
    )
    assert int(size, 16) == NVS_PARTITION_SIZE, (
        f"partition size {size} != hub constant {hex(NVS_PARTITION_SIZE)}"
    )


NVS_STORE_CPP = (
    Path(__file__).resolve().parents[2]
    / "firmware" / "src" / "storage" / "nvs_store.cpp"
)


@pytest.mark.skipif(not NVS_STORE_CPP.exists(), reason="firmware checkout not present")
def test_schema_matches_the_firmware_nvs_store():
    """The firmware owns this schema — bind the hub's copy to its source.

    Parses the Preferences calls in nvs_store.cpp so that renaming a key,
    dropping one, or switching a getter (putString <-> putUShort) fails here
    instead of silently producing an image the firmware cannot read.
    """
    source = NVS_STORE_CPP.read_text(encoding="utf-8")

    namespace = re.search(r'NS\s*=\s*"([^"]+)"', source)
    assert namespace, "could not find the NVS namespace in nvs_store.cpp"
    assert namespace.group(1) == NVS_NAMESPACE, (
        f"firmware namespace is {namespace.group(1)!r}, hub builds {NVS_NAMESPACE!r}"
    )

    # putString("wifi_ssid", ...) / putUShort("mqtt_port", ...)
    getter_to_encoding = {"String": "string", "UShort": "u16"}
    found = {}
    for getter, key in re.findall(r'put(String|UShort)\(\s*"([^"]+)"', source):
        found[key] = getter_to_encoding[getter]

    declared = dict(PROVISIONING_SCHEMA)
    assert found == declared, (
        "hub NVS schema does not match firmware/src/storage/nvs_store.cpp.\n"
        f"  firmware: {sorted(found.items())}\n"
        f"  hub:      {sorted(declared.items())}"
    )


FIRMWARE_SRC = Path(__file__).resolve().parents[2] / "firmware" / "src"
MAIN_CPP = FIRMWARE_SRC / "main.cpp"
HARDWARE_INFO_CPP = FIRMWARE_SRC / "hardware" / "hardware_info.cpp"


@pytest.mark.skipif(
    not HARDWARE_INFO_CPP.exists(), reason="firmware checkout not present"
)
def test_hardware_info_reports_the_board_id_the_node_was_flashed_with():
    """Close the identity loop: the id in nvs.bin is the id the hub gets back.

    The hub cannot see which carrier board an ESP32 is soldered to, so the
    flash-time declaration is the only evidence there is. This walks the chain
    the value takes through the firmware:

        nvs.bin "board_prof"  ->  NvsStore::load -> s_prov.boardProfile
                              ->  BoardProfile::begin
                              ->  BoardProfile::configuredId()
                              ->  hardware_info["board_profile_id"]

    Breaking any link silently reintroduces BOARD-BUG-005, where discovery had
    no reported id to trust and every node resolved to bp_devkit30.
    """
    main_src = MAIN_CPP.read_text(encoding="utf-8")
    hw_src = HARDWARE_INFO_CPP.read_text(encoding="utf-8")

    # The value handed to the board resolver must be the one loaded from NVS,
    # not a literal and not something re-derived from chip facts.
    begin_call = re.search(r"BoardProfile::begin\(\s*([^)]+?)\s*\)", main_src)
    assert begin_call, "main.cpp no longer initialises BoardProfile"
    assert begin_call.group(1) == "s_prov.boardProfile", (
        "BoardProfile::begin no longer receives the NVS-loaded board id "
        f"(got {begin_call.group(1)!r})"
    )
    assert re.search(r'getString\(\s*"board_prof"', NVS_STORE_CPP.read_text(
        encoding="utf-8")), "s_prov.boardProfile no longer comes from NVS"

    # hardware_info must publish it at the top level under the id the hub
    # stores, taken verbatim from the declaration.
    published = re.search(
        r'doc\[\s*"board_profile_id"\s*\]\s*=\s*([^;]+);', hw_src
    )
    assert published, (
        "hardware_info does not publish board_profile_id — the hub would have "
        "nothing to trust and would fall back to guessing"
    )
    assert published.group(1).strip() == "BoardProfile::configuredId()", (
        "board_profile_id must be the exact flashed declaration; "
        f"got {published.group(1).strip()!r}. BoardProfile::id() is the "
        "runtime profile and falls back to bp_devkit30 on an unknown board."
    )
    assert '"profile_key"' not in hw_src, (
        "hardware_info must report the firmware-facing bp_* id, not the "
        "hub-side profile_key"
    )


def test_flash_context_publishes_the_canonical_layout(tmp_path):
    """Clients get the offsets from the hub instead of hardcoding them.

    The application offset is no longer a constant in the hub either: it comes
    from the firmware target's released manifest, which is generated from the
    real PlatformIO flash plan.
    """
    db_path = _bootstrapped_db(tmp_path)
    with ASGITestClient(_app(SQLiteManager(db_path), tmp_path)) as client:
        context = client.get("/api/flash").json()

    assert context["nvs_partition_offset"] == NVS_PARTITION_OFFSET
    assert context["nvs_partition_size"] == NVS_PARTITION_SIZE

    target = FirmwareTargetRegistry().get("esp32")
    assert context["app_partition_offset"] == target.artifact(ROLE_APPLICATION).offset
    assert not hasattr(flash_api, "APP_PARTITION_OFFSET"), (
        "the application offset must come from the firmware target manifest, "
        "not from a constant the hub maintains by hand"
    )


# ── Board profile authority (§27, §28) ─────────────────────────


@requires_mosquitto_passwd
def test_image_carries_the_firmware_board_id_not_the_profile_key(tmp_path):
    """The firmware resolver matches bp_* ids; a profile_key silently defaults."""
    db_path = _bootstrapped_db(tmp_path)
    _, image = _fetch_nvs_image(_app(SQLiteManager(db_path), tmp_path))

    board = read_nvs(image)[NVS_NAMESPACE]["board_prof"].value
    assert board == BOARD_PROFILE_ID, f"expected the bp_* id, got {board!r}"
    assert not board.startswith("esp32_"), (
        "a profile_key was provisioned — the firmware would fall back to the "
        "30-pin default and use the wrong I2C pins"
    )


@requires_mosquitto_passwd
def test_standard_flash_provisions_the_camera_board(tmp_path):
    """ESP32-CAM through the ordinary Standard Flash provisioning path.

    Now that the board is offered in the picker, the plain path has to
    provision it like any other: the flashed NVS carries the exact bp_* id, so
    the firmware resolves the camera board rather than falling back to the
    30-pin default. No camera GPIO comes from the UI — the BoardProfile stays
    the only pin authority — and nothing camera-specific enters the
    provisioning namespace.
    """
    db_path = _bootstrapped_db(tmp_path)
    _, image = _fetch_nvs_image(
        _app(SQLiteManager(db_path), tmp_path),
        board_profile_id="bp_esp32cam",
    )

    namespace = read_nvs(image)[NVS_NAMESPACE]
    assert namespace["board_prof"].value == "bp_esp32cam"

    # Ordinary Wi-Fi/Hub provisioning semantics, unchanged by the board.
    assert set(namespace) == {
        "wifi_ssid", "wifi_pass", "hub_host", "mqtt_port",
        "mqtt_user", "mqtt_pass", "board_prof",
    }, "the camera board provisions the same keys as any other board"

    # Camera wiring is firmware truth, never provisioned data.
    for key, entry in namespace.items():
        assert "camera" not in key, f"{key} leaked camera wiring into NVS"
        assert "pin" not in str(entry.value).lower() or key.endswith("pass"), (
            f"{key} looks like pin data; the BoardProfile owns pins")


@requires_mosquitto_passwd
def test_unknown_board_profile_is_rejected(tmp_path):
    db_path = _bootstrapped_db(tmp_path)
    status, _headers, _body = _post_binary(
        _app(SQLiteManager(db_path), tmp_path),
        "/api/flash/nvs-image",
        _nvs_request(board_profile_id="bp_does_not_exist"),
    )
    assert status == 422, f"unknown board profile must be rejected, got {status}"


@requires_mosquitto_passwd
def test_profile_key_is_not_accepted_as_a_board_id(tmp_path):
    """Sending the hub-side key must fail loudly, not provision a wrong board."""
    db_path = _bootstrapped_db(tmp_path)
    status, _headers, _body = _post_binary(
        _app(SQLiteManager(db_path), tmp_path),
        "/api/flash/nvs-image",
        _nvs_request(board_profile_id="esp32_devkit_38pin"),
    )
    assert status == 422, f"profile_key must not be accepted, got {status}"


# ── Credential invariant carried into NVS (§34) ────────────────


@requires_mosquitto_passwd
def test_nvs_carries_canonical_plaintext_never_the_hash(tmp_path):
    db_path = _bootstrapped_db(tmp_path)
    _, image = _fetch_nvs_image(_app(SQLiteManager(db_path), tmp_path))

    entries = read_nvs(image)[NVS_NAMESPACE]
    provisioned = entries["mqtt_pass"].value

    assert (provisioned == _read_plaintext(db_path)), (
        "NVS must provision the canonical MQTT secret"
    )
    assert (provisioned != _read_hash(db_path)), (
        "NVS must not provision the stored password hash"
    )
    assert not provisioned.startswith("$"), "provisioned password looks like a hash"
    assert entries["mqtt_user"].value == "nodegarden_nodes"


@requires_mosquitto_passwd
def test_hub_address_and_port_reach_nvs(tmp_path):
    db_path = _bootstrapped_db(tmp_path)
    _, image = _fetch_nvs_image(
        _app(SQLiteManager(db_path), tmp_path), hub_address="10.0.0.9")

    entries = read_nvs(image)[NVS_NAMESPACE]
    assert entries["hub_host"].value == "10.0.0.9"
    assert entries["mqtt_port"].value == 1883


@requires_mosquitto_passwd
def test_installer_hub_address_environment_reaches_factory_nvs(tmp_path, monkeypatch):
    """Compose's installer-provided default is used when the UI sends none."""
    monkeypatch.setenv("HUB_ADDRESS", "192.168.8.192")
    db_path = _bootstrapped_db(tmp_path)
    body = flash_api.NvsImageRequest(**_nvs_request())
    image = flash_api._build_provisioning_image(body, SQLiteManager(db_path))

    entries = read_nvs(image)[NVS_NAMESPACE]
    assert entries["hub_host"].value == "192.168.8.192"


# ── All three flash paths share one builder (§35) ──────────────


@requires_mosquitto_passwd
def test_download_package_ships_nvs_bin_not_json(tmp_path):
    db_path = _bootstrapped_db(tmp_path)
    status, _headers, raw = _post_binary(
        _app(SQLiteManager(db_path), tmp_path),
        "/api/flash/download-package",
        _nvs_request(),
    )
    assert status == 200, f"download-package failed: {status}"

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = set(zf.namelist())
        assert "nvs.bin" in names, f"package must ship nvs.bin, got {sorted(names)}"
        assert "config.bin" not in names, "the raw JSON config blob must be gone"
        packaged = zf.read("nvs.bin")
        plan = json.loads(zf.read("flash-plan.json"))

    assert len(packaged) == NVS_PARTITION_SIZE
    entries = read_nvs(packaged)[NVS_NAMESPACE]
    assert (entries["mqtt_pass"].value == _read_plaintext(db_path)), (
        "download package must provision the canonical secret"
    )
    nvs_step = next(s for s in plan["steps"] if s["role"] == "nvs")
    assert nvs_step["offset"] == NVS_PARTITION_OFFSET, (
        "packaged plan must place nvs at the canonical offset"
    )


def test_hub_direct_uses_the_shared_builder():
    """Hub-direct reaches the provisioning builder through the flash plan.

    The offsets it flashes at are covered behaviourally in
    test_factory_flash_bundle.test_hub_direct_writes_every_plan_step, which
    reads the staged job rather than the source text.
    """
    source = inspect.getsource(flash_api.start_hub_direct_flash)
    assert "_build_plan(" in source, (
        "hub-direct must flash the canonical plan, not an ad-hoc artifact list"
    )
    assert "_build_provisioning_image(" in inspect.getsource(flash_api._build_plan), (
        "the plan builder must reuse the shared provisioning builder"
    )


def test_every_flash_path_routes_through_one_builder():
    source = inspect.getsource(flash_api)
    assert source.count("def _build_provisioning_image(") == 1, (
        "there must be exactly one provisioning builder"
    )
    assert source.count("build_provisioning_nvs(") == 1, (
        "only the shared builder may call the NVS generator"
    )


# ── The old raw-JSON path must not come back (§33) ─────────────


def test_no_flash_path_writes_json_to_the_nvs_offset():
    source = inspect.getsource(flash_api)
    assert "json.dumps" not in source, (
        "a flash path is serialising JSON again — the NVS partition takes a "
        "real NVS image, never raw JSON"
    )
    assert "config-blob" not in source, "the raw JSON endpoint must stay gone"
    assert "config.bin" not in source, "config.bin was the raw JSON artifact"


def test_nvs_offset_has_a_single_definition():
    """One canonical constant, not several independent magic numbers."""
    source = inspect.getsource(flash_api)
    assert "0x9000" not in source, (
        "flash/api.py hardcodes the NVS offset; use NVS_PARTITION_OFFSET"
    )


# ── Security handling (§42) ────────────────────────────────────


@requires_mosquitto_passwd
def test_nvs_response_is_marked_no_store(tmp_path):
    db_path = _bootstrapped_db(tmp_path)
    headers, _image = _fetch_nvs_image(_app(SQLiteManager(db_path), tmp_path))
    assert "no-store" in headers.get("cache-control", ""), (
        "an image full of credentials must not be cacheable"
    )


@requires_mosquitto_passwd
def test_generation_failure_never_leaks_credentials(tmp_path, monkeypatch):
    """A generator failure must produce a safe, non-secret message."""
    db_path = _bootstrapped_db(tmp_path)
    secret = _read_plaintext(db_path)

    import nodegarden.flash.nvs_image as nvs_module

    def _boom(*_a, **_kw):
        raise NvsGenerationError("generation failed")

    monkeypatch.setattr(flash_api, "build_provisioning_nvs", _boom)

    status, _headers, body = _post_binary(
        _app(SQLiteManager(db_path), tmp_path),
        "/api/flash/nvs-image",
        _nvs_request(),
    )
    text = body.decode("utf-8", "replace")

    assert status == 500, "a failed generation must not report success"
    assert (secret not in text), "the error response leaked the MQTT secret"
    assert ("test-wifi-pw" not in text), "the error response leaked the WiFi password"
    assert "could not prepare" in text, "error should carry the user-facing wording"
    assert nvs_module is not None


def test_temporary_files_are_removed(tmp_path, monkeypatch):
    """No CSV or image may outlive the request."""
    created: list[str] = []
    real_mkdtemp = __import__("tempfile").mkdtemp

    def _tracking_mkdtemp(*args, **kwargs):
        path = real_mkdtemp(*args, **kwargs)
        created.append(path)
        return path

    monkeypatch.setattr("tempfile.mkdtemp", _tracking_mkdtemp)

    build_provisioning_nvs(
        wifi_ssid="n", wifi_password="p", hub_host="h", mqtt_port=1883,
        mqtt_username="u", mqtt_password="s", board_profile_id=BOARD_PROFILE_ID,
    )

    assert created, "generation should have used a temporary directory"
    for path in created:
        assert not Path(path).exists(), f"temporary directory {path} was left behind"


def test_generation_rejects_oversized_and_invalid_values():
    with pytest.raises(NvsGenerationError):
        build_provisioning_nvs(
            wifi_ssid="n", wifi_password="p", hub_host="h",
            mqtt_port=70000,  # out of u16 range
            mqtt_username="u", mqtt_password="s",
            board_profile_id=BOARD_PROFILE_ID,
        )

    with pytest.raises(NvsGenerationError):
        build_provisioning_nvs(
            wifi_ssid="x" * 5000, wifi_password="p", hub_host="h",
            mqtt_port=1883, mqtt_username="u", mqtt_password="s",
            board_profile_id=BOARD_PROFILE_ID,
        )


def test_schema_keys_fit_the_nvs_key_limit():
    for key, _encoding in PROVISIONING_SCHEMA:
        assert len(key) <= 15, f"NVS key '{key}' exceeds the 15 character limit"
    assert len(NVS_NAMESPACE) <= 15
