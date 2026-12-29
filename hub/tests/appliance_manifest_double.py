"""A synthetic canonical input manifest, for the tests that need one.

D3.6.3 states, for one Appliance artifact, the exact inputs and authorities
its build admitted before anything was mutated. Two suites need a document of
that shape for opposite reasons.

test_appliance_input_manifest.py builds one in order to BREAK it — one field
at a time — and watch the model and the qualifier refuse each.

test_appliance_image_builder.py builds one in order to get PAST it. The
property that suite tests is the sidecar's: that generated documents identify
content and never the build host's filesystem layout. The evidence writer now
refuses to produce a sidecar without the frozen manifest the admission stage
handed it, so a test that cannot supply one cannot observe the thing it exists
to observe.

WHAT IS REAL HERE AND WHAT IS INVENTED
--------------------------------------
The CANONICAL FORM is real: bytes come from manifest.py's own writer, never
from json.dumps in this file. A double with its own idea of canonical would
let the production writer drift and still pass, which is the one thing these
tests exist to prevent.

The AUTHORITY REFERENCES are real, read from the checked-in pins, because the
qualifier's comparison against them is the point of those fields.

The CONTENT IDENTITIES are invented and deliberately unlike anything on this
machine, so a test that started passing because it matched a developer's cache
would be visible as such. The one exception is where a suite needs the real
values, and those suites read them from the authorities themselves.

Nothing here runs a build, hashes a payload, or reads ~/.cache.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
BUILDER_DIR = APPLIANCE / "builder"
MANIFEST_PY = BUILDER_DIR / "manifest.py"

sys.path.append(str(BUILDER_DIR))
import manifest as model  # noqa: E402

SCHEMA = model.SCHEMA

# The canonical writer, re-exported so no test has to reach past this module
# for it — and so there is exactly one way a test can produce manifest bytes.
canonical_bytes = model.canonical_bytes
digest_bytes = model.digest_bytes

# Invented, and not one of them is any real artifact's identity.
BASE_COMPRESSED = "a1" * 32
BASE_DECOMPRESSED = "a2" * 32
LOCK_SHA256 = "b1" * 32
LOCK_DIGEST = "b2" * 32
OBJECT_FINGERPRINT = "b3" * 32
BASE_STATE = "b4" * 32
FINAL_STATE = "b5" * 32
PAYLOAD_IDENTITY = "c1" * 32
PAYLOAD_PIN_SHA256 = "c2" * 32
SOURCE_FINGERPRINT = "d1" * 32
BASE_CONF_SHA256 = "e1" * 32


def _authority(path: Path, schema: str | None = None) -> dict:
    """A real authority reference, from the real checked-in bytes."""
    return model.authority(path, schema)


def manifest(**overrides) -> dict:
    """A complete, valid input manifest. Passing nothing is the accept case."""
    document = {
        "schema": SCHEMA,
        "target": "rpi4-arm64",
        "parameters": {
            "profile": "hygiene",
            "architecture": "arm64",
            "platform": "linux/arm64",
            "target_free_mb": 3072,
            "xz_preset": 6,
        },
        "source": {
            "head": "0123456789abcdef0123456789abcdef01234567",
            "short": "0123456",
            "dirty": True,
            "version": "0.1.0-alpha.2",
            "build_inputs": {
                "fingerprint": SOURCE_FINGERPRINT,
                "files": 44,
                "scope": list(model.SOURCE_SCOPE),
            },
            "limitation": "head names the commit this working tree was based "
                          "on and does NOT identify it.",
        },
        "foundation": {
            "name": "Raspberry Pi OS Lite",
            "release": "2026-06-18",
            "debian": {"version": "13", "codename": "trixie"},
            "architecture": "arm64",
            "image_file": "2026-06-18-raspios-trixie-arm64-lite.img.xz",
            "url": "https://downloads.raspberrypi.com/example.img.xz",
            "sha256_compressed": BASE_COMPRESSED,
            "sha256_decompressed": BASE_DECOMPRESSED,
            "authority": {"document": "rpi4-arm64.conf", "sha256": BASE_CONF_SHA256},
        },
        "dependencies": {
            "authority": {
                "schema": model.DEPENDENCY_SCHEMA,
                "document": "rpi4-arm64.inputs.json",
                "sha256": LOCK_SHA256,
                "digest": LOCK_DIGEST,
            },
            "objects": {"count": 13, "bytes": 66131100,
                        "fingerprint": OBJECT_FINGERPRINT},
            "base_package_state": {"manifest": "rpi4-arm64.base-packages.txt",
                                   "sha256": BASE_STATE, "packages": 632},
            "expected_final_package_state": {
                "manifest": "rpi4-arm64.final-packages.txt",
                "sha256": FINAL_STATE, "packages": 642},
            "public_apt_network": "none",
        },
        "payload": {
            "embedded": True,
            "candidate_id": "d3.3-fictional",
            "identity_sha256": PAYLOAD_IDENTITY,
            "identity_pin": "pinned",
            "platform": "linux/arm64",
            "target": "rpi4-arm64",
            "measured_load_bytes": 1234567890,
            "authority": {"document": "identity.pin", "sha256": PAYLOAD_PIN_SHA256},
        },
        "factory_authorities": {
            "builder": _authority(BUILDER_DIR / "appliance-builder.pin.json",
                                  model.BUILDER_SCHEMA),
            "arm64_emulation": _authority(BUILDER_DIR / "appliance-binfmt.pin.json",
                                          model.BINFMT_SCHEMA),
            "host_contract": _authority(BUILDER_DIR / "appliance-host-contract.json",
                                        model.HOST_SCHEMA),
        },
    }
    document.update(overrides)
    return document


def prepared_manifest(**overrides) -> dict:
    """What a D3.2 build admits: no product, and the manifest says so."""
    document = manifest(payload={"embedded": False}, **overrides)
    document["parameters"] = dict(document["parameters"], profile="prepared")
    return document


def native_manifest(**overrides) -> dict:
    """A --native build: no builder object, no host contract, still ARM64."""
    document = manifest(**overrides)
    document["factory_authorities"] = dict(document["factory_authorities"],
                                           builder=None, host_contract=None)
    return document


def write(path: Path, document: dict | None = None) -> tuple[Path, str]:
    """Freeze one manifest where a build would have, and return its digest."""
    raw = canonical_bytes(manifest() if document is None else document)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return path, hashlib.sha256(raw).hexdigest()
