"""The canonical flash plan.

    board profile → firmware target → static manifest + generated NVS
                                   → flash plan
                                   → hub-direct / Web Serial / download package

One plan, three executors. Each executor differs only in the medium it writes
through; the roles, offsets and bytes are decided here, once.

WHY A PLAN EXISTS AT ALL
------------------------
A NodeGarden node is flashed from a fully erased chip. Erasing removes the
bootloader, the partition table and otadata along with everything else, so a
flash that writes only the application and the NVS image leaves a chip with no
boot code — the ROM loader finds nothing at the bootloader offset and the node
never comes up. The plan is the object that makes "erase everything, then write
this" provably complete.

ATOMICITY
---------
build_flash_plan() resolves and validates *every* artifact — static and
generated — before it returns. An executor must build its plan before it
erases, so a missing bootloader or an unbuildable provisioning image fails
while the node is still intact, never after it has been wiped.

INTEGRITY
---------
Assembling the plan re-hashes the stored application and holds it against the
manifest. Validating at upload time proves what arrived; this proves what is
about to be written, which is the only claim a flash actually depends on. A
mismatch aborts plan construction, so no executor ever reaches its erase.

SECRETS
-------
Static artifacts are not secret and are served and cached as ordinary files.
The generated NVS step carries live WiFi and MQTT credentials: its bytes stay
in memory, never reach a log, and its public description omits any digest of
its content.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass

from ..ota.firmware_store import FirmwareIntegrityError
from .nvs_image import NVS_PARTITION_OFFSET, NVS_PARTITION_SIZE
from .targets import (
    ESP_IMAGE_MAGIC,
    ROLE_APPLICATION,
    ROLE_NVS,
    ROLE_SOURCES,
    SOURCE_BUNDLE,
    SOURCE_FIRMWARE_STORE,
    FirmwareTarget,
)

log = logging.getLogger(__name__)

# Where a step's bytes come from, as seen by a client.
ORIGIN_STATIC = "static"        # fetchable release artifact, safe to cache
ORIGIN_GENERATED = "generated"  # built per device, never cached

# Filenames used inside the download package. Roles map to stable names so an
# offline package reads the same way whoever produced it.
PACKAGE_FILENAMES = {
    "bootloader": "bootloader.bin",
    "partition_table": "partition-table.bin",
    "ota_data_initial": "ota_data_initial.bin",
    ROLE_APPLICATION: "firmware.bin",
    ROLE_NVS: "nvs.bin",
}


class FlashPlanError(RuntimeError):
    """A complete flash plan could not be assembled.

    Raised before anything touches a board. Messages are user-safe and never
    contain credential material.
    """


@dataclass(frozen=True)
class FlashStep:
    """One write in the plan: these bytes, at this offset."""

    role: str
    offset: int
    size: int
    origin: str
    filename: str
    sha256: str | None = None
    # Exactly one of these is set. Neither is ever serialised to a client:
    # _path is host layout; _data is bytes already held in memory — the
    # provisioning image (credential material) or the application exactly as
    # it was verified when the plan was built.
    _path: str | None = None
    _data: bytes | None = None

    @property
    def end(self) -> int:
        return self.offset + self.size

    def read(self) -> bytes:
        """The bytes to write at this offset."""
        if self._data is not None:
            return self._data
        if self._path is None:
            raise FlashPlanError(
                f"Flash step '{self.role}' has no source bytes.")
        try:
            with open(self._path, "rb") as handle:
                data = handle.read()
        except OSError as exc:
            raise FlashPlanError(
                f"The {self.role} artifact could not be read from this hub."
            ) from exc
        # A bundle file replaced after the target was loaded is refused here,
        # before any executor stages or writes it (issue #48, R4 F1).
        if len(data) != self.size or (
                self.sha256 is not None
                and hashlib.sha256(data).hexdigest() != self.sha256):
            raise FlashPlanError(
                f"The {self.role} artifact on this hub no longer matches its "
                "manifest. Nothing was written.")
        return data

    def public(self, *, artifact_url: str | None = None) -> dict:
        """Client-facing description. No host paths, no device material."""
        entry: dict = {
            "role": self.role,
            "offset": self.offset,
            "size": self.size,
            "origin": self.origin,
            "filename": self.filename,
            # Null for the generated step by design: a digest of a credential
            # image is a fingerprint of the credentials.
            "sha256": self.sha256 if self.origin == ORIGIN_STATIC else None,
        }
        if artifact_url is not None:
            entry["url"] = artifact_url
        return entry


@dataclass(frozen=True)
class FlashPlan:
    """A complete, validated factory flash for one node."""

    target_id: str
    mcu_family: str
    chip: str
    flash_size: str
    flash_mode: str
    flash_freq: str
    # Factory semantics: the chip is erased first, and the plan below is
    # complete enough to leave it bootable afterwards.
    erase_before_write: bool
    steps: tuple[FlashStep, ...]

    def step(self, role: str) -> FlashStep:
        for step in self.steps:
            if step.role == role:
                return step
        raise FlashPlanError(f"Flash plan has no '{role}' step.")

    @property
    def roles(self) -> tuple[str, ...]:
        return tuple(step.role for step in self.steps)

    def public(self, *, artifact_urls: dict[str, str] | None = None) -> dict:
        urls = artifact_urls or {}
        return {
            "target_id": self.target_id,
            "mcu_family": self.mcu_family,
            "chip": self.chip,
            "flash_size": self.flash_size,
            "flash_mode": self.flash_mode,
            "flash_freq": self.flash_freq,
            "erase_before_write": self.erase_before_write,
            "steps": [s.public(artifact_url=urls.get(s.role)) for s in self.steps],
        }


def _validate_layout(target: FirmwareTarget, steps: list[FlashStep]) -> None:
    """Reject a plan that could not produce a working chip."""
    ordered = sorted(steps, key=lambda s: s.offset)
    for earlier, later in zip(ordered, ordered[1:]):
        if earlier.end > later.offset:
            raise FlashPlanError(
                f"Flash plan is invalid: '{earlier.role}' "
                f"({hex(earlier.offset)}..{hex(earlier.end)}) overlaps "
                f"'{later.role}' at {hex(later.offset)}."
            )

    capacity = target.flash_size_bytes
    if capacity is not None:
        for step in ordered:
            if step.end > capacity:
                raise FlashPlanError(
                    f"Flash plan is invalid: '{step.role}' ends at "
                    f"{hex(step.end)}, past the {target.flash_size} flash."
                )


def build_flash_plan(
    *,
    target: FirmwareTarget,
    firmware_store,
    nvs_image: bytes,
    erase_before_write: bool = True,
) -> FlashPlan:
    """Assemble the complete factory flash for one node.

    Combines the target's released static artifacts, the current application
    from the firmware store, and this device's provisioning image. Raises
    FlashPlanError if any part is missing or inconsistent — always before a
    caller has had a reason to erase anything.
    """
    steps: list[FlashStep] = []

    for artifact in target.artifacts:
        # The role decides where the bytes come from (load_target enforces
        # ROLE_SOURCES; a target built any other way is refused here too, so
        # the application can never skip the firmware store's admission).
        if ROLE_SOURCES.get(artifact.role) != artifact.source:
            raise FlashPlanError(
                f"Firmware target '{target.target_id}' role '{artifact.role}' "
                f"cannot come from '{artifact.source}'."
            )
        if artifact.source == SOURCE_BUNDLE:
            steps.append(FlashStep(
                role=artifact.role,
                offset=artifact.offset,
                size=artifact.size or 0,
                origin=ORIGIN_STATIC,
                filename=PACKAGE_FILENAMES.get(
                    artifact.role, artifact.filename or f"{artifact.role}.bin"),
                sha256=artifact.sha256,
                _path=artifact.path,
            ))
        elif artifact.source == SOURCE_FIRMWARE_STORE:
            steps.append(_application_step(target, artifact, firmware_store))
        else:  # pragma: no cover — load_target rejects unknown sources first
            raise FlashPlanError(
                f"Firmware target '{target.target_id}' role '{artifact.role}' "
                f"has unknown source '{artifact.source}'."
            )

    steps.append(_nvs_step(target, nvs_image))
    steps.sort(key=lambda s: s.offset)
    _validate_layout(target, steps)

    return FlashPlan(
        target_id=target.target_id,
        mcu_family=target.mcu_family,
        chip=target.chip,
        flash_size=target.flash_size,
        flash_mode=target.flash_mode,
        flash_freq=target.flash_freq,
        erase_before_write=erase_before_write,
        steps=tuple(steps),
    )


def _application_step(target, artifact, firmware_store) -> FlashStep:
    """Resolve the application image out of the firmware store."""
    if firmware_store is None or not firmware_store.has_firmware():
        raise FlashPlanError(
            "No firmware uploaded. Upload a firmware binary before flashing."
        )

    # Re-hash the stored bytes and hold them against the manifest, every time,
    # on every executor path. Upload-time validation proves what arrived; this
    # proves what is about to be written. Because build_flash_plan() runs
    # before any executor is allowed to erase, a corrupted or swapped artifact
    # is refused while the node is still intact — and so is firmware whose
    # identity the hub's own records dispute, or any firmware while the store
    # could not be fully checked for such disputes.
    #
    # One resolution yields both the manifest and the bytes, and the plan
    # carries those bytes: what was verified is exactly what every executor
    # writes, whatever is published in between.
    try:
        manifest, payload = firmware_store.read_for_flash()
    except FirmwareIntegrityError as exc:
        raise FlashPlanError(str(exc)) from exc

    if not manifest.get("version") or not manifest.get("build_hash"):
        raise FlashPlanError(
            "The stored firmware has no version information and cannot be "
            "flashed."
        )

    head, size = payload[:1], len(payload)
    if not head or head[0] != ESP_IMAGE_MAGIC:
        raise FlashPlanError(
            "The stored firmware is not a valid ESP32 application image."
        )

    app_partition = target.app_partition
    if size > app_partition.size:
        raise FlashPlanError(
            f"The stored firmware is {size} bytes and does not fit the "
            f"{app_partition.size}-byte '{app_partition.name}' partition of "
            f"firmware target '{target.target_id}'."
        )

    return FlashStep(
        role=ROLE_APPLICATION,
        offset=artifact.offset,
        size=size,
        origin=ORIGIN_STATIC,
        filename=PACKAGE_FILENAMES[ROLE_APPLICATION],
        sha256=manifest.get("sha256"),
        _data=payload,
    )


def _nvs_step(target: FirmwareTarget, nvs_image: bytes) -> FlashStep:
    """The per-device provisioning partition."""
    nvs_partition = target.nvs_partition
    if len(nvs_image) != nvs_partition.size:
        raise FlashPlanError(
            f"The provisioning image is {len(nvs_image)} bytes but the nvs "
            f"partition is {nvs_partition.size}."
        )
    if nvs_partition.offset != NVS_PARTITION_OFFSET or \
            nvs_partition.size != NVS_PARTITION_SIZE:  # pragma: no cover
        raise FlashPlanError(
            "The firmware target's nvs partition does not match the hub's "
            "provisioning layout."
        )
    return FlashStep(
        role=ROLE_NVS,
        offset=nvs_partition.offset,
        size=len(nvs_image),
        origin=ORIGIN_GENERATED,
        filename=PACKAGE_FILENAMES[ROLE_NVS],
        sha256=None,
        _data=nvs_image,
    )


def plan_identity(plan: FlashPlan) -> tuple[tuple[str, int, str], ...]:
    """(role, offset, content digest) for every step.

    Used to prove the three executors flash the same node state. The digest is
    computed over the actual bytes, so a plan that agreed on offsets but
    disagreed on content would still differ here.
    """
    identity = []
    for step in sorted(plan.steps, key=lambda s: s.offset):
        identity.append((
            step.role,
            step.offset,
            hashlib.sha256(step.read()).hexdigest(),
        ))
    return tuple(identity)
