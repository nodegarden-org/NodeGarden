"""BoardProfile canonical truth — model, data, API and the firmware mirror.

These tests read the production catalog and the production API. They do not
restate pin numbers except where a number IS the fact under test (an ADC bank,
a printed label, an official header set), because a test that keeps its own
copy of the board is how the repository ended up with four disagreeing pin
maps in the first place.
"""

import json
import re
from pathlib import Path

import pytest
from fastapi import FastAPI

from nodegarden.api.deps import get_db
from nodegarden.boards import model
from nodegarden.boards.catalog import BOARD_PROFILES, as_map, pin_map
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.onboarding.api import (
    get_board_profile,
    list_board_profiles,
    router as onboarding_router,
)
from test_journal_api import ASGITestClient

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "boards.db")
    run_migrations(path)
    run_seed(path)
    return SQLiteManager(path)


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(onboarding_router)
    app.dependency_overrides[get_db] = lambda: db
    with ASGITestClient(app) as c:
        yield c


def catalog(board_profile_id):
    for entry in BOARD_PROFILES:
        if entry["board_profile_id"] == board_profile_id:
            return entry
    raise AssertionError(f"no such profile: {board_profile_id}")


ALL_IDS = [entry["board_profile_id"] for entry in BOARD_PROFILES]


# ── Model shape ────────────────────────────────────────────────


@pytest.mark.parametrize("board_profile_id", ALL_IDS)
def test_every_profile_names_one_concrete_reference_layout(board_profile_id):
    """"Some 30-pin ESP32" cannot produce a diagram anyone can follow."""
    assert catalog(board_profile_id)["reference_layout"]


def test_profile_ids_and_keys_are_unique():
    ids = [entry["board_profile_id"] for entry in BOARD_PROFILES]
    keys = [entry["profile_key"] for entry in BOARD_PROFILES]
    assert len(ids) == len(set(ids))
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize("board_profile_id", ALL_IDS)
def test_every_exposed_pin_carries_a_printed_label(board_profile_id):
    """The guide tells a user to find a silkscreen label, not a GPIO number."""
    for gpio, entry in pin_map(board_profile_id).items():
        assert entry["label"], f"{board_profile_id} GPIO{gpio} has no label"


@pytest.mark.parametrize("board_profile_id", ALL_IDS)
def test_adc_classification_is_valid_and_channelled(board_profile_id):
    for gpio, entry in pin_map(board_profile_id).items():
        assert entry["adc"] in (None, "adc1", "adc2"), gpio
        # An ADC bank without a channel is half a fact.
        assert bool(entry["adc"]) == bool(entry["adc_channel"]), gpio
        if entry["adc_channel"]:
            assert entry["adc_channel"].startswith(entry["adc"].upper()), gpio


@pytest.mark.parametrize("board_profile_id", ALL_IDS)
def test_analog_capability_follows_the_adc_bank(board_profile_id):
    """ADC2 pins stay analog-capable: Standard declines them, physics does not."""
    for gpio, entry in pin_map(board_profile_id).items():
        assert entry["analog_in"] == bool(entry["adc"]), gpio


@pytest.mark.parametrize("board_profile_id", ALL_IDS)
def test_restrictions_are_well_formed(board_profile_id):
    for gpio, entry in pin_map(board_profile_id).items():
        for item in entry["restrictions"]:
            assert item["severity"] in model.SEVERITIES, gpio
            assert item["reason"], f"{gpio} {item['code']} has no reason"
            if item["severity"] == model.CONDITIONAL:
                assert item["condition"], gpio
            if item["condition"]:
                assert item["condition"]["fact"] in model.CONDITION_FACTS


@pytest.mark.parametrize("board_profile_id", ALL_IDS)
def test_preferred_resources_point_at_pins_that_can_do_the_job(board_profile_id):
    """A preference for a pin the board does not expose is worse than none."""
    entry = catalog(board_profile_id)
    pins = pin_map(board_profile_id)

    for gpio in entry["preferred_resources"]["analog"]:
        p = pins.get(str(gpio))
        assert p, f"{board_profile_id} prefers GPIO{gpio}, which it does not expose"
        assert p["adc"] == "adc1", f"GPIO{gpio} is not ADC1"
        assert model.is_standard_available(p), f"GPIO{gpio} is restricted"

    for resource in ("onewire", "digital"):
        for gpio in entry["preferred_resources"][resource]:
            p = pins.get(str(gpio))
            assert p, f"{board_profile_id} prefers GPIO{gpio}, not exposed"
            assert p["digital_out"], f"GPIO{gpio} cannot drive a {resource} line"
            assert model.is_standard_available(p), f"GPIO{gpio} is restricted"


@pytest.mark.parametrize("board_profile_id", ALL_IDS)
def test_power_rails_are_represented(board_profile_id):
    rails = {r["rail"] for r in catalog(board_profile_id)["power_rails"]}
    assert {"3v3", "gnd"} <= rails, board_profile_id
    for rail in catalog(board_profile_id)["power_rails"]:
        assert rail["labels"], "a rail with no printed label cannot be found"
        assert rail["pin_count"] >= 1


def test_board_profiles_carry_no_presentation_geometry():
    """Backend owns electrical truth; x/y anchors belong to the renderer."""
    banned = {"x", "y", "cx", "cy", "svg", "anchor", "coords", "side", "row"}
    blob = json.dumps(BOARD_PROFILES)
    for entry in BOARD_PROFILES:
        for p in entry["pins"]:
            assert not (banned & set(p)), f"{entry['board_profile_id']} {p['gpio']}"
    assert "viewBox" not in blob


# ── Restriction semantics ──────────────────────────────────────


def test_flash_pins_are_hard_not_merely_discouraged():
    """GPIO6-11 are exposed on the 38-pin header and will halt the chip."""
    pins = pin_map("bp_devkit38")
    for gpio in (6, 7, 8, 9, 10, 11):
        entry = pins[str(gpio)]
        assert model.restriction_severity(entry) == model.HARD
        assert not model.is_standard_available(entry)


def test_the_30_pin_board_does_not_expose_the_flash_pins_at_all():
    """Not-on-the-header and on-the-header-but-lethal are different facts."""
    pins = pin_map("bp_devkit30")
    for gpio in (6, 7, 8, 9, 10, 11):
        assert str(gpio) not in pins
    assert "0" not in pins, "GPIO0 is not broken out on the DOIT V1 30-pin"


def test_gpio12_is_present_but_excluded_from_standard():
    """The distinction the old model could not express: exists, not offered."""
    entry = pin_map("bp_devkit30")["12"]
    assert entry["strapping"] is True
    assert entry["digital_out"] is True, "it is a perfectly ordinary GPIO"
    assert model.restriction_severity(entry) == model.STANDARD_EXCLUSION
    assert not model.is_standard_available(entry)


def test_input_only_pins_cannot_be_outputs():
    for gpio in (34, 35, 36, 39):
        entry = pin_map("bp_devkit30")[str(gpio)]
        assert entry["digital_out"] is False
        assert entry["digital_in"] is True
        assert entry["analog_in"] is True


def test_adc2_is_physically_represented_even_though_standard_refuses_it():
    """BOARD-BUG-007: GPIO2 and GPIO4 were recorded as having no ADC."""
    pins = pin_map("bp_devkit30")
    assert pins["2"]["adc"] == "adc2" and pins["2"]["adc_channel"] == "ADC2_CH2"
    assert pins["4"]["adc"] == "adc2" and pins["4"]["adc_channel"] == "ADC2_CH0"
    # Physically analog, and still not offered as analog by Standard Mode.
    assert pins["4"]["analog_in"] is True
    assert "analog" not in model.legacy_types(pins["4"])


def test_conditional_restrictions_resolve_against_runtime_facts():
    """A pin shared with the SD slot is free only once we know there is no card."""
    entry = pin_map("bp_esp32cam")["13"]
    assert not model.is_standard_available(entry), "unknown must stay restricted"
    assert not model.is_standard_available(entry, {"has_microsd": True})
    assert model.is_standard_available(entry, {"has_microsd": False})


def test_unknown_runtime_fact_is_not_read_as_permission():
    entry = pin_map("bp_esp32cam")["13"]
    assert not model.is_standard_available(entry, {"has_camera": True})


# ── Board data: verified physical truth ────────────────────────


def test_devkit30_labels_match_the_doit_v1_silkscreen():
    pins = pin_map("bp_devkit30")
    assert pins["36"]["label"] == "VP"
    assert pins["39"]["label"] == "VN"
    assert pins["34"]["label"] == "D34"
    assert pins["35"]["label"] == "D35"
    assert pins["16"]["label"] == "RX2"
    assert pins["17"]["label"] == "TX2"


def test_devkit38_exposes_more_than_the_30_pin_and_labels_differ():
    """BOARD-BUG-004: the extra pins are GPIO0 and the flash pins, not VP/VN."""
    thirty = set(pin_map("bp_devkit30"))
    thirty_eight = set(pin_map("bp_devkit38"))

    assert thirty < thirty_eight
    assert thirty_eight - thirty == {"0", "6", "7", "8", "9", "10", "11"}
    assert {"36", "39"} <= thirty, "VP/VN are on the 30-pin board too"

    # Espressif prints IOxx; "D2" on a DevKitC V4 is GPIO9, not GPIO2.
    assert pin_map("bp_devkit38")["2"]["label"] == "IO2"
    assert pin_map("bp_devkit38")["9"]["label"] == "D2"


def test_devkit_prefers_dedicated_adc1_inputs_over_sensor_vp_vn():
    """BOARD-BUG-001. GPIO36/39 are SENSOR_VP/VN: Espressif documents both
    being pulled low for ~80 ns whenever an RTC/ADC peripheral powers on. They
    stay usable — they just stop being the first choice."""
    preferred = catalog("bp_devkit30")["preferred_resources"]["analog"]
    assert preferred[:2] == [34, 35]
    assert preferred.index(36) > preferred.index(33)
    assert preferred.index(39) > preferred.index(33)
    # Still offered, not banned.
    assert model.is_standard_available(pin_map("bp_devkit30")["36"])


def test_firebeetle_uses_the_manufacturer_analog_labels():
    """DFRobot dual-labels every pin; A0-A3 are what a user reads."""
    pins = pin_map("bp_firebeetle")
    assert pins["36"]["label"] == "A0"
    assert pins["39"]["label"] == "A1"
    assert pins["34"]["label"] == "A2"
    assert pins["35"]["label"] == "A3"
    assert pins["15"]["label"] == "A4"
    assert pins["25"]["label"] == "D2"
    assert pins["4"]["label"] == "D12"


def test_firebeetle_a4_is_an_adc2_pin_despite_its_analog_label():
    """The trap this board sets: A4 is printed like A0-A3 but is ADC2_CH3."""
    entry = pin_map("bp_firebeetle")["15"]
    assert entry["adc"] == "adc2"
    assert "analog" not in model.legacy_types(entry)


def test_firebeetle_does_not_expose_pins_dfrobot_does_not_bring_out():
    """The old profile offered GPIO32/33 and assigned EC to GPIO33.

    DFRobot's pin table lists 20 GPIOs and neither of those is among them.
    """
    pins = pin_map("bp_firebeetle")
    for gpio in (5, 16, 17, 27, 32, 33):
        assert str(gpio) not in pins, f"GPIO{gpio} is not on the FireBeetle header"
    assert catalog("bp_firebeetle")["preferred_resources"]["analog"] == [34, 35, 36, 39]


def test_firebeetle_i2c_is_the_manufacturer_bus():
    entry = catalog("bp_firebeetle")
    assert (entry["i2c_sda_pin"], entry["i2c_scl_pin"]) == (21, 22)
    assert pin_map("bp_firebeetle")["21"]["label"] == "SDA"
    assert pin_map("bp_firebeetle")["22"]["label"] == "SCL"


def test_firebeetle_battery_divider_is_not_guessed():
    """BOARD-BUG-008: repo sources disagreed (GPIO36 vs GPIO34) and DFRobot's
    pin table does not state it. Null beats a plausible wrong number, which
    would silently misreport charge. Battery is post-Alpha."""
    defaults = catalog("bp_firebeetle")["power_defaults"]
    assert defaults["battery_adc_pin"] is None
    assert defaults["battery_voltage_divider"] is None


def test_esp32cam_gpio16_is_not_standard_available():
    """BOARD-BUG-003: it was listed as a free digital pin; it is PSRAM CS."""
    entry = pin_map("bp_esp32cam")["16"]
    assert not model.is_standard_available(entry)
    assert model.legacy_types(entry) == []
    assert [r["code"] for r in entry["restrictions"]] == ["psram"]


def test_esp32cam_sd_pins_are_conditional_not_free():
    pins = pin_map("bp_esp32cam")
    for gpio in (2, 4, 12, 13, 14, 15):
        codes = {r["code"] for r in pins[str(gpio)]["restrictions"]}
        assert "microsd_shared" in codes, gpio


def test_esp32cam_i2c_pins_are_the_sd_pins_and_say_so():
    """§15: the SD conflict is represented, not papered over."""
    entry = catalog("bp_esp32cam")
    assert (entry["i2c_sda_pin"], entry["i2c_scl_pin"]) == (14, 15)
    for gpio in (14, 15):
        codes = {r["code"] for r in pin_map("bp_esp32cam")[str(gpio)]["restrictions"]}
        assert {"i2c_bus", "microsd_shared"} <= codes


def test_esp32cam_is_not_standard_planner_qualified():
    """Honest empty rather than a plausible-looking assignment."""
    preferred = catalog("bp_esp32cam")["preferred_resources"]
    assert preferred == {"analog": [], "onewire": [], "digital": []}


# ── API contract ───────────────────────────────────────────────


def test_board_profile_list_returns_the_i2c_bus(client):
    """BOARD-BUG-002: stored, typed by the frontend, never serialized — so
    every board looked like it had no I2C bus and custom mode offered no
    BME280/BMP280/BH1750 anywhere."""
    items = {i["board_profile_id"]: i for i in client.get("/api/board-profiles").json()["items"]}

    assert items["bp_devkit30"]["i2c_sda_pin"] == 21
    assert items["bp_devkit30"]["i2c_scl_pin"] == 22
    assert items["bp_esp32cam"]["i2c_sda_pin"] == 14
    for item in items.values():
        assert item["i2c_sda_pin"] is not None
        assert item["i2c_scl_pin"] is not None


def test_board_profile_detail_exposes_the_canonical_model(client):
    body = client.get("/api/board-profiles/bp_devkit30").json()

    assert body["i2c_sda_pin"] == 21 and body["i2c_scl_pin"] == 22
    assert body["reference_layout"] == "DOIT ESP32 DEVKIT V1 (30-pin)"
    assert body["preferred_resources"]["analog"][:2] == [34, 35]
    assert {r["rail"] for r in body["power_rails"]} == {"3v3", "5v", "gnd"}

    pin34 = body["pin_map"]["34"]
    assert pin34["label"] == "D34"
    assert pin34["adc_channel"] == "ADC1_CH6"
    assert pin34["digital_out"] is False
    assert pin34["restrictions"] == []

    pin12 = body["pin_map"]["12"]
    assert pin12["restrictions"][0]["severity"] == "standard_exclusion"
    assert pin12["types"] == [], "a restricted pin is not offered by the editor"


def test_detail_payload_matches_the_checked_in_frontend_fixture(db):
    """The frontend contract script runs offline against a snapshot of this
    payload. Binding them here is what stops the snapshot inventing fields the
    API does not serialize — which is precisely how the missing I2C pins
    survived: the fixture supplied them."""
    fixture = REPO_ROOT / "frontend/src/api/__fixtures__/board-profile-devkit30.json"
    live = get_board_profile("bp_devkit30", db)

    assert json.loads(fixture.read_text()) == live


def test_api_never_ships_presentation_geometry(client):
    body = client.get("/api/board-profiles/bp_devkit38").json()
    for entry in body["pin_map"].values():
        assert not ({"x", "y", "svg", "coords"} & set(entry))


# ── Firmware mirror ────────────────────────────────────────────

BOARD_PROFILE_CPP = REPO_ROOT / "firmware/src/core/board_profile.cpp"


@pytest.mark.skipif(
    not BOARD_PROFILE_CPP.exists(), reason="firmware checkout not present"
)
def test_firmware_profile_table_matches_the_hub_board_profiles():
    """The firmware keeps its own tiny mirror because it must resolve I2C pins
    before it can talk to the hub at all. That mirror is the one legitimate
    duplicate of this data, so bind it: a hub-side I2C change that does not
    reach PROFILES[] would leave nodes scanning the wrong two pins and
    reporting no sensors, with nothing in the logs to explain why.
    """
    source = BOARD_PROFILE_CPP.read_text(encoding="utf-8")
    rows = re.findall(
        r'\{\s*"(bp_[a-z0-9_]+)"\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(true|false)\s*\}',
        source,
    )
    assert rows, "could not parse PROFILES[] out of board_profile.cpp"

    firmware = {
        board_id: (int(sda), int(scl), camera == "true")
        for board_id, sda, scl, camera in rows
    }
    hub = {
        entry["board_profile_id"]: (
            entry["i2c_sda_pin"], entry["i2c_scl_pin"], bool(entry["has_camera"])
        )
        for entry in BOARD_PROFILES
    }

    assert firmware == hub, (
        "firmware/src/core/board_profile.cpp disagrees with the hub catalog.\n"
        f"  firmware: {sorted(firmware.items())}\n"
        f"  hub:      {sorted(hub.items())}"
    )


@pytest.mark.skipif(
    not BOARD_PROFILE_CPP.exists(), reason="firmware checkout not present"
)
def test_firmware_knows_every_board_the_hub_can_flash():
    """A profile the hub offers at flash time but the firmware cannot resolve
    boots on the 30-pin default's pins while honestly reporting its own id."""
    source = BOARD_PROFILE_CPP.read_text(encoding="utf-8")
    known = set(re.findall(r'"(bp_[a-z0-9_]+)"', source))
    assert {entry["board_profile_id"] for entry in BOARD_PROFILES} <= known


# ── Board identity trust ───────────────────────────────────────


def test_reported_and_manual_identities_are_trusted():
    assert model.is_trusted_identity("reported")
    assert model.is_trusted_identity("manual")


def test_unknown_identity_is_not_eligible_for_automatic_planning():
    """Migration 010 kept the guessed board_profile_id of legacy rows. Those
    values look exactly like real ones; showing them is fine, wiring a probe
    because of them is not."""
    assert not model.is_trusted_identity("unknown")
    assert not model.is_trusted_identity(None)


def test_a_legacy_row_is_visibly_untrusted_while_keeping_its_board(db):
    """The seam the onboarding picker reads.

    Planning is hub-side and node-scoped, but the board-profile endpoint is
    not, so what it owes the client is the ability to tell a guessed board from
    an established one on the same payload that carries the board — which is
    what stops the wizard offering guided setup for a board nobody confirmed.
    """
    conn = db.get_connection()
    conn.execute(
        """INSERT INTO nodes (node_id, board_profile_id, provisioning_state,
           discovered_at, created_at, updated_at)
           VALUES ('legacy', 'bp_devkit30', 'discovered', ?, ?, ?)""",
        ("2026-08-16T12:00:00Z",) * 3,
    )
    conn.commit()

    item = next(
        i for i in list_board_identity(db) if i["node_id"] == "legacy"
    )
    assert item["board_profile_id"] == "bp_devkit30"
    assert item["board_identity_source"] == "unknown"
    assert not model.is_trusted_identity(item["board_identity_source"])


def list_board_identity(db):
    from nodegarden.onboarding.api import list_discovered
    return list_discovered(db)["items"]


def test_config_validation_still_uses_an_untrusted_pin_map(db, client):
    """Deliberate: for VALIDATION, a plausible board is stricter than none.

    Dropping an untrusted pin map would fall back to the chip-level ADC1 list,
    which checks less — no digital capability, no restrictions. Trust gates
    automatic ASSIGNMENT, where the hub picks a pin the user never considered;
    it must not be used to weaken the check on a pin they did choose.
    """
    conn = db.get_connection()
    conn.execute(
        """INSERT INTO nodes (node_id, board_profile_id, provisioning_state,
           has_camera, has_microsd, discovered_at, created_at, updated_at)
           VALUES ('legacy', 'bp_devkit30', 'onboarding', 0, 0, ?, ?, ?)""",
        ("2026-08-16T12:00:00Z",) * 3,
    )
    conn.execute(
        """INSERT INTO node_config_state (node_id, sync_status, created_at,
           updated_at) VALUES ('legacy', 'unknown', ?, ?)""",
        ("2026-08-16T12:00:00Z",) * 2,
    )
    conn.commit()

    response = client.post("/api/nodes/legacy/config/validate", json={
        "power_policy": "wired",
        "devices": {"d_1": {"type": "generic_digital", "pin": 12}},
        "intervals": {"d_1": 30},
    })

    assert response.json()["valid"] is False
    assert {e["code"] for e in response.json()["errors"]} == {"pin_restricted"}
