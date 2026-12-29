"""The P4.2 Firmware reference shows the Hub's own OTA answers.

The A5 connected reference (``frontend/reference/manage``) renders the
Firmware & OTA experience (UX W08.2) without a hub. Every OTA fact it shows
— a node's capability, eligibility and reasons, an operation's state,
outcome and explanation, a request's per-node result, the artifact verdict,
the artifact store's condition and the re-anchor answer — must be what the
Hub's OTA routes actually serve. A hand-written state, reason or
explanation would be a second OTA authority (OTA_HUB_PRODUCT_INTEGRATION.md
§4), and the reference would be proven against something nobody ships.

This test drives the real routes (``GET /api/ota``, ``POST /api/ota/update``,
``POST /api/ota/upload``, ``GET /api/ota/operations/{id}``,
``POST /api/ota/nodes/{id}/reanchor``) over real Hub databases, the same
worlds the OTA tests use, and writes the wire answers to ``ota-hub.json``:

- ``status``: the hub-wide answer under each artifact condition (OTA ready,
  a newer upload, USB-only, absent, unavailable in a degraded store, failed
  store, closed gate). The artifact is the Workshop's own hub artifact
  (workshop-seeds.json), so both tabs name the same file;
- ``nodes`` and ``reject``: one live v1 node per readiness the reference
  shows (eligible, already running the artifact, legacy firmware, battery,
  configuration pending, stale snapshot, fenced with re-anchor available or
  refused, counter exhausted, re-anchored), and what an update request for
  it answers;
- ``operations``: one operation per lifecycle state (all thirteen, plus the
  node's "already running" claim) on that live node, with its
  ``GET /api/ota`` node entry and its detail;
- ``update``: request results (created, replayed, rejected) and the
  whole-request ``idempotency_conflict`` refusal. ``already_current`` is a
  legacy-path answer only (M6, §10.5) and is not produced for v1 nodes;
- ``reanchor``: the success answer and refusals.

Timestamps, generated identifiers and the node identity and runtime facts
are the only values the reference rebinds (frontend ``model/otaHub.ts``);
the drift check here compares everything else exactly.

Reference-only: nothing here changes Hub behaviour. Regenerate after an
intentional OTA contract change:
  python tests/test_alpha_p4_ota_fixtures.py --write
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parents[1]))

import pytest  # noqa: E402

pytest.importorskip("fastapi", reason="route tests need FastAPI")
pytest.importorskip("uvicorn", reason="route tests need Uvicorn")

from nodegarden.api.deps import get_db  # noqa: E402
from nodegarden.ota import admission as A  # noqa: E402
from nodegarden.ota import api  # noqa: E402
from nodegarden.ota import operations as ops  # noqa: E402
from nodegarden.ota.firmware_store import FirmwareStore  # noqa: E402
from ota_operation_fixtures import (  # noqa: E402
    BOOT_NEW, BOOT_OLD, add_node, confirmed_detail, database, event, health,
)
from test_ota_admission import NODE, World  # noqa: E402
from test_ota_execution import candidate as _candidate  # noqa: E402

FIXTURE = Path(__file__).parents[2] / "frontend/reference/manage/fixtures/ota-hub.json"
SEEDS = Path(__file__).parents[2] / "frontend/reference/manage/fixtures/workshop-seeds.json"

# One hub, one artifact: the firmware the Workshop's Fleet answers compare
# against (workshop-seeds.json), built as an OTA v1 candidate with its own
# identity record, so the Firmware page and the Workshop name the same file.
_ARTIFACT = json.loads(SEEDS.read_text(encoding="utf-8"))["artifact"]
VERSION, BUILD = _ARTIFACT["version"], _ARTIFACT["build_hash"]
# A newer upload, for "the firmware on the hub changed during review".
NEXT_VERSION, NEXT_BUILD = "0.2.4", "c51d8e07"
# The Firmware Library (P4.2-OE1): artifacts an earlier upload left on the
# hub, each addressed by its SHA-256. A rebuild under the same version, an
# older version, an older USB-only file, and two uploads the reference can
# make (one with an OTA identity, one without).
REBUILD = ("0.2.3", "5e0f9a13")
OLDER = ("0.2.2", "4a7d19e3")
USB_OLDER = ("0.2.1", "0c3b8f52")
NEXT_USB = ("0.2.4", "e2f7b0c4")
# Free-text changelogs as an upload stores them (the hub's only release-notes
# field). Illustrative reference text, marked as such wherever it is shown.
MAIN_NOTES = ("Illustrative reference notes.\n"
              "Reconnects to Wi-Fi sooner after a router restart.\n"
              "Soil moisture readings settle faster after watering.\n"
              "Fixes a rare restart when a sensor is unplugged.")
OLDER_NOTES = ("Illustrative reference notes.\n"
               "Adds support for the SHT45 air sensor.\n"
               "Fixes a reading gap after daylight-saving changes.")
USB_OLDER_NOTES = "Illustrative reference notes.\nFirst release with camera snapshots."
NEXT_NOTES = ("Illustrative reference notes.\n"
              "Lower power use while a battery node sleeps.\n"
              "Clearer reasons when a sensor stops answering.")


def candidate(version: str = VERSION, build: str = BUILD) -> bytes:
    return _candidate(f"NGFWID2|{version}|{build}|target=esp32|session=1|ota=1|jr=1|jw=1|dv=1|")


def usb_bytes(size: int) -> bytes:
    """An image without an OTA identity record: stored, flashed over USB, never sent over the air."""
    return b"\xe9" + bytes(size - 1)

STATES = ("queued", "dispatched", "downloading", "installed", "verifying", "succeeded",
          "unknown", "rolled_back", "failed", "declined", "expired", "cancelled", "abandoned",
          "declined_already_current")
#: Variants of a lifecycle state, by the state the Hub reports.
STATE_OF = {"declined_already_current": "declined"}


def _route(tmp: Path, db, sessions=None):
    from test_ota_artifact_store import _RouteClient
    import fastapi
    app = fastapi.FastAPI()
    app.include_router(api.router)
    app.state.firmware_store = FirmwareStore(str(tmp / "fw"))
    app.dependency_overrides[get_db] = lambda: db
    app.state.settings = SimpleNamespace(hub_base_url="http://127.0.0.1:8000")
    app.state.ota_sessions = sessions
    return SimpleNamespace(http=_RouteClient(app), app=app)


def _live(w: World) -> World:
    from test_ota_product_integration import live_now
    return live_now(w)


def _json(response, status=(200, 202)) -> dict:
    assert response.status_code in status, response.text
    return response.json()


def _post(route, path: str, body: dict | None = None):
    return route.http.request("POST", path, body=json.dumps(body).encode() if body is not None else b"",
                              headers={"Content-Type": "application/json"})


class Hub:
    """One Hub database with the live v1 node "Tower Climate" and its routes."""

    def __init__(self, tmp: Path, name: str, **world):
        self.dir = tmp / name
        self.dir.mkdir(parents=True)
        self.db = database(self.dir)
        self.w = _live(World(self.db, **{"executor": "ready", **world}))
        self.conn = self.db.get_connection()
        self.conn.execute("UPDATE nodes SET name = 'Tower Climate' WHERE node_id = ?", (NODE,))
        self.route = _route(self.dir, self.db, self.w.sessions)
        self.upload = None

    def publish(self, data: bytes = None, version: str = VERSION, build: str = BUILD, changelog: str | None = None) -> dict:
        # The hub's own artifact carries its release notes wherever it is published.
        if data is None and changelog is None and (version, build) == (VERSION, BUILD):
            changelog = MAIN_NOTES
        self.upload = _json(self.route.http.upload(data if data is not None else candidate(version, build), version, build, changelog))
        return self.upload

    def try_upload(self, data: bytes, version: str, build: str, changelog: str | None = None) -> dict:
        """An upload the hub may refuse: its status code and body, as answered."""
        r = self.route.http.upload(data, version, build, changelog)
        return {"status": r.status_code, "body": r.json()}

    def publish_library(self) -> dict:
        """The library hub's artifacts, oldest upload first; the hub's own artifact last (current)."""
        uploads = {
            "older": self.publish(candidate(*OLDER), *OLDER, OLDER_NOTES),
            "usb_older": self.publish(usb_bytes(4000), *USB_OLDER, USB_OLDER_NOTES),
            "rebuild": self.publish(candidate(*REBUILD), *REBUILD),
        }
        uploads["main"] = self.publish()
        return uploads

    def status(self) -> dict:
        return _json(self.route.http.get("/api/ota"))

    def node(self) -> dict:
        return next(n for n in self.status()["nodes"] if n["node_id"] == NODE)

    def binding(self):
        return ops.bind_artifact(self.route.app.state.firmware_store, self.upload["sha256"])

    def close(self):
        self.route.http.close()


def _drive(h: Hub, state: str) -> str:
    """One operation on the live node, brought into ``state`` along a legal path.

    As ``ota_operation_fixtures.drive`` — real service and product SQL, no
    state written by hand — but on the published artifact and the Hub's own
    clock, so ``GET /api/ota`` reads it as the reference shows it.
    """
    t0 = h.w.clock.t

    def at(seconds: int) -> str:
        from datetime import timedelta
        return (t0 + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")

    oid = ops.create_operation(h.db, node_id=NODE, artifact=h.binding(), now=at(0),
                               gate=ops.OtaGate(lambda: True, lambda conn, node: True),
                               request_key="ui-" + "2" * 32, request_node_ids=[NODE],
                               ).operation["operation_id"]
    if state == "queued":
        return oid
    if state == "expired":
        ops.reconcile_deadlines(h.db, now=at(24 * 3600))
        return oid
    if state == "cancelled":
        h.conn.execute(
            """UPDATE node_commands SET delivery_status = 'failed',
                   failure_reason = 'firmware_not_supported', terminal_at = ?
               WHERE command_id = (SELECT command_id FROM ota_operations WHERE operation_id = ?)""",
            (at(5), oid))
        return oid
    assert ops.mark_dispatch_attempt(h.db, oid, now=at(10))
    if state == "dispatched":
        return oid
    if state == "unknown":
        ops.reconcile_deadlines(h.db, now=at(24 * 3600))
        return oid
    if state == "abandoned":
        h.conn.execute("UPDATE nodes SET registration_generation = ? WHERE node_id = ?",
                       (f"gen_replaced_{NODE}", NODE))
        return oid
    if state == "declined":
        event(h.db, oid, "rejected", {"reason": "battery_low"}, now=at(20))
        return oid
    if state == "declined_already_current":
        # v1 is never suppressed on labels (§10.5): the node itself answers.
        event(h.db, oid, "already_current", {"fw_version": VERSION, "fw_build_hash": BUILD}, now=at(20))
        return oid
    event(h.db, oid, "accepted", now=at(20))
    if state == "downloading":
        return oid
    if state == "failed":
        event(h.db, oid, "failed", {"reason": "checksum_mismatch"}, now=at(30))
        return oid
    event(h.db, oid, "installed", {"boot_id": BOOT_OLD}, now=at(30))
    if state == "installed":
        return oid
    if state == "rolled_back":
        event(h.db, oid, "rolled_back", {"boot_id": BOOT_NEW}, now=at(40))
        return oid
    event(h.db, oid, "confirmed", confirmed_detail(version=VERSION, build=BUILD), now=at(40))
    if state == "verifying":
        return oid
    health(h.db, oid, at(101), version=VERSION, build=BUILD, uptime=61)
    health(h.db, oid, at(102), version=VERSION, build=BUILD, uptime=62)
    assert h.conn.execute("SELECT state FROM ota_operations WHERE operation_id = ?",
                          (oid,)).fetchone()[0] == "succeeded"
    return oid


def _store_degraded(h: Hub) -> None:
    """The current firmware contradicted by a second record of the same bytes."""
    from test_ota_artifact_store import _write_generation
    base = Path(h.route.app.state.firmware_store._base_path)
    _write_generation(base, candidate(), VERSION, BUILD, changelog="a different changelog")
    store = FirmwareStore(str(base))
    store.migrate()
    h.route.app.state.firmware_store = store


def _store_failed(h: Hub, monkeypatch) -> None:
    import errno
    import nodegarden.ota.firmware_store as fwstore
    real = fwstore.os.listdir

    def listdir(path="."):
        if str(path).endswith("/generations"):
            raise OSError(errno.EIO, "simulated I/O error")
        return real(path)

    monkeypatch.setattr(fwstore.os, "listdir", listdir)
    store = FirmwareStore(h.route.app.state.firmware_store._base_path)
    store.migrate()
    h.route.app.state.firmware_store = store


def _report_running(h: Hub) -> None:
    """The node reconnects from a new boot running the hub's artifact (connect, then retry)."""
    from nodegarden.ota import protocol
    running = {"slot": "ota_1", "img_state": "valid", "fw_version": VERSION, "fw_build_hash": BUILD,
               "app_sha256": h.upload["sha256"], "image_len": h.upload["file_size"]}
    new_boot = dict(running=running, boot_id="7e" * 16, session_nonce="6e" * 16, conn_seq=1)
    r = h.w.sessions.on_hello(NODE, h.w.hello("connect", **new_boot))
    challenge = protocol.parse("grant", r.publish[0][1]).message["challenge"]
    r = h.w.sessions.on_hello(NODE, h.w.hello("retry", challenge, **new_boot))
    assert r.outcome == "promoted", r.outcome


_UPLOADS = {
    "compatible": (candidate(NEXT_VERSION, NEXT_BUILD), (NEXT_VERSION, NEXT_BUILD), NEXT_NOTES),
    "usb_only": (usb_bytes(4200), NEXT_USB, None),
}


def _library(tmp: Path) -> dict:
    h = Hub(tmp, "library")
    # The reference uploads share one second. Keep the store's real
    # (uploaded_at, sha256) ordering even across a wall-clock tick.
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("nodegarden.ota.firmware_store._now", lambda: "2026-12-14T08:15:49Z")
        uploads = h.publish_library()
    store = h.route.app.state.firmware_store
    current = h.upload["sha256"]
    artifacts = []
    for a in store.list_artifacts():
        binding = ops.bind_artifact(store, a.sha256)
        upload = next(u for u in uploads.values() if u["sha256"] == a.sha256)
        artifacts.append({
            "manifest": {k: a.manifest.get(k) for k in ("version", "build_hash", "sha256", "file_size", "uploaded_at", "changelog")},
            # The upload's early verdict: what the hub said when the file arrived.
            "upload_ota_v1": {"compatible": upload["ota_v1"]["compatible"], "reason_code": upload["ota_v1"]["reason_code"]},
            # What a request naming this SHA-256 is checked against (operations.bind_artifact).
            "binding": {"size": binding.size, "v1_incompatibility": binding.v1_incompatibility},
        })
    lib: dict = {"current_sha256": current, "artifacts": artifacts, "status": h.status()}
    # A request may name any stored artifact; an unknown SHA-256 is refused as a whole.
    requests = {}
    for key, version_build in (("older", OLDER), ("rebuild", REBUILD), ("usb_older", USB_OLDER)):
        sha = next(x["manifest"]["sha256"] for x in artifacts if (x["manifest"]["version"], x["manifest"]["build_hash"]) == version_build)
        hub = Hub(tmp, f"library-request-{key}")
        hub.publish_library()
        body = {"node_ids": [NODE], "artifact_sha256": sha, "request_key": f"ui-library-{key}"}
        requests[key] = _json(_post(hub.route, "/api/ota/update", body))
        hub.close()
    unknown = _post(h.route, "/api/ota/update", {"node_ids": [NODE], "artifact_sha256": "0" * 64, "request_key": "ui-library-unknown"})
    requests["unknown"] = {"status": unknown.status_code, "body": unknown.json()}
    lib["requests"] = requests
    # Uploads: each makes the uploaded file the hub's current firmware (the
    # upload contract), and the hub-wide answer after it.
    lib["after_upload"] = {}
    for key, (data, (version, build), notes) in _UPLOADS.items():
        lib["after_upload"][key] = {"upload": h.publish(data, version, build, notes), "status": h.status()}
    # The hub's refusals, each as answered.
    lib["upload_refused"] = {
        # The hub's own labels on other bytes.
        "identity_conflict": h.try_upload(usb_bytes(4096), VERSION, BUILD),
        "invalid_firmware": h.try_upload(b"not a firmware image", "0.2.5", "a1b2c3d4"),
        "too_large": h.try_upload(b"\xe9" + bytes(api._FALLBACK_MAX_UPLOAD_BYTES), "0.2.5", "a1b2c3d4"),
    }
    h.close()
    return lib


def generate(tmp: Path, monkeypatch) -> dict:
    out: dict = {"status": {}, "nodes": {}, "reject": {}, "reject_usb": {}, "operations": {}, "update": {}, "reanchor": {}}

    # ── Hub-wide conditions ───────────────────────────────────────────────
    h = Hub(tmp, "ready")
    out["status"]["absent"] = h.status()
    h.publish()
    out["status"]["ota_ready"] = h.status()
    out["nodes"]["eligible"] = h.node()
    # Requests: created, replayed, whole-request conflict.
    body = {"node_ids": [NODE], "artifact_sha256": h.upload["sha256"], "request_key": "ui-" + "1" * 32}
    out["update"]["created"] = _json(_post(h.route, "/api/ota/update", body))
    out["reject"]["eligible"] = out["update"]["created"]["results"][0]
    out["update"]["replayed"] = _json(_post(h.route, "/api/ota/update", body))
    conflict = _post(h.route, "/api/ota/update", {**body, "node_ids": [NODE, "n_other"]})
    assert conflict.status_code == 409
    out["update"]["idempotency_conflict"] = {"status": 409, "body": conflict.json()}
    out["update"]["rejected_in_progress"] = _json(_post(
        h.route, "/api/ota/update", {**body, "request_key": "ui-" + "3" * 32}))
    h.close()

    h = Hub(tmp, "next")
    h.publish()
    h.publish(candidate(NEXT_VERSION, NEXT_BUILD), NEXT_VERSION, NEXT_BUILD)
    out["status"]["ota_ready_next"] = h.status()
    h.close()

    h = Hub(tmp, "usb")
    # The same labels, built without an OTA identity record: USB only.
    h.publish(b"\xe9" + bytes(4095), VERSION, BUILD)
    out["status"]["usb_only"] = h.status()
    out["upload"] = {"usb_only": h.upload}
    h.close()
    h = Hub(tmp, "upload")
    out["upload"]["compatible"] = h.publish()
    h.close()

    # ── Firmware Library (P4.2-OE1) ──────────────────────────────────────
    # No route lists the stored artifacts or says whether one of them, other
    # than the current one, is an OTA candidate (A6 requirement). The library
    # is therefore recorded from the store's own records (list_artifacts) and
    # the two checks the hub does make: the upload answer's early ota_v1
    # verdict and bind_artifact, the check every update request applies to
    # the SHA-256 it names.
    out["library"] = _library(tmp)

    h = Hub(tmp, "degraded")
    h.publish()
    _store_degraded(h)
    out["status"]["store_degraded"] = h.status()
    # Degraded quarantines only the firmware involved: another file still publishes.
    out["library"]["after_upload_degraded"] = {}
    for key, (data, (version, build), notes) in _UPLOADS.items():
        out["library"]["after_upload_degraded"][key] = {"upload": h.publish(data, version, build, notes), "status": h.status()}
    h.close()

    h = Hub(tmp, "failed")
    h.publish()
    _store_failed(h, monkeypatch)
    out["status"]["store_failed"] = h.status()
    # Publishing is fail-closed until the store's check succeeds.
    out["library"]["upload_refused"]["store_unverified"] = h.try_upload(candidate(NEXT_VERSION, NEXT_BUILD), NEXT_VERSION, NEXT_BUILD, NEXT_NOTES)
    monkeypatch.undo()
    h.close()

    h = Hub(tmp, "closed")
    h.publish()
    closed = api.ota_ops.OtaGate(lambda: False, api.ota_ops.node_reports_ota_capability)
    h.route.app.dependency_overrides[api.get_ota_gate] = lambda: closed
    out["status"]["closed_gate"] = h.status()
    h.close()

    # ── Node readiness (one live node each) ──────────────────────────────
    def node_case(name, setup=None, **world):
        hub = Hub(tmp, f"node-{name}", **world)
        # An older file without an OTA identity stays stored beside the current one.
        usb_sha = hub.publish(usb_bytes(4000), *USB_OLDER, USB_OLDER_NOTES)["sha256"]
        hub.publish()
        if setup:
            setup(hub)
        out["nodes"][name] = hub.node()
        # What an update request for this node answers, as the Hub decides it.
        body = {"node_ids": [NODE], "artifact_sha256": hub.upload["sha256"], "request_key": f"ui-case-{name}"}
        out["reject"][name] = _json(_post(hub.route, "/api/ota/update", body))["results"][0]
        # The same node, asked to install a stored file without an OTA identity (by its SHA-256).
        body = {"node_ids": [NODE], "artifact_sha256": usb_sha, "request_key": f"ui-case-usb-{name}"}
        out["reject_usb"][name] = _json(_post(hub.route, "/api/ota/update", body))["results"][0]
        return hub

    def current(x):
        # The node reports, from its own session, that it runs the hub's artifact.
        _report_running(x)
    node_case("current", current).close()
    node_case("legacy", executor="absent").close()
    node_case("battery", lambda x: x.conn.execute(
        "UPDATE node_runtime_state SET power_policy = 'battery', battery_percent = 71 WHERE node_id = ?",
        (NODE,))).close()

    def stale(x):
        from datetime import timedelta
        x.w.clock.t = x.w.clock.t - A.SNAPSHOT_MAX_AGE - timedelta(seconds=60)
        x.w.refresh()
    node_case("stale", stale).close()

    def config_pending(x):
        from nodegarden.commands import service as command_service
        x.conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, "
                       "created_at) VALUES (?, 2, '{}', 'user_edit', ?)", (NODE, x.w.clock.iso()))
        command_service.create_command(x.conn, NODE, "config", config_version=2)
    node_case("config_pending", config_pending).close()

    def fenced(x):
        x.conn.execute("UPDATE ota_node_authority SET fence = 'regressed', fence_evidence_json = ? "
                       "WHERE node_id = ?", (json.dumps({"fixture": "regressed"}), NODE))
        x.conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, "
                       "created_at) VALUES (?, 1, '{}', 'onboarding', ?)", (NODE, x.w.clock.iso()))
    hub = node_case("fenced_reanchor", fenced)
    ok = _post(hub.route, f"/api/ota/nodes/{NODE}/reanchor")
    out["reanchor"]["accepted"] = _json(ok, (200,))
    out["nodes"]["reanchored"] = hub.node()
    again = _post(hub.route, f"/api/ota/nodes/{NODE}/reanchor")
    out["reanchor"]["not_fenced"] = {"status": again.status_code, "body": again.json()}
    hub.close()

    def fenced_offline(x):
        x.conn.execute("UPDATE ota_node_authority SET fence = 'quarantined', fence_evidence_json = ?, "
                       "live_session_id = NULL WHERE node_id = ?", (json.dumps({"fixture": "quarantined"}), NODE))
    hub = node_case("fenced_refused", fenced_offline)
    refused = _post(hub.route, f"/api/ota/nodes/{NODE}/reanchor")
    out["reanchor"]["no_live_session"] = {"status": refused.status_code, "body": refused.json()}
    hub.close()

    node_case("op_seq_exhausted", lambda x: x.conn.execute(
        "UPDATE ota_node_authority SET op_seq_last = ? WHERE node_id = ?", (A.OP_SEQ_MAX, NODE))).close()
    # Node-side causes a USB reinstall addresses (presentReason remedy usb_reinstall).
    node_case("journal_not_ready", state="absent").close()
    node_case("image_unconfirmed", identity=False).close()

    # ── Operations: every lifecycle state on the live node ───────────────
    for state in STATES:
        hub = Hub(tmp, f"op-{state}")
        hub.publish()
        oid = _drive(hub, state)
        node = hub.node()
        detail = _json(hub.route.http.get(f"/api/ota/operations/{oid}"))
        entry = {"node": node, "detail": detail}
        if state == "succeeded":
            # The node then reconnects from its new boot and reports the
            # target image itself (a new session: connect, then retry). The
            # Hub's eligibility stays artifact-agnostic; the frontend's
            # runsTargetArtifact() reads this report as "already running".
            _report_running(hub)
            entry["node_after_report"] = hub.node()
        if state == "unknown":
            body = {"node_ids": [NODE], "artifact_sha256": hub.upload["sha256"],
                    "request_key": "ui-" + "5" * 32}
            out["update"]["rejected_unknown"] = _json(_post(hub.route, "/api/ota/update", body))
        out["operations"][state] = entry
        hub.close()
    return out


# ── Drift check ──────────────────────────────────────────────────────────

_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")
_VOLATILE_KEYS = {
    "operation_id", "command_id", "node_generation", "generation", "config_command_id",
    "fingerprint", "uploaded_at", "session_nonce", "boot_id", "challenge",
}
_GENERATED = re.compile(r"(ota|cmd|gen|bsl|sess)_[0-9a-zA-Z_]+|(?<=generation )[0-9a-f]{32}")


def stable(value, key: str | None = None):
    """The answer without what differs between two runs: times and generated ids."""
    if isinstance(value, dict):
        return {k: stable(v, k) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [stable(v) for v in value]
    if isinstance(value, str):
        if key in _VOLATILE_KEYS or _ISO.match(value):
            return "<volatile>"
        return _GENERATED.sub("<id>", value)
    if key in ("generation_number", "op_seq_last", "config_version", "uptime_s", "seq") and isinstance(value, int):
        return "<counter>"
    return value


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    try:
        return generate(tmp_path_factory.mktemp("p42"), mp)
    finally:
        mp.undo()


def test_the_committed_fixture_is_the_hubs_answer(generated):
    stored = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert stable(stored) == stable(generated), (
        "frontend/reference/manage/fixtures/ota-hub.json has drifted from the "
        "Hub's OTA answers; regenerate it")


def test_the_scenarios_mean_what_the_reference_claims(generated):
    s = generated["status"]
    assert s["ota_ready"]["current_firmware_state"] == "available"
    assert s["ota_ready"]["current_firmware_ota_v1"] == {"compatible": True, "reason_code": None}
    assert s["ota_ready"]["ota_support"] == {"enabled": True, "reason_code": None}
    assert s["absent"]["current_firmware_state"] == "absent" and s["absent"]["current_firmware"] is None
    assert s["usb_only"]["current_firmware_ota_v1"]["compatible"] is False
    assert s["store_degraded"]["artifact_store"]["state"] == "degraded"
    assert s["store_degraded"]["current_firmware_state"] == "unavailable"
    assert s["store_failed"]["artifact_store"]["state"] == "failed"
    assert s["closed_gate"]["ota_support"]["enabled"] is False

    n = {k: v["ota_eligibility"]["reason_codes"] for k, v in generated["nodes"].items()}
    assert n["eligible"] == [] and generated["reject"]["eligible"]["status"] == "created"
    assert n["current"] == [] and generated["nodes"]["current"]["ota_session"]["running"]["app_sha256"] == \
        s["ota_ready"]["current_firmware"]["sha256"]
    # The Hub would create it (v1 is never suppressed on labels, §10.5): the
    # frontend's runsTargetArtifact() is what keeps it out of a request.
    assert generated["reject"]["current"]["status"] == "created"
    assert (s["ota_ready"]["current_firmware"]["version"], s["ota_ready"]["current_firmware"]["build_hash"]) == (VERSION, BUILD)
    assert s["ota_ready_next"]["current_firmware"]["version"] == NEXT_VERSION
    assert s["ota_ready_next"]["current_firmware"]["sha256"] != s["ota_ready"]["current_firmware"]["sha256"]
    for case, codes in n.items():
        if codes and case != "reanchored":
            assert generated["reject"][case]["status"] == "rejected"
            assert generated["reject"][case]["reason_code"] == codes[0], case
    assert n["legacy"][0] == "node_ota_unsupported"
    assert s["closed_gate"]["nodes"][0]["ota_eligibility"]["reason_codes"] == [
        "firmware_not_supported", "executor_not_accepted"]
    assert n["battery"][0] == "power_policy_not_eligible"
    assert n["config_pending"] == ["config_pending"]
    assert n["stale"][0] == "session_snapshot_stale"
    assert n["fenced_reanchor"][0] == "authority_fenced"
    assert generated["nodes"]["fenced_reanchor"]["ota_recovery"]["reanchor"]["available"] is True
    assert generated["nodes"]["fenced_refused"]["ota_recovery"]["reanchor"] == {
        "available": False, "reason_code": "no_live_session"}
    assert n["op_seq_exhausted"] == ["op_seq_exhausted"]
    assert n["journal_not_ready"][0] == "journal_not_ready"
    assert n["image_unconfirmed"][0] == "running_image_unconfirmed"
    assert generated["nodes"]["reanchored"]["ota_authority"]["fenced"] is False
    # Re-anchor clears the hold; it does not by itself make the node ready.
    assert generated["nodes"]["reanchored"]["ota_eligible"] is False
    after = generated["operations"]["succeeded"]["node_after_report"]
    assert after["ota_session"]["running"]["app_sha256"] == generated["status"]["ota_ready"]["current_firmware"]["sha256"]

    for state in STATES:
        entry = generated["operations"][state]
        summary = entry["node"]["pending_ota"] or entry["node"]["latest_terminal_ota"]
        assert summary["state"] == STATE_OF.get(state, state) == entry["detail"]["state"]
        assert summary["artifact_sha256"] == entry["detail"]["artifact"]["sha256"]
    assert generated["operations"]["unknown"]["node"]["ota_eligibility"]["reason_codes"][0] == "ota_outcome_unknown"
    assert generated["operations"]["queued"]["node"]["ota_eligibility"]["reason_codes"][0] == "ota_in_progress"
    assert generated["operations"]["succeeded"]["node"]["latest_terminal_ota"]["installation_outcome"] == "installed_and_verified"

    u = generated["update"]
    created = u["created"]["results"][0]
    assert created["status"] == "created" and u["replayed"]["results"][0]["status"] == "replayed"
    assert u["replayed"]["results"][0]["operation_id"] == created["operation_id"]
    assert u["idempotency_conflict"]["body"]["detail"]["error"] == "idempotency_conflict"
    assert u["rejected_in_progress"]["results"][0]["reason_code"] == "ota_in_progress"
    assert "already_current" not in u  # legacy-only answer (M6, §10.5); v1 declines instead
    claim = generated["operations"]["declined_already_current"]["node"]["latest_terminal_ota"]
    assert (claim["installation_outcome"], claim["outcome_reason"]) == ("not_installed", "node_reports_already_current")
    assert u["rejected_unknown"]["results"][0]["reason_code"] == "ota_outcome_unknown"
    assert generated["reanchor"]["accepted"]["reanchored"] is True
    assert generated["reanchor"]["no_live_session"]["body"]["detail"]["error"] == "no_live_session"


def test_the_library_means_what_the_reference_claims(generated):
    """P4.2-OE1: stored artifacts by SHA-256, and what the hub checks for each."""
    lib = generated["library"]
    by_labels = {(a["manifest"]["version"], a["manifest"]["build_hash"]): a for a in lib["artifacts"]}
    assert set(by_labels) == {(VERSION, BUILD), REBUILD, OLDER, USB_OLDER}
    assert lib["current_sha256"] == by_labels[(VERSION, BUILD)]["manifest"]["sha256"] == \
        generated["status"]["ota_ready"]["current_firmware"]["sha256"]
    # Two builds of one version are two artifacts.
    assert by_labels[(VERSION, BUILD)]["manifest"]["sha256"] != by_labels[REBUILD]["manifest"]["sha256"]
    # The upload's early verdict and the request-time binding agree for every stored file.
    for a in lib["artifacts"]:
        assert a["upload_ota_v1"]["compatible"] == (a["binding"]["v1_incompatibility"] is None)
        assert a["upload_ota_v1"]["reason_code"] == a["binding"]["v1_incompatibility"]
    assert by_labels[USB_OLDER]["binding"]["v1_incompatibility"] == "artifact_identity_missing"
    assert by_labels[REBUILD]["manifest"]["changelog"] is None
    assert by_labels[(VERSION, BUILD)]["manifest"]["changelog"] == MAIN_NOTES
    # A request may name any stored file by SHA-256, older ones included: the hub has no downgrade rule.
    for key in ("older", "rebuild"):
        assert lib["requests"][key]["results"][0]["status"] == "created", key
        assert lib["requests"][key]["results"][0]["operation"]["artifact_sha256"] == lib["requests"][key]["artifact_sha256"]
    usb = lib["requests"]["usb_older"]["results"][0]
    assert (usb["status"], usb["reason_code"]) == ("rejected", "artifact_identity_missing")
    assert lib["requests"]["unknown"]["body"]["detail"]["error"] == "artifact_not_found"
    # An upload makes the uploaded file the hub's current firmware.
    for key, (_, labels, notes) in _UPLOADS.items():
        after = lib["after_upload"][key]
        assert (after["status"]["current_firmware"]["version"], after["status"]["current_firmware"]["build_hash"]) == labels
        assert after["status"]["current_firmware"]["sha256"] == after["upload"]["sha256"]
        assert after["status"]["current_firmware"]["changelog"] == notes
        assert after["status"]["current_firmware_ota_v1"]["compatible"] is (key == "compatible")
        deg = lib["after_upload_degraded"][key]["status"]
        assert deg["artifact_store"]["state"] == "degraded" and deg["current_firmware_state"] == "available"
    refused = {k: (v["status"], v["body"]["detail"]["error"]) for k, v in lib["upload_refused"].items()}
    assert refused == {
        "identity_conflict": (409, "firmware_identity_conflict"),
        "invalid_firmware": (422, "invalid_firmware"),
        "too_large": (413, "firmware_too_large"),
        "store_unverified": (503, "firmware_store_unverified"),
    }
    # A v1 node refuses a file without an OTA identity before anything else; a legacy node answers as legacy.
    assert generated["reject_usb"]["battery"]["reason_code"] == "artifact_identity_missing"
    assert generated["reject_usb"]["legacy"]["reason_code"] == "node_ota_unsupported"


if __name__ == "__main__":
    if sys.argv[1:] != ["--write"]:
        sys.exit("usage: test_alpha_p4_ota_fixtures.py --write")
    mp = pytest.MonkeyPatch()
    with tempfile.TemporaryDirectory() as tmp:
        fixture = generate(Path(tmp), mp)
    mp.undo()
    FIXTURE.write_text(json.dumps(fixture, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {FIXTURE}")
