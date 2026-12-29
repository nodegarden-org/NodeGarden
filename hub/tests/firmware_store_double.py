"""A firmware store double that keeps the real store's contract.

The flash plan depends on more of FirmwareStore than "give me the bytes": it
re-hashes the stored artifact against the manifest before every flash, because
that is the check standing between a corrupted binary and an erased node. A
double that always answered "fine" would hide exactly the regression that
check exists for, so this one recomputes for real — over whatever is on disk
at the moment it is asked, which is what lets a test tamper with the file and
watch the plan refuse.

One double, used by every flash test, so a change to the store contract
surfaces in one place instead of four.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

from nodegarden.ota.firmware_store import (
    FirmwareIntegrityError,
    FirmwareManifestError,
)

# The ESP32 image magic byte. Present because the plan refuses an application
# that is not a valid image, and most tests want to get past that check.
ESP_IMAGE_MAGIC = b"\xe9"

DEFAULT_PAYLOAD = ESP_IMAGE_MAGIC + b"firmware-test-bytes" * 8


class StubFirmwareStore:
    """Minimal store over one file, honouring the flash-facing contract."""

    def __init__(
        self,
        path: Path | str,
        payload: bytes = DEFAULT_PAYLOAD,
        *,
        version: str | None = "0.0.0-test",
        build_hash: str | None = "deadbeef",
        write: bool = True,
    ):
        self.binary_path = str(path)
        if write:
            Path(self.binary_path).write_bytes(payload)
        # Recorded at "store time", exactly like the real manifest. Tests that
        # corrupt the file afterwards leave this pointing at the original.
        self._sha256 = hashlib.sha256(payload).hexdigest()
        self._size = len(payload)
        self._version = version
        self._build_hash = build_hash

    # -- store contract ----------------------------------------

    def has_firmware(self) -> bool:
        return os.path.exists(self.binary_path)

    def get_manifest(self) -> dict:
        manifest = {"sha256": self._sha256, "file_size": self._size}
        if self._version is not None:
            manifest["version"] = self._version
        if self._build_hash is not None:
            manifest["build_hash"] = self._build_hash
        return manifest

    def get_manifest_strict(self) -> dict:
        manifest = self.get_manifest()
        for field in ("version", "build_hash"):
            if not manifest.get(field):
                raise FirmwareManifestError(
                    f"Firmware manifest has invalid {field}")
        return manifest

    def compute_sha256(self) -> str:
        with open(self.binary_path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()

    def verify_integrity(self) -> dict:
        """Re-hash the bytes on disk, the way the real store does."""
        manifest = self.get_manifest()
        if not manifest.get("sha256"):
            raise FirmwareIntegrityError(
                "The stored firmware manifest carries no checksum, so this "
                "hub cannot prove which binary it holds.")
        try:
            actual = self.compute_sha256()
            actual_size = os.path.getsize(self.binary_path)
        except OSError as exc:
            raise FirmwareIntegrityError(
                "The stored firmware binary could not be read from this hub."
            ) from exc
        if actual_size != manifest["file_size"] or actual != manifest["sha256"]:
            raise FirmwareIntegrityError(
                "The stored firmware binary does not match its recorded "
                "checksum. Upload the firmware again before flashing.")
        return manifest

    def read_for_flash(self) -> tuple[dict, bytes]:
        """Verified manifest and the exact bytes verified, as the real store.

        Reads once and checks what was read, so a test that tampers with the
        file is refused exactly like the real store refuses it.
        """
        manifest = self.get_manifest()
        try:
            data = Path(self.binary_path).read_bytes()
        except OSError as exc:
            raise FirmwareIntegrityError(
                "The stored firmware binary could not be read from this hub."
            ) from exc
        if (len(data) != manifest["file_size"]
                or hashlib.sha256(data).hexdigest() != manifest["sha256"]):
            raise FirmwareIntegrityError(
                "The stored firmware binary does not match its recorded "
                "checksum. Upload the firmware again before flashing.")
        return manifest, data

    def servable_artifact(self, sha256: str | None = None):
        """The verified application to serve by path, or None if not held."""
        manifest = self.verify_integrity()
        if sha256 is not None and sha256 != manifest["sha256"]:
            return None
        return SimpleNamespace(sha256=manifest["sha256"],
                               binary_path=self.binary_path,
                               etag=f'"{manifest["sha256"]}"')

    def open_artifact(self, sha256: str):
        """``(artifact, fd)`` verified as one act, or None if not held (as
        the real store: the caller owns the descriptor and reads through it)."""
        artifact = self.servable_artifact(sha256)
        if artifact is None:
            return None
        return artifact, os.open(self.binary_path, os.O_RDONLY)

    def open_current(self):
        return self.open_artifact(None)

    # -- test affordances --------------------------------------

    def tamper(self, payload: bytes = b"\xe9" + b"tampered" * 32) -> None:
        """Rewrite the binary without touching the manifest.

        Models the thing integrity checking is for: a stored artifact whose
        bytes stopped matching what the hub recorded about them.
        """
        Path(self.binary_path).write_bytes(payload)
