"""OTA protocol v1 codec against the shared golden vectors (F1-B1A).

The vectors (firmware/test/vectors/ota_protocol_v1.txt) are shared with the
firmware codec's host test, so both codecs are held to the same expected bytes,
verdicts, digests and fingerprints. The expected values are independent of
both codecs: see the vector file's header. On top of that, this file checks
the fixture itself against the committed contract and the standard library,
and runs deliberately broken copies of the codec to show that the vectors
detect broken serialisation, parsing, digests and fingerprints.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import sys
import types
from pathlib import Path

import pytest

from nodegarden.ota import protocol

REPO_ROOT = Path(__file__).resolve().parents[2]
VECTORS = REPO_ROOT / "firmware/test/vectors/ota_protocol_v1.txt"
CONTRACT = REPO_ROOT / "docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md"
NO_FIELD = ("ok", protocol.TOO_LARGE, protocol.NONCANONICAL)
DURABLE = {"accepted", "installed", "confirmed", "rolled_back", "failed"}  # §4.5.7

# Values the contract itself states (§4.5.4, §4.5.9), independent of the fixture.
CONTRACT_FINGERPRINT = "63f63d93b6ffc225789630a1aba7fc295fc59784a611f0b208417cde09f3f72e"
CONTRACT_INSTALLED_DIGEST = "f54e90036210adc0aa4ac529f60fc1e79c0131f0ef3f2829e3d3299a11f1d34c"
CONTRACT_CONFIRMED_DIGEST = "46eea2f8c8a20cabbe9cb392996b89df196cb3d33f50a9618020fd075c699537"


def load_vectors(path: Path = VECTORS) -> list[dict[str, str]]:
    vectors: list[dict[str, str]] = []
    for line in path.read_text(encoding="ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            assert line.endswith("]"), line
            vectors.append({"id": line[1:-1]})
            continue
        key, sep, value = line.partition("=")
        assert sep and vectors, line
        vectors[-1][key.strip()] = value[1:] if value.startswith(" ") else value
    return vectors


ALL = load_vectors()
MESSAGES = [v for v in ALL if v.get("type", "message") == "message"]
FINGERPRINTS = [v for v in ALL if v.get("type") == "fingerprint"]
SHA256 = [v for v in ALL if v.get("type") == "sha256"]


def payload(v: dict[str, str]) -> bytes:
    if "payload" in v:
        return v["payload"].encode("ascii")
    return bytes.fromhex(v["payload_hex"])


def check_message(codec: types.ModuleType, v: dict[str, str]) -> list[str]:
    """Every expectation of one message vector; returns the failures."""
    data = payload(v)
    problems = []
    try:
        result = codec.parse(v["channel"], data)
    except Exception as exc:  # parse must never raise on input
        return [f"parse raised {exc!r}"]
    got = result.error or "ok"
    if got != v["expect"]:
        problems.append(f"verdict {got}/{result.field!r}, expected {v['expect']}/{v.get('field')!r}")
    elif got not in NO_FIELD and result.field != v["field"]:
        problems.append(f"field {result.field!r}, expected {v['field']!r}")
    for key in ("doc_size", "size"):
        if key in v and len(data) != int(v[key]):
            problems.append(f"{key} {len(data)} != {v[key]}")
    if v["expect"] == "ok":
        try:
            message = json.loads(data)
            again = codec.encode(v["channel"], dict(reversed(list(message.items()))))
            if again != data:
                problems.append("encode() does not reproduce the canonical bytes")
        except Exception as exc:
            problems.append(f"encode() raised {exc!r}")
    if "digest" in v:
        try:
            if codec.event_digest(data) != v["digest"]:
                problems.append("event digest differs")
        except Exception as exc:
            problems.append(f"event_digest raised {exc!r}")
        if not codec.verify_event_digest(data, v["digest"]):
            problems.append("verify_event_digest refused the expected digest")
    elif v["expect"] == "ok":  # valid, but not a durable event: no payload_sha256
        try:
            codec.event_digest(data)
            problems.append("event_digest accepted a message that is not a durable event")
        except codec.ProtocolError:
            pass
        if codec.verify_event_digest(data, hashlib.sha256(data).hexdigest()):
            problems.append("verify_event_digest accepted a non-event")
    if "fingerprint_valid" in v:
        if codec.verify_ota_fingerprint(result) != (v["fingerprint_valid"] == "true"):
            problems.append("fingerprint verdict differs")
    return problems


def check_fingerprint(codec: types.ModuleType, v: dict[str, str]) -> list[str]:
    args = (v["command_id"], v["node_generation"], int(v["op_seq"]), v["artifact_sha256"],
            int(v["size"]), v["target_version"], v["target_build_hash"], v["firmware_target"])
    problems = []
    if codec._fingerprint_preimage(*args) != bytes.fromhex(v["preimage_hex"]):
        problems.append("preimage differs")
    if codec.fingerprint(*args) != v["expect"]:
        problems.append("fingerprint differs")
    return problems


def run_all(codec: types.ModuleType) -> dict[str, list[str]]:
    failures = {}
    for v in MESSAGES:
        if problems := check_message(codec, v):
            failures[v["id"]] = problems
    for v in FINGERPRINTS:
        if problems := check_fingerprint(codec, v):
            failures[v["id"]] = problems
    return failures


# ── the vectors ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("vector", MESSAGES, ids=[v["id"] for v in MESSAGES])
def test_message_vector(vector):
    assert check_message(protocol, vector) == []


@pytest.mark.parametrize("vector", FINGERPRINTS, ids=[v["id"] for v in FINGERPRINTS])
def test_fingerprint_vector(vector):
    assert check_fingerprint(protocol, vector) == []


def test_vector_file_shape():
    ids = [v["id"] for v in ALL]
    assert len(ids) == len(set(ids)), "duplicate vector id"
    assert len(MESSAGES) >= 250 and len(FINGERPRINTS) == 3 and len(SHA256) == 4
    for v in MESSAGES:
        assert v["channel"] in protocol.CHANNEL_CAPS, v["id"]
        assert ("payload" in v) != ("payload_hex" in v), v["id"]
        assert ("field" in v) == (v["expect"] not in NO_FIELD), v["id"]
        durable = (v["expect"] == "ok" and v["channel"] == "status"
                   and json.loads(payload(v)).get("status") in DURABLE)
        assert ("digest" in v) == durable, v["id"]  # a digest iff a valid durable event
    expects = {v["expect"] for v in MESSAGES}
    assert expects == {"ok", protocol.TOO_LARGE, protocol.NONCANONICAL, protocol.UNKNOWN_MESSAGE,
                       protocol.UNKNOWN_FIELD, protocol.MISSING_FIELD, protocol.WRONG_TYPE,
                       protocol.BAD_VALUE, protocol.UNSUPPORTED_VERSION}
    kinds = {protocol.parse(v["channel"], payload(v)).kind for v in MESSAGES if v["expect"] == "ok"}
    assert kinds == {k.name for k in protocol._KINDS}, "every message kind has a valid vector"


# ── the fixture against independent references ───────────────────────────

def test_documented_examples_are_the_fixture():
    """The doc.* payloads are the contract's examples in canonical form."""
    text = CONTRACT.read_text(encoding="utf-8")
    examples = re.findall(r"<!-- example: (\S+) -->\n```json\n(.*?)\n```", text, re.S)
    assert len(examples) == 21
    by_id = {v["id"]: v for v in MESSAGES}
    for name, body in examples:
        canonical = json.dumps(json.loads(body), sort_keys=True, separators=(",", ":"))
        assert by_id["doc." + name.replace("/", ".")]["payload"] == canonical, name


def test_valid_vectors_are_stdlib_canonical():
    for v in MESSAGES:
        if v["expect"] == "ok":
            data = payload(v)
            assert json.dumps(json.loads(data), sort_keys=True, separators=(",", ":")).encode() == data, v["id"]


def test_values_stated_by_the_contract():
    by_id = {v["id"]: v for v in MESSAGES}
    ota = protocol.parse("cmd", payload(by_id["doc.ota.all"]))
    assert ota.ok and ota.message["fingerprint"] == CONTRACT_FINGERPRINT
    assert protocol.verify_ota_fingerprint(ota)
    assert protocol.event_digest(payload(by_id["doc.installed.all"])) == CONTRACT_INSTALLED_DIGEST
    assert protocol.event_digest(payload(by_id["doc.confirmed.all"])) == CONTRACT_CONFIRMED_DIGEST


@pytest.mark.parametrize("vector", SHA256, ids=[v["id"] for v in SHA256])
def test_sha256_known_answers(vector):
    data = (vector["message"] * int(vector["repeat"])).encode("ascii")
    assert hashlib.sha256(data).hexdigest() == vector["expect"]
    assert protocol._sha256_hex(data) == vector["expect"]


# ── API behaviour beyond the vectors ─────────────────────────────────────

def _doc_message(vid: str) -> dict:
    return json.loads(payload(next(v for v in MESSAGES if v["id"] == vid)))


def test_encode_refuses_invalid_messages():
    msg = _doc_message("doc.accepted.all")
    del msg["boot_id"]
    with pytest.raises(protocol.ProtocolError) as exc:
        protocol.encode("status", msg)
    assert (exc.value.code, exc.value.field) == (protocol.MISSING_FIELD, "boot_id")
    for value in (5.0, None, -1, "é", 'a"b', {"x": {"y": 1}}, [1, True], [-1]):
        msg = _doc_message("doc.accepted.all")
        msg["op_seq"] = value
        with pytest.raises(protocol.ProtocolError) as exc:
            protocol.encode("status", msg)
        assert exc.value.field.startswith("op_seq"), value
        assert exc.value.code == protocol.UNENCODABLE, value


def test_encode_refuses_impossible_events_and_receipts():
    """F1-B1A review F-01..F-03: the codec cannot emit these, so cannot hash them."""
    def refused(channel, msg):
        with pytest.raises(protocol.ProtocolError) as exc:
            protocol.encode(channel, msg)
        return (exc.value.code, exc.value.field)

    for phase, reason in (("verify", "checksum_mismatch"), ("switch", "switch_rejected")):
        for bytes_ in (None, 0):
            msg = _doc_message("doc.failed.post")
            msg.update(phase=phase, reason=reason)
            if bytes_ is None:
                del msg["bytes"]
            else:
                msg["bytes"] = bytes_
            assert refused("status", msg) == (protocol.BAD_VALUE, "failed.image_bytes")
            with pytest.raises(protocol.ProtocolError):
                protocol.event_digest(protocol._write_canonical(msg).encode())
    for update in ({"phase": "download", "reason": "interrupted"}, {"phase": "download", "reason": "http_error", "bytes": 0}):
        msg = _doc_message("doc.failed.post")
        msg.update(update)
        if "bytes" not in update:
            del msg["bytes"]
        assert protocol.event_digest(protocol.encode("status", msg))
    for supports in ([2], [1, 2], [1, 2, 3, 255]):
        for key in ("session", "ota", "journal_r", "journal_w"):
            msg = _doc_message("doc.hello.idle")
            msg["supports"][key] = supports
            assert refused("hello", msg) == (protocol.BAD_VALUE, f"supports.{key}")
    for event_seq, need in ((2, [2]), (2, [3]), (1, [1]), (3, [1, 3])):
        msg = _doc_message("doc.ota_receipt.staged")
        msg.update(event_seq=event_seq, need=need)
        assert refused("cmd", msg) == (protocol.BAD_VALUE, "receipt.need_predecessor")


def test_oversized_member_sets_and_long_keys_are_refused():
    """F-04: refused, identically to the bounded firmware codec."""
    many = {f"a{i:02d}": 0 for i in range(64)}
    for msg in ({**many, "cmd": "ota"}, {"cmd": "ota", **many}, {**many, "a64": 0}):
        result = protocol.parse("cmd", protocol._write_canonical(msg).encode())
        assert (result.error, result.field) == (protocol.UNKNOWN_FIELD, "")
    result = protocol.parse("status", payload(next(v for v in MESSAGES if v["id"] == "doc.accepted.all"))
                            .replace(b"{", b'{"' + b"z" * 200 + b'":1,', 1))
    assert result.error == protocol.NONCANONICAL  # unsorted: the long key comes first
    msg = _doc_message("doc.accepted.all")
    msg["z" * 200] = 1
    result = protocol.parse("status", protocol._write_canonical(msg).encode())
    assert (result.error, result.field) == (protocol.UNKNOWN_FIELD, "z" * protocol.FIELD_MAX)


def test_event_digest_only_for_durable_events():
    rejected = payload(next(v for v in MESSAGES if v["id"] == "doc.rejected.all"))
    with pytest.raises(protocol.ProtocolError):
        protocol.event_digest(rejected)
    assert not protocol.verify_event_digest(rejected, hashlib.sha256(rejected).hexdigest())
    installed = payload(next(v for v in MESSAGES if v["id"] == "doc.installed.all"))
    assert not protocol.verify_event_digest(installed, CONTRACT_CONFIRMED_DIGEST)
    tampered = installed.replace(b'"op_seq":5', b'"op_seq":6')
    assert protocol.parse("status", tampered).ok
    assert not protocol.verify_event_digest(tampered, CONTRACT_INSTALLED_DIGEST)


def test_parse_result_of_valid_message():
    result = protocol.parse("hello", payload(next(v for v in MESSAGES if v["id"] == "doc.hello.txn")))
    assert (result.ok, result.kind, result.variant) == (True, "hello", "txn")
    assert result.message["journal"]["pending"] == []
    assert protocol.parse("status", b"{}").error == protocol.UNKNOWN_MESSAGE
    with pytest.raises(ValueError):
        protocol.parse("telemetry", b"{}")


def test_parse_never_raises_on_mutated_input():
    rng = random.Random(20261102)
    seeds = [payload(v) for v in MESSAGES if v["expect"] == "ok"]
    for _ in range(3000):
        data = bytearray(rng.choice(seeds))
        for _ in range(rng.randint(1, 4)):
            op = rng.randrange(3)
            pos = rng.randrange(len(data) + 1)
            if op == 0 and pos < len(data):
                data[pos] = rng.randrange(256)
            elif op == 1:
                data.insert(pos, rng.choice(b'{}[]",:0123456789az\\ -.'))
            elif pos < len(data):
                del data[pos]
        for channel in protocol.CHANNEL_CAPS:
            assert isinstance(protocol.parse(channel, bytes(data)), protocol.Result)


# ── deliberately broken codecs must fail the vectors ─────────────────────

SOURCE = Path(protocol.__file__).read_text(encoding="utf-8")
MUTANTS = {
    "writer_separator_with_space": ('return "{" + ",".join(parts) + "}"', 'return "{" + ", ".join(parts) + "}"'),
    "writer_unsorted_keys": ("for key in sorted(obj):", "for key in obj:"),
    "parser_accepts_duplicate_keys": ("if prev is not None and not prev < key:", "if prev is not None and prev > key:"),
    "parser_accepts_unsorted_keys": ("if prev is not None and not prev < key:", "if prev is not None and prev == key:"),
    # Removing only the inner "0 then digit" test is an equivalent mutant (the
    # scanner then refuses the digit after "0" anyway), so accept 0 as a first digit.
    "parser_accepts_leading_zero": [("        if c == 0x30:\n", "        if False:\n"),
                                    ("if not 0x31 <= c <= 0x39:", "if not 0x30 <= c <= 0x39:")],
    "parser_accepts_trailing_bytes": ("    if end != n:\n        raise _NonCanonical", "    if end > n:\n        raise _NonCanonical"),
    "parser_accepts_escapes": ("if c < 0x20 or c > 0x7E or c == 0x5C:", "if c < 0x20 or c > 0x7E:"),
    "cap_off_by_one": ("if len(data) > CHANNEL_CAPS[channel]:", "if len(data) >= CHANNEL_CAPS[channel]:"),
    "bool_accepted_as_integer": ("    if type(val) is not want:\n", "    if not isinstance(val, want):\n"),
    "any_version_accepted": ("return None if val == PROTOCOL_VERSION else UNSUPPORTED_VERSION", "return None"),
    "variant_field_leak": ('return "admission" if msg.get("phase") == "admission" else "post"', 'return "post"'),
    "missing_fields_ignored": ("        if fdef.required and fdef.path not in flat:", "        if False:"),
    "rule_dropped_pending_admit": ('return "hello.pending_admit"', "return None"),
    "digest_over_other_bytes": ("return _sha256_hex(bytes(payload))", 'return _sha256_hex(bytes(payload) + b"\\n")'),
    "fingerprint_without_final_lf": ('return "".join(p + "\\n" for p in parts).encode("ascii")', 'return "\\n".join(parts).encode("ascii")'),
    "fingerprint_with_host": ('f"{_URL_PATH}{artifact_sha256}.bin"', 'f"nodegarden.local{_URL_PATH}{artifact_sha256}.bin"'),
    "fingerprint_fields_swapped": ("target_version, target_build_hash, firmware_target]", "target_build_hash, target_version, firmware_target]"),
    "url_query_accepted": ('return (path.startswith(_URL_PATH) and path.endswith(".bin")\n            and len(path) == len(_URL_PATH) + 64 + 4',
                           'return (path.startswith(_URL_PATH)'),
    "rule_dropped_image_bytes": ('return "failed.image_bytes"', "return None"),
    "rule_need_off_by_one": ('any(seq >= m["event_seq"]', 'any(seq > m["event_seq"]'),
    "ver_set_any_set": ("_set(1, 1, 1, 1)", "_set(1, 4, 1, 255)"),
    "member_bound_dropped": ("    if members > MAX_MEMBERS:\n        return Result(UNKNOWN_FIELD)\n", ""),
    "field_not_truncated": ("    if len(result.field) > FIELD_MAX:", "    if False:"),
    "digest_any_kind": ('    if result.kind not in DURABLE_EVENTS:\n        raise ProtocolError(UNKNOWN_MESSAGE, "status")\n', ""),
    "hex128_zero_accepted": ('"hex128": (str, lambda s: _hex_nonzero(s, 32)),', '"hex128": (str, lambda s: _hex(s, 32)),'),
}


def _mutant(edits) -> types.ModuleType:
    source = SOURCE
    for old, new in edits if isinstance(edits, list) else [edits]:
        assert source.count(old) == 1, f"mutation anchor not unique: {old!r}"
        source = source.replace(old, new)
    module = types.ModuleType("protocol_mutant")
    sys.modules["protocol_mutant"] = module  # dataclasses resolve annotations through it
    try:
        exec(compile(source, "protocol_mutant", "exec"), module.__dict__)
    finally:
        del sys.modules["protocol_mutant"]
    return module


def test_unmutated_codec_passes_everything():
    assert run_all(protocol) == {}


@pytest.mark.parametrize("name", sorted(MUTANTS))
def test_mutant_is_detected(name):
    failures = run_all(_mutant(MUTANTS[name]))
    assert failures, f"mutant {name} passed every vector"
