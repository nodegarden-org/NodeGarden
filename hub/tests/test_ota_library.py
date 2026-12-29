"""P6.5b Firmware Library, using the same isolated Hub as the P4.2 recordings.

A listing only conveys metadata. A verdict has to follow a fresh binding
of that specific artifact, and an update still goes through its own binding
and creation checks. Nothing in this module dispatches a command.
"""

from pathlib import Path

import pytest

from nodegarden.commands.service import create_command
from nodegarden.ota import api, operations as ops
from ota_operation_fixtures import add_node
from test_alpha_p4_ota_fixtures import (
    BUILD, MAIN_NOTES, NEXT_BUILD, NEXT_VERSION, NODE, OLDER, OLDER_NOTES,
    REBUILD, VERSION, Hub, _drive, _json, _post, _report_running,
    _store_degraded, _store_failed, candidate, usb_bytes,
)
from test_ota_artifact_store import _make_writable


@pytest.fixture
def hub(tmp_path):
    h = Hub(tmp_path, "library")
    try:
        yield h
    finally:
        h.close()


def status(hub, sha=None):
    path = "/api/ota?library=true"
    if sha is not None:
        path += "&artifact_sha256=" + sha
    return _json(hub.route.http.get(path))


def library(hub, sha=None):
    return status(hub, sha)["library"]


def selected(result):
    return next(e for e in result["entries"] if e["sha256"] == result["selected_sha256"])


def test_library_absent_still_has_nodes_and_keeps_plain_status_contract(hub):
    plain = hub.status()
    assert "library" not in plain
    result = status(hub)
    assert result.pop("library") == {
        "listable": True, "entries": [], "selected_sha256": None,
        "blocked_reason": None, "current_node_ids": [], "ready_node_ids": [],
        "config_unconfirmed_node_ids": [],
    }
    assert result == plain
    assert [n["node_id"] for n in result["nodes"]] == [NODE]


def test_library_only_binds_current_and_selected_once_each(hub, monkeypatch):
    uploads = hub.publish_library()
    main = uploads["main"]["sha256"]
    older = uploads["older"]["sha256"]
    for i in range(40):
        add_node(hub.db, f"legacy-{i}")
    store = hub.route.app.state.firmware_store
    verified = []
    open_strict = store.open_artifact_strict

    def record(sha):
        verified.append(sha)
        return open_strict(sha)

    monkeypatch.setattr(store, "open_artifact_strict", record)
    first = library(hub)
    assert verified == [main]
    assert first["listable"]
    assert first["selected_sha256"] == main
    assert first["entries"][0] == selected(first)
    assert selected(first)["changelog"] == MAIN_NOTES
    assert selected(first)["current"] is True
    assert all(f["verdict"] is None for f in first["entries"][1:])
    assert {f["sha256"] for f in first["entries"]} == {u["sha256"] for u in uploads.values()}
    assert len(first["entries"]) == 4

    verified.clear()
    assert library(hub, main) == first
    assert verified == [main]
    verified.clear()
    result = library(hub, older)
    assert verified == [main, older]
    assert result["ready_node_ids"] == [NODE]
    entry = selected(result)
    assert entry == {
        "version": OLDER[0], "build_hash": OLDER[1], "changelog": OLDER_NOTES,
        "file_size": uploads["older"]["file_size"], "sha256": older,
        "uploaded_at": store.get_artifact(older).manifest["uploaded_at"],
        "current": False, "verdict": {"compatible": True, "reason_code": None},
    }
    rebuild = selected(library(hub, uploads["rebuild"]["sha256"]))
    assert rebuild["version"] == VERSION and rebuild["build_hash"] == REBUILD[1]
    assert rebuild["changelog"] is None
    assert store.describe_current()["firmware"]["sha256"] == main
    assert hub.conn.execute("SELECT COUNT(*) FROM ota_operations").fetchone()[0] == 0


def test_an_unknown_or_malformed_choice_never_borrows_the_hub_default(hub):
    hub.publish()
    absent = library(hub, "0" * 64)
    assert absent["selected_sha256"] is None
    assert absent["current_node_ids"] == absent["ready_node_ids"] == []
    for bad in ("", "not-a-sha", "a" * 63, "A" * 64, "a" * 64 + "%0A"):
        r = hub.route.http.get("/api/ota?library=true&artifact_sha256=" + bad)
        assert r.status_code == 422
        assert r.json()["detail"]["error"] == "invalid_artifact"


def test_usb_only_never_borrows_a_verdict_in_either_direction(hub):
    files = hub.publish_library()
    other = library(hub, files["usb_older"]["sha256"])
    assert selected(other)["verdict"] == {
        "compatible": False, "reason_code": "artifact_identity_missing"}
    assert other["ready_node_ids"] == []
    hub.publish(usb_bytes(4500), "0.3.0", "usb-only")
    info = status(hub, files["main"]["sha256"])
    assert not info["current_firmware_ota_v1"]["compatible"]
    assert selected(info["library"])["verdict"]["compatible"]
    assert info["library"]["ready_node_ids"] == [NODE]


def test_running_sha_beats_labels_for_both_selections_and_legacy_falls_back(hub):
    files = hub.publish_library()
    _report_running(hub)
    # The runtime table and live v1 session disagree. Only the live image
    # identifies the running bytes. A legacy row has labels alone.
    hub.conn.execute("UPDATE node_runtime_state SET fw_version=?, fw_build_hash=?", OLDER)
    add_node(hub.db, "legacy", fw=OLDER)
    now = status(hub)
    assert not any(n["is_current"] for n in now["nodes"])
    assert now["library"]["current_node_ids"] == [NODE]
    assert now["library"]["ready_node_ids"] == []
    old = library(hub, files["older"]["sha256"])
    assert old["current_node_ids"] == ["legacy"]
    assert old["ready_node_ids"] == [NODE]
    hub.conn.execute("UPDATE node_runtime_state SET generation_id='old' WHERE node_id='legacy'")
    changed = status(hub, files["older"]["sha256"])
    assert changed["library"]["current_node_ids"] == []
    assert next(n for n in changed["nodes"] if n["node_id"] == "legacy")["fw_version"] is None


def test_selected_binding_is_rechecked_after_a_successful_preview(hub):
    sha = hub.publish_library()["older"]["sha256"]
    assert library(hub, sha)["ready_node_ids"] == [NODE]
    binary = Path(hub.route.app.state.firmware_store.get_artifact(sha).binary_path)
    _make_writable(binary)
    data = bytearray(binary.read_bytes())
    data[-1] ^= 0xff
    binary.write_bytes(data)
    result = library(hub, sha)
    assert result["ready_node_ids"] == []
    assert selected(result)["verdict"] == {
        "compatible": False, "reason_code": "artifact_unavailable"}
    response = _post(hub.route, "/api/ota/update", {
        "node_ids": [NODE], "artifact_sha256": sha, "request_key": "reviewed"})
    assert response.status_code == 500
    assert response.json()["detail"]["error"] == "firmware_integrity_failed"
    assert hub.conn.execute("SELECT COUNT(*) FROM ota_operations").fetchone()[0] == 0


def test_failed_scan_does_not_expose_library_but_still_reports_nodes(hub, monkeypatch):
    hub.publish_library()
    _store_failed(hub, monkeypatch)
    info = status(hub)
    assert info["artifact_store"]["state"] == "failed"
    assert info["library"]["listable"] is False
    assert info["library"]["entries"] == []
    assert [n["node_id"] for n in info["nodes"]] == [NODE]


def test_withheld_current_does_not_look_like_an_empty_store(hub):
    hub.publish()
    _store_degraded(hub)
    result = library(hub)
    assert not result["listable"]
    assert result["entries"] == [] and result["ready_node_ids"] == []


def test_partial_store_quarantines_contested_bytes_only(hub):
    files = hub.publish_library()
    _store_degraded(hub)
    info = status(hub, files["main"]["sha256"])
    assert info["artifact_store"]["state"] == "degraded"
    assert info["current_firmware"] is None
    result = info["library"]
    assert result["selected_sha256"] is None
    assert {e["sha256"] for e in result["entries"]} == {
        f["sha256"] for name, f in files.items() if name != "main"}
    assert library(hub, files["older"]["sha256"])["ready_node_ids"] == [NODE]


def test_directory_io_failure_is_not_an_empty_library(hub, monkeypatch):
    files = hub.publish_library()

    def unavailable():
        raise OSError("test failure")

    monkeypatch.setattr(hub.route.app.state.firmware_store, "_scan_artifacts", unavailable)
    result = library(hub, files["older"]["sha256"])
    assert not result["listable"]
    assert result["selected_sha256"] is None
    assert not result["ready_node_ids"]
    assert [e["sha256"] for e in result["entries"]] == [files["main"]["sha256"]]


def test_gate_and_download_url_remain_authoritative(hub):
    sha = hub.publish()["sha256"]
    app = hub.route.app
    assert library(hub, sha)["ready_node_ids"] == [NODE]
    app.state.settings.hub_base_url = "https://hub.invalid"
    result = library(hub, sha)
    assert selected(result)["verdict"]["compatible"] is True
    assert result["blocked_reason"] == "hub_url_not_v1"
    assert result["ready_node_ids"] == []
    app.state.settings.hub_base_url = "http://127.0.0.1:8000"
    app.dependency_overrides[api.get_ota_gate] = lambda: ops.OtaGate(
        lambda: False, ops.node_reports_ota_capability)
    assert library(hub, sha)["ready_node_ids"] == []


def test_unconfirmed_configuration_qualifies_but_never_releases_the_hold(hub):
    hub.publish()
    conn = hub.conn
    created = hub.w.clock.iso()
    conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, "
                 "origin, created_at) VALUES (?, 2, '{}', 'user_edit', ?)", (NODE, created))
    conn.execute("INSERT INTO node_config_state (node_id, desired_config_version, sync_status, "
                 "created_at, updated_at) VALUES (?, 2, 'pending_delivery', ?, ?)",
                 (NODE, created, created))
    create_command(conn, NODE, "config", config_version=2)
    assert library(hub)["config_unconfirmed_node_ids"] == []
    conn.execute("UPDATE node_config_state SET sync_status='unknown'")
    info = status(hub)
    assert info["library"]["config_unconfirmed_node_ids"] == [NODE]
    assert info["nodes"][0]["ota_eligibility"]["reason_codes"] == ["config_pending"]
    assert info["library"]["ready_node_ids"] == []
    conn.execute("UPDATE node_config_state SET generation_id='earlier'")
    assert library(hub)["config_unconfirmed_node_ids"] == []


@pytest.mark.parametrize("state", ["unknown", "verifying"])
def test_unresolved_operations_keep_their_own_file(hub, state):
    files = hub.publish_library()
    _drive(hub, state)
    info = status(hub, files["older"]["sha256"])
    assert info["library"]["ready_node_ids"] == []
    pending = info["nodes"][0]["pending_ota"]
    assert (pending["state"], pending["artifact_sha256"]) == (state, files["main"]["sha256"])


def test_lost_response_replays_the_bound_file_after_upload(hub):
    files = hub.publish_library()
    sha = files["older"]["sha256"]
    request = {"node_ids": [NODE, "missing"], "artifact_sha256": sha,
               "request_key": "p65b-unchanged"}
    assert library(hub, sha)["ready_node_ids"] == [NODE]
    first = _json(_post(hub.route, "/api/ota/update", request))["results"]
    assert [r["status"] for r in first] == ["created", "rejected"]
    current = hub.publish(candidate(NEXT_VERSION, NEXT_BUILD), NEXT_VERSION, NEXT_BUILD)
    retry = _json(_post(hub.route, "/api/ota/update", request))["results"]
    assert [r["status"] for r in retry] == ["replayed", "rejected"]
    assert retry[0]["operation_id"] == first[0]["operation_id"]
    assert retry[0]["operation"]["artifact_sha256"] == sha
    conflict = _post(hub.route, "/api/ota/update",
                     {**request, "artifact_sha256": current["sha256"]})
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["error"] == "idempotency_conflict"
    assert hub.conn.execute("SELECT COUNT(*) FROM ota_operations").fetchone()[0] == 1


def test_identity_conflict_names_the_complete_known_digest(hub):
    files = hub.publish_library()
    for data, version, build, expected in [
        (usb_bytes(4096), VERSION, BUILD, "main"),
        (usb_bytes(4096), *OLDER, "older"),
        (candidate(*OLDER), VERSION, "different", "older"),
        (candidate(*OLDER), *OLDER, "older"),
    ]:
        refusal = hub.try_upload(data, version, build)
        assert refusal["status"] == 409
        detail = refusal["body"]["detail"]
        assert detail["error"] == "firmware_identity_conflict"
        assert files[expected]["sha256"] in detail["message"]


def test_read_errors_do_not_masquerade_as_usb_only_or_persist(hub, monkeypatch):
    sha = hub.publish_library()["older"]["sha256"]
    store = hub.route.app.state.firmware_store
    original = store.open_artifact_strict

    def unavailable(target):
        if target == sha:
            raise OSError("Error reading firmware")
        return original(target)

    with monkeypatch.context() as state:
        state.setattr(store, "open_artifact_strict", unavailable)
        result = library(hub, sha)
        assert selected(result)["verdict"] == {
            "compatible": False, "reason_code": "artifact_unreadable"}
        assert result["ready_node_ids"] == []
    assert library(hub, sha)["ready_node_ids"] == [NODE]


def test_library_retains_absent_optional_metadata_and_omits_missing_files(hub):
    import json

    sha = hub.publish_library()["older"]["sha256"]
    binary = Path(hub.route.app.state.firmware_store.get_artifact(sha).binary_path)
    manifest = binary.with_name("manifest.json")
    record = json.loads(manifest.read_text())
    for key in ("uploaded_at", "file_size", "changelog"):
        record.pop(key)
    _make_writable(manifest)
    manifest.write_text(json.dumps(record))
    entry = selected(library(hub, sha))
    assert entry["uploaded_at"] is entry["file_size"] is entry["changelog"] is None
    assert entry["verdict"]["compatible"]
    binary.rename(binary.with_name("unavailable.bin"))
    answer = library(hub, sha)
    assert answer["selected_sha256"] is None
    assert all(e["sha256"] != sha for e in answer["entries"])
