"""Factory provisioning NVS image generation.

NodeGarden ships ONE universal ``firmware.bin`` for every supported board. What
makes a node *that* node is a small, device-specific NVS partition image
generated here and flashed alongside the firmware.

    firmware.bin   same software for every node
    nvs.bin        this node's network + broker credentials + board profile

The firmware owns the schema. It reads its provisioning through Arduino
``Preferences``, which is ESP-IDF NVS underneath, from the namespace and keys
declared in ``firmware/src/storage/nvs_store.h``. This module mirrors that
contract exactly — see PROVISIONING_SCHEMA — and there is deliberately no
JSON bootstrap path in the firmware to parse anything else.

Only the provisioning namespace is written. The device-config namespace
("ng_cfg") and the calibration namespace ("ng_cal") are intentionally left
absent so a freshly flashed node boots *unprovisioned*, reaches the broker and
enters the normal discovery -> onboarding flow. A factory image must never
fake a fully provisioned node.

Image generation uses Espressif's official generator
(``esp-idf-nvs-partition-gen``, a pinned dependency in requirements.txt). We do
not hand-roll the NVS binary format, and we do not depend on a developer having
PlatformIO or ESP-IDF installed — the hub must be able to do this on a bare Pi.
"""

import csv
import logging
import os
import shutil
import subprocess
import sys
import tempfile

log = logging.getLogger(__name__)

# ── Canonical flash layout ────────────────────────────────────
# MUST match firmware/partitions.csv. tests/test_nvs_provisioning.py parses
# that CSV and fails if these drift, so a partition table change cannot
# silently leave a stale magic offset behind in the flash paths.
NVS_PARTITION_NAME = "nvs"
NVS_PARTITION_TYPE = "data"
NVS_PARTITION_SUBTYPE = "nvs"
NVS_PARTITION_OFFSET = 0x9000
NVS_PARTITION_SIZE = 0x5000

# ── Firmware NVS contract ─────────────────────────────────────
# Authority: firmware/src/storage/nvs_store.h (namespace "ng_prov").
# The encoding column must match the Preferences getter the firmware uses:
# getString -> string, getUShort -> u16. Storing everything as a string would
# make getUShort return its default and silently mis-provision the node.
NVS_NAMESPACE = "ng_prov"

PROVISIONING_SCHEMA = (
    ("wifi_ssid", "string"),   # getString
    ("wifi_pass", "string"),   # getString
    ("hub_host", "string"),    # getString
    ("mqtt_port", "u16"),      # getUShort
    ("mqtt_user", "string"),   # getString
    ("mqtt_pass", "string"),   # getString
    ("board_prof", "string"),  # getString — board_profile_id, e.g. "bp_devkit38"
)

# NVS limits (nvs_flash.h): key and namespace names are capped at 15 usable
# characters, string values at 4000 bytes for the v2 multipage format.
NVS_KEY_MAX_LEN = 15
NVS_STRING_MAX_LEN = 4000

_GENERATOR_MODULE = "esp_idf_nvs_partition_gen"


class NvsGenerationError(RuntimeError):
    """Provisioning image could not be built.

    Messages are safe to surface to a user: they never carry credential
    material, only which field or step failed.
    """


def _validate_schema() -> None:
    """Fail loudly if the declared schema cannot exist in NVS at all."""
    if len(NVS_NAMESPACE) > NVS_KEY_MAX_LEN:
        raise NvsGenerationError(
            f"NVS namespace '{NVS_NAMESPACE}' exceeds {NVS_KEY_MAX_LEN} characters"
        )
    for key, _encoding in PROVISIONING_SCHEMA:
        if len(key) > NVS_KEY_MAX_LEN:
            raise NvsGenerationError(
                f"NVS key '{key}' exceeds {NVS_KEY_MAX_LEN} characters. Rename it "
                "in the firmware NVS contract first — never truncate it here."
            )


def _validate_values(values: dict) -> None:
    """Range- and type-check inputs without ever echoing them."""
    for key, encoding in PROVISIONING_SCHEMA:
        value = values[key]
        if encoding == "u16":
            if not isinstance(value, int) or not (0 <= value <= 0xFFFF):
                raise NvsGenerationError(
                    f"'{key}' must be an integer between 0 and 65535"
                )
        else:
            if not isinstance(value, str):
                raise NvsGenerationError(f"'{key}' must be a string")
            # NVS stores strings NUL-terminated; count the encoded bytes.
            if len(value.encode("utf-8")) + 1 > NVS_STRING_MAX_LEN:
                raise NvsGenerationError(
                    f"'{key}' is too long for an NVS string entry"
                )
            if "\x00" in value:
                raise NvsGenerationError(f"'{key}' must not contain a NUL byte")


def _write_csv(path: str, values: dict) -> None:
    """Write the generator's input CSV.

    Uses the csv module rather than f-string concatenation: WiFi passwords and
    SSIDs legitimately contain commas, quotes and backslashes, and hand-built
    lines would corrupt them (or worse, shift a value into the wrong column).
    """
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["key", "type", "encoding", "value"])
        writer.writerow([NVS_NAMESPACE, "namespace", "", ""])
        for key, encoding in PROVISIONING_SCHEMA:
            writer.writerow([key, "data", encoding, values[key]])


def build_provisioning_nvs(
    *,
    wifi_ssid: str,
    wifi_password: str,
    hub_host: str,
    mqtt_port: int,
    mqtt_username: str,
    mqtt_password: str,
    board_profile_id: str,
) -> bytes:
    """Build the factory provisioning NVS partition image.

    Returns exactly NVS_PARTITION_SIZE bytes, ready to be written at
    NVS_PARTITION_OFFSET. This is the single authority for all three flash
    paths (hub-direct, download package, Web Serial).

    ``board_profile_id`` must be the firmware-facing identifier ("bp_devkit38"),
    not the hub's profile_key and not a display name — the firmware's board
    profile resolver matches on the bp_* id and silently falls back to the
    30-pin default for anything it does not recognise.

    The generated image contains live credentials. Treat it exactly like the
    MQTT secret itself: never log it, never persist it, never put it in an
    error response.
    """
    _validate_schema()

    values = {
        "wifi_ssid": wifi_ssid,
        "wifi_pass": wifi_password,
        "hub_host": hub_host,
        "mqtt_port": mqtt_port,
        "mqtt_user": mqtt_username,
        "mqtt_pass": mqtt_password,
        "board_prof": board_profile_id,
    }
    _validate_values(values)

    # Everything below touches plaintext credentials on disk. mkdtemp gives us
    # a 0700 directory; the tree is removed in the finally block whatever
    # happens, so no CSV or image outlives the request.
    workdir = tempfile.mkdtemp(prefix="ng-nvs-")
    try:
        csv_path = os.path.join(workdir, "provisioning.csv")
        bin_path = os.path.join(workdir, "nvs.bin")
        _write_csv(csv_path, values)

        result = subprocess.run(
            [
                sys.executable, "-m", _GENERATOR_MODULE, "generate",
                csv_path, bin_path, hex(NVS_PARTITION_SIZE),
                "--outdir", workdir,
            ],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=workdir,
        )
        if result.returncode != 0:
            # The generator echoes offending CSV values on error, so its output
            # must never reach the caller or the log.
            log.error(
                "NVS generation failed (exit %s). Generator output suppressed "
                "because it can contain credential material.",
                result.returncode,
            )
            raise NvsGenerationError(
                "The provisioning image could not be generated. Check that the "
                "board profile and network details are valid."
            )

        with open(bin_path, "rb") as handle:
            image = handle.read()
    except FileNotFoundError as exc:
        raise NvsGenerationError(
            "The NVS partition generator is not available in this hub runtime."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise NvsGenerationError(
            "The NVS partition generator timed out."
        ) from exc
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    if len(image) != NVS_PARTITION_SIZE:
        # A short image would leave stale bytes from the previous owner of the
        # partition in place; an oversized one would run into otadata.
        raise NvsGenerationError(
            f"Generated NVS image is {len(image)} bytes, expected "
            f"{NVS_PARTITION_SIZE}."
        )
    return image


def generator_version() -> str:
    """Installed generator version — for diagnostics, never for control flow."""
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version("esp-idf-nvs-partition-gen")
    except PackageNotFoundError:
        return "unknown"
