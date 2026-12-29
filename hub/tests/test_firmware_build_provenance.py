"""Firmware build provenance and OTA prerequisites (F1-A1 + BLOCK D1–D6).

Pins what docs/OTA_F1_A1_BUILD_PROVENANCE.md establishes:

  * the PlatformIO toolchain and every library are exact versions, so a
    rebuild cannot silently move to another framework, sdkconfig or bootloader;
  * scripts/fwimage.py (used by scripts/ota_slot_gate.py and
    scripts/export_release.py) verifies the partition table and the
    application image by the pinned ESP-IDF 4.4.7 rules and fails closed (D1,
    D2), and the gate runs for every target that can build, select, export or
    upload an image (D3);
  * the build identity macros are reserved and the identity compiled into the
    image is what the build and the release manifest claim (D4);
  * scripts/build_meta.py gives development and release builds of one commit
    different labels, and counts staged and untracked changes as dirty;
  * scripts/otadata.py reads otadata the way the pinned bootloader does,
    including equal sequence numbers and PENDING_VERIFY -> ABORTED (D6);
  * the deferred-confirmation override exists only in the bench envs, and
    bench images are hard-wired to the placeholder credentials.

The SCons scripts are executed against a stub env (and a stub SCons.Script
module), as in test_release_security.py. The counterexamples are the exact
inputs of docs/OTA_F1_A1_INDEPENDENT_ACCEPTANCE_REVIEW.md.
"""

from __future__ import annotations

import configparser
import hashlib
import json
import os
import re
import runpy
import shutil
import struct
import subprocess
import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
FIRMWARE_DIR = REPO_ROOT / "firmware"
PLATFORMIO_INI = FIRMWARE_DIR / "platformio.ini"
SCRIPTS = FIRMWARE_DIR / "scripts"
TARGET_DIR = REPO_ROOT / "hub" / "firmware_targets" / "esp32"
SEED_BINARY = TARGET_DIR / "release" / "firmware.bin"
PARTITION_TABLE = TARGET_DIR / "partition-table.bin"
BOOTLOADER = TARGET_DIR / "bootloader.bin"
OTADATA_INITIAL = TARGET_DIR / "ota_data_initial.bin"
# The otadata the 0.2.0 / 0.2.1 bundles shipped (PlatformIO's boot_app0.bin,
# issue #48): kept as a negative regression fixture, never as a bundle file.
HISTORICAL_SEED = REPO_ROOT / "hub" / "tests" / "fixtures" / "otadata" / \
    "boot_app0-seq1-undefined.bin"
ERASED_OTADATA_SHA256 = \
    "7d2c7ac4888bfd75cd5f56e8d61f69595121183afc81556c876732fd3782c62f"
HISTORICAL_SEED_SHA256 = \
    "f94c5d786a7a8fab06ac5d10e33bf37711a6697636dc037559ea19cc410a17f0"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"

SLOT_SIZE = 0x140000
SEED_SIZE = 1_192_784
FLASH = 4 * 1024 * 1024


# ── SCons stand-ins ────────────────────────────────────────────

_SCONS_SCRIPT = types.ModuleType("SCons.Script")
_SCONS_SCRIPT.BUILD_TARGETS = []
_SCONS_SCRIPT.COMMAND_LINE_TARGETS = []
sys.modules.setdefault("SCons", types.ModuleType("SCons"))
sys.modules.setdefault("SCons.Script", _SCONS_SCRIPT)


class _StubEnv(dict):
    """Just enough SCons for the scripts' module-level wiring."""

    def __init__(self, project_dir=FIRMWARE_DIR, **values):
        super().__init__()
        self._project_dir = str(project_dir)
        self.update(values)
        self.appended = []
        self.depends = []

    def subst(self, text):
        return (str(text).replace("$PROJECT_DIR", self._project_dir)
                .replace("$PROJECT_CORE_DIR", ""))

    def Append(self, **kwargs):
        self.appended.append(kwargs)

    def Alias(self, name, *args, **kwargs):
        return "alias:%s" % name

    def AlwaysBuild(self, *args, **kwargs):
        pass

    def Depends(self, target, dependency):
        self.depends.append((target, dependency))

    def VerboseAction(self, *args, **kwargs):
        return object()

    def StringifyMacro(self, value):
        return '"%s"' % value

    def BoardConfig(self):
        return {"upload.flash_size": "4MB"}


def _load(script, env=None, command_line_targets=()):
    env = env if env is not None else _StubEnv()
    _SCONS_SCRIPT.COMMAND_LINE_TARGETS[:] = list(command_line_targets)
    _SCONS_SCRIPT.BUILD_TARGETS[:] = []
    namespace = {"__name__": "under_test", "__file__": str(script),
                 "Import": lambda *a, **k: None, "env": env}
    exec(compile(script.read_text(encoding="utf-8"), str(script), "exec"),  # noqa: S102
         namespace)
    return namespace, env


@pytest.fixture(scope="module")
def gate():
    namespace, _ = _load(SCRIPTS / "ota_slot_gate.py")
    return namespace


@pytest.fixture(scope="module")
def fw():
    sys.path.insert(0, str(SCRIPTS))
    try:
        import fwimage
    finally:
        sys.path.remove(str(SCRIPTS))
    return fwimage


@pytest.fixture(scope="module")
def otadata():
    namespace, _ = _load(SCRIPTS / "otadata.py")
    return namespace


# ── 1. Exact pins ──────────────────────────────────────────────

def _ini():
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(PLATFORMIO_INI, encoding="utf-8")
    return parser


def _lines(value):
    return [line.strip() for line in value.splitlines() if line.strip()]


_RANGE = re.compile(r"[\^~<>*]|>=|<=")


def test_the_platform_is_an_exact_version():
    base = _ini()["env:esp32-node"]
    assert base["platform"].replace(" ", "") == "espressif32@7.0.1"


def test_framework_toolchain_and_esptool_are_exact():
    packages = _lines(_ini()["env:esp32-node"]["platform_packages"])
    assert packages == [
        "platformio/framework-arduinoespressif32 @ 3.20017.241212+sha.dcc1105b",
        "espressif/toolchain-xtensa-esp32 @ 8.4.0+2021r2-patch5",
        "platformio/tool-esptoolpy @ 2.41100.0",
    ]


def test_every_library_is_an_exact_version():
    deps = _lines(_ini()["env:esp32-node"]["lib_deps"])
    assert deps, "lib_deps disappeared"
    for dep in deps:
        name, sep, version = dep.partition("@")
        assert sep, f"{dep!r} has no version"
        assert not _RANGE.search(version), f"{dep!r} is a range, not a pin"
        assert re.fullmatch(r"\s*\d+\.\d+\.\d+\s*", version), dep


def test_no_env_overrides_the_pins():
    parser = _ini()
    for section in parser.sections():
        if section == "env:esp32-node" or not section.startswith("env:"):
            continue
        assert parser[section].get("extends") == "env:esp32-node", section
        for key in ("platform", "platform_packages", "lib_deps"):
            assert key not in parser[section], f"{section} overrides {key}"


def test_ci_installs_the_pinned_platformio_core():
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    installs = re.findall(r"pip install platformio\S*", workflow)
    assert installs == ["pip install platformio==6.1.19"]


def test_the_gate_runs_in_every_env_and_before_the_export():
    scripts = _lines(_ini()["env:esp32-node"]["extra_scripts"])
    assert scripts == ["pre:scripts/build_meta.py",
                       "post:scripts/ota_slot_gate.py",
                       "post:scripts/export_release.py"]
    export = (SCRIPTS / "export_release.py").read_text(encoding="utf-8")
    assert 'env.Depends(_bundle, env.Alias("ota-slot-gate"))' in export


# ── 2. Partition table (D1) ────────────────────────────────────

def _entry(label, ptype, subtype, offset, size, flags=0):
    return struct.pack("<HBBII16sI", 0x50AA, ptype, subtype, offset, size,
                       label.encode(), flags)


def _seal(entries, md5=True, end=True):
    """A partitions.bin the way gen_esp32part.py writes one."""
    blob = b"".join(entries)
    if md5:
        blob += b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(blob).digest()
    if end:
        blob += b"\xff" * 32
    return blob + b"\xff" * (0xC00 - len(blob))


NVS = ("nvs", 1, 0x02, 0x9000, 0x5000)
OTADATA = ("otadata", 1, 0x00, 0xE000, 0x2000)
APP0 = ("app0", 0, 0x10, 0x10000, SLOT_SIZE)
APP1 = ("app1", 0, 0x11, 0x150000, SLOT_SIZE)


def _layout(*apps, extra=()):
    return _seal([_entry(*NVS), _entry(*OTADATA)]
                 + [_entry(*a) for a in apps] + [_entry(*e) for e in extra])


def test_the_tracked_table_parses_completely(fw):
    entries = fw.parse_partition_table(PARTITION_TABLE.read_bytes(), FLASH)
    assert [(e["label"], e["offset"], e["size"]) for e in entries] == [
        ("nvs", 0x9000, 0x5000), ("otadata", 0xE000, 0x2000),
        ("app0", 0x10000, SLOT_SIZE), ("app1", 0x150000, SLOT_SIZE),
        ("spiffs", 0x290000, 0x160000), ("coredump", 0x3F0000, 0x10000)]
    layout = fw.ota_layout(entries)
    assert [s["label"] for s in layout["slots"]] == ["app0", "app1"]
    assert layout["factory"] is None


def test_the_seal_helper_matches_the_built_table():
    tracked = PARTITION_TABLE.read_bytes()
    entries = [tracked[i:i + 32] for i in range(0, 192, 32)]
    assert _seal(entries) == tracked


def _corrupt(offset, value):
    blob = bytearray(PARTITION_TABLE.read_bytes())
    blob[offset] = value
    return bytes(blob)


@pytest.mark.parametrize("blob, message", [
    # the review's three counterexamples
    (PARTITION_TABLE.read_bytes()[:128], "truncated"),
    (_corrupt(128, 0x00), "invalid magic"),
    (_corrupt(208, PARTITION_TABLE.read_bytes()[208] ^ 0xFF), "MD5 mismatch"),
    # the neighbouring rules
    (_seal([_entry(*NVS), _entry(*OTADATA), _entry(*APP0), _entry(*APP1)], end=False)
     .replace(b"\xff" * 32, b"\x00" * 32, 1)[:0xC00], "invalid magic"),
    (_seal([_entry(*NVS), _entry(*OTADATA), _entry(*APP0), _entry(*APP1)], md5=False),
     "no MD5"),
    (b"".join([_entry(*NVS), _entry(*OTADATA), _entry(*APP0), _entry(*APP1)])
     + b"\xeb\xeb" + b"\xff" * 30, "MD5 mismatch"),
    (b"\xff" * 0xC01, "more than the"),
    (_seal([]), "no partitions"),
])
def test_a_malformed_table_is_refused(fw, gate, blob, message):
    with pytest.raises(fw.ImageError, match=message):
        fw.parse_partition_table(blob, FLASH)
    with pytest.raises(gate["GateError"], match=message):
        gate["check"](SEED_BINARY.read_bytes(), blob, FLASH)


# The 0xC00-byte table region holds 96 entry slots
# (ESP_PARTITION_TABLE_MAX_ENTRIES). The bootloader scans all 96; partitions,
# the MD5 entry and the end marker share them. gen_esp32part refuses a table
# whose partitions + MD5 reach 0xC00, so with MD5 the largest table has 94
# partitions: entries 0-93, MD5 at 94, end marker at 95, the last slot.
def _data_entries(count, start=0x290000):
    return [_entry("d%02d" % i, 1, 0x40, start + i * 0x1000, 0x1000)
            for i in range(count)]


def _largest(partitions):
    return [_entry(*NVS), _entry(*OTADATA), _entry(*APP0), _entry(*APP1)] + \
        _data_entries(partitions - 4)


def test_the_largest_valid_table_is_accepted(fw, gate):
    blob = _seal(_largest(94))
    assert len(blob) == 0xC00
    assert blob[94 * 32:94 * 32 + 2] == b"\xeb\xeb"   # MD5 in slot 94
    assert blob[95 * 32:] == b"\xff" * 32               # end marker, slot 95
    entries = fw.parse_partition_table(blob, FLASH)
    assert len(entries) == 94
    assert gate["check"](SEED_BINARY.read_bytes(), blob, FLASH)["slot_label"] == "app0"


def test_one_partition_more_leaves_no_slot_for_the_end_marker(fw):
    # 95 partitions + MD5 fill all 96 slots: the bootloader finds no end
    # marker ("partition table has no terminating entry").
    blob = _seal(_largest(95), end=False)
    assert len(blob) == 0xC00
    with pytest.raises(fw.ImageError, match="no terminating entry"):
        fw.parse_partition_table(blob, FLASH)
    # Appending the end marker anyway runs past the region.
    with pytest.raises(fw.ImageError, match="more than the"):
        fw.parse_partition_table(blob + b"\xff" * 32, FLASH)


def test_without_md5_the_end_marker_slot_is_policy_not_format(fw):
    # 95 partitions + end marker in slot 95 is a table the bootloader accepts
    # (only gen_esp32part --disable-md5sum emits it). NodeGarden refuses it by
    # POLICY, for the missing MD5, not for its length.
    blob = _seal(_largest(95), md5=False)
    assert len(blob) == 0xC00
    with pytest.raises(fw.ImageError, match="no MD5"):
        fw.parse_partition_table(blob, FLASH)


def test_a_table_without_any_end_marker_is_refused(fw):
    # all 96 slots are partitions
    blob = b"".join(_largest(96))
    assert len(blob) == 0xC00
    with pytest.raises(fw.ImageError, match="no terminating entry"):
        fw.parse_partition_table(blob, FLASH)


def test_the_boundary_agrees_with_the_pinned_gen_esp32part(fw, tmp_path):
    """The real build tool's output, not this file's model of it."""
    framework = _pinned_package("framework-arduinoespressif32")
    tool =framework / "tools" / "gen_esp32part.py"

    def generate(partitions):
        rows = ["nvs,data,nvs,0x9000,0x5000", "otadata,data,ota,0xe000,0x2000",
                "app0,app,ota_0,0x10000,0x140000", "app1,app,ota_1,0x150000,0x140000"]
        rows += ["d%02d,data,0x40,0x%x,0x1000" % (i, 0x290000 + i * 0x1000)
                 for i in range(partitions - 4)]
        csv = tmp_path / ("p%d.csv" % partitions)
        csv.write_text("\n".join(rows) + "\n", encoding="utf-8")
        out = tmp_path / ("p%d.bin" % partitions)
        run = subprocess.run([sys.executable, "-I", str(tool), "--flash-size", "4MB",
                              "-q", str(csv), str(out)], capture_output=True, text=True)
        return run, out

    run, out = generate(94)
    assert run.returncode == 0, run.stderr
    assert out.read_bytes() == _seal(_largest(94))
    assert len(fw.parse_partition_table(out.read_bytes(), FLASH)) == 94
    run, _ = generate(95)
    assert run.returncode != 0 and "longer than max" in run.stderr


def test_a_second_md5_or_an_entry_after_it_is_refused(fw):
    base = b"".join([_entry(*NVS), _entry(*OTADATA), _entry(*APP0), _entry(*APP1)])
    md5 = b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(base).digest()
    with pytest.raises(fw.ImageError, match="more than one MD5"):
        fw.parse_partition_table(base + md5 + md5 + b"\xff" * 32, FLASH)
    with pytest.raises(fw.ImageError, match="follows the MD5"):
        fw.parse_partition_table(
            base + md5 + _entry("late", 1, 0x40, 0x290000, 0x1000) + b"\xff" * 32,
            FLASH)


@pytest.mark.parametrize("apps, extra, message", [
    ((APP0, ("app0", 0, 0x11, 0x150000, SLOT_SIZE)), (), "duplicate partition name"),
    ((APP0, ("app1", 0, 0x11, 0x140000, SLOT_SIZE)), (), "overlaps"),
    ((APP0, ("app1", 0, 0x11, 0x158000, SLOT_SIZE)), (), "not 64 KiB aligned"),
    ((APP0, APP1), (("data1", 1, 0x40, 0x290800, 0x1000),), "not 4 KiB aligned"),
    ((APP0, ("app1", 0, 0x11, 0x350000, SLOT_SIZE)), (), "exceeds"),
    ((APP0, APP1), (("otadata2", 1, 0x00, 0x290000, 0x2000),), "more than one otadata"),
    ((APP0, APP1), (("low", 1, 0x40, 0x8000, 0x1000),), "below 0x9000"),
    ((APP0, APP1), (("zero", 1, 0x40, 0x290000, 0),), "size 0"),
])
def test_a_bad_layout_is_refused(fw, apps, extra, message):
    with pytest.raises(fw.ImageError, match=message):
        fw.ota_layout(fw.parse_partition_table(_layout(*apps, extra=extra), FLASH))


def test_otadata_must_be_0x2000(fw):
    blob = _seal([_entry(*NVS), _entry("otadata", 1, 0, 0xE000, 0x1000),
                  _entry(*APP0), _entry(*APP1)])
    with pytest.raises(fw.ImageError, match="must be 0x2000"):
        fw.parse_partition_table(blob, FLASH)


@pytest.mark.parametrize("apps, without, message", [
    ((APP0, ("app2", 0, 0x12, 0x150000, SLOT_SIZE)), None, "not contiguous"),
    ((APP0, ("app1b", 0, 0x10, 0x150000, SLOT_SIZE)), None, "duplicate OTA app subtype"),
    ((APP0,), None, "needs at least 2"),
    ((("factory", 0, 0x00, 0x10000, SLOT_SIZE), ("app0", 0, 0x10, 0x150000, SLOT_SIZE)),
     None, "needs at least 2"),
    ((APP0, ("app1", 0, 0x11, 0x150000, SLOT_SIZE - 0x800)), None, "multiple of 4 KiB"),
    ((APP0, APP1), "otadata", "without an otadata"),
    ((APP0, APP1), "nvs", "no nvs"),
])
def test_the_ota_slots_themselves_are_validated(fw, apps, without, message):
    fixed = [e for e in (NVS, OTADATA) if e[0] != without]
    blob = _seal([_entry(*e) for e in fixed] + [_entry(*a) for a in apps])
    with pytest.raises(fw.ImageError, match=message):
        fw.ota_layout(fw.parse_partition_table(blob, FLASH))


def test_unknown_flags_and_bad_names_are_refused(fw):
    with pytest.raises(fw.ImageError, match="unknown flags"):
        fw.parse_partition_table(_layout(APP0, ("app1", 0, 0x11, 0x150000, SLOT_SIZE, 0x4)), FLASH)
    with pytest.raises(fw.ImageError, match="name"):
        fw.parse_partition_table(_layout(APP0, ("ap\x01", 0, 0x11, 0x150000, SLOT_SIZE)), FLASH)


def test_the_exporter_parses_the_table_fail_closed(tmp_path):
    module, _ = _load(SCRIPTS / "export_release.py")
    good = tmp_path / "good.bin"
    good.write_bytes(PARTITION_TABLE.read_bytes())
    entries, partitions = module["_parse_partition_table"](str(good), FLASH)
    assert len(entries) == len(partitions) == 6
    for name, blob in (("short", PARTITION_TABLE.read_bytes()[:128]),
                       ("md5", _corrupt(208, PARTITION_TABLE.read_bytes()[208] ^ 1))):
        bad = tmp_path / ("%s.bin" % name)
        bad.write_bytes(blob)
        with pytest.raises(SystemExit, match="REFUSING TO EXPORT: partition table"):
            module["_parse_partition_table"](str(bad), FLASH)


def test_the_exporter_validates_the_table_before_copying_anything():
    source = (SCRIPTS / "export_release.py").read_text(encoding="utf-8")
    body = source[source.index("def export_bundle("):]
    assert body.index("_parse_partition_table(") < body.index("shutil.copyfile(")
    assert body.index("_require_valid_identified_image(") < body.index("shutil.copyfile(")
    # The initial otadata is derived and pinned before the first bundle write.
    first_write = min(body.index("shutil.copyfile("), body.index("_write_if_changed("))
    assert body.index("_ota_data_initial(") < first_write


# ── 2b. The initial otadata (issue #48, R1) ────────────────────

def test_the_erased_otadata_is_bound_to_the_parsed_partition(fw):
    entries = fw.parse_partition_table(PARTITION_TABLE.read_bytes(), FLASH)
    offset, image = fw.erased_otadata(entries)
    assert (offset, len(image)) == (0xE000, 0x2000)
    assert image == b"\xff" * 0x2000
    assert hashlib.sha256(image).hexdigest() == ERASED_OTADATA_SHA256
    # Follows the table, not a constant: move the partition, the image moves.
    moved = [dict(e, offset=0xF000) if e["type"] == 1 and e["subtype"] == 0 else e
             for e in entries]
    assert fw.erased_otadata(moved)[0] == 0xF000


@pytest.mark.parametrize("mutate, message", [
    (lambda es: [e for e in es if not (e["type"] == 1 and e["subtype"] == 0)],
     "0 otadata partitions"),
    (lambda es: es + [dict(next(e for e in es if e["type"] == 1 and e["subtype"] == 0),
                           label="otadata2", offset=0x3F0000)],
     "2 otadata partitions"),
    (lambda es: [dict(e, size=0x1000) if e["type"] == 1 and e["subtype"] == 0 else e
                 for e in es], "reads exactly"),
    (lambda es: [dict(e, offset=0xE800) if e["type"] == 1 and e["subtype"] == 0 else e
                 for e in es], "not sector aligned"),
])
def test_the_erased_otadata_refuses_an_unusable_table(fw, mutate, message):
    entries = fw.parse_partition_table(PARTITION_TABLE.read_bytes(), FLASH)
    with pytest.raises(fw.ImageError, match=message):
        fw.erased_otadata(mutate(entries))


def test_the_exporter_pins_the_initial_otadata(fw):
    module, _ = _load(SCRIPTS / "export_release.py")
    entries = fw.parse_partition_table(PARTITION_TABLE.read_bytes(), FLASH)
    offset, image = module["_ota_data_initial"]("esp32", entries, 0xE000)
    assert (offset, image) == (0xE000, b"\xff" * 0x2000)
    assert module["ERASED_OTADATA"]["esp32"] == (0xE000, 0x2000, ERASED_OTADATA_SHA256)
    # PlatformIO's plan writing otadata elsewhere than the table places it.
    with pytest.raises(SystemExit, match="PlatformIO writes otadata at 0xf000"):
        module["_ota_data_initial"]("esp32", entries, 0xF000)
    # No pin for the target, or a layout that no longer matches the pin.
    with pytest.raises(SystemExit, match="no pinned initial otadata"):
        module["_ota_data_initial"]("esp32s3", entries, 0xE000)
    moved = [dict(e, offset=0xF000) if e["type"] == 1 and e["subtype"] == 0 else e
             for e in entries]
    with pytest.raises(SystemExit, match="is not the pinned 0xe000"):
        module["_ota_data_initial"]("esp32", moved, None)


class _ExportEnv(_StubEnv):
    """The SCons environment export_bundle reads, for one release build."""

    def __init__(self, build_dir, extra_images):
        super().__init__(PIOENV="esp32-node-release",
                         FLASH_EXTRA_IMAGES=extra_images)
        self._subs = {
            "$BUILD_DIR": str(build_dir), "${PROGNAME}": "firmware",
            "$ESP32_APP_OFFSET": "0x10000", "$BOARD": "esp32dev",
            "${__get_board_flash_mode(__env__)}": "dio",
            "${__get_board_f_image(__env__)}": "40m",
        }

    def subst(self, text):
        text = super().subst(text)
        for token, value in self._subs.items():
            text = text.replace(token, value)
        return text


def _export(tmp_path, extra_images, previous=None):
    """export_bundle on PlatformIO's real inputs, every gate stubbed out
    except the ones this section is about, into a scratch bundle."""
    module, _ = _load(SCRIPTS / "export_release.py")
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    if previous:
        for name, data in previous.items():
            (bundle / name).write_bytes(data)
    build = tmp_path / "build"
    build.mkdir(exist_ok=True)
    (build / "firmware.bin").write_bytes(b"\xe9app")
    for gate in ("_require_release_define", "_require_clean_tree"):
        module[gate] = lambda env: None
    module["_scan_release_payload"] = lambda env, payload: None
    module["_require_valid_identified_image"] = lambda env, payload: None
    module["export_release_application"] = lambda env, image, target: {
        "version": "0.0.0", "build_hash": "0000000", "file_size": 4,
        "git_dirty": False}
    module["BUNDLE_DIR"] = str(bundle)
    module["export_bundle"](None, None, _ExportEnv(build, extra_images))
    return bundle, json.loads((bundle / "target.json").read_text())


def _pio_inputs(tmp_path):
    """PlatformIO's FLASH_EXTRA_IMAGES as the pinned platform builds them:
    boot_app0.bin is PlatformIO's own (the historical seed's bytes)."""
    src = tmp_path / "pio"
    src.mkdir()
    for name, data in (("bootloader.bin", BOOTLOADER.read_bytes()),
                       ("partitions.bin", PARTITION_TABLE.read_bytes()),
                       ("boot_app0.bin", HISTORICAL_SEED.read_bytes())):
        (src / name).write_bytes(data)
    return [("0x1000", str(src / "bootloader.bin")),
            ("0x8000", str(src / "partitions.bin")),
            ("0xe000", str(src / "boot_app0.bin"))]


def test_the_export_never_ships_platformios_boot_app0(tmp_path):
    bundle, manifest = _export(tmp_path, _pio_inputs(tmp_path),
                               previous={"boot_app0.bin": HISTORICAL_SEED.read_bytes()})
    assert (bundle / "ota_data_initial.bin").read_bytes() == b"\xff" * 0x2000
    assert not (bundle / "boot_app0.bin").exists(), \
        "a stale boot_app0.bin must not survive an export"
    ota = [a for a in manifest["artifacts"] if a["role"] == "ota_data_initial"]
    assert ota == [{"role": "ota_data_initial", "file": "ota_data_initial.bin",
                    "offset": 0xE000, "size": 0x2000,
                    "sha256": ERASED_OTADATA_SHA256, "source": "bundle"}]


def test_the_export_reproduces_the_tracked_manifest(tmp_path):
    """Exporter and tracked target manifest agree, generated_at aside."""
    _bundle, manifest = _export(tmp_path, _pio_inputs(tmp_path))
    tracked = json.loads((TARGET_DIR / "target.json").read_text())
    strip = lambda m: {k: v for k, v in m.items() if k != "generated_at"}  # noqa: E731
    assert strip(manifest) == strip(tracked)
    for artifact in tracked["artifacts"]:
        if artifact["file"]:
            data = (TARGET_DIR / artifact["file"]).read_bytes()
            assert (len(data), hashlib.sha256(data).hexdigest()) == \
                (artifact["size"], artifact["sha256"]), artifact["role"]


def test_the_export_writes_otadata_even_when_platformio_omits_it(tmp_path):
    _bundle, manifest = _export(tmp_path, _pio_inputs(tmp_path)[:2])
    roles = {a["role"]: a for a in manifest["artifacts"]}
    assert roles["ota_data_initial"]["sha256"] == ERASED_OTADATA_SHA256


def test_the_export_refuses_a_plan_that_moves_otadata(tmp_path):
    images = _pio_inputs(tmp_path)
    images[2] = ("0xf000", images[2][1])
    with pytest.raises(SystemExit, match="PlatformIO writes otadata"):
        _export(tmp_path, images)
    assert not (tmp_path / "bundle" / "target.json").exists(), \
        "a refusal writes nothing"


# ── 3. Application image (D2) ──────────────────────────────────

def _segments(image):
    count = image[1]
    pos, out = 24, []
    for _ in range(count):
        load, length = struct.unpack_from("<II", image, pos)
        out.append((pos, load, length))
        pos += 8 + length
    return out, pos


def _reseal(image):
    """Recompute checksum and appended digest, as an attacker or a broken
    tool would, so only the rule under test can refuse the image."""
    image = bytearray(image)
    segments, end = _segments(image)
    checksum = 0xEF
    for pos, _load, length in segments:
        for byte in image[pos + 8:pos + 8 + length]:
            checksum ^= byte
    end = (end + 1 + 15) & ~15
    image[end - 1] = checksum
    image[end:end + 32] = hashlib.sha256(bytes(image[:end])).digest()
    return bytes(image[:end + 32])


def _with_load_addr(payload, index, addr):
    image = bytearray(payload)
    pos = _segments(image)[0][index][0]
    struct.pack_into("<I", image, pos, addr)
    return _reseal(image)


def test_the_reseal_helper_is_the_identity_on_a_valid_image():
    assert _reseal(SEED_BINARY.read_bytes()) == SEED_BINARY.read_bytes()


def test_the_tracked_seed_passes_with_its_measured_margin(gate, fw):
    payload = SEED_BINARY.read_bytes()
    manifest = json.loads(SEED_BINARY.with_suffix(".json").read_text())
    result = gate["check"](payload, PARTITION_TABLE.read_bytes(), FLASH)
    assert result["size"] == SEED_SIZE
    assert result["slot_size"] == SLOT_SIZE
    assert result["free"] == SLOT_SIZE - SEED_SIZE == 117_936
    assert [size for _label, _offset, size in result["slots"]] == [SLOT_SIZE, SLOT_SIZE]
    image = result["image"]
    assert image["digest_ok"] is True and image["image_length"] == SEED_SIZE
    assert image["app_desc"]["idf_ver"] == "v4.4.7-dirty"
    assert [hex(s["load_addr"]) for s in image["segment_table"]] == [
        "0x3f400020", "0x3ffbdb60", "0x40080000", "0x400d0020", "0x40086394",
        "0x50000200"]
    labels = (manifest["version"], manifest["build_hash"])
    assert fw.embedded_identity(payload) == labels == ("0.2.2", "036539f")
    assert fw.embedded_identity_v2(payload) == {
        "version": labels[0], "build_hash": labels[1], "target": "esp32",
        "session": (1,), "ota": (1,), "jr": (1,), "jw": (1,), "dv": 1,
    }


def test_the_bootloader_is_not_an_application(fw):
    """Review D2: the 17,536-byte bootloader.bin was accepted."""
    boot = BOOTLOADER.read_bytes()
    assert len(boot) == 17_536
    with pytest.raises(fw.ImageError, match="overlaps bootloader data"):
        fw.inspect_app_image(boot)


def test_a_misaligned_mapped_segment_is_refused_despite_a_fresh_digest(fw):
    """Review D2: 0x3f400020 -> 0x3f400024 with the digest recomputed."""
    image = _with_load_addr(SEED_BINARY.read_bytes(), 0, 0x3F400024)
    assert hashlib.sha256(image[:-32]).digest() == image[-32:]
    with pytest.raises(fw.ImageError, match="MMU page"):
        fw.inspect_app_image(image)


@pytest.mark.parametrize("index, addr, message", [
    (3, 0x400D0024, "MMU page"),                      # IROM
    (1, 0x3FFF0000, "overlaps bootloader data"),       # DRAM
    (1, 0x3FFE0000, "bad load address range"),         # D/IRAM alias of IRAM
    (4, 0x40078000, "bad load address range"),         # loader IRAM, below IRAM
    (4, 0x40070000, "bad load address range"),
    (4, 0x400A0000, "bad load address range"),         # past SOC_IRAM_HIGH
    (5, 0x60000000, "bad load address range"),         # peripheral space
])
def test_segment_addresses_follow_the_bootloader(fw, index, addr, message):
    with pytest.raises(fw.ImageError, match=message):
        fw.inspect_app_image(_with_load_addr(SEED_BINARY.read_bytes(), index, addr))


@pytest.fixture(scope="module")
def legacy_image(fw):
    """Model a legacy ESP32 image with a valid container and no identity records."""
    from test_ota_execution import candidate

    image = candidate(record="")
    assert fw.inspect_app_image(image)["digest_ok"]
    assert b"NGFWID1|" not in image and b"NGFWID2|" not in image
    return image


def test_descriptor_segment_must_be_mapped_drom(fw, legacy_image):
    # This fixture's descriptor segment fits in DRAM, so the address-range
    # check passes and the descriptor placement rule decides the result.
    with pytest.raises(fw.ImageError, match="segment 0.*not mapped DROM"):
        fw.inspect_app_image(_with_load_addr(legacy_image, 0, 0x3FFB0000))


def _with_extra_segment(load_addr, data=b"\x00" * 4):
    """The seed plus one segment after its last, count incremented, checksum
    and digest recomputed (the final review's L1 padding control)."""
    image = bytearray(SEED_BINARY.read_bytes())
    end = _segments(image)[1]
    image[1] += 1
    extended = bytes(image[:end]) + struct.pack("<II", load_addr, len(data)) + data
    return _reseal(extended + b"\x00" * 48)     # room for checksum and digest


@pytest.mark.parametrize("addr, message", [
    # should_load() false: IDF skips these and never checks their address
    (0x00000000, "valid for ESP-IDF, refused by NodeGarden policy"),   # padding
    (0x00000004, "valid for ESP-IDF, refused by NodeGarden policy"),   # MD5 slot
    (0x0FFFFFFC, "valid for ESP-IDF, refused by NodeGarden policy"),
    # should_load() true: the bootloader's own address check refuses it
    (0x10000000, "bad load address range"),
])
def test_a_non_loaded_segment_is_policy_not_format(fw, addr, message):
    """Review L1. An unmapped segment below 0x10000000 is IDF-valid (the
    pinned esptool even emits one at 0x0 as alignment padding) but outside
    NodeGarden's candidate profile; at 0x10000000 the same segment is loaded
    and fails the BOOTLOADER rule instead. Each image is otherwise valid: the
    seed's own six segments, a fresh checksum and a fresh digest."""
    image = _with_extra_segment(addr)
    assert image[1] == 7
    assert hashlib.sha256(image[:-32]).digest() == image[-32:]
    with pytest.raises(fw.ImageError, match=message):
        fw.inspect_app_image(image)


def test_no_supported_candidate_has_a_non_loaded_segment(fw):
    """The profile the L1 policy defines is what the seed actually is."""
    table = fw.inspect_app_image(SEED_BINARY.read_bytes())["segment_table"]
    assert all(s["mapped"] or s["load_addr"] >= fw.NON_LOADED_LIMIT for s in table)
    assert fw.NON_LOADED_LIMIT == 0x10000000


def test_the_application_descriptor_is_required(fw):
    image = bytearray(SEED_BINARY.read_bytes())
    data = _segments(image)[0][0][0] + 8
    assert struct.unpack_from("<I", image, data)[0] == 0xABCD5432
    image[data] ^= 0xFF
    with pytest.raises(fw.ImageError, match="no application descriptor"):
        fw.inspect_app_image(_reseal(image))


def test_a_segment_count_above_the_limit_is_refused(fw):
    image = bytearray(SEED_BINARY.read_bytes())
    image[1] = 17
    with pytest.raises(fw.ImageError, match="exceeds max 16"):
        fw.inspect_app_image(bytes(image))


@pytest.mark.parametrize("mutate, message", [
    (lambda b: b + b"\x00", "trailing byte"),
    (lambda b: b + b"ABC", "trailing byte"),
    (lambda b: b[:-1], "truncated"),
    (lambda b: b"\xe8" + b[1:], "bad image magic"),
    (lambda b: b[:12] + b"\x09\x00" + b[14:], "not ESP32"),
    (lambda b: b[:100] + bytes([b[100] ^ 0xFF]) + b[101:], "checksum mismatch"),
    (lambda b: b[:-1] + bytes([b[-1] ^ 0x01]), "digest does not match"),
    (lambda b: b[:23] + b"\x00" + b[24:-32], "no appended SHA-256"),
])
def test_a_malformed_image_is_refused(gate, mutate, message):
    image = mutate(SEED_BINARY.read_bytes())
    with pytest.raises(gate["GateError"], match=message):
        gate["check"](image, PARTITION_TABLE.read_bytes(), FLASH)


def test_the_smallest_slot_is_the_limit_and_the_boundary_is_exact(gate):
    image = SEED_BINARY.read_bytes()
    sector = 0x1000
    fitting_size = ((len(image) + sector - 1) // sector) * sector
    exact = _layout(APP0, ("app1", 0, 0x11, 0x150000, fitting_size))
    result = gate["check"](image, exact, FLASH)
    assert result["slot_label"] == "app1"
    assert result["free"] == fitting_size - SEED_SIZE
    assert 0 <= result["free"] < sector
    short = _layout(APP0, ("app1", 0, 0x11, 0x150000, fitting_size - sector))
    with pytest.raises(gate["GateError"], match="over the smallest OTA slot app1"):
        gate["check"](image, short, FLASH)


# ── Cross-checks against the pinned PlatformIO packages ────────
#
# These read the real bootloader ELF, soc.h and gen_esp32part.py of the pinned
# framework instead of trusting this file's constants. A developer machine
# without the packages skips them (and says so with -ra). The qualifying
# firmware CI job runs them through scripts/ci/run-firmware-crosschecks.sh
# (firmware_crosschecks.py): NG_REQUIRE_PIO_CROSSCHECKS=1 turns every such skip
# into a failure, the checks are selected by exact node id, and the JUnit
# report must hold each of them, and nothing else, PASSED exactly once
# (review C1).

REQUIRE_CROSSCHECKS = "NG_REQUIRE_PIO_CROSSCHECKS"
CROSSCHECK_RUNNER = REPO_ROOT / "scripts" / "ci" / "firmware_crosschecks.py"
CROSSCHECK_WRAPPER = REPO_ROOT / "scripts" / "ci" / "run-firmware-crosschecks.sh"
CROSSCHECK_TESTS = (
    "test_the_boundary_agrees_with_the_pinned_gen_esp32part",
    "test_bootloader_regions_match_the_pinned_bootloader_elf",
    "test_memory_map_matches_the_pinned_soc_header",
)


def _package_pins():
    """{package name: exact version} from platform_packages."""
    pins = {}
    for line in _lines(_ini()["env:esp32-node"]["platform_packages"]):
        owner_name, _, version = (part.strip() for part in line.partition("@"))
        pins[owner_name.split("/", 1)[1]] = version
    return pins


def _missing_prerequisite(what):
    if os.environ.get(REQUIRE_CROSSCHECKS) == "1":
        pytest.fail("%s=1 but %s; this cross-check must run here"
                    % (REQUIRE_CROSSCHECKS, what))
    pytest.skip(what)


def _pinned_package(name):
    """The installed package directory, only if it is the pinned version.

    Exactly one PlatformIO core is inspected: $PLATFORMIO_CORE_DIR when the
    variable is set, PlatformIO's default ~/.platformio only when it is unset.
    A configured core with the package missing, malformed or at another
    version is never rescued by a matching package somewhere else — the core
    that is checked must be the core the build uses (review C2). A set but
    empty variable names no core at all and is refused the same way.
    Calls _missing_prerequisite (skip, or fail when required) otherwise.
    """
    pin = _package_pins()[name]
    configured = os.environ.get("PLATFORMIO_CORE_DIR")
    if configured is None:
        core, where = Path.home() / ".platformio", "~/.platformio"
    elif not configured:
        _missing_prerequisite("PLATFORMIO_CORE_DIR is set but empty, so it "
                              "names no PlatformIO core")
    else:
        core, where = Path(configured), "$PLATFORMIO_CORE_DIR"
    package = core / "packages" / name
    manifest = package / "package.json"
    if not manifest.is_file():
        _missing_prerequisite("pinned package %s @ %s not installed in %s=%s"
                              % (name, pin, where, core))
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        reason = "is unreadable (%s)" % exc
    else:
        if not isinstance(data, dict):
            reason = "is not a package manifest"
        elif data.get("version") == pin:
            return package
        else:
            reason = "holds version %r" % (data.get("version"),)
    _missing_prerequisite("pinned package %s @ %s not installed in %s=%s: %s %s"
                          % (name, pin, where, core, manifest, reason))


def test_a_missing_crosscheck_prerequisite_skips_locally(monkeypatch, tmp_path):
    monkeypatch.setenv("PLATFORMIO_CORE_DIR", str(tmp_path / "core"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv(REQUIRE_CROSSCHECKS, raising=False)
    with pytest.raises(pytest.skip.Exception, match="not installed"):
        _pinned_package("framework-arduinoespressif32")


def test_a_missing_crosscheck_prerequisite_fails_when_required(monkeypatch, tmp_path):
    monkeypatch.setenv("PLATFORMIO_CORE_DIR", str(tmp_path / "core"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv(REQUIRE_CROSSCHECKS, "1")
    with pytest.raises(pytest.fail.Exception, match="must run here"):
        _pinned_package("toolchain-xtensa-esp32")


@pytest.mark.parametrize("version, accepted", [
    ("3.20017.241212+sha.dcc1105b", True),
    ("3.20017.241212", False),          # another build of the framework
])
def test_only_the_pinned_package_version_counts(monkeypatch, tmp_path, version,
                                                accepted):
    package = tmp_path / "core" / "packages" / "framework-arduinoespressif32"
    package.mkdir(parents=True)
    (package / "package.json").write_text(json.dumps({"version": version}),
                                          encoding="utf-8")
    monkeypatch.setenv("PLATFORMIO_CORE_DIR", str(tmp_path / "core"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv(REQUIRE_CROSSCHECKS, "1")
    if accepted:
        assert _pinned_package("framework-arduinoespressif32") == package
    else:
        with pytest.raises(pytest.fail.Exception, match="holds version"):
            _pinned_package("framework-arduinoespressif32")


PIN = "3.20017.241212+sha.dcc1105b"


def _core(root, version=PIN, manifest=None):
    """A synthetic PlatformIO core holding framework-arduinoespressif32."""
    package = root / "packages" / "framework-arduinoespressif32"
    package.mkdir(parents=True)
    if manifest is None and version is not None:
        manifest = json.dumps({"version": version})
    if manifest is not None:
        (package / "package.json").write_text(manifest, encoding="utf-8")
    return package


@pytest.fixture
def cores(monkeypatch, tmp_path):
    """HOME with a valid default core; the configured core is up to the test."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("PLATFORMIO_CORE_DIR", raising=False)
    monkeypatch.setenv(REQUIRE_CROSSCHECKS, "1")
    return _core(tmp_path / "home" / ".platformio")


def test_an_explicit_valid_core_is_used(monkeypatch, tmp_path, cores):
    package = _core(tmp_path / "configured")
    monkeypatch.setenv("PLATFORMIO_CORE_DIR", str(tmp_path / "configured"))
    assert _pinned_package("framework-arduinoespressif32") == package


@pytest.mark.parametrize("version, manifest, reason", [
    ("0.0.0", None, "holds version '0.0.0'"),             # Codex's C2 reproduction
    (None, None, "not installed in"),                     # package missing
    (None, "{not json", "is unreadable"),
    (None, '["3.20017.241212+sha.dcc1105b"]', "is not a package manifest"),
    (None, "null", "is not a package manifest"),
    (None, "{}", "holds version None"),
])
def test_an_explicit_invalid_core_is_never_rescued_by_the_default(
        monkeypatch, tmp_path, cores, version, manifest, reason):
    _core(tmp_path / "configured", version=version, manifest=manifest)
    monkeypatch.setenv("PLATFORMIO_CORE_DIR", str(tmp_path / "configured"))
    with pytest.raises(pytest.fail.Exception, match="must run here") as failed:
        _pinned_package("framework-arduinoespressif32")
    assert reason in str(failed.value)
    assert str(tmp_path / "configured") in str(failed.value)
    assert str(cores) not in str(failed.value)


def test_an_explicit_core_without_packages_is_never_rescued(monkeypatch, tmp_path,
                                                            cores):
    monkeypatch.setenv("PLATFORMIO_CORE_DIR", str(tmp_path / "nowhere"))
    with pytest.raises(pytest.fail.Exception, match="not installed in"):
        _pinned_package("framework-arduinoespressif32")


def test_an_empty_core_variable_is_refused(monkeypatch, cores):
    monkeypatch.setenv("PLATFORMIO_CORE_DIR", "")
    with pytest.raises(pytest.fail.Exception, match="set but empty"):
        _pinned_package("framework-arduinoespressif32")


def test_the_default_core_is_used_only_when_the_variable_is_unset(cores):
    assert _pinned_package("framework-arduinoespressif32") == cores


def test_no_valid_core_fails_when_required(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("PLATFORMIO_CORE_DIR", raising=False)
    monkeypatch.setenv(REQUIRE_CROSSCHECKS, "1")
    _core(tmp_path / "home" / ".platformio", version="0.0.0")
    with pytest.raises(pytest.fail.Exception, match="~/.platformio=.*holds version"):
        _pinned_package("framework-arduinoespressif32")


def test_an_explicit_invalid_core_still_skips_locally(monkeypatch, tmp_path, cores):
    monkeypatch.delenv(REQUIRE_CROSSCHECKS)
    _core(tmp_path / "configured", version="0.0.0")
    monkeypatch.setenv("PLATFORMIO_CORE_DIR", str(tmp_path / "configured"))
    with pytest.raises(pytest.skip.Exception, match="holds version"):
        _pinned_package("framework-arduinoespressif32")


# The runner itself (review C1). Its JUnit check against synthetic reports, then
# the real wrapper end to end against a throwaway tree whose stand-in module
# has trivially passing "cross-checks" — so the negative controls below fail
# for the reason they name, not for want of the pinned packages.

@pytest.fixture(scope="module")
def crosschecks():
    return runpy.run_path(str(CROSSCHECK_RUNNER), run_name="crosscheck_runner")


def _junit(*cases):
    rows = []
    for classname, name, child in cases:
        body = "<%s/>" % child if child else ""
        rows.append('<testcase classname="%s" name="%s" time="0.01">%s</testcase>'
                    % (classname, name, body))
    return '<testsuites><testsuite name="pytest">%s</testsuite></testsuites>' % "".join(rows)


GENUINE = [("tests.test_firmware_build_provenance", name, None)
           for name in CROSSCHECK_TESTS]
DECOY = ("tests.test_firmware_build_provenance.TestUnrelated", CROSSCHECK_TESTS[1], None)


@pytest.mark.parametrize("cases, problem", [
    (GENUINE, None),
    (GENUINE[:1] + GENUINE[2:], "NOT RUN"),                              # missing case
    ([], "NOT RUN"),
    (GENUINE + GENUINE[1:2], "REPORTED 2 TIMES"),                        # duplicate
    ([GENUINE[0], GENUINE[1][:2] + ("skipped",), GENUINE[2]], "SKIPPED"),
    ([GENUINE[0], GENUINE[1][:2] + ("failure",), GENUINE[2]], "FAILURE"),
    ([GENUINE[0], GENUINE[1][:2] + ("error",), GENUINE[2]], "ERROR"),
    ([GENUINE[0], GENUINE[1][:2] + ("rerun",), GENUINE[2]], "RERUN"),   # not a plain pass
    ([GENUINE[0], DECOY, GENUINE[2]], "unexpected test"),                # substituted
    (GENUINE + [DECOY], "unexpected test"),                              # extra identity
    (GENUINE + [("", "tests.test_firmware_build_provenance", "error")],  # collection error
     "unexpected test"),
])
def test_the_crosscheck_report_must_hold_exactly_the_required_passes(
        crosschecks, tmp_path, cases, problem):
    report = tmp_path / "report.xml"
    report.write_text(_junit(*cases), encoding="utf-8")
    problems = crosschecks["check_report"](report)
    if problem is None:
        assert problems == []
    else:
        assert any(problem in p for p in problems), problems


def test_a_missing_crosscheck_report_is_refused(crosschecks, tmp_path):
    assert "no readable JUnit report" in crosschecks["check_report"](
        tmp_path / "absent.xml")[0]
    (tmp_path / "torn.xml").write_text("<testsuites><testsuite>", encoding="utf-8")
    assert "no readable JUnit report" in crosschecks["check_report"](
        tmp_path / "torn.xml")[0]


def _stand_in(*, skip=(), fail=(), drop=(), decoy=False):
    lines = ["import pytest", ""]
    for name in CROSSCHECK_TESTS:
        if name in drop:
            continue
        if name in skip:
            lines.append('@pytest.mark.skip(reason="negative control")')
        lines += ["def %s():" % name, "    assert %s" % (name not in fail), ""]
    if decoy:   # Codex's decoy: same function name, another class, passes
        lines += ["class TestUnrelated:",
                  "    def %s(self):" % CROSSCHECK_TESTS[1], "        pass", ""]
    return "\n".join(lines)


def _run_crosschecks(tmp_path, module, *, conftest=None, args=(), env=None):
    tree = tmp_path / "tree"
    (tree / "scripts" / "ci").mkdir(parents=True)
    (tree / "hub" / "tests").mkdir(parents=True)
    for script in (CROSSCHECK_RUNNER, CROSSCHECK_WRAPPER):
        shutil.copy(script, tree / "scripts" / "ci" / script.name)
    (tree / "hub" / "tests" / "test_firmware_build_provenance.py").write_text(
        module, encoding="utf-8")
    if conftest is not None:
        (tree / "hub" / "tests" / "conftest.py").write_text(conftest, encoding="utf-8")
    child = {k: v for k, v in os.environ.items()
             if k not in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", REQUIRE_CROSSCHECKS)}
    child.update(PATH=os.path.dirname(sys.executable) + os.pathsep + child["PATH"],
                 PYTHONDONTWRITEBYTECODE="1", **(env or {}))
    run = subprocess.run(["bash", str(tree / "scripts" / "ci" / CROSSCHECK_WRAPPER.name),
                          *args], env=child, capture_output=True, text=True, timeout=120)
    return run.returncode, run.stdout + run.stderr


def test_a_genuine_crosscheck_run_passes(tmp_path):
    status, out = _run_crosschecks(tmp_path, _stand_in())
    assert status == 0, out
    assert out.count(" PASSED") == 3, out


DESELECT_CONFTEST = """
def pytest_collection_modifyitems(config, items):
    kept = [i for i in items if not i.nodeid.endswith("::%s")]
    config.hook.pytest_deselected(items=[i for i in items if i not in kept])
    items[:] = kept
""" % CROSSCHECK_TESTS[1]


@pytest.mark.parametrize("module, kwargs, status, message", [
    # Codex C1 #1: the real check skipped, a same-named decoy passes
    (_stand_in(skip=CROSSCHECK_TESTS[1:2], decoy=True), {}, 1, "SKIPPED"),
    # Codex C1 #2: the real check deselected from outside, the decoy passes
    (_stand_in(decoy=True),
     {"env": {"PYTEST_ADDOPTS": "--deselect=tests/test_firmware_build_provenance.py::"
              + CROSSCHECK_TESTS[1]}}, 2, "refusing to qualify with PYTEST_ADDOPTS"),
    # the same deselection by a route the runner cannot refuse
    (_stand_in(decoy=True), {"conftest": DESELECT_CONFTEST}, 1, "NOT RUN"),
    (_stand_in(), {"env": {"PYTEST_PLUGINS": "pytester"}}, 2, "PYTEST_PLUGINS"),
    (_stand_in(), {"args": ["--deselect", "x"]}, 2, "takes no arguments"),
    # an ordinary skip, with nothing standing in
    (_stand_in(skip=CROSSCHECK_TESTS[2:]), {}, 1, "SKIPPED"),
    # pytest's own status is the runner's
    (_stand_in(fail=CROSSCHECK_TESTS[:1]), {}, 1, "pytest exited 1"),
    (_stand_in(drop=CROSSCHECK_TESTS[1:2], decoy=True), {}, 4, "pytest exited 4"),
])
def test_a_crosscheck_that_did_not_genuinely_pass_fails_the_run(
        tmp_path, module, kwargs, status, message):
    got, out = _run_crosschecks(tmp_path, module, **kwargs)
    assert got == status, out
    assert message in out, out


def test_the_firmware_ci_job_requires_the_crosschecks(crosschecks):
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    job = workflow[workflow.index("\n  firmware:"):workflow.index("\n  compose:")]
    assert 'PLATFORMIO_CORE_DIR=$HOME/.platformio' in job
    install = job.index("pio pkg install -e esp32-node")
    run = job.index("bash scripts/ci/run-firmware-crosschecks.sh\n")
    assert install < run
    assert 'firmware_crosschecks.py" "$@"' in CROSSCHECK_WRAPPER.read_text(
        encoding="utf-8")
    # the runner names exactly these checks, by node id of this very module,
    # and each is a module-level test function here (so classname = module)
    assert crosschecks["REQUIRED"] == CROSSCHECK_TESTS
    assert crosschecks["HUB_DIR"] / crosschecks["MODULE"] == Path(__file__).resolve()
    assert crosschecks["MODULE"] == "tests/" + Path(__file__).name
    assert crosschecks["CLASSNAME"] == "tests." + Path(__file__).stem
    for name in CROSSCHECK_TESTS:
        assert callable(globals()[name]), name
    assert crosschecks["node_ids"]() == [
        "tests/test_firmware_build_provenance.py::%s" % name for name in CROSSCHECK_TESTS]


def test_bootloader_regions_match_the_pinned_bootloader_elf(fw):
    framework = _pinned_package("framework-arduinoespressif32")
    toolchain = _pinned_package("toolchain-xtensa-esp32")
    nm = toolchain / "bin" / "xtensa-esp32-elf-nm"
    elf = framework / "tools" / "sdk" / "esp32" / "bin" / "bootloader_dio_40m.elf"
    out = subprocess.run([str(nm), str(elf)], check=True, capture_output=True,
                         text=True).stdout
    symbols = {name: int(addr, 16) for addr, _kind, name in
               (line.split() for line in out.splitlines() if len(line.split()) == 3)}
    assert (symbols["_dram_start"], symbols["_dram_end"]) == fw.BOOTLOADER_DRAM
    assert (symbols["_loader_text_start"], symbols["_loader_text_end"]) == \
        fw.BOOTLOADER_LOADER_TEXT


def test_memory_map_matches_the_pinned_soc_header(fw):
    framework = _pinned_package("framework-arduinoespressif32")
    header =(framework / "tools" / "sdk" / "esp32" / "include" / "soc" / "esp32"
              / "include" / "soc" / "soc.h").read_text(encoding="utf-8")
    defined = dict(re.findall(r"#define\s+(SOC_\w+?)\s+(0x[0-9A-Fa-f]+)", header))
    for name in ("DROM", "IROM", "DRAM", "IRAM", "RTC_IRAM", "RTC_DRAM",
                 "RTC_DATA", "DIRAM_IRAM", "DIRAM_DRAM"):
        for edge in ("LOW", "HIGH"):
            key = "SOC_%s_%s" % (name, edge)
            assert int(defined[key], 16) == getattr(fw, key), key
    assert re.search(r"#define\s+SOC_DIRAM_INVERTED\s+1\b", header)


# ── 4. Gate coverage of PlatformIO targets (D3) ────────────────

@pytest.mark.parametrize("targets, gated", [
    ([], []),
    (["upload"], ["upload"]),
    (["nobuild", "upload"], ["nobuild", "upload"]),
    ([".pio/build/esp32-node-release/firmware.bin"],
     [".pio/build/esp32-node-release/firmware.bin"]),
    (["export-factory-bundle"], ["export-factory-bundle"]),
    (["size"], ["size"]),
    (["some-future-target"], ["some-future-target"]),
    (["erase"], []),
    (["clean"], []),
    (["uploadfs"], []),
    (["upload", "monitor"], ["upload", "monitor"]),
])
def test_every_image_target_is_gated(gate, targets, gated):
    assert gate["gate_targets"](targets) == gated


@pytest.mark.parametrize("targets, expect_alias_deps, expect_build_target", [
    ([], set(), False),
    (["upload"], {"upload"}, True),
    (["nobuild", "upload"], {"nobuild", "upload"}, True),
    ([".pio/build/esp32-node-release/firmware.bin"], set(), True),
    # the image depends on checkprogsize: a dependency would be a cycle
    (["checkprogsize"], set(), True),
    (["size"], {"size"}, True),
    (["erase"], set(), False),
])
def test_the_gate_is_wired_into_the_requested_targets(targets, expect_alias_deps,
                                                      expect_build_target):
    _, env = _load(SCRIPTS / "ota_slot_gate.py", command_line_targets=targets)
    gate_alias = "alias:ota-slot-gate"
    deps = {target for target, dep in env.depends if dep == gate_alias}
    assert {"buildprog", "upload"} <= deps
    assert deps - {"buildprog", "upload"} == expect_alias_deps - {"upload"}
    assert ("ota-slot-gate" in _SCONS_SCRIPT.BUILD_TARGETS) is expect_build_target


def test_the_gate_action_refuses_an_existing_corrupted_image(gate, tmp_path):
    """The SCons action exits, rather than warning, on a refused image."""
    build = tmp_path / "build"
    build.mkdir()
    (build / "firmware.bin").write_bytes(SEED_BINARY.read_bytes() + b"ABC")
    (build / "partitions.bin").write_bytes(PARTITION_TABLE.read_bytes())

    class _Env(_StubEnv):
        def subst(self, text):
            return (super().subst(text).replace("$BUILD_DIR", str(build))
                    .replace("${PROGNAME}", "firmware"))

    env = _Env(FLASH_EXTRA_IMAGES=[("0x8000", str(build / "partitions.bin"))],
               NG_FW_BUILD_HASH="e566e25")
    with pytest.raises(SystemExit, match="REFUSING THIS IMAGE: 3 trailing"):
        gate["ota_slot_gate"](None, None, env)
    # `-t nobuild`: no FLASH_EXTRA_IMAGES, the built table in $BUILD_DIR is used
    env = _Env(NG_FW_BUILD_HASH="e566e25")
    with pytest.raises(SystemExit, match="REFUSING THIS IMAGE: 3 trailing"):
        gate["ota_slot_gate"](None, None, env)
    (build / "partitions.bin").unlink()
    with pytest.raises(SystemExit, match="REFUSING: missing build output"):
        gate["ota_slot_gate"](None, None, env)


# ── 5. Reserved build identity (D4) ────────────────────────────

@pytest.fixture
def build_meta():
    namespace, _ = _load(SCRIPTS / "build_meta.py")
    return namespace


@pytest.mark.parametrize("sources, hits", [
    # the review's override: PLATFORMIO_BUILD_FLAGS='-DFW_BUILD_HASH=\"manual\"'
    ({"PLATFORMIO_BUILD_FLAGS": '-DFW_BUILD_HASH=\\"manual\\"'},
     [("PLATFORMIO_BUILD_FLAGS", "FW_BUILD_HASH")]),
    ({"BUILD_FLAGS": ["-DBOARD_HAS_PSRAM", '-DNG_RELEASE_BUILD=1 -DFW_BUILD_HASH=\\"manual\\"']},
     [("BUILD_FLAGS", "FW_BUILD_HASH")]),
    ({"SRC_BUILD_FLAGS": ['-D FW_VERSION="9.9.9"']}, [("SRC_BUILD_FLAGS", "FW_VERSION")]),
    ({"CCFLAGS": ["-UFW_BUILD_HASH"]}, [("CCFLAGS", "FW_BUILD_HASH")]),
    ({"CPPDEFINES": [("FW_BUILD_HASH", '"x"')]}, [("CPPDEFINES", "FW_BUILD_HASH")]),
    ({"CPPDEFINES": ["FW_VERSION"]}, [("CPPDEFINES", "FW_VERSION")]),
    ({"CPPDEFINES": {"FW_VERSION": "1"}}, [("CPPDEFINES", "FW_VERSION")]),
    ({"BUILD_FLAGS": ["-DFW_BUILD_HASHX=1", "-DNG_FW_BUILD_HASH=1",
                      "-DBOARD_HAS_PSRAM", "-include", "FW_VERSION"]}, []),
    ({"CPPDEFINES": [("NG_RELEASE_BUILD", 1), "BOARD_HAS_PSRAM"]}, []),
    ({"PLATFORMIO_BUILD_FLAGS": None}, []),
])
def test_external_identity_definitions_are_found(build_meta, sources, hits):
    assert build_meta["reserved_overrides"](sources) == hits


def test_unflagging_an_identity_macro_is_found(build_meta):
    assert build_meta["reserved_unflags"]({"BUILD_UNFLAGS": ["-DFW_BUILD_HASH"]}) == \
        [("BUILD_UNFLAGS", "FW_BUILD_HASH")]
    assert build_meta["reserved_unflags"]({"BUILD_UNFLAGS": ["-Os"]}) == []


def test_the_firmware_sources_define_the_identity_only_in_config_h(build_meta):
    assert build_meta["reserved_source_definitions"](str(FIRMWARE_DIR)) == []


def test_a_source_redefinition_is_found(build_meta, tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "x.cpp").write_text(
        '#undef FW_BUILD_HASH\n#define FW_BUILD_HASH "manual"\n')
    assert build_meta["reserved_source_definitions"](str(tmp_path)) == [
        ("src/x.cpp", "undef", "FW_BUILD_HASH"),
        ("src/x.cpp", "define", "FW_BUILD_HASH")]


def test_an_override_stops_the_build_before_compiling(build_meta):
    env = _StubEnv(BUILD_FLAGS=["-DBOARD_HAS_PSRAM"])
    build_meta["require_reserved_identity"](env, environ={})
    with pytest.raises(SystemExit, match="REFUSING TO BUILD.*PLATFORMIO_BUILD_FLAGS"):
        build_meta["require_reserved_identity"](
            env, environ={"PLATFORMIO_BUILD_FLAGS": '-DFW_BUILD_HASH=\\"manual\\"'})


def test_build_meta_checks_before_defining_and_keeps_the_record():
    source = (SCRIPTS / "build_meta.py").read_text(encoding="utf-8")
    assert source.index("require_reserved_identity(env)") < \
        source.index('env.Append(CPPDEFINES=[("FW_BUILD_HASH"')
    _, env = _load(SCRIPTS / "build_meta.py",
                   env=_StubEnv(BUILD_FLAGS=["-DBOARD_HAS_PSRAM"]))
    assert {"LINKFLAGS": ["-Wl,--undefined=ng_fw_identity"]} in env.appended


def test_config_h_refuses_an_external_fw_version():
    text = (FIRMWARE_DIR / "include" / "config.h").read_text(encoding="utf-8")
    guard = text.index("#ifdef FW_VERSION")
    assert guard < text.index("#error", guard) < text.index('#define FW_VERSION "')


def test_the_identity_record_compiles_both_macros():
    source = (FIRMWARE_DIR / "src" / "build_identity.cpp").read_text(encoding="utf-8")
    assert 'const char ng_fw_identity[] = "NGFWID1|" FW_VERSION "|" FW_BUILD_HASH "|";' \
        in source
    assert 'extern "C"' in source and '#include "config.h"' in source


def test_the_embedded_identity_is_read_and_compared(fw, legacy_image):
    payload = b"\x00junk" + b"NGFWID1|0.1.0|e566e25|\x00" + b"more"
    assert fw.embedded_identity(payload) == ("0.1.0", "e566e25")
    assert fw.check_identity(payload, "0.1.0", "e566e25") == ("0.1.0", "e566e25")
    manual = payload.replace(b"e566e25", b"manual")
    with pytest.raises(fw.ImageError, match="'manual'.*'e566e25'"):
        fw.check_identity(manual, "0.1.0", "e566e25")
    with pytest.raises(fw.ImageError, match="2 build identity records"):
        fw.embedded_identity(payload + payload)
    with pytest.raises(fw.ImageError, match="0 build identity records"):
        fw.embedded_identity(legacy_image)
    with pytest.raises(fw.ImageError, match="malformed"):
        fw.embedded_identity(b"NGFWID1|0.1.0|e566 25|\x00")


def test_fw_version_is_read_from_its_single_definition(fw):
    text = (FIRMWARE_DIR / "include" / "config.h").read_text(encoding="utf-8")
    version = fw.read_fw_version(text)
    assert f'#define FW_VERSION "{version}"' in text.splitlines()
    assert fw.read_fw_version('#define FW_VERSION "0.1.0"') == "0.1.0"
    with pytest.raises(fw.ImageError, match="exactly once"):
        fw.read_fw_version(text + f'\n#define FW_VERSION "{version}-duplicate"\n')


def test_the_exporter_refuses_bytes_without_the_claimed_identity(project_with_config, legacy_image):
    module, env = _load(SCRIPTS / "export_release.py",
                        env=_StubEnv(project_with_config, NG_FW_BUILD_HASH="e566e25"))
    with pytest.raises(SystemExit, match="REFUSING TO EXPORT: image has 0 build"):
        module["_require_valid_identified_image"](env, legacy_image)
    with pytest.raises(SystemExit, match="REFUSING TO EXPORT: image embeds.*'036539f'.*'e566e25'"):
        module["_require_valid_identified_image"](env, SEED_BINARY.read_bytes())
    source = (SCRIPTS / "export_release.py").read_text(encoding="utf-8")
    body = source[source.index("def export_release_application("):]
    assert body.index("_require_valid_identified_image(") < body.index("_write_if_changed(")


@pytest.fixture
def project_with_config(tmp_path):
    (tmp_path / "include").mkdir()
    shutil.copyfile(FIRMWARE_DIR / "include" / "config.h",
                    tmp_path / "include" / "config.h")
    return tmp_path


# ── 6. Build labels ────────────────────────────────────────────

def test_release_and_development_labels_differ(build_meta):
    label = build_meta["build_label"]
    assert label("e566e25", False, True) == "e566e25"
    assert label("e566e25", False, False) == "e566e25+dev"
    assert label("e566e25", True, True) == "e566e25-dirty"
    assert label("e566e25", True, False) == "e566e25-dirty+dev"
    assert label(None, None, True) == "nogit"
    assert label(None, None, False) == "nogit+dev"


@pytest.mark.parametrize("flags, release", [
    (["-DBOARD_HAS_PSRAM", "-D NG_RELEASE_BUILD=1"], True),
    (["-DNG_RELEASE_BUILD"], True),
    (["-DBOARD_HAS_PSRAM -D NG_RELEASE_BUILD=1"], True),
    (["-DBOARD_HAS_PSRAM"], False),
    (["-D NG_RELEASE_BUILDER=1"], False),
    (["-D NG_OTA_BENCH=1", "-D NOT_NG_RELEASE_BUILD=1"], False),
])
def test_the_release_define_is_read_from_the_build_flags(build_meta, flags,
                                                         release):
    assert build_meta["defines_release"](flags) is release


def test_the_envs_get_the_labels_they_should():
    parser = _ini()
    meta, _ = _load(SCRIPTS / "build_meta.py")
    base = _lines(parser["env:esp32-node"]["build_flags"])
    for section in parser.sections():
        if not section.startswith("env:"):
            continue
        flags = _lines(parser[section].get("build_flags", "").replace(
            "${env:esp32-node.build_flags}", "\n".join(base)))
        expected = section == "env:esp32-node-release"
        assert meta["defines_release"](flags or base) is expected, section


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.org")
    _git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "firmware").mkdir()
    (tmp_path / "firmware" / "main.cpp").write_text("int x;\n")
    (tmp_path / "README").write_text("r\n")
    (tmp_path / ".gitignore").write_text("firmware/include/dev_secrets.h\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def test_a_clean_checkout_is_clean(build_meta, repo):
    head, dirty = build_meta["git_state"](str(repo / "firmware"))
    assert re.fullmatch(r"[0-9a-f]{7,}", head)
    assert dirty is False


def test_a_staged_change_is_dirty(build_meta, repo):
    (repo / "firmware" / "main.cpp").write_text("int y;\n")
    _git(repo, "add", "firmware/main.cpp")
    assert build_meta["git_state"](str(repo / "firmware"))[1] is True


def test_an_unstaged_change_anywhere_in_the_repo_is_dirty(build_meta, repo):
    (repo / "README").write_text("changed\n")
    assert build_meta["git_state"](str(repo / "firmware"))[1] is True


def test_an_untracked_firmware_source_is_dirty(build_meta, repo):
    (repo / "firmware" / "extra.cpp").write_text("int z;\n")
    assert build_meta["git_state"](str(repo / "firmware"))[1] is True


def test_untracked_files_outside_the_firmware_and_ignored_files_are_not(
        build_meta, repo):
    (repo / "notes.md").write_text("n\n")
    (repo / "firmware" / "include").mkdir()
    (repo / "firmware" / "include" / "dev_secrets.h").write_text("#define X\n")
    assert build_meta["git_state"](str(repo / "firmware"))[1] is False


def test_no_git_is_unknown_not_clean(build_meta, tmp_path):
    assert build_meta["git_state"](str(tmp_path)) == (None, None)


# ── 7. otadata bench tooling (D6) ──────────────────────────────

def test_the_seed_otadata_crc_formula(otadata):
    assert otadata["seq_crc"](1) == 0x4743989A
    assert otadata["seq_crc"](0) == 0xFFFFFFFF


def test_the_historical_seed_selects_ota_0_undefined_and_never_valid(otadata):
    """Issue #48 negative fixture: the 0.2.0 / 0.2.1 boot_app0.bin."""
    blob = HISTORICAL_SEED.read_bytes()
    assert hashlib.sha256(blob).hexdigest() == HISTORICAL_SEED_SHA256
    decoded = otadata["decode"](blob)
    sel = decoded["selection"]
    assert (sel["sector"], sel["seq"], sel["slot"], sel["state"]) == \
        (0, 1, "ota_0", "undefined")
    nxt = decoded["next_boot"]
    assert (nxt["slot"], nxt["sector"], nxt["transitions"]) == ("ota_0", 0, [])
    # The defect: a selectable record suppresses the initial-contents path,
    # so the bootloader never writes VALID and the image stays UNDEFINED.
    assert nxt["initial_contents"] is False
    assert "after_load_writes" not in nxt
    assert nxt["state_at_boot"] == "undefined"


def test_the_historical_seed_is_rebuilt_byte_for_byte(otadata):
    built = otadata["build"]([(1, "undefined"), (0, "undefined")])
    assert built == HISTORICAL_SEED.read_bytes()


def test_the_historical_seed_is_not_in_any_bundle():
    for path in (REPO_ROOT / "hub" / "firmware_targets").rglob("*"):
        if path.is_file():
            assert hashlib.sha256(path.read_bytes()).hexdigest() != \
                HISTORICAL_SEED_SHA256, path


def test_the_shipped_initial_otadata_is_erased_in_both_sectors():
    blob = OTADATA_INITIAL.read_bytes()
    assert len(blob) == 0x2000
    assert blob[:0x1000] == b"\xff" * 0x1000, "sector 0"
    assert blob[0x1000:] == b"\xff" * 0x1000, "sector 1"
    assert hashlib.sha256(blob).hexdigest() == ERASED_OTADATA_SHA256
    otadata_part = next(p for p in json.loads((TARGET_DIR / "target.json").read_text())
                        ["partitions"] if p["type"] == "data" and p["subtype"] == "ota")
    assert (otadata_part["offset"], otadata_part["size"]) == (0xE000, 0x2000)


def test_the_shipped_initial_otadata_predicts_ota_0_valid(otadata):
    """The pinned bootloader's initial-contents path (simulated by the
    otadata reading aid, not observed on hardware): no selection is stored,
    ota_0 is tried, and VALID is written only after it loaded."""
    decoded = otadata["decode"](OTADATA_INITIAL.read_bytes())
    assert decoded["selection"] is None
    nxt = decoded["next_boot"]
    assert (nxt["slot"], nxt["initial_contents"], nxt["transitions"]) == ("ota_0", True, [])
    assert nxt["after_load_writes"] == {"sector": 0, "seq": 1, "state": "valid"}
    after = otadata["build"]([(1, "valid"), None])
    assert otadata["decode"](after)["selection"]["state"] == "valid"


@pytest.mark.parametrize("previous", [
    [(1, "undefined"), (0, "undefined")],          # the historical seed
    [(1, "valid"), None],                          # a node that ran ota_0
    [(1, "valid"), (2, "valid")],                  # updated to ota_1
    [(1, "valid"), (2, "pending_verify")],         # interrupted trial
    [(3, "aborted"), (2, "invalid")],              # rolled back, failed
])
def test_a_reinstall_over_programmed_otadata_restarts_from_erased(otadata, previous):
    """A reinstall (whole-chip erase, or the plan's own otadata write, which
    esptool erases sector by sector first) leaves exactly the erased image,
    whatever a previous install or OTA left there."""
    flash = bytearray(otadata["build"](previous))
    assert flash != OTADATA_INITIAL.read_bytes()
    flash[0:0x2000] = OTADATA_INITIAL.read_bytes()   # the plan's write
    nxt = otadata["decode"](bytes(flash))["next_boot"]
    assert nxt["after_load_writes"] == {"sector": 0, "seq": 1, "state": "valid"}


def _sel(decoded):
    sel = decoded["selection"]
    return None if sel is None else (sel["sector"], sel["slot"], sel["state"])


@pytest.mark.parametrize("sector0, sector1, selection", [
    # review D6: equal sequence numbers -> sector 0, whatever the states
    ((2, "valid"), (2, "new"), (0, "ota_1", "valid")),
    ((2, "new"), (2, "valid"), (0, "ota_1", "new")),
    ((1, "pending_verify"), (1, "valid"), (0, "ota_0", "pending_verify")),
    # higher sequence wins otherwise
    ((1, "undefined"), (2, "new"), (1, "ota_1", "new")),
    ((3, "new"), (2, "valid"), (0, "ota_0", "new")),
    # invalid / aborted records are not selectable
    ((1, "valid"), (2, "aborted"), (0, "ota_0", "valid")),
    ((1, "valid"), (2, "invalid"), (0, "ota_0", "valid")),
    ((2, "invalid"), (2, "valid"), (1, "ota_1", "valid")),
])
def test_the_stored_selection_follows_the_bootloader(otadata, sector0, sector1,
                                                     selection):
    assert _sel(otadata["decode"](otadata["build"]([sector0, sector1]))) == selection


def test_equal_sequences_with_different_states_predict_from_sector_0(otadata):
    nxt = otadata["decode"](otadata["build"]([(2, "valid"), (2, "new")]))["next_boot"]
    assert (nxt["slot"], nxt["sector"], nxt["state_at_boot"]) == ("ota_1", 0, "valid")
    assert nxt["transitions"] == []


def test_a_new_selection_becomes_pending_verify_on_the_trial_boot(otadata):
    decoded = otadata["decode"](otadata["build"]([(1, "undefined"), (2, "new")]))
    nxt = decoded["next_boot"]
    assert (nxt["slot"], nxt["state_at_boot"]) == ("ota_1", "pending_verify")
    assert [(t["sector"], t["from"], t["to"]) for t in nxt["transitions"]] == \
        [(1, "new", "pending_verify")]


def test_an_unconfirmed_pending_image_is_aborted_and_rolled_back(otadata):
    """Review D6: the pending record must not be reported as the next boot."""
    decoded = otadata["decode"](otadata["build"]([(1, "undefined"), (2, "pending_verify")]))
    assert _sel(decoded) == (1, "ota_1", "pending_verify")   # stored
    nxt = decoded["next_boot"]
    assert (nxt["slot"], nxt["sector"], nxt["state_at_boot"]) == ("ota_0", 0, "undefined")
    assert [(t["sector"], t["from"], t["to"]) for t in nxt["transitions"]] == \
        [(1, "pending_verify", "aborted")]


def test_the_reverse_direction_rolls_back_to_ota_1(otadata):
    """T5: sector 0 seq 3 pending (ota_0), sector 1 seq 2 valid (ota_1)."""
    nxt = otadata["decode"](otadata["build"]([(3, "pending_verify"), (2, "valid")]))["next_boot"]
    assert (nxt["slot"], nxt["sector"]) == ("ota_1", 1)


def test_both_records_unusable_falls_back_to_ota_0(otadata):
    both_pending = otadata["decode"](otadata["build"]([(1, "pending_verify"),
                                                       (2, "pending_verify")]))
    nxt = both_pending["next_boot"]
    assert nxt["slot"] == "ota_0" and nxt["initial_contents"] is False
    assert len(nxt["transitions"]) == 2
    blank = otadata["decode"](b"\xff" * 0x2000)
    assert blank["selection"] is None
    assert blank["next_boot"]["slot"] == "ota_0"
    assert blank["next_boot"]["initial_contents"] is True
    assert blank["next_boot"]["after_load_writes"] == {"sector": 0, "seq": 1,
                                                       "state": "valid"}


def test_a_bad_crc_is_not_selectable(otadata):
    built = bytearray(otadata["build"]([(1, "valid"), (2, "valid")]))
    built[0x1000 + 28] ^= 0xFF
    decoded = otadata["decode"](bytes(built))
    assert decoded["sectors"][1]["crc_ok"] is False
    assert decoded["sectors"][1]["selectable"] is False
    assert decoded["selection"]["slot"] == "ota_0"
    assert decoded["next_boot"]["slot"] == "ota_0"


def test_no_crc_valid_record_scans_forward_from_ota_0(otadata):
    built = bytearray(otadata["build"]([(1, "valid"), (2, "valid")]))
    built[28] ^= 0xFF
    built[0x1000 + 28] ^= 0xFF
    decoded = otadata["decode"](bytes(built))
    assert decoded["selection"] is None
    assert decoded["next_boot"]["slot"] == "ota_0"
    assert decoded["next_boot"]["initial_contents"] is False


def test_otadata_must_be_the_partition_size(otadata):
    with pytest.raises(ValueError):
        otadata["decode"](b"\xff" * 0x1000)


# ── 8. Deferred confirmation is bench-only ─────────────────────

BOOT_VALIDATION = FIRMWARE_DIR / "src" / "ota" / "boot_validation.cpp"
MAIN_CPP = FIRMWARE_DIR / "src" / "main.cpp"


def test_the_override_has_c_linkage_and_is_bench_guarded():
    source = BOOT_VALIDATION.read_text(encoding="utf-8")
    guard = source.index("#if defined(NG_OTA_BENCH)")
    override = source.index('extern "C" bool verifyRollbackLater()')
    assert guard < override < source.index("#endif  // NG_OTA_BENCH")
    # Exactly one definition, and never a C++-linkage one that would not
    # override the framework's weak C symbol.
    assert len(re.findall(r"bool\s+verifyRollbackLater\s*\(", source)) == 1


def test_main_calls_boot_validation_only_in_bench_builds():
    lines = MAIN_CPP.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if "BootValidation::" in line or "ota/boot_validation.h" in line:
            assert lines[index - 1].strip() == "#if defined(NG_OTA_BENCH)", line
            assert lines[index + 1].strip() == "#endif", line


def test_only_the_bench_envs_define_the_bench_flag():
    parser = _ini()
    for section in parser.sections():
        if not section.startswith("env:"):
            continue
        defines = "NG_OTA_BENCH=1" in parser[section].get("build_flags", "")
        assert defines is section.startswith("env:esp32-node-ota-bench-"), section
        if defines:
            assert "NG_RELEASE_BUILD" not in parser[section]["build_flags"]


def test_the_slot_gate_infers_dv_from_the_deferred_validation_flag(gate):
    """NGFWID2 dv=1 only for the build that confirms through T08-T10
    (NG_OTA_DEFERRED_VALIDATION, docs/OTA_POST_BOOT_RECOVERY.md); the bench
    builds confirm by a timer and declare dv=0."""
    infer = gate["build_identity2"]
    assert infer({"CPPDEFINES": [("NG_OTA_EXECUTOR_ESP", "1"), ("NG_OTA_DEFERRED_VALIDATION", "1")]}) == \
        {"target": "esp32", "dv": 1}
    assert infer({"CPPDEFINES": [("NG_OTA_BENCH", "1")]})["dv"] == 0
    assert infer({"CPPDEFINES": [("NG_OTA_EXECUTOR_ESP", "1")]})["dv"] == 0
    assert infer({"CPPDEFINES": []})["dv"] == 0


def test_bench_images_are_hard_wired_to_the_placeholders():
    """Not inferred from the env name: main.cpp names the example header for
    NG_OTA_BENCH before dev_secrets.h is ever considered."""
    source = MAIN_CPP.read_text(encoding="utf-8")
    bench = source.index("#elif defined(NG_OTA_BENCH)")
    nxt = source.index("#else", bench)
    assert '#include "dev_secrets.example.h"' in source[bench:nxt]
    assert "dev_secrets.h\"" not in source[bench:nxt]
    assert bench < source.index('#include "dev_secrets.h"')
