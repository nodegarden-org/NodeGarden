"""The P4 Hardware Workshop reference shows real Fleet answers.

The A5 connected reference (``frontend/reference/manage``) renders the
Hardware Workshop (UX W08.1) without a hub. It reads its ``GET /api/fleet``
answers from a fixture file. That file must be what the Hub's Fleet read
model actually serves for the same nodes: a hand-written section, setup
stage, reason, severity or detail would be a second technical authority
(FLEET_CONTRACT.md §2, §6, §11), and the reference would be proven correct
against something nobody ships.

``workshop-seeds.json`` is the single source of the reference installation.
This test seeds a real Hub database from it (nodes, runtime state, applied
configuration and config state, sensor errors, telemetry through the same
fake Influx the Fleet backend tests use, and the firmware artifact
manifest), calls the real ``GET /api/fleet`` route and writes the wire
answers to ``fleet-hub.json``:

- ``responses``: every seed under the four evidence conditions (telemetry
  available or unavailable × firmware artifact present or absent);
- ``attention``: the same with ``?attention=true`` (backend-owned filter,
  FLEET_CONTRACT.md §30.1);
- ``templates``: one Hub answer per lifecycle state the reference can reach
  at runtime (a setup started in the P3 wizard, a first reading arriving),
  so the fixture hub never classifies a node itself.

Each seeded channel is one applied device keyed by its measurement id; the
Fleet verdict depends only on how many expected readings are current,
stale, failed or never reported, which this preserves exactly.

Reference-only: nothing here changes Hub behaviour. Regenerate after an
intentional Fleet or seed change:
  .venv/bin/python tests/test_alpha_p4_reference_fixtures.py --write
"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from fastapi import FastAPI  # noqa: E402

import nodegarden.fleet.service as fleet_service  # noqa: E402
from nodegarden.api.fleet import router as fleet_router  # noqa: E402
from nodegarden.db.sqlite import SQLiteManager  # noqa: E402
from nodegarden.init.migrate import run_migrations  # noqa: E402
from nodegarden.init.seed import run_seed  # noqa: E402
from test_fleet_backend import (  # noqa: E402
    FakeFirmwareStore,
    FakeInflux,
    NoSessions,
    add_node,
    add_sensor_error,
)
from test_journal_api import ASGITestClient  # noqa: E402

MANAGE = Path(__file__).parents[2] / "frontend/reference/manage/fixtures"
SEEDS = MANAGE / "workshop-seeds.json"
FIXTURE = MANAGE / "fleet-hub.json"

CONDITIONS = {
    "measurements=available|artifact=present": (True, True),
    "measurements=unavailable|artifact=present": (False, True),
    "measurements=available|artifact=absent": (True, False),
    "measurements=unavailable|artifact=absent": (False, False),
}

# Runtime lifecycle states the fixture hub can reach after a reload of the
# seed: what the P3 wizard and the explicit data events produce. Every
# template node is wired, online, on the Hub artifact and placed.
TEMPLATES = {
    "setup:discovered": {"provisioning": "discovered", "sync": "missing", "readings": "none", "placed": False},
    "setup:awaiting_configuration": {"provisioning": "onboarding", "sync": "unknown", "readings": "none"},
    "setup:config_sending": {"provisioning": "onboarding", "sync": "pending_delivery", "readings": "none"},
    "setup:config_awaiting_confirmation": {"provisioning": "onboarding", "sync": "pending_ack", "readings": "none"},
    "setup:config_rejected": {"provisioning": "onboarding", "sync": "rejected", "readings": "none"},
    "setup:awaiting_placement": {"provisioning": "onboarding", "sync": "in_sync", "readings": "none"},
    "operational:awaiting_first_readings": {"readings": "awaiting"},
    "operational:current": {"readings": "current"},
    "operational:failed": {"readings": "failed"},
    "operational:camera": {"readings": "none", "camera": True},
    "operational:config_rejected": {"readings": "current", "sync": "rejected"},
    **{f"operational:unavailable:{n}": {"readings": "partial_failed", "failed": n} for n in (1, 2, 3)},
}


def _parse(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _database(directory: Path, seed: dict, now_text: str) -> SQLiteManager:
    path = str(directory / "fleet.db")
    run_migrations(path)
    run_seed(path)
    db = SQLiteManager(path)
    conn = db.get_connection()
    for garden in seed["gardens"]:
        conn.execute("INSERT INTO gardens VALUES (?,?,NULL,0,?,?)",
                     (garden["id"], garden["name"], now_text, now_text))
    for system in seed["systems"]:
        conn.execute("INSERT INTO systems VALUES (?,?,?,?,?)",
                     (system["id"], system["gardenId"], system["name"], now_text, now_text))
    return db


def _config(node: dict) -> dict:
    channels = node.get("channels") or []
    return {
        "power_policy": node["power"],
        "devices": {c["id"]: {"type": "analog_ph"} for c in channels},
        "intervals": {c["id"]: 60 for c in channels},
        "camera": {"snapshot_interval": 300} if node.get("camera") else None,
    }


def _seed_node(db, node: dict, now: datetime) -> list[dict]:
    """One registration as the Hub stores it; returns its telemetry."""
    provisioned = node["provisioning"] == "provisioned"
    last_seen = now - timedelta(minutes=node["lastSeenMinutes"])
    add_node(
        db,
        node["nodeId"],
        name=node["name"],
        provisioning_state=node["provisioning"],
        garden_id=node["gardenId"],
        system_id=node["systemId"],
        connectivity=node["connectivity"],
        last_seen=_iso(last_seen),
        power_policy=node["power"],
        battery_percent=node["battery"],
        fw_version=node["fw"],
        fw_build_hash=node["fwBuild"],
        sync_status=node["sync"],
        # A setup registration holds a revision once one was sent.
        config=_config(node) if provisioned or node["sync"] not in ("unknown", "missing") else None,
        board_profile_id=node["board"],
    )
    readings = []
    channels = node.get("channels") or []
    state = node["readings"]
    if state == "awaiting":
        # This setup just applied its configuration on the workshop clock.
        # The shared helper uses an unrelated August clock by default.
        db.get_connection().execute(
            "UPDATE node_config_state SET updated_at=? WHERE node_id=?",
            (_iso(now), node["nodeId"]),
        )
    for index, channel in enumerate(channels):
        if state == "current":
            readings.append({"node_id": node["nodeId"], "measurement_id": channel["id"], "time": _iso(now)})
        elif state == "stale":
            readings.append({"node_id": node["nodeId"], "measurement_id": channel["id"], "time": _iso(last_seen)})
        elif state == "failed" or (state == "partial_failed" and index < node["failed"]):
            add_sensor_error(db, node["nodeId"], channel["id"], when=_iso(now))
        elif state == "partial_failed":
            readings.append({"node_id": node["nodeId"], "measurement_id": channel["id"], "time": _iso(now)})
    return readings


def _serve(seed: dict, now_text: str, artifact: dict, *, measurements: bool, artifact_present: bool, attention: bool = False) -> dict:
    now = _parse(now_text)
    with tempfile.TemporaryDirectory() as tmp:
        db = _database(Path(tmp), seed, now_text)
        readings = []
        for node in seed["nodes"]:
            readings.extend(_seed_node(db, node, now))
        app = FastAPI()
        app.state.db = db
        app.state.influxdb = FakeInflux(readings, available=measurements)
        app.state.calibration_sessions = NoSessions()
        app.state.firmware_store = FakeFirmwareStore(
            {"version": artifact["version"], "build_hash": artifact["build_hash"]} if artifact_present else None)
        app.include_router(fleet_router)
        original = fleet_service.utc_now
        fleet_service.utc_now = lambda: now
        try:
            with ASGITestClient(app) as client:
                response = client.get("/api/fleet?attention=true" if attention else "/api/fleet")
        finally:
            fleet_service.utc_now = original
        assert response.status_code == 200, response.text
        payload = response.json()
        # The archived P4 seeds never set provenance (migration 010).
        # Verify the three additive P6.5 fields before comparing every P4 field.
        seeded = {node["nodeId"]: node for node in seed["nodes"]}
        for item in payload["items"]:
            identity = item["identity"]
            source = identity.pop("board_identity_source")
            profile = identity.pop("board_profile_id")
            assert source == "unknown"
            assert profile is None
            actual = item["technical_context"].pop("fw_version")
            assert actual == seeded[item["node_id"]]["fw"]
        return payload


def _boards(now_text: str) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        db = _database(Path(tmp), {"gardens": [], "systems": []}, now_text)
        rows = db.get_connection().execute(
            "SELECT board_profile_id, display_name FROM board_profiles ORDER BY board_profile_id").fetchall()
        return {row[0]: row[1] for row in rows}


def _template_seed() -> dict:
    nodes = []
    for index, (key, spec) in enumerate(TEMPLATES.items()):
        placed = spec.get("placed", True)
        nodes.append({
            "nodeId": f"T{index:05d}", "name": f"Template {index:02d}",
            "gardenId": "g" if placed else None, "systemId": None, "board": "bp_devkit30",
            "provisioning": spec.get("provisioning", "provisioned"), "power": "wired", "battery": None,
            "connectivity": "online", "lastSeenMinutes": 0, "fw": None, "fwBuild": None,
            "sync": spec.get("sync", "in_sync"), "readings": spec["readings"], "failed": spec.get("failed", 0),
            "camera": spec.get("camera", False),
            "channels": [] if spec.get("camera") or spec["readings"] == "none" else [
                {"id": f"m{c}"} for c in range(max(3, spec.get("failed", 0) + 1))],
            "key": key,
        })
    return {"gardens": [{"id": "g", "name": "Template Garden"}], "systems": [], "nodes": nodes}


# P4.2-OE1: the Workshop follows the OTA fixture hub's firmware. The files
# the Firmware reference can make current (the hub's own artifact, and the
# two uploads it offers) and every firmware a node there can run (seed
# firmware, the library's files, those uploads).
CURRENT_CANDIDATES = [("0.2.3", "b7e41c2a"), ("0.2.4", "c51d8e07"), ("0.2.4", "e2f7b0c4")]
LIBRARY_LABELS = [("0.2.3", "5e0f9a13"), ("0.2.2", "4a7d19e3"), ("0.2.1", "0c3b8f52")]
OTA_SEEDS = ("update", "update40")


def _label(version, build) -> str:
    return f"{version}|{build}" if version else "none"


def _firmware(seeds: dict, now_text: str) -> dict:
    """The hub's own firmware words and reason order, for a running/artifact pair.

    ``firmware_reasons`` and ``REASON_DEFINITIONS`` are what the Fleet
    service composes a node's operator verdict from (service.py
    ``compose_operator``); ``served`` are whole Fleet answers under another
    current artifact and other running firmware, which the reference's
    composition must reproduce exactly.
    """
    running = {(None, None)} | set(CURRENT_CANDIDATES) | set(LIBRARY_LABELS)
    for seed in seeds["seeds"]:
        if seed["id"] in OTA_SEEDS:
            running |= {(n["fw"], n["fwBuild"]) for n in seed["nodes"]}
    reasons = {}
    for version, build in sorted(running, key=lambda x: (x[0] or "", x[1] or "")):
        for a_version, a_build in CURRENT_CANDIDATES:
            node = {"fw_version": version, "fw_build_hash": build}
            manifest = {"version": a_version, "build_hash": a_build}
            reasons[f"{_label(version, build)}>{_label(a_version, a_build)}"] = [
                json.loads(r.model_dump_json()) for r in fleet_service.firmware_reasons(node, manifest)]
    order = {code: [fleet_service.SEVERITY_BAND[d[0]], d[2], bool(d[1])]
             for code, d in fleet_service.REASON_DEFINITIONS.items()}
    update = next(s for s in seeds["seeds"] if s["id"] == "update")
    served = {}
    for a_version, a_build in CURRENT_CANDIDATES[1:]:
        served[f"update@{_label(a_version, a_build)}"] = _serve(
            update, now_text, {"version": a_version, "build_hash": a_build}, measurements=True, artifact_present=True)
    relabelled = {**update, "nodes": [{**n, "fw": "0.2.2", "fwBuild": "4a7d19e3"} if n["fw"] else n for n in update["nodes"]]}
    served["update+0.2.2|4a7d19e3@0.2.3|b7e41c2a"] = _serve(
        relabelled, now_text, seeds["artifact"], measurements=True, artifact_present=True)
    return {"reasons": reasons, "order": order, "served": served}


def generate() -> dict:
    seeds = json.loads(SEEDS.read_text(encoding="utf-8"))
    now_text, artifact = seeds["generated_at"], seeds["artifact"]
    responses, attention = {}, {}
    for seed in seeds["seeds"]:
        responses[seed["id"]] = {}
        attention[seed["id"]] = {}
        for name, (measurements, present) in CONDITIONS.items():
            responses[seed["id"]][name] = _serve(seed, now_text, artifact, measurements=measurements, artifact_present=present)
            attention[seed["id"]][name] = _serve(seed, now_text, artifact, measurements=measurements, artifact_present=present, attention=True)
    template_seed = _template_seed()
    for node in template_seed["nodes"]:
        node["fw"], node["fwBuild"] = artifact["version"], artifact["build_hash"]
    templates = {}
    for name, (measurements, present) in CONDITIONS.items():
        served = {i["node_id"]: i for i in _serve(template_seed, now_text, artifact, measurements=measurements, artifact_present=present)["items"]}
        templates[name] = {
            node["key"]: {
                "section": served[node["nodeId"]]["section"],
                "setup": served[node["nodeId"]]["setup"],
                "operator": served[node["nodeId"]]["operator"],
                "expected_contact": served[node["nodeId"]]["technical_context"]["expected_contact"],
            }
            for node in template_seed["nodes"]
        }
    firmware = _firmware(seeds, now_text)
    return {
        "$comment": "GENERATED by hub/tests/test_alpha_p4_reference_fixtures.py from workshop-seeds.json. Do not edit.",
        "generated_at": now_text,
        "artifact": artifact,
        "boards": _boards(now_text),
        "conditions": list(CONDITIONS),
        "responses": responses,
        "attention": attention,
        "templates": templates,
        "firmware": firmware,
    }


def test_the_p4_workshop_fleet_fixtures_are_what_the_hub_serves():
    stored = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert stored == generate(), (
        "frontend/reference/manage/fixtures/fleet-hub.json has drifted from "
        "the Hub's Fleet answers or from workshop-seeds.json; regenerate it")


def test_the_workshop_scenarios_mean_what_they_claim():
    fixture = generate()
    house = {i["node_id"]: i for i in fixture["responses"]["household"]["measurements=available|artifact=present"]["items"]}

    def primary(node_id):
        reason = house[node_id]["operator"]["primary_reason"]
        return reason and reason["code"]

    assert house["5E19C0"]["section"] == "setup" and house["5E19C0"]["setup"]["stage"] == "discovered"
    assert house["5E19C0"]["technical_context"]["connectivity_status"] is None  # FLEET §8
    assert primary("90723C") is None and house["90723C"]["operator"]["secondary_reasons"] == []
    assert primary("90724A") == "config_rejected"
    assert primary("5C02B7") == "firmware_outdated"
    assert primary("71E4C9") == "no_contact"
    assert primary("2B9D55") == "contact_stale"
    assert primary("C4A012") is None  # camera only: no expected readings
    degraded = {i["node_id"]: i for i in fixture["responses"]["household"]["measurements=unavailable|artifact=present"]["items"]}
    assert degraded["90723C"]["operator"]["primary_reason"]["code"] == "assessment_unavailable"
    assert degraded["C4A012"]["operator"]["primary_reason"] is None  # expected_count = 0 (FLEET §32)
    absent = {i["node_id"]: i for i in fixture["responses"]["household"]["measurements=available|artifact=absent"]["items"]}
    assert absent["5C02B7"]["operator"]["primary_reason"] is None  # no artifact, no comparison
    assert fixture["responses"]["empty"]["measurements=available|artifact=present"]["items"] == []
    assert len(fixture["responses"]["fleet40"]["measurements=available|artifact=present"]["items"]) == 40
    # P4.1-OE1 edge cases: several reasons, unknown evidence, missing facts, two waiting setups.
    edge = {i["node_id"]: i for i in fixture["responses"]["edge"]["measurements=available|artifact=present"]["items"]}
    assert edge["E10004"]["operator"]["primary_reason"]["code"] == "no_contact"
    assert len(edge["E10004"]["operator"]["secondary_reasons"]) == 2
    assert edge["E10002"]["operator"]["primary_reason"]["code"] == "firmware_unknown"
    assert edge["E10005"]["operator"]["primary_reason"]["code"] == "connectivity_unknown"
    assert edge["E10003"]["operator"]["primary_reason"] is None
    assert edge["E10003"]["technical_context"]["battery_percent"] is None
    assert edge["E10001"]["identity"]["display_name"] == "Greenhouse North Wall Nutrient Reservoir Monitor"
    assert sorted(i["setup"]["stage"] for i in edge.values() if i["section"] == "setup") == ["awaiting_configuration", "discovered"]
    for seed in fixture["attention"].values():
        for answer in seed.values():
            assert all(i["section"] == "operational" and i["operator"]["needs_attention"] for i in answer["items"])
    stages = {k: v["setup"]["stage"] for k, v in fixture["templates"]["measurements=available|artifact=present"].items() if v["setup"]}
    assert stages == {
        "setup:discovered": "discovered",
        "setup:awaiting_configuration": "awaiting_configuration",
        "setup:config_sending": "config_sending",
        "setup:config_awaiting_confirmation": "config_awaiting_confirmation",
        "setup:config_rejected": "config_rejected",
        "setup:awaiting_placement": "awaiting_placement",
    }



def test_the_firmware_table_is_the_fleet_services_words():
    """P4.2-OE1: the Workshop's firmware facts follow the OTA fixture hub."""
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))["firmware"]
    assert fixture["reasons"]["0.2.3|b7e41c2a>0.2.3|b7e41c2a"] == []
    outdated = fixture["reasons"]["0.2.3|b7e41c2a>0.2.4|c51d8e07"]
    assert [r["code"] for r in outdated] == ["firmware_outdated"]
    assert outdated[0]["detail"] == "Running 0.2.3 · Hub artifact 0.2.4."
    assert [r["code"] for r in fixture["reasons"]["none>0.2.3|b7e41c2a"]] == ["firmware_unknown"]
    assert fixture["order"]["firmware_outdated"] == [2, 12, False]
    assert set(fixture["served"]) == {"update@0.2.4|c51d8e07", "update@0.2.4|e2f7b0c4",
                                      "update+0.2.2|4a7d19e3@0.2.3|b7e41c2a"}


if __name__ == "__main__":
    if sys.argv[1:] != ["--write"]:
        sys.exit("usage: test_alpha_p4_reference_fixtures.py --write")
    FIXTURE.write_text(json.dumps(generate(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {FIXTURE}")
