"""The NodeGarden flash-time Wi-Fi provisioning artifact — pure codec.

D4.5.2a-2. The data and validation layer for a future flash-time Wi-Fi
provisioning artifact (APPLIANCE_WIFI_ONBOARDING.md §13). It answers exactly
two questions: which bytes are a valid version-1 artifact, and which
validated values they carry. It owns nothing else.

PURE BY CONSTRUCTION

Inputs are in-memory values or artifact bytes; outputs are a validated
:class:`WifiProvision` or canonical artifact bytes. Nothing here opens a
file, reads the environment, runs a process, touches the network, logs or
prints. Where the artifact lives on FAT, how it is found, imported and
scrubbed, and how NetworkManager, rfkill or the regulatory domain are driven
belong to later passes and are deliberately absent. In particular this is
not ``hub/nodegarden/flash/wifi.py``, which serves node firmware flashing and
is no authority for appliance provisioning.

THE VERSION-1 ARTIFACT

    schema=nodegarden-wifi-provision/1
    country=<two uppercase ASCII letters>
    ssid_b64=<canonical RFC 4648 Base64 of 1..32 SSID octets>
    security=wpa-psk
    psk_b64=<canonical RFC 4648 Base64 of the WPA-PSK bytes>

The schema line must be the first line, byte for byte. The four remaining
keys must each appear exactly once, in any order; :func:`encode` always emits
the order above. Each line is split on its FIRST ``=``. There are no comments,
sections, blank lines, unknown keys or optional fields.

FRAMING (bytes, never decoded text)

- 1..4096 bytes in total, at most 32 lines, each at most 1024 bytes before
  its line terminator.
- Every line is terminated, the last one included. A missing final
  terminator is refused: an artifact cut short on a Base64 quantum boundary
  could otherwise still parse, and carry a different credential.
- Either every terminator is LF, or every terminator is CRLF (which is
  normalised to LF before lines are read). A bare CR, or a mixture of LF and
  CRLF, is ambiguous framing and refused.
- Line content is printable ASCII (0x20..0x7E) only. Control bytes, DEL and
  non-ASCII bytes are refused; arbitrary octets travel only inside Base64.

VALUES

- ``country``: exactly ``[A-Z]{2}``. Validated and carried, never inferred,
  and never applied here.
- ``ssid_b64``: the SSID is an octet string of 1..32 bytes. Any byte value is
  permitted, including NUL and bytes that are not UTF-8. Nothing is
  normalised, trimmed, case-folded or decoded as text.
- ``security``: exactly ``wpa-psk``. SAE/WPA3 is later, capability-gated work.
- ``psk_b64``: exactly one WPA-PSK form — a passphrase of 8..63 printable
  ASCII bytes (0x20..0x7E), or 64 ASCII hexadecimal characters. The bytes are
  kept as validated; nothing is derived, hashed or case-normalised.
- Base64 is the standard alphabet with correct padding and no whitespace, and
  must be canonical: re-encoding the decoded bytes must reproduce the field
  exactly, so no alternate spelling of the same bytes is accepted.

REFUSAL

Any defect refuses the whole artifact with :class:`ProvisionError`; no
partially parsed value is ever returned. The error carries a stable reason
code, and at most an allow-listed field name and a line number. It never
carries input bytes: not the PSK, not its Base64, not the SSID, not a
rejected line, not even an unknown key's spelling.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass

# ── Schema ─────────────────────────────────────────────────────
SCHEMA = "nodegarden-wifi-provision/1"
SECURITY_WPA_PSK = "wpa-psk"

# Canonical order of the keys after the schema line.
FIELDS = ("country", "ssid_b64", "security", "psk_b64")

MAX_ARTIFACT_BYTES = 4096
MAX_LINES = 32
MAX_LINE_BYTES = 1024
SSID_MIN_BYTES = 1
SSID_MAX_BYTES = 32
PASSPHRASE_MIN_BYTES = 8
PASSPHRASE_MAX_BYTES = 63
RAW_PSK_HEX_CHARS = 64

# ── Reason codes ───────────────────────────────────────────────
# Stable and machine-readable: a caller records WHY an artifact was refused
# without parsing prose, and without the refusal carrying the artifact.
REASONS = (
    # framing
    "empty",
    "oversize",
    "bare_cr",
    "mixed_line_endings",
    "unterminated",
    "too_many_lines",
    "line_too_long",
    "control_byte",
    "non_ascii",
    # schema
    "missing_schema",
    "schema_not_first",
    "unsupported_schema",
    # line syntax
    "blank_line",
    "comment_line",
    "section_line",
    "missing_separator",
    "empty_key",
    # keys
    "unknown_key",
    "duplicate_key",
    "missing_key",
    # values
    "invalid_base64",
    "noncanonical_base64",
    "invalid_country",
    "invalid_ssid_length",
    "unsupported_security",
    "invalid_psk",
)

# Field names an error may carry: constants of this module, never input.
_ERROR_FIELDS = frozenset(("schema",) + FIELDS + ("ssid", "psk"))

_SCHEMA_LINE = b"schema=" + SCHEMA.encode("ascii")
_COUNTRY = re.compile(rb"[A-Z]{2}")
_RAW_PSK = re.compile(rb"[0-9A-Fa-f]{64}")
# Whole quanta, then at most one correctly padded final quantum.
_BASE64 = re.compile(
    rb"(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?"
)


class ProvisionError(ValueError):
    """An artifact or value that is refused, with a stable reason code.

    ``code`` is one of :data:`REASONS`. ``field`` is an allow-listed field
    name or ``None``; ``line`` is a 1-based line number or ``None``. The
    message is built only from those three, so it is safe to record.
    """

    def __init__(self, code: str, *, field: str | None = None, line: int | None = None) -> None:
        if code not in REASONS:
            raise AssertionError("unregistered provisioning reason code")
        if field is not None and field not in _ERROR_FIELDS:
            raise AssertionError("unregistered provisioning error field")
        message = code
        if field is not None:
            message += f" ({field})"
        if line is not None:
            message += f" at line {line}"
        super().__init__(message)
        self.code = code
        self.field = field
        self.line = line


# ── Value validators ───────────────────────────────────────────
# Shared by the parser and by direct model construction, so a validated
# model cannot be built from values the parser would refuse.

def _check_country(country: object, field: str, line: int | None = None) -> None:
    if not (isinstance(country, str) and country.isascii()
            and _COUNTRY.fullmatch(country.encode("ascii"))):
        raise ProvisionError("invalid_country", field=field, line=line)


def _check_ssid(ssid: bytes, field: str, line: int | None = None) -> None:
    if not SSID_MIN_BYTES <= len(ssid) <= SSID_MAX_BYTES:
        raise ProvisionError("invalid_ssid_length", field=field, line=line)


def _check_security(security: object, field: str, line: int | None = None) -> None:
    if not (isinstance(security, str) and security == SECURITY_WPA_PSK):
        raise ProvisionError("unsupported_security", field=field, line=line)


def _check_psk(psk: bytes, field: str, line: int | None = None) -> None:
    if len(psk) == RAW_PSK_HEX_CHARS:
        valid = _RAW_PSK.fullmatch(psk) is not None
    else:
        valid = (PASSPHRASE_MIN_BYTES <= len(psk) <= PASSPHRASE_MAX_BYTES
                 and all(0x20 <= byte <= 0x7E for byte in psk))
    if not valid:
        raise ProvisionError("invalid_psk", field=field, line=line)


def _decode_base64(value: bytes, field: str, line: int) -> bytes:
    """Strict, canonical RFC 4648 Base64, or a refusal.

    Decoding happens only after the shape is proven, and never inside an
    ``except`` block that a refusal could chain to.
    """
    if _BASE64.fullmatch(value) is None:
        raise ProvisionError("invalid_base64", field=field, line=line)
    decoded = base64.b64decode(value, validate=True)
    if base64.b64encode(decoded) != value:
        raise ProvisionError("noncanonical_base64", field=field, line=line)
    return decoded


# ── Model ──────────────────────────────────────────────────────

@dataclass(frozen=True, slots=True, repr=False)
class WifiProvision:
    """One validated version-1 provisioning request. Construction implies validity.

    ``ssid`` and ``psk`` are the exact validated bytes. Neither appears in
    :func:`repr` or :func:`str`: the SSID is shown by length only and the PSK
    not at all.
    """

    country: str
    ssid: bytes
    psk: bytes
    security: str = SECURITY_WPA_PSK

    def __post_init__(self) -> None:
        if type(self.ssid) is not bytes or type(self.psk) is not bytes:
            raise TypeError("ssid and psk must be bytes")
        _check_country(self.country, "country")
        _check_ssid(self.ssid, "ssid")
        _check_security(self.security, "security")
        _check_psk(self.psk, "psk")

    def __repr__(self) -> str:
        return (
            f"WifiProvision(country={self.country!r}, ssid=<{len(self.ssid)} bytes>, "
            f"security={self.security!r}, psk=<redacted>)"
        )

    __str__ = __repr__


# ── Parser ─────────────────────────────────────────────────────

def _framed_lines(data: bytes) -> list[bytes]:
    """Split ``data`` into line contents, or refuse its framing outright."""
    if not data:
        raise ProvisionError("empty")
    if len(data) > MAX_ARTIFACT_BYTES:
        raise ProvisionError("oversize")
    crlf = data.count(b"\r\n")
    if data.count(b"\r") != crlf:
        raise ProvisionError("bare_cr")
    if crlf:
        if data.count(b"\n") != crlf:
            raise ProvisionError("mixed_line_endings")
        data = data.replace(b"\r\n", b"\n")
    if not data.endswith(b"\n"):
        raise ProvisionError("unterminated")
    lines = data[:-1].split(b"\n")
    if len(lines) > MAX_LINES:
        raise ProvisionError("too_many_lines")
    for lineno, line in enumerate(lines, start=1):
        if len(line) > MAX_LINE_BYTES:
            raise ProvisionError("line_too_long", line=lineno)
        for byte in line:
            if byte >= 0x80:
                raise ProvisionError("non_ascii", line=lineno)
            if byte < 0x20 or byte == 0x7F:
                raise ProvisionError("control_byte", line=lineno)
    return lines


def _check_schema(lines: list[bytes]) -> None:
    if lines[0] == _SCHEMA_LINE:
        return
    if lines[0].startswith(b"schema="):
        raise ProvisionError("unsupported_schema", field="schema", line=1)
    if any(line.startswith(b"schema=") for line in lines[1:]):
        raise ProvisionError("schema_not_first", field="schema")
    raise ProvisionError("missing_schema", field="schema")


def _split(line: bytes, lineno: int) -> tuple[bytes, bytes]:
    if line == b"":
        raise ProvisionError("blank_line", line=lineno)
    if line.startswith(b"#"):
        raise ProvisionError("comment_line", line=lineno)
    if line.startswith(b"["):
        raise ProvisionError("section_line", line=lineno)
    key, separator, value = line.partition(b"=")
    if not separator:
        raise ProvisionError("missing_separator", line=lineno)
    if not key:
        raise ProvisionError("empty_key", line=lineno)
    return key, value


def parse(data: bytes) -> WifiProvision:
    """Parse version-1 artifact bytes into a :class:`WifiProvision`, or refuse.

    The artifact is data: it is never sourced, evaluated or passed to a shell.
    Checks run framing → schema → line syntax → keys → values, and the first
    defect refuses the whole artifact.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("a provisioning artifact is bytes")
    lines = _framed_lines(bytes(data))
    _check_schema(lines)

    values: dict[str, tuple[bytes, int]] = {}
    for lineno, line in enumerate(lines[1:], start=2):
        key, value = _split(line, lineno)
        if key == b"schema":
            raise ProvisionError("duplicate_key", field="schema", line=lineno)
        name = key.decode("ascii")
        if name not in FIELDS:
            raise ProvisionError("unknown_key", line=lineno)
        if name in values:
            raise ProvisionError("duplicate_key", field=name, line=lineno)
        values[name] = (value, lineno)

    for name in FIELDS:
        if name not in values:
            raise ProvisionError("missing_key", field=name)

    country, lineno = values["country"]
    _check_country(country.decode("ascii"), "country", lineno)
    value, lineno = values["ssid_b64"]
    ssid = _decode_base64(value, "ssid_b64", lineno)
    _check_ssid(ssid, "ssid_b64", lineno)
    security, lineno = values["security"]
    _check_security(security.decode("ascii"), "security", lineno)
    value, lineno = values["psk_b64"]
    psk = _decode_base64(value, "psk_b64", lineno)
    _check_psk(psk, "psk_b64", lineno)

    return WifiProvision(
        country=country.decode("ascii"),
        ssid=ssid,
        psk=psk,
        security=security.decode("ascii"),
    )


# ── Canonical encoder ──────────────────────────────────────────

def encode(model: WifiProvision) -> bytes:
    """The one canonical artifact for ``model``.

    Schema line first, then :data:`FIELDS` in order, canonical Base64, each
    line terminated by exactly one LF and nothing after the last. The bytes
    returned necessarily contain the credential; this function returns them
    and does nothing else with them.
    """
    if not isinstance(model, WifiProvision):
        raise TypeError("encode takes a WifiProvision")
    # Revalidated, so a model mutated around its frozen guard cannot be
    # serialised into an artifact the parser would refuse.
    WifiProvision(country=model.country, ssid=model.ssid, psk=model.psk,
                  security=model.security)
    return b"".join(
        line + b"\n"
        for line in (
            _SCHEMA_LINE,
            b"country=" + model.country.encode("ascii"),
            b"ssid_b64=" + base64.b64encode(model.ssid),
            b"security=" + model.security.encode("ascii"),
            b"psk_b64=" + base64.b64encode(model.psk),
        )
    )
