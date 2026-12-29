"""The firmware release that ships with this hub.

WHY THIS EXISTS
---------------
A normal self-hosted NodeGarden install must be able to flash a node the
moment it comes up: no PlatformIO, no internet, no operator typing a version
string. That means the release itself has to carry a matching application
image, and the hub has to adopt it without being asked.

    firmware_targets/<target>/release/firmware.bin   the compiled application
    firmware_targets/<target>/release/firmware.json   what it is

Both are produced together by firmware/scripts/export_release.py out of one
PlatformIO build, so the metadata always describes the bytes beside it.

PRECEDENCE
----------
The firmware store is the single authority for "which application is current".
The bundled release only ever *seeds* an empty store:

    store already holds an artifact  →  keep it, untouched, forever
    store empty                      →  seed from the bundled release

An operator who uploaded their own build keeps it across restarts, upgrades
and container rebuilds. Seeding is not an upgrade mechanism and never
overwrites; there is deliberately no "the bundle is newer" branch, because the
hub cannot know whether a stored artifact was chosen on purpose.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path

from ..ota.firmware_store import FirmwareIntegrityError
from .targets import DEFAULT_TARGETS_ROOT

log = logging.getLogger(__name__)

RELEASE_DIRNAME = "release"
RELEASE_BINARY = "firmware.bin"
RELEASE_MANIFEST = "firmware.json"

SUPPORTED_SCHEMA_VERSIONS = (1,)

# Credential provenance a distributable release may declare.
#
# A release is compiled against firmware/include/dev_secrets.example.h, so the
# only honest answer is "example". A binary built from a developer's real
# include/dev_secrets.h carries their WiFi and MQTT passwords and is a
# development artifact — it is not distributable, and this hub will not adopt
# one as the firmware it flashes nodes with, however it got into the bundle.
#
# The declaration is required, not optional: a manifest that says nothing
# about its secret source is refused rather than assumed safe. See
# docs/RELEASE_SECURITY_CONTRACT.md.
SAFE_SECRET_SOURCES = ("example",)


class BundledReleaseError(RuntimeError):
    """The shipped release is absent or does not describe its own binary."""


@dataclass(frozen=True)
class BundledRelease:
    """A validated application image shipped with this hub."""

    target_id: str
    version: str
    build_hash: str
    sha256: str
    file_size: int
    git_dirty: bool | None
    secret_source: str
    path: Path

    def read(self) -> bytes:
        return self.path.read_bytes()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise BundledReleaseError(message)


def load_bundled_release(
    target_id: str = "esp32",
    root: Path | None = None,
) -> BundledRelease | None:
    """Load the release shipped for one firmware target.

    Returns None when this build ships no release — a source checkout that has
    never run PlatformIO, for instance. Raises BundledReleaseError when a
    release exists but is unusable, because silently ignoring a corrupt
    release would leave a fresh install mysteriously unable to flash.
    """
    base = (root or DEFAULT_TARGETS_ROOT) / target_id / RELEASE_DIRNAME
    manifest_path = base / RELEASE_MANIFEST
    binary_path = base / RELEASE_BINARY

    if not manifest_path.is_file() and not binary_path.is_file():
        return None

    _require(
        manifest_path.is_file(),
        f"The bundled firmware release for target '{target_id}' has a binary "
        f"but no {RELEASE_MANIFEST}.",
    )
    _require(
        binary_path.is_file(),
        f"The bundled firmware release for target '{target_id}' has a "
        f"{RELEASE_MANIFEST} but no {RELEASE_BINARY}.",
    )

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BundledReleaseError(
            f"The bundled firmware release for target '{target_id}' has an "
            f"unreadable {RELEASE_MANIFEST}."
        ) from exc

    _require(
        isinstance(manifest, dict),
        f"The bundled firmware release for target '{target_id}' has a "
        f"malformed {RELEASE_MANIFEST}.",
    )
    schema = manifest.get("schema_version")
    _require(
        schema in SUPPORTED_SCHEMA_VERSIONS,
        f"The bundled firmware release for target '{target_id}' declares "
        f"schema_version {schema!r}, which this hub does not understand.",
    )

    for field in ("version", "build_hash", "sha256"):
        value = manifest.get(field)
        _require(
            isinstance(value, str) and bool(value),
            f"The bundled firmware release for target '{target_id}' has no "
            f"{field}.",
        )

    secret_source = manifest.get("secret_source")
    _require(
        isinstance(secret_source, str) and secret_source in SAFE_SECRET_SOURCES,
        f"The bundled firmware release for target '{target_id}' declares "
        f"secret_source {secret_source!r}. A release this hub distributes "
        "must be built against the safe example credentials, so it will not "
        "be adopted.",
    )

    declared_target = manifest.get("firmware_target")
    _require(
        declared_target == target_id,
        f"The bundled firmware release in '{target_id}' declares firmware "
        f"target {declared_target!r}. A release must not be flashed onto a "
        "target it was not built for.",
    )

    payload = binary_path.read_bytes()
    actual_sha = hashlib.sha256(payload).hexdigest()
    _require(
        actual_sha == manifest["sha256"],
        f"The bundled firmware release for target '{target_id}' does not "
        "match its own manifest checksum and will not be used.",
    )

    declared_size = manifest.get("file_size")
    _require(
        not isinstance(declared_size, int) or declared_size == len(payload),
        f"The bundled firmware release for target '{target_id}' declares "
        f"{declared_size} bytes but is {len(payload)}.",
    )

    dirty = manifest.get("git_dirty")
    return BundledRelease(
        target_id=target_id,
        version=manifest["version"],
        build_hash=manifest["build_hash"],
        sha256=actual_sha,
        file_size=len(payload),
        git_dirty=dirty if isinstance(dirty, bool) else None,
        secret_source=secret_source,
        path=binary_path,
    )


def seed_firmware_store(
    store,
    target_id: str = "esp32",
    root: Path | None = None,
) -> dict | None:
    """Adopt the bundled release if — and only if — the store is empty.

    Returns the manifest written, or None when nothing was seeded. Never
    raises for the ordinary "no release shipped" case: a developer checkout
    that has not built firmware still starts, it just has nothing to flash
    with until someone uploads or builds one.
    """
    if store is None:
        return None
    if store.has_firmware():
        # An artifact is already current. It might be this same release from
        # a previous start, or an operator's own build — either way it wins,
        # and routine restarts must not disturb it. So does one that is
        # damaged: it is still what this hub holds, and evidence besides.
        return None

    try:
        release = load_bundled_release(target_id, root=root)
    except BundledReleaseError:
        log.exception(
            "The firmware release shipped with this hub is unusable; the "
            "firmware store stays empty")
        return None

    if release is None:
        log.info(
            "This hub ships no bundled firmware release for target '%s'; "
            "upload one before flashing", target_id)
        return None

    try:
        manifest = store.store(
            release.read(),
            release.version,
            release.build_hash,
            changelog=None,
        )
    except (ValueError, OSError):
        log.exception("Could not seed the firmware store from the bundle")
        return None
    except FirmwareIntegrityError as exc:
        # The store refused: what it holds for these bytes is damaged or
        # disputed. That is its fail-closed answer, not a startup failure,
        # and the damaged copy stays exactly as it is for an operator.
        log.error("Could not seed the firmware store from the bundle; the "
                  "store refused it: %s", exc)
        return None

    log.info(
        "Seeded the firmware store from the bundled release: %s/%s "
        "(%d bytes, secrets: %s)",
        release.version, release.build_hash, release.file_size,
        release.secret_source)
    return manifest
