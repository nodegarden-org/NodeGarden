"""OTA v1 compatibility of an artifact's bytes (Hub side).

The Hub port of the identity half of ``firmware/scripts/fwimage.py``
(``embedded_identity`` / ``embedded_identity_v2``), which the Hub image does
not ship. The grammar is the same; ``hub/tests/test_ota_artifact_compat.py``
checks both readers agree on the same bytes.

This decides only whether stored bytes are a candidate a v1 node would take
(OTA F1-B0 §10.3, decision D-8: labels and target equal the bound ones, every
protocol set holds 1, ``dv=1``). It is not an integrity check — the store's
verified open is — and it never decides whether bytes may be stored or
flashed over USB: an artifact that is not an OTA candidate is still a valid
firmware for the USB paths. The node re-checks everything (D5/D6) and is
never weakened by this.
"""

from __future__ import annotations

import re

from .policy import DEFAULT_POLICY, OtaPolicy

ESP32_IMAGE_MAGIC = 0xE9

_ID1_PREFIX = b"NGFWID1|"
_ID1 = re.compile(rb"NGFWID1\|([!-{}~]{1,64})\|([!-{}~]{1,128})\|\x00")
_ID2_PREFIX = b"NGFWID2|"
_VER = rb"(?:[1-9][0-9]{0,2})"
_SET = rb"(" + _VER + rb"(?:," + _VER + rb"){0,3})"
_ID2 = re.compile(
    rb"NGFWID2\|([0-9A-Za-z][0-9A-Za-z._+-]{0,31})\|([0-9A-Za-z][0-9A-Za-z._+-]{0,39})"
    rb"\|target=([a-z0-9_]{1,16})"
    rb"\|session=" + _SET + rb"\|ota=" + _SET + rb"\|jr=" + _SET + rb"\|jw=" + _SET
    + rb"\|dv=([01])\|\x00")
_SETS = ("session", "ota", "jr", "jw")

# The reason codes, in check order. ``artifact_not_checked`` is never
# produced here: it is the value of a binding nobody checked (fail closed).
REASON_CODES = (
    "artifact_too_large",
    "artifact_not_esp32_image",
    "artifact_identity_missing",
    "artifact_identity_mismatch",
    "artifact_target_mismatch",
    "artifact_protocol_unsupported",
    "artifact_dv_missing",
)


def _set(text: str) -> tuple[int, ...] | None:
    values = tuple(int(v) for v in text.split(","))
    if any(v > 255 for v in values) or list(values) != sorted(set(values)):
        return None
    return values


def identity_v2(data: bytes) -> dict | None:
    """The single NGFWID2 record as a dict, or None (absent, repeated, malformed)."""
    if data.count(_ID2_PREFIX) != 1:
        return None
    match = _ID2.search(data)
    if match is None:
        return None
    g = [x.decode("ascii") for x in match.groups()]
    sets = [_set(t) for t in g[3:7]]
    if any(s is None for s in sets):
        return None
    record = {"version": g[0], "build_hash": g[1], "target": g[2], "dv": int(g[7])}
    record.update(zip(_SETS, sets))
    return record


def _identity_v1(data: bytes) -> tuple[str, str] | None:
    if data.count(_ID1_PREFIX) != 1:
        return None
    match = _ID1.search(data)
    return None if match is None else (match.group(1).decode("ascii"),
                                       match.group(2).decode("ascii"))


def check(data: bytes, version: str, build_hash: str,
          policy: OtaPolicy = DEFAULT_POLICY) -> dict:
    """``{"compatible", "reason_code", "identity"}`` for these bytes under
    the labels they are stored with. ``identity`` is the NGFWID2 record when
    one parses (a claim inside the bytes, never an attestation)."""
    def result(code: str | None, identity: dict | None = None) -> dict:
        return {"compatible": code is None, "reason_code": code,
                "identity": None if identity is None else
                {k: list(v) if isinstance(v, tuple) else v for k, v in identity.items()}}

    if len(data) > policy.app_slot_max_bytes:
        return result("artifact_too_large")
    if not data or data[0] != ESP32_IMAGE_MAGIC:
        return result("artifact_not_esp32_image")
    v2 = identity_v2(data)
    if v2 is None:
        return result("artifact_identity_missing")
    labels = (version, build_hash)
    # NGFWID2 is what the node checks (D5); NGFWID1 (the F1-A1 export
    # identity, in every exported image) must agree wherever it is present.
    if (v2["version"], v2["build_hash"]) != labels or (
            _ID1_PREFIX in data and _identity_v1(data) != labels):
        return result("artifact_identity_mismatch", v2)
    if v2["target"] != policy.store_release_target:
        return result("artifact_target_mismatch", v2)
    if any(1 not in v2[name] for name in _SETS):
        return result("artifact_protocol_unsupported", v2)
    if v2["dv"] != 1:
        return result("artifact_dv_missing", v2)
    return result(None, v2)
