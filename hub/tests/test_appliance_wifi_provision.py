"""D4.5.2a-2 — the pure flash-time Wi-Fi provisioning codec.

Authority: docs/distribution/APPLIANCE_WIFI_ONBOARDING.md §13. Every test
drives the real ``parse`` / ``encode`` / ``WifiProvision`` from
``scripts/appliance/provisioning/wifi_provision.py``, loaded by path exactly
as the appliance loads its other sibling modules. No credential here is real:
the PSK is a synthetic canary whose only job is to be searched for.
"""

from __future__ import annotations

import ast
import base64
import builtins
import dataclasses
import importlib.util
import itertools
import os
import re
import socket
import subprocess
import sys
import traceback
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_ROOT / "scripts/appliance/provisioning/wifi_provision.py"


def _load():
    spec = importlib.util.spec_from_file_location("appliance_wifi_provision", MODULE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # Registered before exec_module: @dataclass needs sys.modules[__module__].
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


wp = _load()

CANARY = "NODEGARDEN_TEST_SECRET_9x7Q"
PSK = CANARY.encode("ascii")
SSID = b"NodeGarden-Test"
SCHEMA_LINE = "schema=nodegarden-wifi-provision/1"


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def noncanonical_b64(data: bytes) -> str:
    """A Base64 spelling of ``data`` with a non-zero padding bit set."""
    assert len(data) % 3, "needs a padded final quantum"
    text = b64(data).rstrip("=")
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    last = alphabet[alphabet.index(text[-1]) + 1]
    spelled = text[:-1] + last + "=" * (-len(text) % 4)
    assert base64.b64decode(spelled) == data and spelled != b64(data)
    return spelled


FIELD_LINES = {
    "country": "country=DE",
    "ssid_b64": f"ssid_b64={b64(SSID)}",
    "security": "security=wpa-psk",
    "psk_b64": f"psk_b64={b64(PSK)}",
}


def artifact(*lines: str, ending: str = "\n") -> bytes:
    return "".join(line + ending for line in lines).encode("latin-1")


def with_fields(**override: str | None) -> bytes:
    """The canonical artifact with selected field lines replaced or dropped."""
    lines = [SCHEMA_LINE]
    for key in wp.FIELDS:
        line = override.get(key, FIELD_LINES[key])
        if line is not None:
            lines.append(line)
    return artifact(*lines)


CANONICAL = artifact(SCHEMA_LINE, *FIELD_LINES.values())

# A refusal message is a reason code, optionally an allow-listed field and a
# line number. Nothing else, so no input byte can ride along.
SAFE_MESSAGE = re.compile(r"[a-z0-9_]+(?: \([a-z0-9_]+\))?(?: at line \d+)?")
# Includes the Base64 of the canary's first 18 bytes: a prefix shared by the
# Base64 of every credential below that starts with the canary.
SECRET_SPELLINGS = (CANARY, b64(PSK), b64(PSK[:18]), repr(PSK), PSK.hex())


def refused(data: bytes, code: str | None = None):
    with pytest.raises(wp.ProvisionError) as caught:
        wp.parse(data)
    error = caught.value
    assert error.code in wp.REASONS
    assert SAFE_MESSAGE.fullmatch(str(error)), str(error)
    if code is not None:
        assert error.code == code, str(error)
    return error


def assert_no_secret(text: str) -> None:
    for spelling in SECRET_SPELLINGS:
        assert spelling not in text


# ══ Canonical form ═════════════════════════════════════════════

def test_canonical_artifact_parses_to_exact_values():
    model = wp.parse(CANONICAL)
    assert (model.country, model.ssid, model.security, model.psk) == (
        "DE", SSID, "wpa-psk", PSK,
    )


def test_canonical_encoding_is_exact_golden_bytes():
    model = wp.WifiProvision(country="GB", ssid=b"Garden", psk=b"password")
    assert wp.encode(model) == (
        b"schema=nodegarden-wifi-provision/1\n"
        b"country=GB\n"
        b"ssid_b64=R2FyZGVu\n"
        b"security=wpa-psk\n"
        b"psk_b64=cGFzc3dvcmQ=\n"
    )


def test_canonical_encoding_ends_in_exactly_one_lf_and_has_no_cr():
    data = wp.encode(wp.parse(CANONICAL))
    assert data.endswith(b"\n") and not data.endswith(b"\n\n")
    assert b"\r" not in data
    assert data.count(b"\n") == 5


def test_encode_of_parsed_canonical_is_byte_identical():
    assert wp.encode(wp.parse(CANONICAL)) == CANONICAL


def test_crlf_artifact_is_accepted_and_canonicalised():
    crlf = artifact(SCHEMA_LINE, *FIELD_LINES.values(), ending="\r\n")
    assert wp.parse(crlf) == wp.parse(CANONICAL)
    assert wp.encode(wp.parse(crlf)) == CANONICAL


@pytest.mark.parametrize("order", list(itertools.permutations(wp.FIELDS)))
def test_any_field_order_after_schema_canonicalises(order):
    data = artifact(SCHEMA_LINE, *(FIELD_LINES[key] for key in order))
    assert wp.encode(wp.parse(data)) == CANONICAL


def test_bytearray_input_is_bytes():
    assert wp.parse(bytearray(CANONICAL)) == wp.parse(CANONICAL)


@pytest.mark.parametrize("value", [CANONICAL.decode("ascii"), None, 5, memoryview(CANONICAL)])
def test_non_bytes_input_is_refused_without_decoding(value):
    with pytest.raises(TypeError) as caught:
        wp.parse(value)
    assert_no_secret(str(caught.value))


# ══ Framing ════════════════════════════════════════════════════

def test_empty_artifact():
    refused(b"", "empty")


def _padded(total: int) -> bytes:
    """CANONICAL plus unknown-key filler lines, to exactly ``total`` bytes."""
    data = CANONICAL
    while len(data) < total:
        room = min(1001, total - len(data))
        data += b"x" * (room - 2) + b"=\n"
    assert len(data) == total
    return data


def test_4096_bytes_passes_the_size_gate():
    refused(_padded(4096), "unknown_key")


def test_4097_bytes_is_oversize():
    refused(_padded(4097), "oversize")


def test_oversize_is_judged_before_anything_else():
    refused(b"\r" * 4097, "oversize")


def test_32_lines_passes_the_line_gate():
    data = CANONICAL + b"x=\n" * 27
    assert data.count(b"\n") == 32
    refused(data, "unknown_key")


def test_33_lines_is_too_many():
    data = CANONICAL + b"x=\n" * 28
    refused(data, "too_many_lines")


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_1024_byte_line_passes_the_length_gate(ending):
    line = "country=" + "A" * (1024 - len("country="))
    assert len(line) == 1024
    refused(with_fields(country=line).replace(b"\n", ending.encode()), "invalid_country")


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_1025_byte_line_is_too_long(ending):
    line = "country=" + "A" * (1025 - len("country="))
    error = refused(with_fields(country=line).replace(b"\n", ending.encode()), "line_too_long")
    assert error.line == 2


@pytest.mark.parametrize("data", [
    CANONICAL.replace(b"country=DE\n", b"country=DE\r"),          # classic Mac ending
    CANONICAL.replace(b"\n", b"\r"),
    CANONICAL.replace(b"DE", b"D\rE"),                            # CR inside a line
    CANONICAL + b"\r",
    artifact(SCHEMA_LINE, *FIELD_LINES.values(), ending="\r\r\n"),
    CANONICAL.replace(b"\n", b"\n\r", 1),
])
def test_bare_cr_is_refused(data):
    refused(data, "bare_cr")


@pytest.mark.parametrize("data", [
    CANONICAL.replace(b"\n", b"\r\n", 1),
    artifact(SCHEMA_LINE, *FIELD_LINES.values(), ending="\r\n")[:-2] + b"\n",
])
def test_mixed_lf_and_crlf_is_refused(data):
    refused(data, "mixed_line_endings")


@pytest.mark.parametrize("data", [
    CANONICAL[:-1],
    artifact(SCHEMA_LINE, *FIELD_LINES.values(), ending="\r\n")[:-2],
    # Cut on a Base64 quantum boundary, where the rest would still decode.
    CANONICAL[: CANONICAL.index(b"psk_b64=") + len("psk_b64=") + 8],
])
def test_missing_final_terminator_is_refused(data):
    refused(data, "unterminated")


@pytest.mark.parametrize("byte", [0x00, 0x01, 0x09, 0x0B, 0x0C, 0x1B, 0x1F, 0x7F])
def test_control_bytes_in_a_line_are_refused(byte):
    data = CANONICAL.replace(b"country=DE", b"country=D" + bytes([byte]) + b"E")
    assert refused(data, "control_byte").line == 2


@pytest.mark.parametrize("data", [
    CANONICAL.replace(b"country=DE", b"country=D\x80E"),
    CANONICAL.replace(b"country=DE", b"country=D\xffE"),
    CANONICAL.replace(b"country=DE", "country=DÉ".encode("utf-8")),
    b"\xef\xbb\xbf" + CANONICAL,                                   # UTF-8 BOM
    CANONICAL.replace(b"country=DE", "country=ＤＥ".encode("utf-8")),
])
def test_non_ascii_bytes_are_refused(data):
    refused(data, "non_ascii")


# ══ Schema ═════════════════════════════════════════════════════

def test_missing_schema():
    refused(artifact(*FIELD_LINES.values()), "missing_schema")


@pytest.mark.parametrize("lines", [
    [FIELD_LINES["country"], SCHEMA_LINE, *list(FIELD_LINES.values())[1:]],
    [*FIELD_LINES.values(), SCHEMA_LINE],
    ["", SCHEMA_LINE, *FIELD_LINES.values()],
])
def test_schema_must_be_first(lines):
    refused(artifact(*lines), "schema_not_first")


@pytest.mark.parametrize("schema", [
    "schema=nodegarden-wifi-provision/2",
    "schema=nodegarden-wifi-provision/0",
    "schema=nodegarden-wifi-provision/01",
    "schema=nodegarden-wifi-provision/1 ",
    "schema=nodegarden-wifi-provision",
    "schema=Nodegarden-wifi-provision/1",
    "schema=nodegarden-appliance-status/1",
    "schema=",
])
def test_unsupported_schema(schema):
    data = artifact(schema, *FIELD_LINES.values())
    error = refused(data, "unsupported_schema")
    assert (error.field, error.line) == ("schema", 1)


@pytest.mark.parametrize("schema", ["SCHEMA=nodegarden-wifi-provision/1", " " + SCHEMA_LINE])
def test_schema_key_is_exact(schema):
    refused(artifact(schema, *FIELD_LINES.values()), "missing_schema")


def test_repeated_schema_is_a_duplicate_key():
    refused(artifact(SCHEMA_LINE, *FIELD_LINES.values(), SCHEMA_LINE), "duplicate_key")


# ══ Line syntax and keys ═══════════════════════════════════════

@pytest.mark.parametrize("data, code", [
    (artifact(SCHEMA_LINE, "", *FIELD_LINES.values()), "blank_line"),
    (CANONICAL + b"\n", "blank_line"),
    (artifact(SCHEMA_LINE, " ", *FIELD_LINES.values()), "missing_separator"),
    (artifact(SCHEMA_LINE, "# comment", *FIELD_LINES.values()), "comment_line"),
    (artifact(SCHEMA_LINE, "#country=US", *FIELD_LINES.values()), "comment_line"),
    (artifact(SCHEMA_LINE, "[wifi]", *FIELD_LINES.values()), "section_line"),
    (artifact(SCHEMA_LINE, "[wifi]=x", *FIELD_LINES.values()), "section_line"),
    (with_fields(country="country DE"), "missing_separator"),
    (with_fields(country="country"), "missing_separator"),
    (with_fields(country="=DE"), "empty_key"),
])
def test_line_syntax_is_strict(data, code):
    refused(data, code)


def test_split_is_on_the_first_equals_only():
    refused(with_fields(country="country=D=E"), "invalid_country")
    # Base64 padding after the first "=" is value, not separator.
    assert wp.parse(with_fields(psk_b64=f"psk_b64={b64(b'password')}")).psk == b"password"


@pytest.mark.parametrize("line", [
    "hidden=0", "priority=1", "bssid=00:11:22:33:44:55", "Country=DE",
    "country =DE", " country=DE", "ssid=NodeGarden", "psk=password", "x=",
])
def test_unknown_keys_are_refused(line):
    refused(artifact(SCHEMA_LINE, *FIELD_LINES.values(), line), "unknown_key")


@pytest.mark.parametrize("key", wp.FIELDS)
def test_duplicate_keys_are_refused(key):
    error = refused(artifact(SCHEMA_LINE, *FIELD_LINES.values(), FIELD_LINES[key]), "duplicate_key")
    assert (error.field, error.line) == (key, 6)


@pytest.mark.parametrize("key", wp.FIELDS)
def test_missing_keys_are_refused(key):
    error = refused(with_fields(**{key: None}), "missing_key")
    assert error.field == key


def test_schema_alone_is_missing_keys():
    refused(artifact(SCHEMA_LINE), "missing_key")


# ══ Base64 ═════════════════════════════════════════════════════

B64_FIELDS = ("ssid_b64", "psk_b64")


@pytest.mark.parametrize("field", B64_FIELDS)
@pytest.mark.parametrize("value", [
    "cGFz-3dvcmQ=",          # URL-safe alphabet
    "cGFz_3dvcmQ=",
    "cGFz*3dvcmQ=",
    "cGFzc3dvcmQ",           # padding missing
    "cGFzc3dvcmQ==",         # padding excess
    "cGFzc3dvc===",          # wrong quantum
    "cGFzc3dvcm=",
    "=cGFzc3dvcmQ",
    "cGFz=c3dvcmQ",
    " cGFzc3dvcmQ=",         # whitespace
    "cGFzc3dvcmQ= ",
    "cGFzc 3dvcmQ=",
    "cGFzc3dvcmQ=AAAA",      # trailing garbage
    "cGFzc3dvcmQ=x",
    "cGFzc3dvcmQ=\\",
])
def test_invalid_base64_is_refused(field, value):
    error = refused(with_fields(**{field: f"{field}={value}"}), "invalid_base64")
    assert error.field == field


@pytest.mark.parametrize("field", B64_FIELDS)
@pytest.mark.parametrize("value", [
    "cGFzc3dvcmR=",           # "password" with non-zero padding bits
    "cGFzc3dvcmS=",
    "cGFzc3dvcm/=",
    noncanonical_b64(b"passwor"),        # two "=" pads
])
def test_noncanonical_base64_is_refused(field, value):
    data = with_fields(**{field: f"{field}={value}"})
    decoded = base64.b64decode(value)
    if b64(decoded) == value:
        pytest.fail(f"fixture {value!r} is canonical")
    assert refused(data, "noncanonical_base64").field == field


def test_canonical_base64_with_each_padding_length_is_accepted():
    # 9, 10 and 11 bytes: no pad, "==", "=".
    for psk in (b"password_", b"password_x", b"password_xy"):
        model = wp.parse(with_fields(psk_b64=f"psk_b64={b64(psk)}"))
        assert model.psk == psk


@pytest.mark.parametrize("field, code", [
    ("ssid_b64", "invalid_ssid_length"), ("psk_b64", "invalid_psk"),
])
def test_empty_base64_value_is_an_invalid_value(field, code):
    refused(with_fields(**{field: f"{field}="}), code)


# ══ SSID: an octet string ══════════════════════════════════════

VALID_SSIDS = [
    b"x",
    b"A" * 32,
    "Gärtnerei ☘".encode("utf-8"),
    b"\xff\xfe\x80\xc3",                     # not UTF-8
    b"a\x00b",                               # embedded NUL
    b"\x00",
    b" padded ",                             # not trimmed
    b"MiXeD-CaSe",                           # not case-folded
    bytes(range(32)),
    bytes(range(224, 256)),
]


@pytest.mark.parametrize("ssid", VALID_SSIDS)
def test_ssid_bytes_are_preserved_exactly(ssid):
    data = with_fields(ssid_b64=f"ssid_b64={b64(ssid)}")
    model = wp.parse(data)
    assert type(model.ssid) is bytes and model.ssid == ssid
    assert wp.encode(model) == data
    assert wp.parse(wp.encode(model)).ssid == ssid


@pytest.mark.parametrize("ssid", [b"", b"A" * 33, bytes(range(64))])
def test_ssid_length_is_one_to_thirty_two_octets(ssid):
    error = refused(with_fields(ssid_b64=f"ssid_b64={b64(ssid)}"), "invalid_ssid_length")
    assert error.field == "ssid_b64"
    with pytest.raises(wp.ProvisionError) as caught:
        wp.WifiProvision(country="DE", ssid=ssid, psk=PSK)
    assert caught.value.code == "invalid_ssid_length"


# ══ Country ════════════════════════════════════════════════════

@pytest.mark.parametrize("country", ["DE", "US", "GB", "NZ"])
def test_explicit_country_is_carried(country):
    model = wp.parse(with_fields(country=f"country={country}"))
    assert model.country == country


@pytest.mark.parametrize("country", [
    "de", "De", "dE", "D", "DEU", "", "00", "D1", "1D", " DE", "DE ", "D E", "D-E", "D_",
])
def test_country_syntax_is_two_uppercase_ascii_letters(country):
    error = refused(with_fields(country=f"country={country}"), "invalid_country")
    assert error.field == "country"


@pytest.mark.parametrize("country", ["ÄÖ", "ＤＥ", "DE\n", "ΑΒ", "de", 49, None, b"DE"])
def test_model_refuses_any_other_country(country):
    with pytest.raises(wp.ProvisionError) as caught:
        wp.WifiProvision(country=country, ssid=SSID, psk=PSK)
    assert caught.value.code == "invalid_country"


# ══ Security ═══════════════════════════════════════════════════

@pytest.mark.parametrize("security", [
    "open", "none", "wep", "sae", "wpa3", "wpa2", "transition", "WPA-PSK", "wpa_psk",
    "wpa-psk ", "wpa2-psk", "wpa-psk-sha256", "wpa-psk,sae", "",
])
def test_only_wpa_psk_is_accepted(security):
    refused(with_fields(security=f"security={security}"), "unsupported_security")
    with pytest.raises(wp.ProvisionError):
        wp.WifiProvision(country="DE", ssid=SSID, psk=PSK, security=security)


def test_default_security_is_wpa_psk():
    assert wp.WifiProvision(country="DE", ssid=SSID, psk=PSK).security == "wpa-psk"


# ══ PSK ════════════════════════════════════════════════════════

VALID_PSKS = [
    b"abcdefgh",                                         # 8
    bytes(range(0x20, 0x20 + 63)),                       # 63, printable incl. space
    bytes(range(0x7E - 62, 0x7F)),                       # 63, up to "~"
    b" leading and trailing spaces ",
    b"=+/\\\"'`$(){};&|<>#!*?",                          # shell metacharacters are data
    b"0123456789abcdef" * 4,                             # 64 hex, lower
    b"0123456789ABCDEF" * 4,                             # 64 hex, upper
    b"0123456789abcDEF" * 4,                             # 64 hex, mixed
    b"0123456789abcdef" * 3 + b"0123456789abcde",        # 63 hex is a passphrase
]


@pytest.mark.parametrize("psk", VALID_PSKS)
def test_valid_psk_bytes_are_preserved_exactly(psk):
    data = with_fields(psk_b64=f"psk_b64={b64(psk)}")
    model = wp.parse(data)
    assert type(model.psk) is bytes and model.psk == psk
    assert wp.encode(model) == data


@pytest.mark.parametrize("psk", [
    b"",
    b"abcdefg",                                          # 7
    b"g" * 64,                                           # 64 printable, not hex
    b"0123456789abcdef" * 3 + b"0123456789abcdeg",       # 63 hex + one non-hex
    b"a" * 65,
    b"0123456789abcdef" * 4 + b"0",                      # 65 hex
    b"password\tpassword",
    b"password\npassword",
    b"password\rpassword",
    b"password\x00password",
    b"password\x7fpassword",
    b"password\x80password",
    "passwört-passwort".encode("utf-8"),
    bytes(range(256))[:40],                              # arbitrary binary
    b"\x00" * 32,                                        # 256-bit binary, not hex text
])
def test_invalid_psk_is_refused(psk):
    error = refused(with_fields(psk_b64=f"psk_b64={b64(psk)}"), "invalid_psk")
    assert error.field == "psk_b64"
    with pytest.raises(wp.ProvisionError) as caught:
        wp.WifiProvision(country="DE", ssid=SSID, psk=psk)
    assert caught.value.code == "invalid_psk"


# ══ Secret safety ══════════════════════════════════════════════

def test_model_repr_and_str_reveal_no_credential_or_ssid():
    secret_ssid = b"SSID_" + PSK
    model = wp.WifiProvision(country="DE", ssid=secret_ssid, psk=PSK)
    for text in (repr(model), str(model), f"{model}", f"{model!r}", repr([model])):
        assert_no_secret(text)
        assert b64(secret_ssid) not in text
        assert "<redacted>" in text and "<32 bytes>" in text


PSK_WITH_TAB = PSK + b"\t"

CANARY_REFUSALS = [
    with_fields(psk_b64=f"psk_b64={b64(PSK_WITH_TAB)}"),                # invalid_psk
    with_fields(psk_b64=f"psk_b64={noncanonical_b64(PSK + b'!')}"),     # noncanonical
    with_fields(psk_b64=f"psk_b64={b64(PSK)}="),                        # invalid base64
    with_fields(psk_b64=f"psk_b64= {b64(PSK)}"),
    with_fields(psk_b64=f"psk_b64={b64(PSK)}" + "A" * 1024),            # line_too_long
    with_fields(psk_b64=f"psk_b64={CANARY}"),
    with_fields(psk_b64=f"psk_b64={b64(PSK)}é"),                        # non_ascii
    with_fields(country=f"country={CANARY}"),
    with_fields(security=f"security={CANARY}"),
    artifact(SCHEMA_LINE, *FIELD_LINES.values(), f"{CANARY}={b64(PSK)}"),  # unknown key
    artifact(SCHEMA_LINE, *FIELD_LINES.values(), CANARY),               # no separator
    artifact(SCHEMA_LINE, *FIELD_LINES.values(), f"# {CANARY}"),
    artifact(SCHEMA_LINE, *FIELD_LINES.values(), f"[{CANARY}]"),
    artifact(SCHEMA_LINE, *FIELD_LINES.values(), FIELD_LINES["psk_b64"]),  # duplicate
    artifact(f"schema={CANARY}", *FIELD_LINES.values()),
    artifact(CANARY, SCHEMA_LINE, *FIELD_LINES.values()),
    CANONICAL.replace(b"\n", b"\r\n", 1),
    CANONICAL[:-1],
    CANONICAL + CANARY.encode() * 200,
]


@pytest.mark.parametrize("data", CANARY_REFUSALS)
def test_refusals_never_carry_the_credential(data):
    assert CANARY.encode() in data or b64(PSK[:18]).encode() in data
    error = refused(data)
    assert error.__cause__ is None and error.__context__ is None
    rendered = "".join(traceback.format_exception(error))
    for text in (str(error), repr(error), repr(error.args), repr(error.code),
                 repr(error.field), repr(error.line), rendered):
        assert_no_secret(text)


@pytest.mark.parametrize("kwargs", [
    {"psk": PSK + b"\x00"},
    {"psk": PSK + b"\xff"},
    {"psk": PSK[:7]},
    {"psk": PSK.decode()},
    {"psk": bytearray(PSK)},
    {"country": CANARY},
    {"security": CANARY},
    {"ssid": PSK + PSK},
])
def test_model_construction_errors_never_carry_the_credential(kwargs):
    arguments = {"country": "DE", "ssid": SSID, "psk": PSK, **kwargs}
    with pytest.raises((wp.ProvisionError, TypeError)) as caught:
        wp.WifiProvision(**arguments)
    rendered = "".join(traceback.format_exception(caught.value))
    assert_no_secret(str(caught.value) + repr(caught.value) + rendered)


def test_every_reason_code_is_a_plain_identifier():
    assert len(set(wp.REASONS)) == len(wp.REASONS)
    assert all(re.fullmatch(r"[a-z][a-z0-9_]*", code) for code in wp.REASONS)


def test_unregistered_codes_and_fields_cannot_be_raised():
    with pytest.raises(AssertionError):
        wp.ProvisionError(CANARY)
    with pytest.raises(AssertionError):
        wp.ProvisionError("invalid_psk", field=CANARY)


# ══ Round trip ═════════════════════════════════════════════════

MODELS = [
    wp.WifiProvision(country=country, ssid=ssid, psk=psk)
    for country, ssid, psk in zip(
        ["DE", "US", "GB", "FR", "JP", "NZ", "SE", "CH", "AT"],
        VALID_SSIDS,
        VALID_PSKS,
    )
]


@pytest.mark.parametrize("model", MODELS, ids=repr)
def test_parse_of_encode_is_identity(model):
    assert wp.parse(wp.encode(model)) == model
    assert wp.encode(model) == wp.encode(model)


@pytest.mark.parametrize("model", MODELS, ids=repr)
def test_encode_emits_fields_in_canonical_order(model):
    keys = [line.split(b"=", 1)[0] for line in wp.encode(model).splitlines()]
    assert keys == [b"schema", b"country", b"ssid_b64", b"security", b"psk_b64"]


# ══ Model ══════════════════════════════════════════════════════

def test_model_is_immutable():
    model = wp.parse(CANONICAL)
    for name, value in (("psk", b"otherpassword"), ("country", "US"), ("ssid", b"x")):
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(model, name, value)
    with pytest.raises((AttributeError, TypeError)):
        model.extra = 1
    assert wp.parse(CANONICAL) == model


@pytest.mark.parametrize("kwargs", [
    {"ssid": "NodeGarden"}, {"ssid": bytearray(b"NodeGarden")},
    {"psk": "password"}, {"psk": bytearray(b"password")}, {"psk": memoryview(b"password")},
])
def test_model_requires_immutable_bytes(kwargs):
    with pytest.raises(TypeError):
        wp.WifiProvision(**{"country": "DE", "ssid": SSID, "psk": PSK, **kwargs})


def test_encode_revalidates_a_model_mutated_around_its_guard():
    model = wp.WifiProvision(country="DE", ssid=SSID, psk=PSK)
    object.__setattr__(model, "psk", b"short")
    with pytest.raises(wp.ProvisionError) as caught:
        wp.encode(model)
    assert caught.value.code == "invalid_psk"


@pytest.mark.parametrize("value", [CANONICAL, None, {"country": "DE"}])
def test_encode_takes_only_a_model(value):
    with pytest.raises(TypeError):
        wp.encode(value)


# ══ Purity and scope ═══════════════════════════════════════════

ALLOWED_IMPORTS = {"__future__", "base64", "re", "dataclasses"}
FORBIDDEN_NAMES = {
    "open", "print", "input", "eval", "exec", "__import__", "breakpoint",
    "os", "sys", "io", "subprocess", "socket", "logging", "pathlib", "shutil",
    "environ", "getenv", "system", "popen",
}


def test_codec_imports_only_pure_standard_library_modules():
    tree = ast.parse(MODULE_PATH.read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported <= ALLOWED_IMPORTS, imported - ALLOWED_IMPORTS


def test_codec_references_no_io_process_environment_or_output():
    tree = ast.parse(MODULE_PATH.read_text())
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not (names | attributes) & FORBIDDEN_NAMES


def test_codec_runs_with_io_processes_and_network_unavailable(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("the provisioning codec must stay pure")

    for target, name in (
        (builtins, "open"), (builtins, "print"), (os, "open"), (os, "system"),
        (os, "getenv"), (subprocess, "Popen"), (subprocess, "run"),
        (socket, "socket"), (socket, "create_connection"),
    ):
        monkeypatch.setattr(target, name, forbidden)
    monkeypatch.setattr(os, "environ", {})
    model = wp.parse(CANONICAL)
    assert wp.encode(model) == CANONICAL
    refused(CANONICAL[:-1], "unterminated")
