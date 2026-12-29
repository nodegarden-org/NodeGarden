#
# ota_slot_gate.py — no invalid application image leaves a build.
#
# Runs as a PlatformIO "post" script in EVERY env. The checks themselves live
# in scripts/fwimage.py (plain Python, shared with export_release.py and the
# hub tests); this file decides WHEN they run.
#
# WHAT IS CHECKED
# ---------------
# On the exact .bin in $BUILD_DIR — whether it was just linked or was already
# lying there:
#
#   * the built partition table verifies the way the pinned bootloader
#     verifies it (entry magic, MD5, end marker, flash bounds) and has the
#     layout gen_esp32part.py guarantees (alignment, no overlap, unique names,
#     one 0x2000 otadata), with contiguous OTA slots ota_0..ota_(n-1), n >= 2;
#   * the .bin is one complete ESP32 *application* image under the pinned
#     ESP-IDF 4.4.7 rules (header, segment length/alignment/MMU page,
#     loadable addresses, application descriptor in segment 0, checksum,
#     appended SHA-256) that ends exactly at the end of the file;
#   * it fits the SMALLEST OTA slot — OTA writes whichever slot is not
#     running. PlatformIO's checkprogsize looks at ELF sections and one
#     partition only;
#   * the image's embedded build identity record equals FW_VERSION of
#     include/config.h and the FW_BUILD_HASH build_meta.py derived, so no
#     overridden macro can make the image claim another identity.
#
# WHEN IT RUNS — deny by default
# ------------------------------
# Hooking `buildprog` alone is not enough. `pio run -t upload` never builds
# buildprog; `-t nobuild -t upload` uploads whatever .bin exists;
# `-t .pio/build/<env>/firmware.bin` builds (or keeps) the file target itself.
# Each of those used to pass a corrupted image with exit status 0.
#
# So: the gate is a dependency of buildprog and upload, and for ANY explicit
# target list it is added to the targets SCons must build, and made a
# dependency of every alias requested (except checkprogsize, which the image
# itself depends on), unless every requested target is one that neither
# builds, selects, exports nor uploads an application image
# (NON_IMAGE_TARGETS). A failure is a SystemExit inside an SCons action, so
# the build exits nonzero and nothing that depends on the gate — upload,
# export — starts.
#
# Not covered, by nature: running esptool.py by hand.
#
import hashlib
import os
import re
import sys

from SCons.Script import BUILD_TARGETS, COMMAND_LINE_TARGETS  # noqa: E402

Import("env")  # noqa: F821  (provided by PlatformIO/SCons)

_HERE = globals().get("__file__")
sys.path.insert(0, os.path.dirname(os.path.abspath(_HERE)) if _HERE else
                env.subst(os.path.join("$PROJECT_DIR", "scripts")))  # noqa: F821
import fwimage  # noqa: E402

GATE_ALIAS = "ota-slot-gate"

# Targets that cannot put an application image anywhere. Everything else,
# including names this list has never heard of, runs the gate.
NON_IMAGE_TARGETS = frozenset([
    "clean", "cleanall", "fullclean", "erase", "monitor", "menuconfig",
    "compiledb", "envdump", "idedata", "__idedata",
    # filesystem image only (target_firm is the FS image in that mode)
    "buildfs", "uploadfs", "uploadfsota",
])

# Above this share of the smallest slot the build still passes but warns.
WARN_FRACTION = 0.90

GateError = fwimage.ImageError


def flash_size_bytes(text):
    """'4MB' (board upload.flash_size) -> 4194304."""
    match = re.fullmatch(r"\s*(\d+)\s*([KM])B\s*", str(text), re.I)
    if not match:
        raise GateError("unrecognised flash size %r" % text)
    return int(match.group(1)) * (1024 if match.group(2).upper() == "K" else 1024 * 1024)


def check(payload, partition_blob, flash_size, version=None, build_hash=None, identity2=None):
    """The whole gate. Returns a summary dict, raises GateError on failure.

    version/build_hash: the identity this build claims; when given, the
    image's embedded record must match it exactly.
    identity2: {"target": ..., "dv": 0|1} of this build; when given (every
    PlatformIO build, see ota_slot_gate below), the image's single NGFWID2
    record must declare the same labels, target, dv and the compiled
    protocol sets (OTA F1-B0 §10.3, D-8).
    """
    result = fwimage.check_candidate(payload, partition_blob, flash_size)
    if version is not None or build_hash is not None:
        result["identity"] = fwimage.check_identity(payload, version, build_hash)
    if identity2 is not None:
        result["identity2"] = fwimage.check_identity_v2(payload, version, build_hash,
                                                        identity2["target"], identity2["dv"])
    return result


def build_identity2(env):
    """This build's NGFWID2 target and dv, from its defines (build_identity.cpp:
    NG_FIRMWARE_TARGET, default "esp32"; dv = 1 only with
    NG_OTA_DEFERRED_VALIDATION, docs/OTA_POST_BOOT_RECOVERY.md; the
    NG_OTA_BENCH builds confirm by a bench timer and declare dv = 0)."""
    defines = {}
    for item in env.get("CPPDEFINES", []):
        if isinstance(item, (tuple, list)):
            defines[str(item[0])] = str(item[1]) if len(item) > 1 else ""
        else:
            defines[str(item)] = ""
    target = defines.get("NG_FIRMWARE_TARGET", '"esp32"').strip('"\\')
    return {"target": target, "dv": 1 if "NG_OTA_DEFERRED_VALIDATION" in defines else 0}


def gate_targets(command_line_targets):
    """The explicit targets that require the gate (pure, for the tests)."""
    requested = [str(t) for t in command_line_targets]
    if not requested or all(t in NON_IMAGE_TARGETS for t in requested):
        return []
    return [t for t in requested if t != GATE_ALIAS]


# Aliases the image itself depends on (builder/main.py:
# env.Depends(target_firm, "checkprogsize")). Making them depend on the gate
# would be a dependency cycle; requesting them still adds the gate to
# BUILD_TARGETS, so it runs right after the image.
IMAGE_PREREQUISITES = frozenset(["checkprogsize"])


def is_alias_name(target):
    """upload / nobuild / size are aliases; .pio/build/x/firmware.bin is a file."""
    return "/" not in target and os.sep not in target and "." not in target


def gated_aliases(command_line_targets):
    """Requested aliases that must not start before the gate passed."""
    return [t for t in gate_targets(command_line_targets)
            if is_alias_name(t) and t not in IMAGE_PREREQUISITES]


def _partition_table_path(env):
    for _offset, path in env.get("FLASH_EXTRA_IMAGES", []):
        if "partition" in os.path.basename(env.subst(path)).lower():
            return env.subst(path)
    # `-t nobuild` skips the framework script that registers
    # FLASH_EXTRA_IMAGES; the table it would name is the one the last build
    # produced in $BUILD_DIR. Absent that file the gate refuses below.
    return env.subst(os.path.join("$BUILD_DIR", "partitions.bin"))


def _claimed_identity(env):
    build_hash = env.get("NG_FW_BUILD_HASH")
    if not build_hash:
        raise SystemExit("[ota_slot_gate] no NG_FW_BUILD_HASH: scripts/"
                         "build_meta.py must run as the 'pre' script")
    config_h = os.path.join(env.subst("$PROJECT_DIR"), "include", "config.h")
    with open(config_h, "r", encoding="utf-8") as handle:
        version = fwimage.read_fw_version(handle.read())
    return version, build_hash


def ota_slot_gate(target, source, env):  # noqa: ARG001  (SCons signature)
    app_image = env.subst(os.path.join("$BUILD_DIR", "${PROGNAME}.bin"))
    table = _partition_table_path(env)
    for path in (app_image, table):
        if not os.path.exists(path):
            raise SystemExit("[ota_slot_gate] REFUSING: missing build output %s"
                             % path)
    with open(app_image, "rb") as handle:
        payload = handle.read()
    with open(table, "rb") as handle:
        partition_blob = handle.read()
    try:
        flash = flash_size_bytes(env.BoardConfig().get("upload.flash_size", "4MB"))
        version, build_hash = _claimed_identity(env)
        result = check(payload, partition_blob, flash, version, build_hash, build_identity2(env))
    except GateError as exc:
        raise SystemExit("[ota_slot_gate] REFUSING THIS IMAGE: %s" % exc)
    print("[ota_slot_gate] %d bytes = %.2f%% of %s (%d bytes), %d free; "
          "identity %s/%s; sha256 %s" % (
              result["size"], 100.0 * result["used_fraction"],
              result["slot_label"], result["slot_size"], result["free"],
              version, build_hash, hashlib.sha256(payload).hexdigest()))
    if result["used_fraction"] > WARN_FRACTION:
        print("[ota_slot_gate] WARNING: above %d%% of the smallest OTA slot"
              % int(WARN_FRACTION * 100))


# An always-built alias over the image file: evaluated on every invocation
# that needs it, on an existing image as much as on a fresh link.
_gate = env.Alias(  # noqa: F821
    GATE_ALIAS,
    os.path.join("$BUILD_DIR", "${PROGNAME}.bin"),
    env.VerboseAction(ota_slot_gate, "Checking OTA candidate image"),  # noqa: F821
)
env.AlwaysBuild(_gate)  # noqa: F821
env.Depends("buildprog", _gate)  # noqa: F821
env.Depends("upload", _gate)  # noqa: F821
for _target in gated_aliases(COMMAND_LINE_TARGETS):
    # An alias such as upload/nobuild/size must not run before the gate
    # passed. (A file target cannot depend on the gate — the gate depends on
    # the file — so it, like checkprogsize, is covered by BUILD_TARGETS.)
    env.Depends(_target, _gate)  # noqa: F821
if gate_targets(COMMAND_LINE_TARGETS):
    BUILD_TARGETS.append(GATE_ALIAS)
