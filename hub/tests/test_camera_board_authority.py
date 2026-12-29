"""Integrated-camera pin authority: one source, no leaks into normal pin truth.

A camera bus is sixteen GPIO numbers whose only origin is one branch of an
Espressif example header. That makes it exactly the kind of fact this
repository has already watched drift into four disagreeing copies, so these
tests do two jobs:

1. Prove there is ONE authority — the canonical catalog — and that the
   firmware's copy is generated from it rather than typed alongside it.
2. Prove the camera bus stays out of everything that allocates, displays or
   edits pins. A camera signal offered to a user as a free GPIO is a sensor
   quietly fighting the camera for a pin.

These read the production catalog, the production generator and the checked-in
firmware header. They do not restate pin numbers except where a number IS the
fact under test.
"""

import json
import re
from pathlib import Path

import pytest
from fastapi import FastAPI

from nodegarden.api.deps import get_db
from nodegarden.boards import model
from nodegarden.boards.camera_render import FIRMWARE_HEADER, render
from nodegarden.boards.catalog import (
    BOARD_PROFILES,
    CAMERA_PIN_UNUSED,
    CAMERA_SIGNALS,
    as_map,
    camera_bus_gpios,
    camera_profile,
    pin_map,
)
from nodegarden.api.nodes import list_nodes
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.onboarding.api import router as onboarding_router
from test_journal_api import ASGITestClient

REPO_ROOT = Path(__file__).resolve().parents[2]

CAMERA_BOARDS = [
    entry["board_profile_id"] for entry in BOARD_PROFILES if entry.get("camera")
]
NON_CAMERA_BOARDS = [
    entry["board_profile_id"]
    for entry in BOARD_PROFILES
    if not entry.get("camera")
]
ALL_IDS = [entry["board_profile_id"] for entry in BOARD_PROFILES]


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "camera_boards.db")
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


# ── The canonical model ────────────────────────────────────────


def test_exactly_one_board_declares_an_integrated_camera():
    """Closed Alpha targets one reference camera class, deliberately."""
    assert CAMERA_BOARDS == ["bp_esp32cam"]


def test_a_camera_board_declares_every_signal_the_driver_needs():
    """A partial map would initialise the sensor onto a pin nobody chose."""
    entry = camera_profile("bp_esp32cam")
    assert set(entry["pin_map"]) == set(CAMERA_SIGNALS)


@pytest.mark.parametrize("board_profile_id", NON_CAMERA_BOARDS)
def test_a_board_without_a_camera_says_so_explicitly(board_profile_id):
    """Absence by omission is how "unknown" and "none" became the same value."""
    profile = next(
        entry for entry in BOARD_PROFILES
        if entry["board_profile_id"] == board_profile_id
    )
    assert "camera" in profile
    assert profile["camera"] is None


def test_camera_facts_record_where_they_came_from():
    """Sixteen numbers nobody can measure need an auditable provenance."""
    source = camera_profile("bp_esp32cam")["source"]
    assert "camera_pins.h" in source
    assert "AI_THINKER" in source
    # The pinned toolchain, not "some version of the Arduino core".
    assert re.search(r"\d+\.\d+", source)


def test_the_reference_camera_requires_psram():
    assert camera_profile("bp_esp32cam")["requires_psram"] is True


def test_an_unwired_signal_is_stated_not_omitted():
    """The AI-Thinker ties RESET internally. -1 says that; a missing key would
    be indistinguishable from a signal nobody established."""
    assert camera_profile("bp_esp32cam")["pin_map"]["reset"] == CAMERA_PIN_UNUSED


def test_every_wired_camera_signal_is_a_real_esp32_gpio():
    for signal, gpio in camera_profile("bp_esp32cam")["pin_map"].items():
        if gpio == CAMERA_PIN_UNUSED:
            continue
        assert 0 <= gpio <= 39, f"{signal} is not an ESP32 GPIO: {gpio}"


def test_no_two_camera_signals_share_a_pin():
    """One pin driving two signals is a mapping typo that boots and produces
    noise rather than an error."""
    wired = [
        gpio for gpio in camera_profile("bp_esp32cam")["pin_map"].values()
        if gpio != CAMERA_PIN_UNUSED
    ]
    assert len(wired) == len(set(wired))


# ── Generated firmware mapping: no drift ───────────────────────


def test_the_checked_in_firmware_header_is_what_the_generator_produces():
    """THE drift test.

    There must be exactly one place to edit AI-Thinker camera pin truth. This
    fails the moment the firmware header stops being a projection of the
    catalog — including when someone edits the generated file by hand.

    Note what this deliberately does NOT do: compare both copies against pin
    numbers written a third time in this test. That would prove the test and
    the code agree, not that the two artifacts do.

    Regenerate with:  python scripts/render_camera_board_profile.py
    """
    checked_in = (REPO_ROOT / FIRMWARE_HEADER).read_text(encoding="utf-8")
    assert checked_in == render(), (
        f"{FIRMWARE_HEADER} no longer matches the canonical catalog.\n"
        "Run: python scripts/render_camera_board_profile.py"
    )


def _parse_firmware_camera_table():
    """Read the camera mapping back out of the generated C++ table."""
    source = (REPO_ROOT / FIRMWARE_HEADER).read_text(encoding="utf-8")
    rows = re.findall(
        r'\{"(bp_[a-z0-9_]+)",\s*(true|false),\s*(nullptr|"[^"]*"),\s*'
        r'(nullptr|"[^"]*"),\s*(true|false),\s*\{([-\d,\s]+)\},\s*(-?\d+)\}',
        source,
    )
    assert rows, "could not parse the camera PROFILES[] table"
    parsed = {}
    for board_id, supported, driver, sensor, psram, pins, led in rows:
        values = [int(v) for v in pins.split(",")]
        parsed[board_id] = {
            "supported": supported == "true",
            "driver_family": None if driver == "nullptr" else driver.strip('"'),
            "sensor": None if sensor == "nullptr" else sensor.strip('"'),
            "requires_psram": psram == "true",
            "pin_map": dict(zip(CAMERA_SIGNALS, values)),
            "flash_led_gpio": int(led),
        }
    return parsed


def test_firmware_camera_mapping_equals_the_hub_camera_mapping():
    """Read the firmware's own table back and compare it fact by fact.

    A hub-side pin correction that never reaches the firmware would leave a
    node driving the sensor's data bus onto the wrong pins — a camera that
    initialises and returns garbage, with nothing in any log to explain it.
    """
    firmware = _parse_firmware_camera_table()
    assert set(firmware) == set(ALL_IDS)

    for board_profile_id in ALL_IDS:
        entry = camera_profile(board_profile_id)
        got = firmware[board_profile_id]
        if entry is None:
            assert got["supported"] is False
            assert got["sensor"] is None
            assert got["driver_family"] is None
            assert got["requires_psram"] is False
            assert set(got["pin_map"].values()) == {CAMERA_PIN_UNUSED}
            assert got["flash_led_gpio"] == CAMERA_PIN_UNUSED
            continue

        assert got["supported"] is True
        assert got["sensor"] == entry["sensor"]
        assert got["driver_family"] == entry["driver_family"]
        assert got["requires_psram"] == entry["requires_psram"]
        assert got["pin_map"] == entry["pin_map"], (
            f"{board_profile_id}: firmware camera pins disagree with the "
            f"catalog\n  firmware: {got['pin_map']}\n  hub:      "
            f"{entry['pin_map']}"
        )
        expected_led = entry["flash_led_gpio"]
        assert got["flash_led_gpio"] == (
            CAMERA_PIN_UNUSED if expected_led is None else expected_led
        )


def test_the_generated_header_is_marked_generated():
    """Someone will open this file and want to fix a number in it."""
    text = (REPO_ROOT / FIRMWARE_HEADER).read_text(encoding="utf-8")
    assert "GENERATED FILE — DO NOT EDIT BY HAND" in text
    assert "scripts/render_camera_board_profile.py" in text


def test_no_handwritten_camera_pins_anywhere_in_the_firmware():
    """The generated header must be the firmware's only camera pin table.

    Written as a source scan on purpose: "nobody added a second copy" is an
    architecture invariant with nothing to execute. Every behavioural claim
    about the camera is proved by running it instead.
    """
    generated = REPO_ROOT / FIRMWARE_HEADER
    offenders = []
    for path in (REPO_ROOT / "firmware" / "src").rglob("*.*"):
        if path == generated or path.suffix not in {".c", ".cpp", ".h", ".hpp"}:
            continue
        text = path.read_text(encoding="utf-8")
        # Espressif's own macro names, and NodeGarden's signal names used as
        # if they were constants to assign a pin to.
        for pattern in (
            r"\bXCLK_GPIO_NUM\b", r"\bPCLK_GPIO_NUM\b", r"\bVSYNC_GPIO_NUM\b",
            r"\bHREF_GPIO_NUM\b", r"\bSIOD_GPIO_NUM\b", r"\bSIOC_GPIO_NUM\b",
            r"\bPWDN_GPIO_NUM\b", r"\bY\d_GPIO_NUM\b",
            r"CAMERA_MODEL_AI_THINKER",
            r"pin_xclk\s*=\s*\d", r"pin_pclk\s*=\s*\d", r"pin_d\d\s*=\s*\d",
        ):
            if re.search(pattern, text):
                offenders.append(f"{path.relative_to(REPO_ROOT)}: {pattern}")
    assert not offenders, (
        "camera pin truth appears outside the generated header:\n  "
        + "\n  ".join(offenders)
    )


def _camera_signal_structure(payload):
    """Camera signal names used as STRUCTURE — a key, or a bare value.

    Prose is exempt on purpose: "Wired to the camera module (XCLK)" is the
    explanation a user reads for why GPIO0 is unavailable, and it binds the
    name to nothing. A key called ``xclk``, or the bare string ``"xclk"`` sitting
    where a value goes, is a mapping and must not exist outside the catalog.
    """
    found = set()
    signals = {signal.lower() for signal in CAMERA_SIGNALS}

    def walk(node, in_reason=False):
        if isinstance(node, dict):
            for key, value in node.items():
                if str(key).lower() in signals:
                    found.add(str(key).lower())
                walk(value, in_reason=str(key).lower() in {"reason", "note"})
        elif isinstance(node, list):
            for item in node:
                walk(item, in_reason)
        elif isinstance(node, str) and not in_reason:
            if node.strip().lower() in signals:
                found.add(node.strip().lower())

    walk(payload)
    return found


# ── Containment: the bus never becomes normal pin truth ────────


def test_camera_bus_pins_are_not_exposed_header_pins():
    """The internal bus and the header are different populations.

    GPIO0 is the one overlap on this board — XCLK is also the BOOT pin — and
    the exposed entry carries its own HARD restriction, checked below.
    """
    exposed = set(int(gpio) for gpio in pin_map("bp_esp32cam"))
    overlap = camera_bus_gpios("bp_esp32cam") & exposed
    assert overlap == {0}, f"unexpected header/camera-bus overlap: {overlap}"


def test_a_camera_signal_on_the_header_is_hard_unavailable():
    """Where a camera signal does surface on the header, the pin is refused —
    in every mode, not merely deprioritised."""
    entry = pin_map("bp_esp32cam")["0"]
    codes = {r["code"]: r for r in model.active_restrictions(entry)}
    assert "camera_bus" in codes
    assert codes["camera_bus"]["severity"] == model.HARD
    assert not model.is_standard_available(entry)


def test_camera_bus_pins_are_never_planner_candidates():
    """preferred_resources is what Standard Mode spends. A camera signal
    appearing there would be handed to a sensor."""
    for board_profile_id in ALL_IDS:
        bus = camera_bus_gpios(board_profile_id)
        if not bus:
            continue
        profile = next(
            entry for entry in BOARD_PROFILES
            if entry["board_profile_id"] == board_profile_id
        )
        for kind, order in profile["preferred_resources"].items():
            assert not (bus & set(order)), (
                f"{board_profile_id}: camera bus pins offered as {kind}"
            )


def test_camera_bus_pins_are_not_standard_available_anywhere():
    for board_profile_id in ALL_IDS:
        bus = camera_bus_gpios(board_profile_id)
        pins = pin_map(board_profile_id)
        for gpio in bus:
            entry = pins.get(str(gpio))
            if entry is None:
                continue  # not on the header at all: the strongest form of no
            assert not model.is_standard_available(entry), (
                f"{board_profile_id}: GPIO{gpio} carries a camera signal and "
                "is still offered by Standard Mode"
            )


def test_a_camera_board_is_still_excluded_from_standard_planning():
    """Adding a camera mapping must not have made this board plannable."""
    profile = next(
        entry for entry in BOARD_PROFILES
        if entry["board_profile_id"] == "bp_esp32cam"
    )
    assert profile["standard_planning"]["enabled"] is False
    assert profile["preferred_resources"] == {
        "analog": [], "onewire": [], "digital": []
    }


@pytest.mark.parametrize("board_profile_id", NON_CAMERA_BOARDS)
def test_camera_work_did_not_move_a_single_non_camera_pin(board_profile_id):
    """DevKit30/38 and the FireBeetle must be bit-for-bit unaffected."""
    profile = next(
        entry for entry in BOARD_PROFILES
        if entry["board_profile_id"] == board_profile_id
    )
    assert camera_bus_gpios(board_profile_id) == set()
    assert profile["has_camera"] == 0
    # Nothing camera-shaped may have appeared on any pin of these boards.
    for gpio, entry in pin_map(board_profile_id).items():
        codes = {r["code"] for r in entry["restrictions"]}
        assert "camera_bus" not in codes, (
            f"{board_profile_id} GPIO{gpio} grew a camera restriction"
        )


# ── Containment: the bus never reaches the API or React ────────


def test_the_seeded_board_row_carries_no_camera_bus(db):
    """The DB row is what the API projects and React consumes.

    The camera bus is deliberately not seeded: it is firmware wiring, and a
    column nothing needs is a column something will eventually read.
    """
    row = db.get_connection().execute(
        "SELECT * FROM board_profiles WHERE board_profile_id = 'bp_esp32cam'"
    ).fetchone()
    assert row is not None

    assert "camera" not in row.keys(), "camera bus grew a seeded column"

    served_pins = json.loads(row["pin_map_json"])
    assert _camera_signal_structure(served_pins) == set(), (
        "the seeded pin map carries camera bus structure"
    )

    # The camera-only GPIOs are absent from the header map entirely; GPIO0 is
    # present because it IS a header pin, carrying its refusal.
    served = set(int(gpio) for gpio in served_pins)
    assert served & camera_bus_gpios("bp_esp32cam") == {0}

    # Static design capability still seeds, because the hub uses it to refuse
    # a camera config on a board that cannot host one.
    assert row["has_camera"] == 1


def test_the_node_list_projects_board_camera_capability(db):
    """The misclassification a real ESP32-CAM exposed.

    Two different facts have confusingly similar names. `nodes.has_camera` is
    a DISCOVERY flag, set from a hardware_info field the shipping firmware
    never publishes — so on a genuine ESP32-CAM it is false. `has_camera` on
    the board profile is the DESIGN capability, and it is true.

    Node Detail, onboarding and the live-view gate already read the board
    profile. Garden Detail read the discovery flag, so a real camera node
    appeared with no Camera role, no camera shortcut and no thumbnail. The
    node list has to carry the capability for every surface to agree.
    """
    now = "2026-08-18T12:00:00Z"
    conn = db.get_connection()
    conn.execute("INSERT INTO gardens VALUES ('g1','Garden',NULL,0,?,?)", (now, now))
    for node_id, name, board in (
        ("cam1", "Camera", "bp_esp32cam"),
        ("sense1", "Sensor", "bp_devkit30"),
    ):
        conn.execute(
            """INSERT INTO nodes (node_id, name, garden_id, board_profile_id,
                has_camera, provisioning_state, discovered_at, created_at,
                updated_at)
               VALUES (?, ?, 'g1', ?, 0, 'provisioned', ?, ?, ?)""",
            (node_id, name, board, now, now, now),
        )
    items = {
        item["node_id"]: item
        for item in list_nodes(
            garden_id=None, system_id=None, provisioning_state=None,
            connectivity_status=None, unassigned=None, db=db,
        )["items"]
    }

    assert items["cam1"]["camera_capable"] is True, (
        "a genuine ESP32-CAM is camera-capable even with has_camera false")
    assert items["cam1"]["has_camera"] is False, (
        "the legacy discovery flag is exactly the fact that misled the UI")
    assert items["sense1"]["camera_capable"] is False, (
        "a sensor board is not silently promoted to a camera")


def test_board_profile_api_never_ships_camera_bus_pins(client):
    """A camera GPIO reaching React is a pin number React could then own.

    Note what is deliberately NOT forbidden: the word "XCLK" inside the
    human-readable reason GPIO0 is refused. That is recognition copy — it tells
    a user why a header pin is unavailable — and it carries no mapping. What
    must never appear is the STRUCTURE: a camera signal bound to a pin number.
    """
    bus = camera_bus_gpios("bp_esp32cam")
    body = client.get("/api/board-profiles/bp_esp32cam").json()

    assert _camera_signal_structure(body) == set(), (
        "the board API ships camera bus structure"
    )

    # And the pin map is the header, not the bus: every camera-only GPIO is
    # absent from it entirely.
    served = set(int(gpio) for gpio in body["pin_map"])
    header_only = bus - served
    assert header_only, "expected camera-only GPIOs to be absent from pin_map"
    assert served & bus == {0}


def test_board_profile_list_carries_no_camera_bus(client):
    body = client.get("/api/board-profiles").json()
    assert _camera_signal_structure(body) == set()


def test_the_frontend_contains_no_camera_gpio_truth():
    """React may name the board. It may never know which pin XCLK is on.

    Scanned as source because the invariant is "this knowledge is absent",
    which has nothing to execute.
    """
    frontend = REPO_ROOT / "frontend" / "src"
    if not frontend.exists():
        pytest.skip("frontend checkout not present")

    patterns = (
        r"\bXCLK\b", r"\bPCLK\b", r"\bVSYNC\b", r"\bSIOD\b", r"\bSIOC\b",
        r"\bPWDN\b", r"\bY[2-9]_GPIO\b", r"CAMERA_MODEL",
        r"camera[_-]?pins", r"cameraPins",
    )
    offenders = []
    for path in frontend.rglob("*.*"):
        if path.suffix not in {".ts", ".tsx", ".js", ".jsx", ".css"}:
            continue
        text = path.read_text(encoding="utf-8")
        for pattern in patterns:
            if re.search(pattern, text):
                offenders.append(f"{path.relative_to(REPO_ROOT)}: {pattern}")
    assert not offenders, (
        "camera pin truth found in the frontend:\n  " + "\n  ".join(offenders)
    )


def test_the_generator_is_deterministic():
    """A generated artifact that changes on every run is unreviewable."""
    assert render() == render()
