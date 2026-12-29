#
# export_release.py — exports the firmware target's factory-flash bundle.
#
# Runs as a PlatformIO "post" script, after the application image is linked.
#
# WHY THIS EXISTS
# ---------------
# A NodeGarden node is flashed from a blank (fully erased) chip. That needs
# more than the application image: an ESP32 will not boot without its
# bootloader, its partition table, and — for an OTA partition layout with no
# factory partition — a defined otadata block. The first two are build
# outputs, so the hub cannot invent them and must not hardcode their offsets.
#
# This script copies them out of the build into a released bundle that ships
# with the hub, together with a machine-readable flash manifest. The otadata
# block is the one exception: it is generated here as the erased otadata
# partition of the built table (see THE INITIAL OTADATA below).
#
# AUTHORITY
# ---------
# Offsets and artifact paths are read from the SCons environment PlatformIO
# itself uses to build the `esptool.py write_flash` command line:
#
#     ESP32_APP_OFFSET     application offset
#     FLASH_EXTRA_IMAGES   [(offset, path), ...] for bootloader/partitions/otadata
#
# so the manifest is by construction the same plan `pio run -t upload` would
# execute. Nothing here restates an offset from memory or from documentation.
#
# The partition layout is read back out of the *built* partitions.bin rather
# than re-parsing partitions.csv, so the manifest describes what is actually
# flashed. hub/tests cross-check the two against each other.
#
# THE RELEASE APPLICATION
# ----------------------
# This script also exports the compiled application image itself, into
# <bundle>/release/, together with firmware.json describing it.
#
# That is what makes a normal self-hosted install able to flash a node without
# PlatformIO: the hub seeds its firmware store from this release on first
# start (see hub/nodegarden/flash/release.py). Nobody types a version or a
# build hash.
#
# The manifest is written from THIS build context — FW_VERSION out of
# include/config.h, FW_BUILD_HASH out of build_meta.py, sha256 and size off
# the bytes just linked. Arduino's esp_app_desc block describes
# arduino-lib-builder, not NodeGarden, so the metadata cannot be recovered
# from the binary afterwards; generating both together in one action is what
# keeps them honest.
#
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone

Import("env")  # noqa: F821  (provided by PlatformIO/SCons)

# Strict image / partition-table / identity validation, shared with
# ota_slot_gate.py (scripts/fwimage.py, plain Python).
_HERE = globals().get("__file__")
sys.path.insert(0, os.path.dirname(os.path.abspath(_HERE)) if _HERE else
                env.subst(os.path.join("$PROJECT_DIR", "scripts")))  # noqa: F821
import fwimage  # noqa: E402

# RELEASE SECURITY
# ----------------
# This script is the last gate before bytes become "the firmware NodeGarden
# ships". It exists in its present form because of a real incident: the
# development env WAS the release env, so an ordinary `pio run` compiled a
# developer's include/dev_secrets.h — real WiFi and MQTT passwords — and
# exported it straight over the tracked release seed the hub distributes.
#
# The fix is structural, not a scan: only env:esp32-node-release may export,
# and that env is hard-wired to dev_secrets.example.h in main.cpp, so real
# credentials are never compiled into a release in the first place. The
# checks below are defence in depth on top of that, and they are FAIL-CLOSED:
#
#   wrong env          -> export nothing (a development build exports nothing)
#   dirty git tree     -> hard fail, no override, ever
#   missing release define -> hard fail
#   safe markers absent    -> hard fail
#   real local secrets present -> hard fail
#
# There is deliberately NO bypass flag. An escape hatch here would be able to
# recreate the exact failure mode this gate exists to prevent; a developer who
# needs a binary off a dirty tree builds env:esp32-node and keeps it out of
# hub/firmware_targets/. See docs/RELEASE_SECURITY_CONTRACT.md.

# The one PlatformIO environment this bundle is released from. The development
# env (esp32-node), the debug env, and any experimental env inherit
# extra_scripts and must never overwrite the released bundle.
RELEASE_ENV = "esp32-node-release"
TARGET_ID = "esp32"

# The compile define env:esp32-node-release sets. main.cpp branches on it to
# include the safe example credentials instead of include/dev_secrets.h, so
# its presence is what makes "this binary has no real secrets" structurally
# true rather than merely hoped for.
RELEASE_DEFINE = "NG_RELEASE_BUILD"

# What the manifest records about where the binary's credentials came from.
# The hub refuses to seed a release that does not declare a safe source.
SECRET_SOURCE_EXAMPLE = "example"

# The tracked, safe placeholder header a release is compiled against, and the
# values it must therefore leave in the linked image. Read from the header
# itself rather than restated here, so the assertion cannot drift from it.
EXAMPLE_SECRETS_HEADER = "dev_secrets.example.h"

# The developer's real credentials, if this machine has any. Never printed,
# never written anywhere — only used to prove absence.
LOCAL_SECRETS_HEADER = "dev_secrets.h"

# Credential macros that carry secret-bearing values.
_SECRET_MACROS = (
    "DEV_WIFI_SSID", "DEV_WIFI_PASSWORD", "DEV_MQTT_HOST",
    "DEV_MQTT_USERNAME", "DEV_MQTT_PASSWORD",
)

# Where the released bundle lands: inside the hub package, because the hub
# image is built from the ./hub context and must carry these artifacts (the
# production hub never runs PlatformIO).
BUNDLE_DIR = os.path.join(
    os.path.dirname(env.subst("$PROJECT_DIR")),  # repo root  # noqa: F821
    "hub", "firmware_targets", TARGET_ID,
)

# esptool flash-image roles, keyed by the offset PlatformIO writes them at.
# Roles — not filenames — are the hub-facing contract.
ROLE_BOOTLOADER = "bootloader"
ROLE_PARTITION_TABLE = "partition_table"
ROLE_OTA_DATA = "ota_data_initial"
ROLE_APPLICATION = "application"

# Stable output names, so a hub bundle is not tied to toolchain file naming.
ROLE_FILENAMES = {
    ROLE_BOOTLOADER: "bootloader.bin",
    ROLE_PARTITION_TABLE: "partition-table.bin",
    ROLE_OTA_DATA: "ota_data_initial.bin",
}

# THE INITIAL OTADATA (issue #48, R1)
# -----------------------------------
# The ota_data_initial artifact is NOT PlatformIO's boot_app0.bin. That file
# holds a selectable {seq 1, UNDEFINED} record, under which the pinned
# bootloader never writes VALID, so a USB-installed node ran an UNDEFINED
# image forever and every OTA baseline refused it. The artifact is the
# ERASED otadata partition (fwimage.erased_otadata), its extent taken from the
# built partition table; the bootloader then initialises it itself, VALID
# only after it actually loaded ota_0. PlatformIO's plan still decides that
# otadata is written and where; its bytes are never used.
#
# Pinned per target, so a layout change cannot move or resize it silently:
#     target -> (offset, size, sha256 of the erased image)
ERASED_OTADATA = {
    "esp32": (0xE000, 0x2000,
              "7d2c7ac4888bfd75cd5f56e8d61f69595121183afc81556c876732fd3782c62f"),
}
# The superseded artifact name. A bundle directory that still holds it is
# cleaned, so nobody can pick the defective seed up by its old name.
SUPERSEDED_OTADATA_FILENAME = "boot_app0.bin"

# The released application image and its manifest. Kept in a subdirectory so
# the target bundle proper stays exactly "the static artifacts a chip needs to
# boot", and the application stays clearly the separately-managed OTA unit.
RELEASE_DIRNAME = "release"
RELEASE_BINARY = "firmware.bin"
RELEASE_MANIFEST = "firmware.json"


# Partition type/subtype numbers we name in the manifest (esp_partition.h).
_TYPE_NAMES = {0x00: "app", 0x01: "data"}
_APP_SUBTYPES = {0x00: "factory", 0x10: "ota_0", 0x11: "ota_1"}
_DATA_SUBTYPES = {
    0x00: "ota", 0x01: "phy", 0x02: "nvs", 0x03: "coredump",
    0x04: "nvs_keys", 0x82: "spiffs",
}


def _flash_size_bytes(text):
    """'4MB' (board upload.flash_size) -> 4194304; anything else refuses."""
    match = re.fullmatch(r"\s*(\d+)\s*([KM])B\s*", str(text), re.I)
    if not match:
        raise SystemExit("[export_release] REFUSING TO EXPORT: unrecognised "
                         "flash size %r" % (text,))
    unit = 1024 if match.group(2).upper() == "K" else 1024 * 1024
    return int(match.group(1)) * unit


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _classify(offset, path):
    """Map a PlatformIO flash image to its role.

    Keyed off the artifact's own filename, which the toolchain owns — the
    offsets are what we are trying to learn here, so they cannot also be the
    thing we recognise the artifact by.
    """
    name = os.path.basename(path).lower()
    if "bootloader" in name:
        return ROLE_BOOTLOADER
    if "boot_app0" in name:
        return ROLE_OTA_DATA
    if "partition" in name:
        return ROLE_PARTITION_TABLE
    raise SystemExit(
        "[export_release] unrecognised flash image %s at %s. It is part of the "
        "PlatformIO upload plan, so it is required for a factory flash — give "
        "it a role here instead of dropping it." % (name, hex(offset))
    )


def _parse_partition_table(path, flash_size):
    """Read the built partition table binary into manifest entries.

    Fail-closed: fwimage verifies the whole table (entry magic, MD5, end
    marker, flash bounds, alignment, overlaps, OTA slots) before a single
    entry is reported. It used to stop silently at the first unexpected
    magic, so a truncated or corrupted table yielded a plausible manifest.
    """
    with open(path, "rb") as handle:
        blob = handle.read()
    try:
        entries = fwimage.parse_partition_table(blob, flash_size)
        fwimage.ota_layout(entries)
    except fwimage.ImageError as exc:
        raise SystemExit(
            "[export_release] REFUSING TO EXPORT: partition table %s: %s"
            % (path, exc))

    partitions = []
    for entry in entries:
        ptype, subtype = entry["type"], entry["subtype"]
        subtype_names = _APP_SUBTYPES if ptype == 0x00 else _DATA_SUBTYPES
        partitions.append({
            "name": entry["label"],
            "type": _TYPE_NAMES.get(ptype, "0x%02x" % ptype),
            "subtype": subtype_names.get(subtype, "0x%02x" % subtype),
            "offset": entry["offset"],
            "size": entry["size"],
        })
    return entries, partitions


def _ota_data_initial(target_id, entries, plan_offset):
    """The erased otadata image (bytes) for the ota_data_initial role.

    Bound three ways before a byte is written: to the built table's data/ota
    partition (extent and offset), to the offset PlatformIO's own upload plan
    writes otadata at, and to the per-target pin in ERASED_OTADATA.
    """
    try:
        offset, image = fwimage.erased_otadata(entries)
    except fwimage.ImageError as exc:
        raise SystemExit(
            "[export_release] REFUSING TO EXPORT: %s" % exc)
    if plan_offset is not None and plan_offset != offset:
        raise SystemExit(
            "[export_release] REFUSING TO EXPORT: PlatformIO writes otadata "
            "at %s but the partition table places it at %s"
            % (hex(plan_offset), hex(offset)))
    pinned = ERASED_OTADATA.get(target_id)
    if pinned is None:
        raise SystemExit(
            "[export_release] REFUSING TO EXPORT: no pinned initial otadata "
            "for target %r" % target_id)
    digest = hashlib.sha256(image).hexdigest()
    if (offset, len(image), digest) != pinned:
        raise SystemExit(
            "[export_release] REFUSING TO EXPORT: initial otadata %s+%d "
            "(sha256 %s) is not the pinned %s+%d (sha256 %s) for target %r"
            % (hex(offset), len(image), digest, hex(pinned[0]), pinned[1],
               pinned[2], target_id))
    return offset, image


def _require_valid_identified_image(env, payload):
    """The exact bytes about to be published are a valid application image
    whose embedded identity is the one the manifest will state.

    ota_slot_gate.py has already run (the export depends on it); this is the
    exporter's own check on its own input, so nothing it publishes rests on
    a different step having looked at a different file.
    """
    version = _fw_version(env)
    build_hash = env.get("NG_FW_BUILD_HASH")
    try:
        fwimage.inspect_app_image(payload)
        return fwimage.check_identity(payload, version, build_hash)
    except fwimage.ImageError as exc:
        raise SystemExit(
            "[export_release] REFUSING TO EXPORT: %s. The manifest would "
            "describe a different build than these bytes." % exc)


def _write_if_changed(path, data):
    """Avoid rewriting identical bytes so rebuilds do not churn the tree."""
    if os.path.exists(path):
        with open(path, "rb") as handle:
            if handle.read() == data:
                return False
    with open(path, "wb") as handle:
        handle.write(data)
    return True


def _fw_version(env):
    """FW_VERSION as the compiler saw it, out of include/config.h.

    config.h is the single human-edited source of truth for the version, and
    it is compiled into this very binary, so reading it here describes the
    artifact rather than guessing at it.
    """
    header = os.path.join(env.subst("$PROJECT_DIR"), "include", "config.h")
    try:
        with open(header, "r", encoding="utf-8") as handle:
            return fwimage.read_fw_version(handle.read())
    except OSError as exc:
        raise SystemExit(
            "[export_release] could not read %s: %s" % (header, exc))
    except fwimage.ImageError:
        pass
    raise SystemExit(
        "[export_release] %s does not define FW_VERSION exactly once as a "
        "string literal. The released manifest "
        "must carry the version the binary was compiled with — it is never "
        "typed by hand." % header
    )


def _read_secret_macros(header_path):
    """Extract the DEV_* string values a credential header defines.

    Returns {macro: value}. Values are secret-bearing when the header is the
    developer's real one, so callers must never print them.
    """
    values = {}
    try:
        with open(header_path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return values
    for macro in _SECRET_MACROS:
        match = re.search(
            r'^\s*#define\s+%s\s+"([^"]*)"' % re.escape(macro),
            text, re.MULTILINE)
        if match:
            values[macro] = match.group(1)
    return values


def _require_release_define(env):
    """The build must have been compiled as a release.

    Without NG_RELEASE_BUILD, main.cpp took the development branch and may
    have compiled include/dev_secrets.h into these very bytes. Refusing here
    is what stops a mislabelled env from exporting a developer binary.
    """
    defines = set()
    for item in env.get("CPPDEFINES", []):
        defines.add(item[0] if isinstance(item, (tuple, list)) else str(item))
    if RELEASE_DEFINE not in defines:
        raise SystemExit(
            "[export_release] REFUSING TO EXPORT: this build does not define "
            "%s, so it was not compiled as a distributable release and may "
            "carry local development credentials. Build env:%s."
            % (RELEASE_DEFINE, RELEASE_ENV))


def _require_clean_tree(env):
    """A distributable release is built from committed source. No exceptions.

    git_dirty was previously recorded as metadata and the export continued,
    which is how a `-dirty` developer build became the tracked release seed.
    It is now a hard failure with no override: the manifest's build_hash must
    identify source anybody can check out and rebuild.
    """
    dirty = env.get("NG_FW_GIT_DIRTY")
    if dirty is None:
        raise SystemExit(
            "[export_release] REFUSING TO EXPORT: this build's git state "
            "could not be determined, so the release could not be traced "
            "back to a commit. A distributable release must be built inside "
            "a git checkout.")
    if dirty:
        raise SystemExit(
            "[export_release] REFUSING TO EXPORT: the working tree has "
            "uncommitted changes. A distributable release must be "
            "reproducible from its build_hash, and there is deliberately no "
            "override for this. Commit the change, or build env:esp32-node "
            "for a development binary that is exported nowhere.")


def _scan_release_payload(env, payload):
    """Prove the linked image carries safe credentials and no real ones.

    Two assertions, both on the bytes that were actually linked:

      positive  the tracked example placeholders ARE present, which is only
                true if main.cpp really compiled dev_secrets.example.h
      negative  this machine's real credentials, if it has any, are ABSENT

    The negative half is defence in depth — the architecture already makes it
    impossible — and it is what would have caught the original incident. It
    can only run on a machine that has a dev_secrets.h to compare against, so
    it is never the only protection. No secret value is ever printed.
    """
    include_dir = os.path.join(env.subst("$PROJECT_DIR"), "include")

    example = _read_secret_macros(
        os.path.join(include_dir, EXAMPLE_SECRETS_HEADER))
    if not example:
        raise SystemExit(
            "[export_release] REFUSING TO EXPORT: could not read the safe "
            "credential placeholders from include/%s, so this release's "
            "secret source cannot be verified." % EXAMPLE_SECRETS_HEADER)

    missing = sorted(
        macro for macro, value in example.items()
        if value.encode("utf-8") not in payload)
    if missing:
        raise SystemExit(
            "[export_release] REFUSING TO EXPORT: the linked image does not "
            "contain the safe placeholder value(s) for %s. A release is "
            "compiled against include/%s, so their absence means this binary "
            "got its credentials somewhere else."
            % (", ".join(missing), EXAMPLE_SECRETS_HEADER))

    local = _read_secret_macros(os.path.join(include_dir, LOCAL_SECRETS_HEADER))
    leaked = []
    for macro, value in local.items():
        # A local file left at its placeholder value is not a secret, and
        # matching it would be the same assertion as the positive check.
        if not value or value == example.get(macro):
            continue
        if value.encode("utf-8") in payload:
            leaked.append(macro)
    if leaked:
        raise SystemExit(
            "[export_release] REFUSING TO EXPORT: the linked image contains "
            "the local development value of %s from include/%s. This is the "
            "credential-leak failure mode; the artifact has NOT been "
            "exported and must not be distributed."
            % (", ".join(sorted(leaked)), LOCAL_SECRETS_HEADER))

    return len(example), len([v for v in local.values() if v])


def export_release_application(env, app_path, target_id):
    """Export the compiled application plus the manifest describing it.

    Returns the manifest dict. Both files are written together so a hub can
    never seed a binary whose metadata came from a different build.
    """
    version = _fw_version(env)
    build_hash = env.get("NG_FW_BUILD_HASH")
    if not build_hash:
        raise SystemExit(
            "[export_release] no FW_BUILD_HASH in the build environment. "
            "scripts/build_meta.py must run before this script (it is the "
            "'pre' script in platformio.ini)."
        )

    with open(app_path, "rb") as handle:
        payload = handle.read()

    # ── Release gates ─────────────────────────────────────────
    # Every one of these runs BEFORE the tracked seed is touched, so a
    # failure leaves the previously released artifact exactly as it was.
    _require_release_define(env)
    _require_clean_tree(env)
    example_count, local_count = _scan_release_payload(env, payload)
    embedded_version, embedded_hash = _require_valid_identified_image(env, payload)
    if (embedded_version, embedded_hash) != (version, build_hash):
        raise SystemExit("[export_release] REFUSING TO EXPORT: identity "
                         "mismatch")  # unreachable: checked just above

    release_dir = os.path.join(BUNDLE_DIR, RELEASE_DIRNAME)
    os.makedirs(release_dir, exist_ok=True)

    manifest = {
        "schema_version": 1,
        "firmware_target": target_id,
        "version": version,
        "build_hash": build_hash,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "file_size": len(payload),
        # Always False by now: _require_clean_tree refuses anything else.
        # Kept in the manifest because the hub and the operator both read it.
        "git_dirty": env.get("NG_FW_GIT_DIRTY"),
        "pio_environment": RELEASE_ENV,
        # Where this binary's compiled-in credentials came from. The hub
        # refuses to seed a release that does not declare a safe source, so
        # a developer build can never be adopted as the shipped firmware
        # even if one were somehow placed here by hand.
        "secret_source": SECRET_SOURCE_EXAMPLE,
        "file": RELEASE_BINARY,
    }

    # Binary first, manifest second, both only after every gate passed. The
    # manifest is what the hub validates the bytes against, so publishing it
    # last means a half-finished export is rejected rather than adopted.
    binary_path = os.path.join(release_dir, RELEASE_BINARY)
    _write_if_changed(binary_path, payload)
    manifest_path = os.path.join(release_dir, RELEASE_MANIFEST)
    _write_if_changed(
        manifest_path, (json.dumps(manifest, indent=2) + "\n").encode("utf-8"))

    print("[export_release]   secret source      %s (%d safe placeholder(s) "
          "asserted present, %d local value(s) asserted absent)"
          % (SECRET_SOURCE_EXAMPLE, example_count, local_count))
    return manifest


def export_bundle(target, source, env):  # noqa: ARG001  (SCons action signature)
    if env["PIOENV"] != RELEASE_ENV:
        # The development and debug envs land here on every build. Exporting
        # nothing is the whole point: an ordinary `pio run` must leave the
        # tracked release seed byte-identical.
        print("[export_release] env %s is not the release env (%s) — "
              "exporting nothing" % (env["PIOENV"], RELEASE_ENV))
        return

    # ── Gates, before a single tracked byte is written ────────
    # The factory bundle and the release application are one released unit,
    # so every gate is evaluated up front. A refusal must leave the whole of
    # hub/firmware_targets/ exactly as it was — a half-replaced bundle would
    # pair a new bootloader with the previous application.
    app_image = env.subst(os.path.join("$BUILD_DIR", "${PROGNAME}.bin"))
    if not os.path.exists(app_image):
        raise SystemExit(
            "[export_release] the linked application image is missing at %s"
            % app_image)
    with open(app_image, "rb") as handle:
        _payload = handle.read()
    _require_release_define(env)
    _require_clean_tree(env)
    _scan_release_payload(env, _payload)
    _require_valid_identified_image(env, _payload)

    board = env.BoardConfig()
    flash_size = _flash_size_bytes(board.get("upload.flash_size", "4MB"))

    # ── The actual PlatformIO flash plan ──────────────────────
    images = [
        (int(str(offset), 0), env.subst(path))
        for offset, path in env.get("FLASH_EXTRA_IMAGES", [])
    ]
    app_offset = int(env.subst("$ESP32_APP_OFFSET"), 0)
    if not images:
        raise SystemExit(
            "[export_release] PlatformIO reported no FLASH_EXTRA_IMAGES. A "
            "factory flash cannot be assembled without the bootloader and "
            "partition table."
        )

    # Classify and validate every input BEFORE the first copy, so a refusal
    # (missing image, invalid partition table) leaves the bundle untouched.
    planned = []
    partition_table_src = None
    for offset, src in images:
        role = _classify(offset, src)
        if not os.path.exists(src):
            raise SystemExit(
                "[export_release] %s image missing at %s" % (role, src))
        if role == ROLE_PARTITION_TABLE:
            partition_table_src = src
        planned.append((offset, src, role))
    if partition_table_src is None:
        raise SystemExit(
            "[export_release] no partition table in the PlatformIO flash plan")
    entries, partitions = _parse_partition_table(partition_table_src, flash_size)

    # The initial otadata is generated, not copied (THE INITIAL OTADATA). Its
    # place in PlatformIO's plan only cross-checks the offset; a plan without
    # it still gets it, because a reinstall that skipped otadata would keep a
    # previous install's records.
    plan_otadata = [offset for offset, _src, role in planned
                    if role == ROLE_OTA_DATA]
    if len(plan_otadata) > 1:
        raise SystemExit(
            "[export_release] PlatformIO's flash plan writes otadata twice")
    otadata_offset, otadata_image = _ota_data_initial(
        TARGET_ID, entries, plan_otadata[0] if plan_otadata else None)
    planned = [p for p in planned if p[2] != ROLE_OTA_DATA]

    os.makedirs(BUNDLE_DIR, exist_ok=True)

    artifacts = []
    otadata_name = ROLE_FILENAMES[ROLE_OTA_DATA]
    _write_if_changed(os.path.join(BUNDLE_DIR, otadata_name), otadata_image)
    artifacts.append({
        "role": ROLE_OTA_DATA,
        "file": otadata_name,
        "offset": otadata_offset,
        "size": len(otadata_image),
        "sha256": hashlib.sha256(otadata_image).hexdigest(),
        "source": "bundle",
    })
    superseded = os.path.join(BUNDLE_DIR, SUPERSEDED_OTADATA_FILENAME)
    if os.path.exists(superseded):
        os.remove(superseded)

    for offset, src, role in planned:
        filename = ROLE_FILENAMES[role]
        dest = os.path.join(BUNDLE_DIR, filename)
        shutil.copyfile(src, dest)
        artifacts.append({
            "role": role,
            "file": filename,
            "offset": offset,
            "size": os.path.getsize(dest),
            "sha256": _sha256(dest),
            "source": "bundle",
        })

    # The application is the OTA unit: its bytes are managed by the hub's
    # firmware store, not shipped in this bundle. The manifest still declares
    # the role so the factory flash plan is complete and single-sourced.
    artifacts.append({
        "role": ROLE_APPLICATION,
        "file": None,
        "offset": app_offset,
        "size": None,
        "sha256": None,
        "source": "firmware_store",
    })
    artifacts.sort(key=lambda a: a["offset"])

    manifest = {
        "schema_version": 1,
        "target_id": TARGET_ID,
        "mcu_family": board.get("build.mcu", "esp32"),
        "chip": board.get("build.mcu", "esp32"),
        # Build authority: this bundle is only valid for artifacts produced by
        # this PlatformIO environment. The hub asserts the pairing.
        "pio_environment": RELEASE_ENV,
        "board": env.subst("$BOARD"),
        "flash_size": board.get("upload.flash_size", "detect"),
        "flash_mode": env.subst("${__get_board_flash_mode(__env__)}"),
        "flash_freq": env.subst("${__get_board_f_image(__env__)}"),
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "artifacts": artifacts,
        "partitions": partitions,
    }

    # Keep the released manifest byte-reproducible: an unchanged build must not
    # produce a new file just because the clock moved. Only a real artifact or
    # layout change re-stamps generated_at.
    manifest_path = os.path.join(BUNDLE_DIR, "target.json")
    previous = None
    if os.path.exists(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as handle:
                previous = json.load(handle)
        except (OSError, ValueError):
            previous = None
    if previous is not None:
        if {k: v for k, v in previous.items() if k != "generated_at"} == \
                {k: v for k, v in manifest.items() if k != "generated_at"}:
            manifest["generated_at"] = previous["generated_at"]

    manifest_bytes = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
    _write_if_changed(manifest_path, manifest_bytes)

    # The released application, exported from the same build that produced
    # everything above. This is what a clean install flashes with. Its gates
    # already passed at the top of this function; export_release_application
    # re-asserts them so it is safe to call on its own.
    release = export_release_application(env, app_image, TARGET_ID)

    print("[export_release] target '%s' bundle -> %s" % (TARGET_ID, BUNDLE_DIR))
    for artifact in artifacts:
        print("[export_release]   %-18s %-8s %s" % (
            artifact["role"], hex(artifact["offset"]),
            artifact["file"] or "(hub firmware store)"))
    print("[export_release]   release app        %s %s (%d bytes%s)" % (
        release["version"], release["build_hash"], release["file_size"],
        ", DIRTY TREE" if release["git_dirty"] else ""))


# AlwaysBuild rather than a plain post-action: a post-action only fires when
# the application is actually relinked, which would let the released bundle
# silently go stale after a partition-table or toolchain change. Re-exporting
# every build is cheap and _write_if_changed keeps the tree quiet.
#
# A phony alias, never a file target. If target.json were declared as a SCons
# target, SCons would delete it before running the action — and the debug env
# inherits this script but skips the export, so building it would wipe the
# released bundle. `pio run -t clean` would take it out too. The bundle is a
# released artifact, not a build product of this directory.
_bundle = env.Alias(  # noqa: F821
    "export-factory-bundle",
    os.path.join("$BUILD_DIR", "${PROGNAME}.bin"),
    env.VerboseAction(export_bundle, "Exporting factory-flash bundle"),  # noqa: F821
)
env.AlwaysBuild(_bundle)  # noqa: F821
env.Depends("buildprog", _bundle)  # noqa: F821
# scripts/ota_slot_gate.py (listed before this script in platformio.ini) must
# have accepted the image before anything is exported.
env.Depends(_bundle, env.Alias("ota-slot-gate"))  # noqa: F821

