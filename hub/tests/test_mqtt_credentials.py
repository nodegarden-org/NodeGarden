"""MQTT credential lifecycle — bootstrap, flash provisioning, rotation.

Covers the credential invariant the physical node bring-up depends on:

    hub_secrets.secret_blob          canonical PLAINTEXT (flashed to the ESP32)
    broker_credentials.password_hash derived mosquitto_passwd HASH (broker only)
    Mosquitto password_file          regenerated from the canonical plaintext

A node authenticates with the plaintext, so the flash config blob must never
carry the hash. Rotation must move every representation together.

Secret hygiene: these tests never print credential material. Comparisons are
reduced to a boolean before asserting so a failure reports a message, not the
secret itself.
"""

import hashlib
import inspect
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import time
import zipfile
from pathlib import Path

import pytest
from fastapi import FastAPI

import nodegarden.flash.api as flash_api
from nodegarden.api.deps import get_db
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.flash.api import router as flash_router
from nodegarden.init import migrate
from nodegarden.init.credentials import (
    ROLES,
    bootstrap_credentials,
    is_mosquitto_hash,
    reconcile_credentials,
    secret_key_for_role,
)
from nodegarden.flash.nvs_image import NVS_NAMESPACE
from nodegarden.init.mosquitto import generate_password_file
from nodegarden.init.seed import run_seed
from nodegarden.settings.api import router as settings_router
from nvs_reader import read_nvs
from test_journal_api import ASGITestClient

# The firmware-facing board id — see nvs_image.PROVISIONING_SCHEMA.
BOARD_PROFILE_ID = "bp_devkit38"

requires_mosquitto_passwd = pytest.mark.skipif(
    shutil.which("mosquitto_passwd") is None,
    reason="mosquitto_passwd not installed",
)
requires_broker = pytest.mark.skipif(
    shutil.which("mosquitto") is None or shutil.which("mosquitto_sub") is None,
    reason="mosquitto broker/clients not installed",
)


# ── Fixtures ───────────────────────────────────────────────────


def _bootstrapped_db(tmp_path: Path) -> str:
    """A migrated, seeded database with credentials bootstrapped."""
    db_path = str(tmp_path / "credentials.db")
    migrate.run_migrations(db_path)
    run_seed(db_path)
    bootstrap_credentials(db_path)
    return db_path


def _read_plaintext(db_path: str, role: str = "node_shared") -> str:
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT secret_blob FROM hub_secrets WHERE secret_key=? AND status='active'",
            (secret_key_for_role(role),),
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _read_hash(db_path: str, role: str = "node_shared") -> str:
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT password_hash FROM broker_credentials WHERE role=? AND status='active'",
            (role,),
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


from firmware_store_double import StubFirmwareStore as _StubFirmwareStore


def _app(db: SQLiteManager, tmp_path: Path) -> FastAPI:
    app = FastAPI()
    app.include_router(flash_router)
    app.include_router(settings_router)
    app.dependency_overrides[get_db] = lambda: db
    app.state.firmware_store = _StubFirmwareStore(tmp_path / "firmware.bin")
    app.state.settings = {}
    return app


# ── Isolated broker harness ────────────────────────────────────


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class IsolatedBroker:
    """A throwaway Mosquitto on loopback with its own config + password file.

    Never touches the developer's real broker or its node credentials.
    """

    def __init__(self, password_file: str, workdir: Path):
        self.password_file = password_file
        self.workdir = workdir
        self.port = _free_port()
        self.proc = None

    def __enter__(self):
        conf = self.workdir / "test-mosquitto.conf"
        conf.write_text(
            f"listener {self.port} 127.0.0.1\n"
            f"allow_anonymous false\n"
            f"password_file {self.password_file}\n"
            f"persistence false\n"
        )
        self.proc = subprocess.Popen(
            ["mosquitto", "-c", str(conf)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(0.2)
                if s.connect_ex(("127.0.0.1", self.port)) == 0:
                    return self
            if self.proc.poll() is not None:
                raise RuntimeError("test broker exited during startup")
            time.sleep(0.1)
        raise RuntimeError("test broker did not become ready")

    def __exit__(self, *_a):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        return False

    def accepts(self, username: str, password: str) -> bool:
        """True if the broker authenticates this pair. Output is discarded."""
        result = subprocess.run(
            ["mosquitto_sub", "-h", "127.0.0.1", "-p", str(self.port),
             "-u", username, "-P", password, "-t", "ng/test", "-E"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
        return result.returncode == 0


# ── Bootstrap (§19) ────────────────────────────────────────────


@requires_mosquitto_passwd
def test_bootstrap_stores_plaintext_and_derived_hash(tmp_path):
    """Fresh state gets a plaintext secret AND a corresponding hash."""
    db_path = _bootstrapped_db(tmp_path)

    for role in ROLES:
        plaintext = _read_plaintext(db_path, role)
        password_hash = _read_hash(db_path, role)

        assert plaintext, f"no canonical plaintext for {role}"
        assert password_hash, f"no broker credential for {role}"
        assert is_mosquitto_hash(password_hash), (
            f"{role}: password_hash must hold a mosquitto hash, not plaintext"
        )
        assert not is_mosquitto_hash(plaintext), (
            f"{role}: hub_secrets must hold plaintext, not a hash"
        )
        assert (plaintext != password_hash), (
            f"{role}: plaintext and hash must not be the same value"
        )


@requires_mosquitto_passwd
def test_bootstrap_is_idempotent(tmp_path):
    """Re-running bootstrap keeps the existing credential (no silent rotation)."""
    db_path = _bootstrapped_db(tmp_path)
    before = _read_plaintext(db_path)

    bootstrap_credentials(db_path)

    assert (_read_plaintext(db_path) == before), "bootstrap must not rotate an existing secret"


@requires_mosquitto_passwd
@requires_broker
def test_bootstrapped_credential_authenticates_against_broker(tmp_path):
    """The generated password_file really authenticates the canonical secret."""
    db_path = _bootstrapped_db(tmp_path)
    password_file = str(tmp_path / "password_file")
    generate_password_file(db_path, password_file)

    plaintext = _read_plaintext(db_path)
    password_hash = _read_hash(db_path)

    with IsolatedBroker(password_file, tmp_path) as broker:
        assert broker.accepts(ROLES["node_shared"], plaintext), (
            "broker rejected the canonical node secret"
        )
        assert not broker.accepts(ROLES["node_shared"], password_hash), (
            "broker accepted the stored hash as a password — hash must not be usable"
        )


# ── Flash config blob (§20) ────────────────────────────────────


def _post_binary(app, path: str, payload: dict) -> bytes:
    """POST returning raw bytes — the shared client assumes UTF-8 bodies."""
    from urllib.request import Request as UrlRequest, urlopen

    with ASGITestClient(app) as client:
        request = UrlRequest(
            f"http://127.0.0.1:{client.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=15) as response:
            assert response.status == 200, f"{path} failed: {response.status}"
            return response.read()


def _provisioned_entries(app) -> dict:
    """Fetch the NVS provisioning image and decode what the node will read."""
    raw = _post_binary(app, "/api/flash/nvs-image", {
        "board_profile_id": BOARD_PROFILE_ID,
        "wifi_ssid": "test-ssid",
        "wifi_password": "test-wifi-pw",
    })
    return read_nvs(raw)[NVS_NAMESPACE]


@requires_mosquitto_passwd
def test_nvs_provisions_plaintext_never_hash(tmp_path):
    """What the ESP32 reads from NVS is the plaintext, not password_hash."""
    db_path = _bootstrapped_db(tmp_path)
    db = SQLiteManager(db_path)
    entries = _provisioned_entries(_app(db, tmp_path))

    plaintext = _read_plaintext(db_path)
    password_hash = _read_hash(db_path)
    provisioned = entries["mqtt_pass"].value

    assert (provisioned == plaintext), "NVS password must equal the canonical secret"
    assert (provisioned != password_hash), "NVS password must NOT be the stored hash"
    assert not is_mosquitto_hash(provisioned), "NVS password must not be a hash"
    assert (entries["mqtt_user"].value == ROLES["node_shared"]), "unexpected node username"


@requires_mosquitto_passwd
@requires_broker
def test_nvs_credential_is_accepted_by_broker(tmp_path):
    """End-to-end: what we flash into NVS is exactly what the broker accepts."""
    db_path = _bootstrapped_db(tmp_path)
    db = SQLiteManager(db_path)
    entries = _provisioned_entries(_app(db, tmp_path))

    password_file = str(tmp_path / "password_file")
    generate_password_file(db_path, password_file)

    with IsolatedBroker(password_file, tmp_path) as broker:
        assert broker.accepts(
            entries["mqtt_user"].value, entries["mqtt_pass"].value
        ), "broker rejected the credential from the provisioning image"


@requires_mosquitto_passwd
def test_download_package_carries_same_credential(tmp_path):
    """Path C (download package) ships the identical config blob."""
    db_path = _bootstrapped_db(tmp_path)
    db = SQLiteManager(db_path)
    app = _app(db, tmp_path)

    raw = _post_binary(app, "/api/flash/download-package", {
        "board_profile_id": BOARD_PROFILE_ID,
        "wifi_ssid": "test-ssid",
        "wifi_password": "test-wifi-pw",
    })

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        packaged = read_nvs(zf.read("nvs.bin"))[NVS_NAMESPACE]

    plaintext = _read_plaintext(db_path)
    password_hash = _read_hash(db_path)

    assert (packaged["mqtt_pass"].value == plaintext), (
        "download package must provision the canonical secret"
    )
    assert (packaged["mqtt_pass"].value != password_hash), (
        "download package must not provision the stored hash"
    )


def _code_lines(module) -> str:
    """Module source with comment text removed (prose may name password_hash)."""
    out = []
    for line in inspect.getsource(module).splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        out.append(line.split("#", 1)[0] if "#" in line else line)
    return "\n".join(out)


def test_no_flash_path_reads_password_hash():
    """Structural guard: no flash code path may source a node password from the hash."""
    source = _code_lines(flash_api)
    assert "password_hash" not in source, (
        "flash/api.py references password_hash — the node credential must come "
        "from the canonical plaintext in hub_secrets"
    )


def test_hub_direct_shares_the_provisioning_builder():
    """Path B (hub-direct) must not build its own credential material.

    It builds the canonical flash plan, and the plan builder is the only
    caller of the shared provisioning builder — one credential authority for
    all three flash paths.
    """
    assert "_build_plan(" in inspect.getsource(flash_api.start_hub_direct_flash), (
        "hub-direct must go through the canonical flash plan"
    )
    assert "_build_provisioning_image(" in inspect.getsource(flash_api._build_plan), (
        "the flash plan must reuse the shared provisioning builder so all "
        "flash paths share one credential authority"
    )


# ── Rotation (§21) ─────────────────────────────────────────────


def _rotate(app, role: str = "node_shared"):
    with ASGITestClient(app) as client:
        return client.post("/api/settings/broker/rotate", json={"role": role})


@requires_mosquitto_passwd
def test_rotation_updates_every_representation(tmp_path):
    """Rotation moves plaintext AND hash to the same new credential state."""
    db_path = _bootstrapped_db(tmp_path)
    db = SQLiteManager(db_path)

    old_plaintext = _read_plaintext(db_path)
    old_hash = _read_hash(db_path)

    response = _rotate(_app(db, tmp_path))
    assert response.status_code == 200, f"rotation failed: {response.status_code}"

    new_plaintext = _read_plaintext(db_path)
    new_hash = _read_hash(db_path)

    assert (new_plaintext != old_plaintext), "rotation must change the canonical secret"
    assert (new_hash != old_hash), "rotation must change the derived hash"
    assert is_mosquitto_hash(new_hash), (
        "rotation must store a mosquitto hash in password_hash, never plaintext"
    )
    assert (new_plaintext != new_hash), "plaintext and hash must not be the same value"
    assert not is_mosquitto_hash(new_plaintext), "hub_secrets must keep plaintext"


@requires_mosquitto_passwd
def test_rotation_reports_broker_restart_honestly(tmp_path):
    """The response must not imply Mosquitto already serves the new credential."""
    db_path = _bootstrapped_db(tmp_path)
    db = SQLiteManager(db_path)

    payload = _rotate(_app(db, tmp_path)).json()

    assert payload["broker_restart_required"] is True, (
        "Phase 1 rotation is not live — the response must say a restart is required"
    )
    assert "warning" in payload, "node_shared rotation must keep its re-flash warning"


@requires_mosquitto_passwd
@requires_broker
def test_rotation_old_rejected_new_accepted(tmp_path):
    """After rotation + password_file regeneration the broker flips credential."""
    db_path = _bootstrapped_db(tmp_path)
    db = SQLiteManager(db_path)
    username = ROLES["node_shared"]

    old_plaintext = _read_plaintext(db_path)
    assert _rotate(_app(db, tmp_path)).status_code == 200
    new_plaintext = _read_plaintext(db_path)

    # This is what init does on the next stack start.
    password_file = str(tmp_path / "password_file")
    generate_password_file(db_path, password_file)

    with IsolatedBroker(password_file, tmp_path) as broker:
        assert broker.accepts(username, new_plaintext), (
            "broker must accept the rotated credential"
        )
        assert not broker.accepts(username, old_plaintext), (
            "broker must stop accepting the pre-rotation credential"
        )


@requires_mosquitto_passwd
def test_rotation_provisioning_follows_rotation(tmp_path):
    """A node flashed after rotation gets the rotated secret."""
    db_path = _bootstrapped_db(tmp_path)
    db = SQLiteManager(db_path)
    app = _app(db, tmp_path)

    assert _rotate(app).status_code == 200
    entries = _provisioned_entries(app)

    assert (entries["mqtt_pass"].value == _read_plaintext(db_path)), (
        "provisioning image must serve the rotated canonical secret"
    )


@requires_mosquitto_passwd
def test_rotation_is_atomic_when_hash_derivation_fails(tmp_path, monkeypatch):
    """A failure deriving the hash must leave the stored state untouched."""
    db_path = _bootstrapped_db(tmp_path)
    db = SQLiteManager(db_path)

    before_plaintext = _read_plaintext(db_path)
    before_hash = _read_hash(db_path)

    import nodegarden.settings.api as settings_api

    def _boom(username, password):
        raise RuntimeError("mosquitto_passwd exploded")

    monkeypatch.setattr(settings_api, "_compute_mosquitto_hash", _boom)

    response = _rotate(_app(db, tmp_path))

    assert response.status_code == 500, "a failed rotation must not report success"
    assert (_read_plaintext(db_path) == before_plaintext), (
        "failed rotation must not change the canonical secret"
    )
    assert (_read_hash(db_path) == before_hash), (
        "failed rotation must not change the stored hash"
    )


@requires_mosquitto_passwd
def test_failed_rotation_error_never_leaks_password(tmp_path, monkeypatch):
    """Error responses must not echo credential material."""
    db_path = _bootstrapped_db(tmp_path)
    db = SQLiteManager(db_path)

    import nodegarden.settings.api as settings_api
    captured = {}

    def _boom(username, password):
        captured["password"] = password
        raise RuntimeError(f"failure containing the secret {password}")

    monkeypatch.setattr(settings_api, "_compute_mosquitto_hash", _boom)

    response = _rotate(_app(db, tmp_path))

    assert captured, "the hash derivation should have been attempted"
    assert (captured["password"] not in response.text), (
        "the API response leaked the candidate password"
    )


# ── Legacy mixed-state reconciliation (§17) ────────────────────


def _simulate_legacy_rotation(db_path: str, role: str = "node_shared") -> str:
    """Reproduce the pre-fix bug: plaintext written into password_hash.

    hub_secrets and the password_file keep the ORIGINAL credential, which is
    what Mosquitto and every already-flashed node still use.
    """
    stray_plaintext = "legacyPlaintextWrittenByOldRotation"
    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        conn.execute(
            "UPDATE broker_credentials SET password_hash=? WHERE role=? AND status='active'",
            (stray_plaintext, role),
        )
    finally:
        conn.close()
    return stray_plaintext


@requires_mosquitto_passwd
def test_reconcile_repairs_plaintext_in_password_hash(tmp_path):
    """Reconciliation restores a real hash derived from the canonical secret."""
    db_path = _bootstrapped_db(tmp_path)
    canonical = _read_plaintext(db_path)
    stray = _simulate_legacy_rotation(db_path)

    assert (_read_hash(db_path) == stray), "fixture did not reproduce the legacy state"

    repaired = reconcile_credentials(db_path)

    assert ("node_shared" in repaired), "reconciliation should have repaired node_shared"
    assert is_mosquitto_hash(_read_hash(db_path)), "password_hash must hold a hash again"
    assert (_read_plaintext(db_path) == canonical), (
        "reconciliation must NOT change the canonical secret — that would lock out nodes"
    )


@requires_mosquitto_passwd
@requires_broker
def test_reconcile_keeps_existing_nodes_working(tmp_path):
    """After repair the broker still accepts the credential flashed to nodes."""
    db_path = _bootstrapped_db(tmp_path)
    canonical = _read_plaintext(db_path)
    _simulate_legacy_rotation(db_path)

    reconcile_credentials(db_path)

    password_file = str(tmp_path / "password_file")
    generate_password_file(db_path, password_file)

    with IsolatedBroker(password_file, tmp_path) as broker:
        assert broker.accepts(ROLES["node_shared"], canonical), (
            "reconciliation locked out nodes holding the canonical secret"
        )


@requires_mosquitto_passwd
def test_reconcile_is_idempotent(tmp_path):
    """Healthy state is a no-op; repeated runs are stable."""
    db_path = _bootstrapped_db(tmp_path)

    assert (reconcile_credentials(db_path) == []), "healthy install must not be touched"

    _simulate_legacy_rotation(db_path)
    reconcile_credentials(db_path)
    first = _read_hash(db_path)

    assert (reconcile_credentials(db_path) == []), "second run must be a no-op"
    assert (_read_hash(db_path) == first), "repeated reconciliation must be stable"


@requires_mosquitto_passwd
def test_reconcile_after_fixed_rotation_is_noop(tmp_path):
    """The fixed rotation leaves nothing for reconciliation to repair."""
    db_path = _bootstrapped_db(tmp_path)
    db = SQLiteManager(db_path)

    assert _rotate(_app(db, tmp_path)).status_code == 200

    assert (reconcile_credentials(db_path) == []), (
        "a rotation done by the fixed endpoint must not need repair"
    )
