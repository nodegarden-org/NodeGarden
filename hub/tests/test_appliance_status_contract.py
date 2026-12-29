"""D4.0 Appliance status contract — schema, writer, reader and precedence.

Two implementations, one contract. The writer is Bash (``scripts/appliance/
status/lib.sh``) because the accepted D3.7 convergence worker is Bash and must
not gain an interpreter dependency in the path that decides whether storage is
safe to write to. The reader is Python (``scripts/appliance/status/status.py``)
because the eventual bootstrap service is Python and needs precedence, not just
a parser.

Two implementations can drift, so this module also holds the conformance tests
that compare their constants directly.

The product invariant under test throughout:

    A missing, malformed, unreadable or stale record is ``unknown``.
    It is never ``ready``.

And its D4.0 correction: a selected record is an observation, not live health;
a current ``unknown`` never hides a proven same-boot ``failed``; publication is
safe as a plain call under ``set -euo pipefail``; framing is exact.

Nothing here touches /run or /var/lib. Every path is a pytest ``tmp_path``, and
``test_library_never_creates_canonical_system_paths`` proves the library did
not reach for the real ones behind the suite's back.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
STATUS_DIR = REPO_ROOT / "scripts" / "appliance" / "status"
LIB = STATUS_DIR / "lib.sh"
CONTRACT = REPO_ROOT / "docs" / "distribution" / "APPLIANCE_STATUS_CONTRACT.md"

_spec = importlib.util.spec_from_file_location(
    "appliance_status", STATUS_DIR / "status.py"
)
assert _spec and _spec.loader
status = importlib.util.module_from_spec(_spec)
# Registered before exec_module because @dataclass resolves field annotations
# through sys.modules[cls.__module__]; a module loaded by path alone is not
# there yet and dataclass construction fails on import.
sys.modules[_spec.name] = status
_spec.loader.exec_module(status)


BOOT_A = "11111111-2222-3333-4444-555555555555"
BOOT_B = "99999999-8888-7777-6666-555555555555"
# BOOT_A and BOOT_B are all digits, so `.upper()` leaves them unchanged. Any
# test about letter case needs a boot id with hex letters in it.
BOOT_HEX = "4f1c2a6e-9b3d-4c7a-8e15-2d6f0b9a3c71"
STAMP = "2026-09-12T00:00:00Z"

# The minimum legal record, as keyword arguments. Individual tests override one
# field at a time so that a failure names exactly the rule that broke.
BASE = {
    "STATE": "preparing",
    "BOOT_ID": BOOT_A,
    "UPDATED_UTC": STAMP,
    "RETRYABLE": "true",
    "ACTION_REQUIRED": "none",
    "DATA_SAFE": "true",
    "SOURCE": "converge",
}


# ── Bash harness ───────────────────────────────────────────────


def _bash(body: str, *, errexit: bool = False) -> subprocess.CompletedProcess[str]:
    prelude = "set -euo pipefail" if errexit else "set -u"
    script = f"{prelude}\nsource {LIB!s}\n{body}\n"
    return subprocess.run(
        ["bash", "-c", script], text=True, capture_output=True, cwd=REPO_ROOT
    )


def _args(**fields: str) -> str:
    return " ".join(shlex.quote(f"{k}={v}") for k, v in fields.items())


def _write(path: Path, **fields: str) -> int:
    proc = _bash(f"ng_status_write {shlex.quote(str(path))} {_args(**fields)}; echo \"rc=$?\"")
    assert "rc=" in proc.stdout, proc.stdout + proc.stderr
    return int(proc.stdout.strip().rsplit("rc=", 1)[1])


def _publish_result(
    volatile: Path | str, persistent: Path | str, **fields: str
) -> tuple[int, str, str]:
    """A guarded call. Returns (exit status, NG_STATUS_HISTORY, stderr)."""
    proc = _bash(
        f"ng_status_publish {shlex.quote(str(volatile))} "
        f"{shlex.quote(str(persistent))} {_args(**fields)}; "
        'echo "rc=$? history=${NG_STATUS_HISTORY-unset}"'
    )
    last = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    assert last.startswith("rc="), proc.stdout + proc.stderr
    rc_part, history_part = last.split(" ", 1)
    return int(rc_part[len("rc="):]), history_part[len("history="):], proc.stderr


def _publish(volatile: Path, persistent: Path | str, **fields: str) -> int:
    return _publish_result(volatile, persistent, **fields)[0]


def _strict_caller(call: str) -> subprocess.CompletedProcess[str]:
    """Run CALL the way the convergence worker would: under
    ``set -euo pipefail``, as a plain command, with a sentinel after it.

    The sentinel line appearing is the proof that the caller survived.
    """
    return _bash(
        call + '\necho "AFTER history=${NG_STATUS_HISTORY-unset}"', errexit=True
    )


def _bash_array(name: str) -> list[str]:
    proc = _bash(f'printf "%s\\n" "${{{name}[@]}}"')
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.split("\n")[:-1]


def _bash_scalar(name: str) -> str:
    proc = _bash(f'printf "%s" "${name}"')
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def _temporaries(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir() if p.name.startswith(".status."))


# ── Conformance: the two implementations agree ─────────────────


def test_schema_marker_is_identical_in_both_implementations():
    assert _bash_scalar("NG_STATUS_SCHEMA") == status.SCHEMA
    assert status.SCHEMA == "nodegarden-appliance-status/1"


@pytest.mark.parametrize(
    "bash_name,python_value",
    [
        ("NG_STATUS_REQUIRED_KEYS", status.REQUIRED_KEYS),
        ("NG_STATUS_OPTIONAL_KEYS", status.OPTIONAL_KEYS),
        ("NG_STATUS_STATES", status.STATES),
        ("NG_STATUS_REASONS", status.REASONS),
        ("NG_STATUS_ACTIONS", status.ACTIONS),
        ("NG_STATUS_BOOLEANS", status.BOOLEANS),
        ("NG_STATUS_TRISTATE", status.TRISTATE),
        ("NG_STATUS_SOURCES", status.SOURCES),
    ],
)
def test_enumerations_match_across_implementations(bash_name, python_value):
    """A field added on one side fails here until the other side agrees."""
    assert _bash_array(bash_name) == list(python_value)


def test_bounds_match_across_implementations():
    assert int(_bash_scalar("NG_STATUS_MAX_BYTES")) == status.MAX_BYTES
    assert int(_bash_scalar("NG_STATUS_MAX_DETAIL")) == status.MAX_DETAIL
    assert int(_bash_scalar("NG_STATUS_MAX_VALUE")) == status.MAX_VALUE


def test_canonical_paths_match_across_implementations():
    assert _bash_scalar("NG_STATUS_VOLATILE_PATH") == status.VOLATILE_PATH
    assert _bash_scalar("NG_STATUS_PERSISTENT_PATH") == status.PERSISTENT_PATH
    assert status.VOLATILE_PATH == "/run/nodegarden-appliance/status"
    assert status.PERSISTENT_PATH == "/var/lib/nodegarden-appliance/status"


def _bash_valid_field(key: str, value: str) -> bool:
    proc = _bash(
        f"ng_status_valid_field {shlex.quote(key)} {shlex.quote(value)}; echo \"rc=$?\""
    )
    return proc.stdout.strip().rsplit("rc=", 1)[1] == "0"


# Every interesting edge in one matrix. This is the test that catches a
# validator drifting on its own: the writer refusing something its own
# valid_field accepts is a divergence the round-trip test alone cannot see,
# because the writer's extra guards would hide it.
_FIELD_MATRIX = [
    ("STATE", "ready"), ("STATE", "healthy"), ("STATE", ""), ("STATE", "READY"),
    ("REASON", "storage_readonly"), ("REASON", "nope"), ("REASON", ""),
    ("RETRYABLE", "true"), ("RETRYABLE", "yes"), ("RETRYABLE", "unknown"),
    ("DATA_SAFE", "unknown"), ("DATA_SAFE", "maybe"),
    ("ACTION_REQUIRED", "required"), ("ACTION_REQUIRED", "urgent"),
    ("SOURCE", "converge"), ("SOURCE", "somebody"),
    ("BOOT_ID", BOOT_A), ("BOOT_ID", BOOT_HEX), ("BOOT_ID", BOOT_HEX.upper()),
    ("BOOT_ID", "xyz"),
    ("UPDATED_UTC", STAMP), ("UPDATED_UTC", "2026-02-30T00:00:00Z"),
    ("UPDATED_UTC", "2026-09-12 00:00:00"), ("UPDATED_UTC", ""),
    ("SINCE_UTC", STAMP), ("SINCE_UTC", "not-a-time"),
    ("DETAIL", "a detail"), ("DETAIL", ""), ("DETAIL", " padded"),
    ("DETAIL", "padded "), ("DETAIL", "d" * 200), ("DETAIL", "d" * 201),
    ("SCHEMA", status.SCHEMA), ("SCHEMA", "nodegarden/appliance-status/v2"),
    ("NOPE", "x"),
]


@pytest.mark.parametrize("key,value", _FIELD_MATRIX)
def test_field_validators_agree_across_implementations(key, value):
    assert _bash_valid_field(key, value) == status.valid_field(key, value), (
        f"{key}={value!r} judged differently by Bash and Python"
    )


def test_bash_writer_output_is_parseable_by_the_python_reader(tmp_path):
    """The round trip that makes the two halves one contract."""
    path = tmp_path / "status"
    assert _write(path, **BASE, REASON="", DETAIL="probing geometry") == 2
    assert _write(path, **BASE, DETAIL="probing geometry") == 0
    record = status.parse(path.read_text())
    assert record.state == "preparing"
    assert record.detail == "probing geometry"
    assert record.boot_id == BOOT_A


# ── Writer: valid round trip ───────────────────────────────────


def test_valid_record_round_trip(tmp_path):
    path = tmp_path / "status"
    assert _write(path, **BASE) == 0
    text = path.read_text()
    assert text.startswith(f"SCHEMA={status.SCHEMA}\n")
    assert text.endswith("\n")
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    record = status.parse(text)
    assert record.state == "preparing"
    assert record.reason is None
    assert record.source == "converge"
    assert _temporaries(tmp_path) == []


def test_writer_supplies_schema_and_refuses_a_caller_supplied_one(tmp_path):
    """A caller that could choose its own schema could forge a version."""
    path = tmp_path / "status"
    assert _write(path, SCHEMA=status.SCHEMA, **BASE) == 2
    assert not path.exists()


# ── Parser refusals ────────────────────────────────────────────


def _record_text(**overrides: str) -> str:
    fields = {"SCHEMA": status.SCHEMA, **BASE, **overrides}
    return "".join(f"{k}={v}\n" for k, v in fields.items())


def _unknown_text(**overrides: str) -> str:
    """A coherent `unknown` record. BASE says DATA_SAFE=true, which D-6 makes
    incoherent for `unknown`, so every valid `unknown` fixture goes through here."""
    return _record_text(**{"STATE": "unknown", "DATA_SAFE": "unknown", **overrides})


def test_unknown_key_is_refused_not_ignored():
    with pytest.raises(status.StatusError) as exc:
        status.parse(_record_text() + "DATA_SAFETY=true\n")
    assert exc.value.code == "unknown_key"


def test_duplicate_key_is_refused():
    with pytest.raises(status.StatusError) as exc:
        status.parse(_record_text() + "STATE=ready\n")
    assert exc.value.code == "duplicate_key"


def test_malformed_line_is_refused():
    with pytest.raises(status.StatusError) as exc:
        status.parse(_record_text() + "this is not a key=value line\n")
    assert exc.value.code == "malformed_line"


@pytest.mark.parametrize("missing", status.REQUIRED_KEYS)
def test_missing_required_key_is_refused(missing):
    text = "".join(
        line + "\n"
        for line in _record_text().splitlines()
        if not line.startswith(f"{missing}=")
    )
    with pytest.raises(status.StatusError) as exc:
        status.parse(text)
    assert exc.value.code in ("missing_key", "invalid_value")


def test_invalid_state_is_refused():
    with pytest.raises(status.StatusError) as exc:
        status.parse(_record_text(STATE="healthy"))
    assert exc.value.code == "invalid_value"


def test_invalid_reason_is_refused():
    with pytest.raises(status.StatusError) as exc:
        status.parse(_record_text(STATE="failed", REASON="disk_went_bang"))
    assert exc.value.code == "invalid_value"


def test_invalid_boolean_is_refused():
    with pytest.raises(status.StatusError) as exc:
        status.parse(_record_text(RETRYABLE="yes"))
    assert exc.value.code == "invalid_value"


def test_invalid_timestamp_calendar_is_refused_by_both_implementations(tmp_path):
    """Shape alone would accept 2026-02-30. Both sides check the calendar."""
    with pytest.raises(status.StatusError):
        status.parse(_record_text(UPDATED_UTC="2026-02-30T00:00:00Z"))
    assert _write(tmp_path / "status", **{**BASE, "UPDATED_UTC": "2026-02-30T00:00:00Z"}) == 2


def test_invalid_boot_id_is_refused():
    with pytest.raises(status.StatusError) as exc:
        status.parse(_record_text(BOOT_ID="not-a-boot-id"))
    assert exc.value.code == "invalid_value"


def test_failed_without_reason_is_incoherent():
    with pytest.raises(status.StatusError) as exc:
        status.parse(_record_text(STATE="failed"))
    assert exc.value.code == "incoherent"


def test_ready_with_a_reason_is_incoherent():
    with pytest.raises(status.StatusError) as exc:
        status.parse(_record_text(STATE="ready", REASON="docker_unavailable"))
    assert exc.value.code == "incoherent"


# ── D-6: `unknown` asserts nothing about data safety ───────────
#
# The defect: a STATE=unknown record could carry DATA_SAFE=true or false. The
# writer published it, the parser accepted it, and resolve() surfaced that
# certainty as Effective.data_safe. Both halves now refuse the combination on
# their own authority, and neither rewrites it to `unknown`.


@pytest.mark.parametrize(
    "data_safe,expected_rc",
    [("unknown", 0), ("true", 2), ("false", 2)],
    ids=["A_unknown_accepted", "B_true_rejected", "C_false_rejected"],
)
def test_writer_unknown_state_requires_unknown_data_safe(tmp_path, data_safe, expected_rc):
    path = tmp_path / "status"
    assert _write(path, **{**BASE, "STATE": "unknown", "DATA_SAFE": data_safe}) == expected_rc
    assert path.exists() is (expected_rc == 0), "a refused record must not be published"
    assert _temporaries(tmp_path) == []
    if expected_rc == 0:
        assert "DATA_SAFE=unknown\n" in path.read_text()


def test_reader_accepts_unknown_state_with_unknown_data_safe():
    """D: a raw canonical record, not one produced by the writer."""
    record = status.parse(_unknown_text())
    assert record.state == status.UNKNOWN
    assert record.data_safe == status.UNKNOWN


@pytest.mark.parametrize(
    "data_safe", ["true", "false"], ids=["E_true_rejected", "F_false_rejected"]
)
def test_reader_refuses_unknown_state_asserting_data_safety(data_safe):
    """E/F: a raw canonical record the Bash writer would never emit. The reader
    refuses it without relying on the writer."""
    with pytest.raises(status.StatusError) as exc:
        status.parse(_record_text(STATE="unknown", DATA_SAFE=data_safe))
    assert exc.value.code == "incoherent"


@pytest.mark.parametrize("state", status.STATES)
@pytest.mark.parametrize("data_safe", status.TRISTATE)
def test_coherence_agrees_across_implementations(state, data_safe):
    reason = "storage_growth_failed" if state == "failed" else ""
    proc = _bash(
        f"ng_status_coherent {shlex.quote(state)} {shlex.quote(reason)} "
        f"{shlex.quote(data_safe)}; echo \"rc=$?\""
    )
    bash_ok = proc.stdout.strip().rsplit("rc=", 1)[1] == "0"
    python_ok = status.coherent(state, reason or None, data_safe)
    assert bash_ok == python_ok, f"{state}/{data_safe} judged differently"
    assert python_ok is not (state == "unknown" and data_safe != "unknown")


# ── Bounds and injection ───────────────────────────────────────


def test_over_size_record_is_refused_before_parsing():
    padding = "#" + "x" * 100 + "\n"
    text = _record_text() + padding * (status.MAX_BYTES // len(padding) + 2)
    with pytest.raises(status.StatusError) as exc:
        status.parse(text)
    assert exc.value.code == "oversize"


def test_over_size_detail_is_refused_by_both_implementations(tmp_path):
    too_long = "d" * (status.MAX_DETAIL + 1)
    with pytest.raises(status.StatusError):
        status.parse(_record_text(DETAIL=too_long))
    assert _write(tmp_path / "status", **BASE, DETAIL=too_long) == 2
    assert status.valid_field("DETAIL", "d" * status.MAX_DETAIL)


def test_over_size_ordinary_value_is_refused():
    assert not status.valid_field("SOURCE", "c" * (status.MAX_VALUE + 1))


@pytest.mark.parametrize("payload", ["a\nSTATE=ready", "a\rb", "a\x07b", "a\tb"])
def test_control_character_injection_is_refused_by_the_writer(tmp_path, payload):
    """Refused outright rather than escaped: a value that cannot be
    represented is a value this writer declines to write."""
    path = tmp_path / "status"
    assert _write(path, **BASE, DETAIL=payload) == 2
    assert not path.exists()


def test_control_character_injection_is_refused_by_the_parser():
    with pytest.raises(status.StatusError) as exc:
        status.parse(_record_text(DETAIL="before\x07after"))
    assert exc.value.code == "invalid_value"


def test_newline_in_detail_cannot_smuggle_a_second_state(tmp_path):
    """The attack this refusal exists to stop, stated as a test."""
    path = tmp_path / "status"
    assert _write(path, **BASE, DETAIL="ok\nSTATE=ready") == 2
    assert not path.exists()


def test_empty_detail_is_refused_as_ambiguous(tmp_path):
    assert _write(tmp_path / "status", **BASE, DETAIL="") == 2
    with pytest.raises(status.StatusError):
        status.parse(_record_text(DETAIL=""))


def test_padded_values_are_refused(tmp_path):
    assert _write(tmp_path / "status", **BASE, DETAIL=" leading") == 2
    assert not status.valid_field("DETAIL", "trailing ")


# ── P-4: framing is exact ──────────────────────────────────────
#
# The defect: parse() split with str.splitlines() and stripped CR, so CRLF, a
# lone CR, VT, FF, FS/GS/RS, NEL, U+2028 and U+2029 were all accepted as line
# breaks, and a record with no final LF -- including one cut off inside its
# last line -- parsed as a valid record.

_FOREIGN_BREAKS = {
    "cr": "\r",
    "vt": "\x0b",
    "ff": "\x0c",
    "fs": "\x1c",
    "gs": "\x1d",
    "rs": "\x1e",
    "nel": "\x85",
    "u2028": "\u2028",
    "u2029": "\u2029",
}


def _refusal(text: str) -> str:
    with pytest.raises(status.StatusError) as exc:
        status.parse(text)
    return exc.value.code


def test_crlf_record_is_refused():
    assert _refusal(_record_text(STATE="ready").replace("\n", "\r\n")) == "malformed_framing"


def test_a_single_stray_cr_is_refused():
    text = _record_text(STATE="ready").replace("STATE=ready\n", "STATE=ready\r\n")
    assert _refusal(text) == "malformed_framing"


@pytest.mark.parametrize("name", sorted(_FOREIGN_BREAKS))
def test_non_lf_line_breaks_are_refused(name):
    text = _record_text(STATE="ready").replace("\n", _FOREIGN_BREAKS[name]) + "\n"
    assert _refusal(text) == "malformed_framing"


def test_missing_final_lf_is_refused():
    text = _record_text(STATE="ready")
    assert _refusal(text[:-1]) == "malformed_framing"


def test_record_truncated_inside_its_last_line_is_refused():
    """The dangerous truncation: what is left of DETAIL is still a legal value,
    so only the framing can tell that the record was cut short."""
    full = _record_text(STATE="ready", DETAIL="all services answered their probes")
    truncated = full[:-12]
    remainder = truncated.rsplit("\n", 1)[1]
    assert remainder.startswith("DETAIL=")
    assert status.valid_field("DETAIL", remainder[len("DETAIL="):])
    assert _refusal(truncated) == "malformed_framing"


def test_comments_and_blank_lines_are_still_legal_framing():
    record = status.parse("# written by a test\n\n" + _record_text())
    assert record.state == "preparing"


def test_non_ascii_comment_line_is_refused():
    assert _refusal("# Größe\n" + _record_text()) == "malformed_line"


@pytest.mark.parametrize(
    "variant",
    ["crlf", "missing_final_lf", "truncated_last_line", "u2028", "nel"],
)
def test_badly_framed_volatile_record_resolves_to_unknown(tmp_path, variant):
    ready = _record_text(STATE="ready", DETAIL="all services answered their probes")
    text = {
        "crlf": ready.replace("\n", "\r\n"),
        "missing_final_lf": ready[:-1],
        "truncated_last_line": ready[:-12],
        "u2028": ready.replace("\n", "\u2028") + "\n",
        "nel": ready.replace("\n", "\x85") + "\n",
    }[variant]
    volatile = tmp_path / "v"
    volatile.write_bytes(text.encode("utf-8"))
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == status.UNKNOWN
    assert not effective.is_ready
    assert effective.origin == status.ORIGIN_SYNTHETIC
    assert "volatile:malformed_framing" in effective.notes


def test_exact_writer_bytes_are_accepted(tmp_path):
    """Strict framing must not refuse the one thing it exists to accept."""
    volatile = tmp_path / "v"
    assert _write(volatile, **{**BASE, "STATE": "ready"}, DETAIL="all services answered") == 0
    raw = volatile.read_bytes()
    assert raw.endswith(b"\n")
    assert b"\r" not in raw
    assert all(0x20 <= byte <= 0x7E or byte == 0x0A for byte in raw)
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == status.READY
    assert effective.origin == status.ORIGIN_VOLATILE
    assert effective.detail == "all services answered"


# ── Reader: absence and invalidity are never health ────────────


def test_absent_files_resolve_to_unknown(tmp_path):
    effective = status.resolve(tmp_path / "v", tmp_path / "p", BOOT_A)
    assert effective.state == status.UNKNOWN
    assert effective.origin == status.ORIGIN_SYNTHETIC
    assert not effective.is_ready
    assert "volatile:absent" in effective.notes
    assert "persistent:absent" in effective.notes


def test_malformed_record_is_not_healthy(tmp_path):
    volatile = tmp_path / "v"
    volatile.write_text("SCHEMA=nodegarden-appliance-status/1\nSTATE=ready\n")
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == status.UNKNOWN
    assert not effective.is_ready
    assert any(note.startswith("volatile:") for note in effective.notes)


def test_unreadable_record_is_not_healthy(tmp_path):
    volatile = tmp_path / "v"
    volatile.write_text(_record_text(STATE="ready"))
    volatile.chmod(0o000)
    if os.geteuid() == 0:
        pytest.skip("root ignores the mode bits this test depends on")
    try:
        effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
        assert effective.state == status.UNKNOWN
        assert "volatile:unreadable" in effective.notes
    finally:
        volatile.chmod(0o644)


def test_symlinked_record_is_refused_rather_than_followed(tmp_path):
    real = tmp_path / "elsewhere"
    real.write_text(_record_text(STATE="ready"))
    volatile = tmp_path / "v"
    volatile.symlink_to(real)
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == status.UNKNOWN
    assert "volatile:symlink" in effective.notes


def test_oversize_file_is_refused_by_the_reader(tmp_path):
    volatile = tmp_path / "v"
    volatile.write_text(_record_text(STATE="ready") + "#" + "x" * status.MAX_BYTES)
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == status.UNKNOWN
    assert "volatile:oversize" in effective.notes


@pytest.mark.parametrize(
    "mutation", ["future_state", "future_schema", "future_key", "future_reason"]
)
def test_future_vocabulary_fails_closed(tmp_path, mutation):
    """A record from a newer writer is not guessed at. It is `unknown`."""
    text = {
        "future_state": _record_text(STATE="degraded"),
        "future_schema": _record_text(STATE="ready").replace(
            status.SCHEMA, "nodegarden-appliance-status/2"
        ),
        "future_key": _record_text(STATE="ready") + "HEALTH_URL=http://hub.local\n",
        "future_reason": _record_text(STATE="failed", REASON="thermal_throttled"),
    }[mutation]
    volatile = tmp_path / "v"
    volatile.write_text(text)
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == status.UNKNOWN
    assert effective.origin == status.ORIGIN_SYNTHETIC
    assert not effective.is_ready
    assert any(
        note in ("volatile:invalid_value", "volatile:unknown_key")
        for note in effective.notes
    ), effective.notes


# ── Precedence and BOOT_ID ─────────────────────────────────────


def test_current_volatile_outranks_persistent(tmp_path):
    volatile = tmp_path / "v"
    persistent = tmp_path / "p"
    volatile.write_text(_record_text(STATE="waiting", REASON="network_unavailable"))
    persistent.write_text(_record_text(STATE="preparing"))
    effective = status.resolve(volatile, persistent, BOOT_A)
    assert effective.state == "waiting"
    assert effective.origin == status.ORIGIN_VOLATILE
    assert effective.reason == "network_unavailable"


def test_stale_volatile_boot_id_is_disqualified(tmp_path):
    volatile = tmp_path / "v"
    volatile.write_text(_record_text(STATE="ready", BOOT_ID=BOOT_B))
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == status.UNKNOWN
    assert not effective.is_ready
    assert "volatile:stale_boot_id" in effective.notes


def test_stale_persistent_ready_cannot_make_the_current_boot_ready(tmp_path):
    """The reboot case. Last boot was healthy; this boot has said nothing."""
    persistent = tmp_path / "p"
    persistent.write_text(_record_text(STATE="ready", BOOT_ID=BOOT_B))
    effective = status.resolve(tmp_path / "v", persistent, BOOT_A)
    assert effective.state == status.UNKNOWN
    assert not effective.is_ready
    assert effective.history is not None
    assert effective.history.state == "ready"
    assert "persistent:stale_boot_id" in effective.notes


def test_same_boot_persistent_ready_is_not_honoured(tmp_path):
    """D-1/D-4: a persisted ready is an old observation and is never latched."""
    persistent = tmp_path / "p"
    persistent.write_text(_record_text(STATE="ready"))
    effective = status.resolve(tmp_path / "v", persistent, BOOT_A)
    assert effective.state == status.UNKNOWN
    assert not effective.is_ready
    assert "persistent:transient_state_not_latched" in effective.notes
    assert effective.history is not None, "the record is still available as history"


def test_same_boot_persistent_failure_is_honoured(tmp_path):
    persistent = tmp_path / "p"
    persistent.write_text(
        _record_text(
            STATE="failed", REASON="storage_growth_failed",
            ACTION_REQUIRED="required", RETRYABLE="false",
        )
    )
    effective = status.resolve(tmp_path / "v", persistent, BOOT_A)
    assert effective.state == "failed"
    assert effective.origin == status.ORIGIN_PERSISTENT
    assert effective.reason == "storage_growth_failed"
    assert effective.action_required == "required"


# ── D-1: the ratified precedence matrix, exhaustively ──────────
#
# One test per row of the contract's matrix. Parametrised over states rather
# than written out, but every arm asserts a *different* expected outcome, so a
# missing case shows up as a missing parameter rather than as a case that
# quietly shares an assertion with its neighbour.

_TRANSIENT = ["preparing", "waiting", "starting"]
_ALL_STATES = _TRANSIENT + ["ready", "failed"]


def _reason_for(state: str) -> dict[str, str]:
    """The extra fields a state needs to be coherent: a REASON for `failed`,
    and DATA_SAFE=unknown for `unknown` (D-6)."""
    if state == "failed":
        return {"REASON": "storage_growth_failed"}
    if state == "unknown":
        return {"DATA_SAFE": "unknown"}
    return {}


@pytest.mark.parametrize("state", _ALL_STATES + ["unknown"])
def test_current_volatile_establishes_every_state(tmp_path, state):
    """Rule 1: a valid current-boot volatile record is authoritative for all six."""
    volatile = tmp_path / "v"
    volatile.write_text(_record_text(STATE=state, **_reason_for(state)))
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == state
    assert effective.origin == status.ORIGIN_VOLATILE


@pytest.mark.parametrize("state", _TRANSIENT + ["ready"])
def test_same_boot_persistent_non_failed_does_not_establish_current_state(
    tmp_path, state
):
    """Rule 2 stops at FAILED. A same BOOT_ID proves a state existed earlier in
    this boot, not that it is live now."""
    persistent = tmp_path / "p"
    persistent.write_text(_record_text(STATE=state))
    effective = status.resolve(tmp_path / "v", persistent, BOOT_A)
    assert effective.state == status.UNKNOWN
    assert effective.origin == status.ORIGIN_SYNTHETIC
    assert "persistent:transient_state_not_latched" in effective.notes


def test_same_boot_persistent_failed_is_the_one_latched_state(tmp_path):
    """Rule 2: FAILED is latched negative evidence and does establish state."""
    persistent = tmp_path / "p"
    persistent.write_text(
        _record_text(STATE="failed", REASON="storage_growth_failed")
    )
    effective = status.resolve(tmp_path / "v", persistent, BOOT_A)
    assert effective.state == "failed"
    assert effective.origin == status.ORIGIN_PERSISTENT
    assert effective.reason == "storage_growth_failed"


@pytest.mark.parametrize("state", _ALL_STATES)
def test_prior_boot_persistent_never_establishes_current_state(tmp_path, state):
    """Rule 3: including FAILED. A previous boot's failure says nothing about
    this one."""
    persistent = tmp_path / "p"
    persistent.write_text(_record_text(STATE=state, BOOT_ID=BOOT_B, **_reason_for(state)))
    effective = status.resolve(tmp_path / "v", persistent, BOOT_A)
    assert effective.state == status.UNKNOWN
    assert effective.origin == status.ORIGIN_SYNTHETIC
    assert "persistent:stale_boot_id" in effective.notes
    assert effective.history is not None
    assert effective.history.state == state


@pytest.mark.parametrize("state", _ALL_STATES)
def test_current_volatile_outranks_same_boot_persistent_failed(tmp_path, state):
    """Rule 1 beats rule 2 for every *specific* volatile state, including the
    positive ones -- a newer observation supersedes a latched failure. The one
    exception, a current `unknown`, is D-3 below."""
    volatile = tmp_path / "v"
    persistent = tmp_path / "p"
    volatile.write_text(_record_text(STATE=state, **_reason_for(state)))
    persistent.write_text(
        _record_text(STATE="failed", REASON="storage_io_failed")
    )
    effective = status.resolve(volatile, persistent, BOOT_A)
    assert effective.state == state
    assert effective.origin == status.ORIGIN_VOLATILE


def test_malformed_volatile_with_persistent_ready_is_unknown(tmp_path):
    volatile = tmp_path / "v"
    persistent = tmp_path / "p"
    volatile.write_text("SCHEMA=" + status.SCHEMA + "\nSTATE=ready\n")
    persistent.write_text(_record_text(STATE="ready"))
    effective = status.resolve(volatile, persistent, BOOT_A)
    assert effective.state == status.UNKNOWN
    assert not effective.is_ready


def test_stale_volatile_with_same_boot_persistent_failed_is_failed(tmp_path):
    """A stale volatile record is not evidence; the latched failure still is."""
    volatile = tmp_path / "v"
    persistent = tmp_path / "p"
    volatile.write_text(_record_text(STATE="ready", BOOT_ID=BOOT_B))
    persistent.write_text(
        _record_text(STATE="failed", REASON="storage_readonly")
    )
    effective = status.resolve(volatile, persistent, BOOT_A)
    assert effective.state == "failed"
    assert effective.origin == status.ORIGIN_PERSISTENT
    assert "volatile:stale_boot_id" in effective.notes


def test_stale_volatile_with_same_boot_persistent_ready_is_unknown(tmp_path):
    volatile = tmp_path / "v"
    persistent = tmp_path / "p"
    volatile.write_text(_record_text(STATE="ready", BOOT_ID=BOOT_B))
    persistent.write_text(_record_text(STATE="ready"))
    effective = status.resolve(volatile, persistent, BOOT_A)
    assert effective.state == status.UNKNOWN
    assert not effective.is_ready
    assert "volatile:stale_boot_id" in effective.notes
    assert "persistent:transient_state_not_latched" in effective.notes


def test_no_volatile_and_no_persistent_is_unknown(tmp_path):
    effective = status.resolve(tmp_path / "v", tmp_path / "p", BOOT_A)
    assert effective.state == status.UNKNOWN
    assert effective.origin == status.ORIGIN_SYNTHETIC
    assert effective.history is None


def test_current_evidence_outranks_stale_history(tmp_path):
    volatile = tmp_path / "v"
    persistent = tmp_path / "p"
    volatile.write_text(
        _record_text(STATE="failed", REASON="storage_readonly", DATA_SAFE="true")
    )
    persistent.write_text(_record_text(STATE="ready", BOOT_ID=BOOT_B))
    effective = status.resolve(volatile, persistent, BOOT_A)
    assert effective.state == "failed"
    assert effective.reason == "storage_readonly"
    assert effective.data_safe == "true"


def test_current_failed_state_is_reported_with_its_fields(tmp_path):
    volatile = tmp_path / "v"
    assert (
        _write(
            volatile,
            STATE="failed", BOOT_ID=BOOT_A, UPDATED_UTC=STAMP,
            RETRYABLE="false", ACTION_REQUIRED="required", DATA_SAFE="true",
            SOURCE="converge", REASON="storage_growth_failed",
            DETAIL="root filesystem did not grow",
        )
        == 0
    )
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == "failed"
    assert effective.reason == "storage_growth_failed"
    assert effective.data_safe == "true"
    assert effective.detail == "root filesystem did not grow"


# ── D-3: a current `unknown` never hides a proven failure ──────


def _latched_failure_text(**overrides: str) -> str:
    return _record_text(
        **{
            "STATE": "failed",
            "REASON": "storage_growth_failed",
            "ACTION_REQUIRED": "required",
            "RETRYABLE": "false",
            **overrides,
        }
    )


def test_current_unknown_does_not_hide_a_same_boot_failed(tmp_path):
    """The defect: a current `unknown` won rule 1 and the proven failure --
    with its REASON and ACTION_REQUIRED=required -- disappeared entirely."""
    volatile = tmp_path / "v"
    persistent = tmp_path / "p"
    volatile.write_text(_unknown_text())
    persistent.write_text(_latched_failure_text(DETAIL="root filesystem did not grow"))
    effective = status.resolve(volatile, persistent, BOOT_A)
    assert effective.state == status.FAILED
    assert effective.origin == status.ORIGIN_PERSISTENT
    assert effective.reason == "storage_growth_failed"
    assert effective.action_required == "required"
    assert effective.retryable == "false"
    assert effective.detail == "root filesystem did not grow"
    assert "volatile:unknown_yields_to_latched_failure" in effective.notes


@pytest.mark.parametrize(
    "persistent_case",
    ["absent", "same_boot_preparing", "same_boot_ready", "prior_boot_failed", "malformed"],
)
def test_current_unknown_without_a_same_boot_failure_stays_unknown(
    tmp_path, persistent_case
):
    volatile = tmp_path / "v"
    persistent = tmp_path / "p"
    volatile.write_text(_unknown_text())
    text = {
        "absent": None,
        "same_boot_preparing": _record_text(STATE="preparing"),
        "same_boot_ready": _record_text(STATE="ready"),
        "prior_boot_failed": _latched_failure_text(BOOT_ID=BOOT_B),
        "malformed": _latched_failure_text().replace("\n", "\r\n"),
    }[persistent_case]
    if text is not None:
        persistent.write_bytes(text.encode("ascii"))
    effective = status.resolve(volatile, persistent, BOOT_A)
    assert effective.state == status.UNKNOWN
    assert effective.origin == status.ORIGIN_VOLATILE
    assert "volatile:unknown_yields_to_latched_failure" not in effective.notes


def test_stale_unknown_with_same_boot_failed_is_failed(tmp_path):
    volatile = tmp_path / "v"
    persistent = tmp_path / "p"
    volatile.write_text(_unknown_text(BOOT_ID=BOOT_B))
    persistent.write_text(_latched_failure_text())
    effective = status.resolve(volatile, persistent, BOOT_A)
    assert effective.state == status.FAILED
    assert effective.origin == status.ORIGIN_PERSISTENT


# ── D-4: `ready` is a point-in-time observation ────────────────


def test_selected_ready_is_a_record_of_observation_not_live_health(tmp_path):
    """The reader does not age, poll or re-check: an old `ready` record is
    still the selected record, and it carries the moment it was observed. What
    it may not be called is live health -- that belongs to D4.1."""
    volatile = tmp_path / "v"
    volatile.write_text(
        _record_text(STATE="ready", UPDATED_UTC="2001-01-01T00:00:00Z", SOURCE="bootstrap")
    )
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == status.READY
    assert effective.is_ready
    assert effective.origin == status.ORIGIN_VOLATILE
    assert effective.updated_utc == "2001-01-01T00:00:00Z"
    assert effective.source == "bootstrap"
    for doc in (status.Effective.__doc__, status.Effective.is_ready.__doc__):
        assert doc and "point-in-time" in doc


def test_contract_does_not_promise_continuing_live_health():
    text = CONTRACT.read_text(encoding="utf-8")
    assert "running and proven healthy" not in text
    # MINOR-3 of the D4.0 acceptance review: the coherence rationale still
    # called a `ready` record "a healthy appliance".
    for body in (text, LIB.read_text(), (STATUS_DIR / "status.py").read_text()):
        assert "a healthy appliance" not in body
    assert "point-in-time observation" in text
    assert "Records are observations, not live health" in text


# ── D-5: `unknown` asserts nothing about action or retry ───────


def test_synthetic_unknown_asserts_no_action_or_retry(tmp_path):
    effective = status.resolve(tmp_path / "v", tmp_path / "p", BOOT_A)
    assert effective.state == status.UNKNOWN
    assert effective.origin == status.ORIGIN_SYNTHETIC
    assert effective.action_required is None
    assert effective.retryable is None
    assert effective.data_safe == status.UNKNOWN


def test_recorded_unknown_does_not_pass_on_action_or_retry(tmp_path):
    """The format forces a writer to supply both keys even for `unknown`, so
    their values there are not knowledge and are not surfaced.

    This test used to write DATA_SAFE=true and assert that "true" came back
    out. That encoded the defect D-6 removes: a coherent `unknown` record can
    only say DATA_SAFE=unknown. The refusal of true/false is tested under D-6."""
    volatile = tmp_path / "v"
    volatile.write_text(_unknown_text(ACTION_REQUIRED="none", RETRYABLE="false"))
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == status.UNKNOWN
    assert effective.origin == status.ORIGIN_VOLATILE
    assert effective.action_required is None
    assert effective.retryable is None
    assert effective.data_safe == status.UNKNOWN


def test_valid_unknown_resolves_without_asserting_anything(tmp_path):
    """The resolver output for a coherent current `unknown`, field by field,
    from a record the Bash writer produced."""
    volatile = tmp_path / "v"
    assert _write(volatile, **{**BASE, "STATE": "unknown", "DATA_SAFE": "unknown"}) == 0
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == "unknown"
    assert effective.origin == status.ORIGIN_VOLATILE
    assert effective.data_safe == "unknown"
    assert effective.action_required is None
    assert effective.retryable is None


@pytest.mark.parametrize("data_safe", ["true", "false"])
def test_incoherent_unknown_record_fails_closed_and_is_not_normalised(tmp_path, data_safe):
    """Refused, not rewritten: the tier is dropped, so the answer is the
    synthetic `unknown` and never the volatile record with its claim."""
    volatile = tmp_path / "v"
    volatile.write_text(_record_text(STATE="unknown", DATA_SAFE=data_safe))
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == status.UNKNOWN
    assert effective.origin == status.ORIGIN_SYNTHETIC
    assert effective.data_safe == status.UNKNOWN
    assert effective.action_required is None
    assert effective.retryable is None
    assert "volatile:incoherent" in effective.notes


@pytest.mark.parametrize("data_safe", ["true", "false"])
def test_incoherent_current_unknown_still_yields_to_a_same_boot_failed(tmp_path, data_safe):
    volatile = tmp_path / "v"
    persistent = tmp_path / "p"
    volatile.write_text(_record_text(STATE="unknown", DATA_SAFE=data_safe))
    persistent.write_text(_latched_failure_text())
    effective = status.resolve(volatile, persistent, BOOT_A)
    assert effective.state == status.FAILED
    assert effective.origin == status.ORIGIN_PERSISTENT
    assert "volatile:incoherent" in effective.notes


def test_an_effective_unknown_never_claims_data_safety(tmp_path):
    """Whatever the tiers hold, an effective `unknown` says `unknown` about
    data. Several fixtures deliberately carry DATA_SAFE=true/false, so neither
    an incoherent record nor history can leak its claim into the answer."""
    volatile_cases = {
        "absent": None,
        "unknown": _unknown_text(),
        "unknown_true": _record_text(STATE="unknown", DATA_SAFE="true"),
        "unknown_false": _record_text(STATE="unknown", DATA_SAFE="false"),
        "stale_ready": _record_text(STATE="ready", BOOT_ID=BOOT_B),
        "crlf_ready": _record_text(STATE="ready").replace("\n", "\r\n"),
    }
    persistent_cases = {
        "absent": None,
        "same_boot_preparing": _record_text(STATE="preparing", DATA_SAFE="true"),
        "same_boot_ready": _record_text(STATE="ready", DATA_SAFE="true"),
        "prior_boot_failed": _latched_failure_text(BOOT_ID=BOOT_B, DATA_SAFE="false"),
        "same_boot_unknown_true": _record_text(STATE="unknown", DATA_SAFE="true"),
    }
    resolved_unknown = 0
    for v_name, v_text in volatile_cases.items():
        for p_name, p_text in persistent_cases.items():
            case = tmp_path / v_name / p_name
            case.mkdir(parents=True)
            if v_text is not None:
                (case / "v").write_bytes(v_text.encode("ascii"))
            if p_text is not None:
                (case / "p").write_bytes(p_text.encode("ascii"))
            effective = status.resolve(case / "v", case / "p", BOOT_A)
            label = f"{v_name}/{p_name}"
            assert effective.state == status.UNKNOWN, label
            resolved_unknown += 1
            assert effective.data_safe == status.UNKNOWN, label
            assert effective.action_required is None, label
            assert effective.retryable is None, label
    assert resolved_unknown == len(volatile_cases) * len(persistent_cases)


@pytest.mark.parametrize("state", _ALL_STATES)
def test_specific_states_still_carry_action_and_retry(tmp_path, state):
    volatile = tmp_path / "v"
    volatile.write_text(
        _record_text(STATE=state, ACTION_REQUIRED="optional", RETRYABLE="true", **_reason_for(state))
    )
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.action_required == "optional"
    assert effective.retryable == "true"


# ── READY requires positive proof ──────────────────────────────


def test_explicit_ready_is_accepted(tmp_path):
    volatile = tmp_path / "v"
    assert (
        _write(
            volatile,
            STATE="ready", BOOT_ID=BOOT_A, UPDATED_UTC=STAMP,
            RETRYABLE="false", ACTION_REQUIRED="none", DATA_SAFE="true",
            SOURCE="bootstrap",
        )
        == 0
    )
    effective = status.resolve(volatile, tmp_path / "p", BOOT_A)
    assert effective.state == status.READY
    assert effective.is_ready
    assert effective.origin == status.ORIGIN_VOLATILE


def test_ready_cannot_be_inferred(tmp_path):
    """The point of the whole contract.

    Every way a record can fail to be current, valid or present -- and every
    combination of them -- must produce something other than READY. Absence of
    a failure is never evidence of health.
    """
    ready = _record_text(STATE="ready")
    variants = {
        "absent": None,
        "empty": "",
        "comment_only": "# nothing here\n",
        "schema_only": f"SCHEMA={status.SCHEMA}\n",
        "wrong_schema": ready.replace(status.SCHEMA, "nodegarden/appliance-status/v2"),
        "truncated": ready[: len(ready) // 2],
        "stale_boot": _record_text(STATE="ready", BOOT_ID=BOOT_B),
        "unknown_key": ready + "HEALTHY=true\n",
        "duplicate": ready + "STATE=ready\n",
        "binary": "\x00\x01\x02",
        "no_state": ready.replace("STATE=ready\n", ""),
        "crlf": ready.replace("\n", "\r\n"),
        "missing_final_lf": ready[:-1],
        "u2028": ready.replace("\n", "\u2028") + "\n",
    }
    for name, volatile_text in variants.items():
        for persistent_text in (None, ready, _record_text(STATE="ready", BOOT_ID=BOOT_B)):
            case = tmp_path / name / (persistent_text or "none")[:12].replace("/", "_")
            case.mkdir(parents=True, exist_ok=True)
            volatile = case / "v"
            persistent = case / "p"
            if volatile_text is not None:
                volatile.write_bytes(volatile_text.encode("utf-8"))
            if persistent_text is not None:
                persistent.write_text(persistent_text)
            effective = status.resolve(volatile, persistent, BOOT_A)
            assert not effective.is_ready, f"{name} inferred READY"
            assert effective.state != status.READY, f"{name} inferred READY"


def test_reader_never_synthesises_a_state_other_than_unknown(tmp_path):
    """A synthetic effective state is always `unknown` -- never a guess, and
    never a claim about action or retry (D-5)."""
    effective = status.resolve(tmp_path / "v", tmp_path / "p", BOOT_A)
    assert effective.origin == status.ORIGIN_SYNTHETIC
    assert effective.state == status.UNKNOWN
    assert effective.data_safe == status.UNKNOWN
    assert effective.action_required is None
    assert effective.retryable is None
    assert effective.source is None


def test_resolve_refuses_a_malformed_current_boot_id(tmp_path):
    with pytest.raises(ValueError):
        status.resolve(tmp_path / "v", tmp_path / "p", "not-a-uuid")


# ── P-5: a boot id is the whole canonical string ───────────────
#
# The defect: resolve() validated its boot_id with `_BOOT_ID.match` and a `$`
# anchor, and Python's `$` also matches just before a final newline. A caller
# passing the kernel's boot_id file contents unstripped got no error, only a
# permanent `unknown` with a misleading `stale_boot_id` note. Bash's `=~` never
# had that gap.

_BOOT_ID_CASES = {
    "A_lowercase": (BOOT_HEX, True),
    "B_uppercase_hex": (BOOT_HEX.upper(), False),
    "C_trailing_lf": (BOOT_HEX + "\n", False),
    "D_trailing_cr": (BOOT_HEX + "\r", False),
    "E_leading_space": (" " + BOOT_HEX, False),
    "F_trailing_space": (BOOT_HEX + " ", False),
    "G_too_short": (BOOT_HEX[:-1], False),
    "G_too_long": (BOOT_HEX + "0", False),
    "G_undashed": (BOOT_HEX.replace("-", ""), False),
}


def test_uppercase_boot_id_fixture_really_differs():
    """The uppercase cases are only evidence if uppercasing changes something."""
    assert any(c in "abcdef" for c in BOOT_HEX)
    assert BOOT_HEX.upper() != BOOT_HEX
    assert any(c in "ABCDEF" for c in BOOT_HEX.upper())


@pytest.mark.parametrize("case", sorted(_BOOT_ID_CASES))
def test_resolve_accepts_only_a_fully_canonical_boot_id(tmp_path, case):
    value, valid = _BOOT_ID_CASES[case]
    volatile = tmp_path / "v"
    volatile.write_text(_record_text(STATE="ready", BOOT_ID=BOOT_HEX))
    if valid:
        effective = status.resolve(volatile, tmp_path / "p", value)
        assert effective.state == status.READY
        assert effective.origin == status.ORIGIN_VOLATILE
    else:
        with pytest.raises(ValueError):
            status.resolve(volatile, tmp_path / "p", value)


@pytest.mark.parametrize("case", sorted(_BOOT_ID_CASES))
def test_boot_id_grammar_agrees_across_implementations(case):
    value, valid = _BOOT_ID_CASES[case]
    proc = _bash(f"ng_status_valid_boot_id {shlex.quote(value)}; echo \"rc=$?\"")
    assert (proc.stdout.strip().rsplit("rc=", 1)[1] == "0") is valid, case
    assert status.valid_field("BOOT_ID", value) is valid, case


def test_uppercase_record_boot_id_is_refused_by_writer_and_reader(tmp_path):
    path = tmp_path / "status"
    assert _write(path, **{**BASE, "BOOT_ID": BOOT_HEX.upper()}) == 2
    assert not path.exists()
    with pytest.raises(status.StatusError) as exc:
        status.parse(_record_text(BOOT_ID=BOOT_HEX.upper()))
    assert exc.value.code == "invalid_value"


def test_reader_performs_no_mutation(tmp_path):
    """Reading is observation. No tier, link, FIFO or directory changes, and
    nothing is created, whatever the reader finds."""
    (tmp_path / "v").write_text(_unknown_text())
    (tmp_path / "p").write_text(_latched_failure_text())
    (tmp_path / "crlf").write_bytes(_record_text(STATE="ready").replace("\n", "\r\n").encode())
    (tmp_path / "link").symlink_to(tmp_path / "v")
    os.mkfifo(tmp_path / "fifo")
    (tmp_path / "dir").mkdir()

    def snapshot():
        entries = {}
        for path in sorted(tmp_path.iterdir()):
            st = path.lstat()
            body = path.read_bytes() if stat.S_ISREG(st.st_mode) else None
            entries[path.name] = (st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns, body)
        top = tmp_path.stat()
        return entries, top.st_mtime_ns, top.st_ctime_ns

    before = snapshot()
    for volatile, persistent in (
        ("v", "p"), ("crlf", "p"), ("link", "fifo"), ("dir", "absent"), ("absent", "v"),
    ):
        status.resolve(tmp_path / volatile, tmp_path / persistent, BOOT_A)
    assert snapshot() == before


# ── Atomicity and failure reporting ────────────────────────────


def test_replacement_is_atomic_and_leaves_no_temporaries(tmp_path):
    path = tmp_path / "status"
    assert _write(path, **BASE) == 0
    first = path.read_text()
    assert _write(path, **{**BASE, "STATE": "starting"}) == 0
    second = path.read_text()
    assert first != second
    assert status.parse(second).state == "starting"
    assert _temporaries(tmp_path) == []


def test_failed_write_leaves_the_previous_record_intact(tmp_path):
    path = tmp_path / "status"
    assert _write(path, **BASE) == 0
    before = path.read_text()
    tmp_path.chmod(0o500)
    if os.geteuid() == 0:
        tmp_path.chmod(0o755)
        pytest.skip("root ignores the mode bits this test depends on")
    try:
        # A state that is legal without a REASON, so the only thing that can
        # fail here is the filesystem -- not the coherence rule.
        assert _write(path, **{**BASE, "STATE": "starting"}) == 3
        assert path.read_text() == before
    finally:
        tmp_path.chmod(0o755)
    assert _temporaries(tmp_path) == []
    assert status.parse(path.read_text()).state == "preparing"


def test_validation_failure_writes_nothing_at_all(tmp_path):
    path = tmp_path / "status"
    assert _write(path, **{**BASE, "STATE": "healthy"}) == 2
    assert not path.exists()
    assert _temporaries(tmp_path) == []


def test_writer_refuses_a_missing_directory(tmp_path):
    assert _write(tmp_path / "no" / "such" / "status", **BASE) == 3


def test_writer_refuses_to_follow_a_symlinked_target(tmp_path):
    target = tmp_path / "target"
    target.write_text("untouched")
    path = tmp_path / "status"
    path.symlink_to(target)
    assert _write(path, **BASE) == 3
    assert target.read_text() == "untouched"


# ── Two-tier publication ───────────────────────────────────────


def test_publish_writes_both_tiers(tmp_path):
    volatile = tmp_path / "run" / "status"
    persistent = tmp_path / "lib" / "status"
    volatile.parent.mkdir()
    persistent.parent.mkdir()
    rc, history, stderr = _publish_result(volatile, persistent, **BASE)
    assert rc == 0
    assert history == "persisted"
    assert stderr == ""
    assert status.parse(volatile.read_text()).state == "preparing"
    assert status.parse(persistent.read_text()).state == "preparing"


def test_volatile_success_is_independent_of_persistent_failure(tmp_path):
    """The boot that most needs a status record is the boot least able to
    store one durably. A read-only /var must not silence /run."""
    volatile = tmp_path / "run" / "status"
    volatile.parent.mkdir()
    persistent = tmp_path / "readonly" / "status"
    persistent.parent.mkdir()
    persistent.parent.chmod(0o500)
    if os.geteuid() == 0:
        persistent.parent.chmod(0o755)
        pytest.skip("root ignores the mode bits this test depends on")
    try:
        rc, history, stderr = _publish_result(
            volatile, persistent,
            STATE="failed", BOOT_ID=BOOT_A, UPDATED_UTC=STAMP,
            RETRYABLE="false", ACTION_REQUIRED="required", DATA_SAFE="true",
            SOURCE="converge", REASON="storage_readonly",
        )
    finally:
        persistent.parent.chmod(0o755)
    assert rc == 0, "a published current-boot record is a successful publication"
    assert history == "not_persisted", "and the lost history is still reported"
    assert "history not persisted" in stderr
    assert not persistent.exists()
    effective = status.resolve(volatile, persistent, BOOT_A)
    assert effective.state == "failed"
    assert effective.reason == "storage_readonly"
    assert effective.origin == status.ORIGIN_VOLATILE


def test_publish_validation_failure_writes_neither_tier(tmp_path):
    volatile = tmp_path / "run" / "status"
    persistent = tmp_path / "lib" / "status"
    volatile.parent.mkdir()
    persistent.parent.mkdir()
    assert _publish(volatile, persistent, **{**BASE, "SOURCE": "somebody"}) == 2
    assert not volatile.exists()
    assert not persistent.exists()


def test_publish_volatile_failure_is_reported_as_failure(tmp_path):
    persistent = tmp_path / "lib" / "status"
    persistent.parent.mkdir()
    rc, history, _ = _publish_result(tmp_path / "no" / "such" / "status", persistent, **BASE)
    assert rc == 3
    assert history == "not_attempted"
    assert not persistent.exists()


def test_publish_without_a_persistent_path_does_not_request_history(tmp_path):
    volatile = tmp_path / "run" / "status"
    volatile.parent.mkdir()
    rc, history, stderr = _publish_result(volatile, "", **BASE)
    assert rc == 0
    assert history == "not_requested"
    assert stderr == ""
    assert status.parse(volatile.read_text()).state == "preparing"


# ── W-2: safe as a plain call under `set -euo pipefail` ─────────
#
# The defect: a persistent refusal after a successful volatile write returned
# 10, so a plain `ng_status_publish ...` in the errexit convergence worker
# killed the worker at the very moment its published record said what was
# wrong. Every test here makes a plain call and puts a command after it.


@pytest.mark.parametrize("shape", ["missing_parent", "directory_destination"])
def test_publish_partial_success_does_not_end_a_set_e_caller(tmp_path, shape):
    volatile = tmp_path / "run" / "status"
    volatile.parent.mkdir()
    if shape == "missing_parent":
        persistent = tmp_path / "never-created" / "status"
    else:
        persistent = tmp_path / "lib" / "status"
        persistent.mkdir(parents=True)
    proc = _strict_caller(
        f"ng_status_publish {shlex.quote(str(volatile))} "
        f"{shlex.quote(str(persistent))} {_args(**BASE)}"
    )
    assert proc.returncode == 0, proc.stderr
    assert "AFTER history=not_persisted" in proc.stdout, "the caller must continue"
    assert "history not persisted" in proc.stderr
    assert status.parse(volatile.read_text()).state == "preparing"
    assert not persistent.is_file()
    assert _temporaries(volatile.parent) == []


def test_publish_full_success_under_set_e(tmp_path):
    volatile = tmp_path / "run" / "status"
    persistent = tmp_path / "lib" / "status"
    volatile.parent.mkdir()
    persistent.parent.mkdir()
    proc = _strict_caller(
        f"ng_status_publish {shlex.quote(str(volatile))} "
        f"{shlex.quote(str(persistent))} {_args(**BASE)}"
    )
    assert proc.returncode == 0, proc.stderr
    assert "AFTER history=persisted" in proc.stdout
    assert proc.stderr == ""


def test_publish_without_history_under_set_e(tmp_path):
    volatile = tmp_path / "run" / "status"
    volatile.parent.mkdir()
    proc = _strict_caller(f"ng_status_publish {shlex.quote(str(volatile))} '' {_args(**BASE)}")
    assert proc.returncode == 0, proc.stderr
    assert "AFTER history=not_requested" in proc.stdout


def test_publish_volatile_failure_genuinely_fails_a_set_e_caller(tmp_path):
    """No authoritative current-boot record exists, so this is a real failure
    and errexit must see it."""
    volatile = tmp_path / "never-created" / "status"
    persistent = tmp_path / "lib" / "status"
    persistent.parent.mkdir()
    proc = _strict_caller(
        f"ng_status_publish {shlex.quote(str(volatile))} "
        f"{shlex.quote(str(persistent))} {_args(**BASE)}"
    )
    assert proc.returncode == 3
    assert "AFTER" not in proc.stdout
    assert not persistent.exists(), "history must never be written without a current record"


def test_publish_validation_failure_genuinely_fails_a_set_e_caller(tmp_path):
    volatile = tmp_path / "run" / "status"
    persistent = tmp_path / "lib" / "status"
    volatile.parent.mkdir()
    persistent.parent.mkdir()
    proc = _strict_caller(
        f"ng_status_publish {shlex.quote(str(volatile))} "
        f"{shlex.quote(str(persistent))} {_args(**{**BASE, 'STATE': 'healthy'})}"
    )
    assert proc.returncode == 2
    assert "AFTER" not in proc.stdout
    assert not volatile.exists()
    assert not persistent.exists()


def test_write_under_set_e_continues_on_success_and_fails_cleanly(tmp_path):
    good = tmp_path / "status"
    proc = _strict_caller(f"ng_status_write {shlex.quote(str(good))} {_args(**BASE)}")
    assert proc.returncode == 0, proc.stderr
    assert "AFTER" in proc.stdout
    assert status.parse(good.read_text()).state == "preparing"

    blocked = tmp_path / "blocked"
    blocked.mkdir()
    proc = _strict_caller(f"ng_status_write {shlex.quote(str(blocked))} {_args(**BASE)}")
    assert proc.returncode == 3
    assert "AFTER" not in proc.stdout
    assert list(blocked.iterdir()) == []
    assert _temporaries(tmp_path) == []


@pytest.mark.parametrize(
    "call", ["ng_status_write", "ng_status_publish", "ng_status_publish only-one-path"]
)
def test_missing_arguments_are_refused_not_unbound_variable_aborts(call):
    proc = _bash(f'{call}; echo "rc=$?"')
    assert proc.stdout.strip() == "rc=2", proc.stdout + proc.stderr
    assert "unbound variable" not in proc.stderr


# ── P-3: the reader refuses every non-regular path, without blocking ───
#
# The defect these exist for: open(O_RDONLY) on a FIFO blocks until a writer
# appears, and O_NOFOLLOW does nothing about it. A FIFO at the status path
# wedged the reader forever -- no timeout, no error, no `unknown`.
#
# Every test here is wrapped in a hard timeout. A regression must fail the
# suite, not hang CI until someone notices.


def _read_within(path, seconds=5):
    """Read with a wall-clock ceiling, in a child process.

    A signal-based timeout is not usable here: the handler's exception has to
    cross `read_record`, and `TimeoutError` is a subclass of `OSError`, so the
    reader's own `except OSError` swallows it and reports a hang as a tidy
    `unreadable`. That false negative is exactly how this defect survived the
    first review. A separate process cannot be lied to.
    """
    code = (
        "import importlib.util,sys;"
        f"spec=importlib.util.spec_from_file_location('s',{str(STATUS_DIR / 'status.py')!r});"
        "m=importlib.util.module_from_spec(spec);sys.modules['s']=m;"
        "spec.loader.exec_module(m);"
        f"r=m.read_record({str(path)!r});"
        "print(r.error if r.error else 'RECORD')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code], text=True, capture_output=True, timeout=seconds
    )
    return proc.stdout.strip()


def test_fifo_with_no_writer_is_refused_without_blocking(tmp_path):
    fifo = tmp_path / "status"
    os.mkfifo(fifo)
    assert _read_within(fifo) == "not_regular"


def test_fifo_with_a_writer_is_refused_without_blocking(tmp_path):
    fifo = tmp_path / "status"
    os.mkfifo(fifo)
    # A writer parked on the other end makes the open succeed immediately
    # rather than block, which is the case that could slip past a naive fix.
    # The holder is killed in the finally block, so it must not turn its own
    # teardown into stderr noise when the pipe goes away underneath it.
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import time\n"
         "try:\n"
         f"    f = open({str(fifo)!r}, 'w'); f.write('x' * 10); f.flush()\n"
         "    time.sleep(30)\n"
         "except BrokenPipeError:\n"
         "    pass\n"],
        stderr=subprocess.DEVNULL,
    )
    try:
        assert _read_within(fifo) == "not_regular"
    finally:
        holder.kill()
        holder.wait(timeout=10)


def test_directory_is_refused_by_the_reader(tmp_path):
    target = tmp_path / "status"
    target.mkdir()
    assert _read_within(target) == "not_regular"


def test_character_device_is_refused(tmp_path):
    assert _read_within("/dev/zero") == "not_regular"
    assert _read_within("/dev/null") == "not_regular"


def test_block_device_is_refused_when_one_is_available(tmp_path):
    candidates = [p for p in ("/dev/loop0", "/dev/ram0", "/dev/sda") if os.path.exists(p)]
    if not candidates:
        pytest.skip("no block device present to test against")
    assert _read_within(candidates[0]) in ("not_regular", "unreadable")


def test_socket_is_refused(tmp_path, monkeypatch):
    import socket

    try:
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    except OSError as exc:
        # Some sandboxes deny AF_UNIX socket creation outright. That is an
        # environment limit, not a contract result -- skip rather than turn it
        # into a red test that says nothing about the reader.
        pytest.skip(f"cannot create an AF_UNIX socket here: {exc}")
    # sun_path holds 108 bytes, and tmp_path under a deep --basetemp is longer
    # than that, which used to fail bind() before the reader was ever asked.
    # Binding a relative name from inside tmp_path keeps the address short at
    # any depth. The socket exists before the reader looks, so there is no race.
    monkeypatch.chdir(tmp_path)
    sock_path = tmp_path / "status"
    try:
        server.bind("status")
        assert sock_path.is_socket()
        # open(2) on a UNIX-domain socket fails with ENXIO, which the reader
        # reports as unreadable: never fstat'd, never read, never parsed.
        assert _read_within(sock_path) == "unreadable"
        effective = status.resolve(sock_path, tmp_path / "p", BOOT_A)
        assert effective.state == status.UNKNOWN
        assert "volatile:unreadable" in effective.notes
    finally:
        server.close()


def test_symlink_is_still_refused_after_the_p3_fix(tmp_path):
    real = tmp_path / "real"
    real.write_text(_record_text(STATE="ready"))
    link = tmp_path / "status"
    link.symlink_to(real)
    assert _read_within(link) == "symlink"


def test_regular_file_still_reads_after_the_p3_fix(tmp_path):
    good = tmp_path / "status"
    good.write_text(_record_text(STATE="waiting", REASON="network_unavailable"))
    assert _read_within(good) == "RECORD"


def test_non_regular_paths_resolve_to_unknown_never_ready(tmp_path):
    """The contract-level consequence: a refused path is never health."""
    fifo = tmp_path / "v"
    os.mkfifo(fifo)
    target = tmp_path / "p"
    target.mkdir()
    effective = status.resolve(fifo, target, BOOT_A)
    assert effective.state == status.UNKNOWN
    assert not effective.is_ready
    assert "volatile:not_regular" in effective.notes
    assert "persistent:not_regular" in effective.notes


# ── W-1: publication means the destination path itself ─────────


def test_directory_destination_is_refused_not_absorbed(tmp_path):
    """The defect: `mv -f tmp somedir` moved the temporary inside and exited 0,
    so the writer reported success while publishing nothing."""
    target = tmp_path / "status"
    target.mkdir()
    assert _write(target, **BASE) == 3
    assert list(target.iterdir()) == [], "nothing may be absorbed into the directory"
    assert _temporaries(tmp_path) == []


def test_symlink_destination_is_refused_and_victim_untouched(tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("untouched")
    link = tmp_path / "status"
    link.symlink_to(victim)
    assert _write(link, **BASE) == 3
    assert victim.read_text() == "untouched"
    assert link.is_symlink()
    assert _temporaries(tmp_path) == []


def test_regular_file_destination_is_replaced_in_place(tmp_path):
    target = tmp_path / "status"
    target.write_text("old content")
    assert _write(target, **BASE) == 0
    assert target.is_file() and not target.is_symlink()
    assert status.parse(target.read_text()).state == "preparing"
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    assert _temporaries(tmp_path) == []


def test_absent_destination_is_created(tmp_path):
    target = tmp_path / "status"
    assert not target.exists()
    assert _write(target, **BASE) == 0
    assert target.is_file()
    assert _temporaries(tmp_path) == []


def test_failed_publication_leaves_no_false_success_and_no_temporary(tmp_path):
    target = tmp_path / "status"
    target.mkdir()
    rc = _write(target, **BASE)
    assert rc != 0, "a refused publication must never report success"
    assert rc == 3
    assert _temporaries(tmp_path) == []
    assert list(target.iterdir()) == []


def test_publish_reports_failure_when_the_volatile_destination_is_a_directory(tmp_path):
    volatile = tmp_path / "run" / "status"
    volatile.parent.mkdir()
    volatile.mkdir()
    persistent = tmp_path / "lib" / "status"
    persistent.parent.mkdir()
    assert _publish(volatile, persistent, **BASE) == 3
    assert not persistent.exists(), "a failed volatile write must not publish persistent"


# ── P-1: DETAIL is ASCII-only machine diagnostic text ──────────
#
# Ratified: DETAIL is low-level diagnostic text, never localized user-facing
# copy. Human-readable localization is derived from STATE/REASON by
# presentation layers. Both implementations must refuse non-ASCII identically.

_ASCII_DETAIL = [
    "storage size mismatch",
    "root filesystem did not grow into its partition",
    "Groesse mismatch",              # deliberate ASCII transliteration
    "attempt 14/120",
    "df: 3.2G avail, 4.1G required",
]

_NON_ASCII_DETAIL = [
    "Größe",
    "Größe mismatch",
    "🌱",
    "é",                        # combining acute
    "non breaking",              # non-breaking space
    "—",                              # em dash
    "日本",
    "café",
]


@pytest.mark.parametrize("detail", _ASCII_DETAIL)
def test_ascii_detail_is_accepted_by_both(tmp_path, detail):
    assert status.valid_field("DETAIL", detail)
    assert _bash_valid_field("DETAIL", detail)
    path = tmp_path / detail[:8].replace("/", "_").replace(" ", "_")
    path.parent.mkdir(parents=True, exist_ok=True)
    assert _write(path, **BASE, DETAIL=detail) == 0
    assert status.parse(path.read_text()).detail == detail


@pytest.mark.parametrize("detail", _NON_ASCII_DETAIL)
def test_non_ascii_detail_is_refused_by_both(tmp_path, detail):
    assert not status.valid_field("DETAIL", detail), "python accepted non-ASCII"
    assert not _bash_valid_field("DETAIL", detail), "bash accepted non-ASCII"
    target = tmp_path / "status"
    assert _write(target, **BASE, DETAIL=detail) == 2
    assert not target.exists()


def test_non_ascii_is_refused_in_every_field_not_only_detail():
    for key in status.REQUIRED_KEYS + status.OPTIONAL_KEYS:
        assert not status.valid_field(key, "Größe")
        assert not _bash_valid_field(key, "Größe")


def test_non_ascii_record_on_disk_is_refused_by_the_parser():
    with pytest.raises(status.StatusError) as exc:
        status.parse(_record_text(DETAIL="Größe"))
    assert exc.value.code == "invalid_value"


# ── P-2: timestamp years 0001..9999 ────────────────────────────


@pytest.mark.parametrize(
    "stamp,valid",
    [
        ("0000-01-01T00:00:00Z", False),
        ("0001-01-01T00:00:00Z", True),
        ("9999-12-31T23:59:59Z", True),
        ("2026-09-12T00:00:00Z", True),
        ("2026-02-30T00:00:00Z", False),
        ("2026-13-01T00:00:00Z", False),
    ],
)
@pytest.mark.parametrize("key", ["UPDATED_UTC", "SINCE_UTC"])
def test_timestamp_year_range_agrees_across_implementations(key, stamp, valid):
    assert status.valid_field(key, stamp) is valid
    assert _bash_valid_field(key, stamp) is valid


def test_year_zero_is_refused_by_the_writer(tmp_path):
    target = tmp_path / "status"
    assert _write(target, **{**BASE, "UPDATED_UTC": "0000-01-01T00:00:00Z"}) == 2
    assert not target.exists()


# ── The library keeps its hands off the real appliance ─────────


def test_library_never_creates_canonical_system_paths(tmp_path):
    """The suite exercises the writer many times. None of it may land on the
    real appliance paths, on a developer laptop or in CI."""
    for real in (status.VOLATILE_DIR, status.PERSISTENT_DIR):
        if os.path.exists(real):
            pytest.skip(f"{real} already exists on this host; cannot attribute it")
    _write(tmp_path / "status", **BASE)
    status.resolve(tmp_path / "v", tmp_path / "p", BOOT_A)
    assert not os.path.exists(status.VOLATILE_DIR)
    assert not os.path.exists(status.PERSISTENT_DIR)


def test_no_shell_sourcing_or_eval_in_the_writer():
    """A status file is data. It must not be able to run a command."""
    body = LIB.read_text()
    for forbidden in ("eval ", "\nsource ", ". \"$", "$(<"):
        assert forbidden not in body, f"{forbidden!r} in the status writer"


# ── D4.2 convergence integration ───────────────────────────────
#
# The builder installs the D4.0 reader and byte-identical writer library.
# Only the real convergence worker sources and calls the writer. install.sh
# and the read-only bootstrap service retain no publication authority.

_ACCEPTED_PATHS = ("scripts/appliance/firstboot", "install.sh")
STAGES_SH = REPO_ROOT / "scripts" / "appliance" / "stages.sh"
_WRITER_MARKERS = (
    "ng_status_",
    "nodegarden-appliance-status",
    "/run/nodegarden-appliance",
)
_STATUS_MARKERS = ("appliance/status", *_WRITER_MARKERS)
# The status directory as a path segment, however the path around it is
# spelled: with a continuation (status/...) or as the final segment (.../status).
_STATUS_SUBPATH = re.compile(r"(?<![\w.-])status/")
_STATUS_DIR_END = re.compile(r"/status(?![\w./-])")
_READER = "status/status.py"
# The in-image library the reader is installed under, as stage 89.5 and the
# prepared-not-installed assertions spell it.
_IN_IMAGE_STATUS_PARENTS = ("${library_root}", "/usr/lib/nodegarden-appliance")
# lib.sh files each side legitimately names. The builder: its own helpers, and
# the payload library it installs as the convergence runtime's lib.sh. The
# convergence worker: that installed payload library, and nothing else.
_LIB_SH = re.compile(r"([^/\s\"']*)/lib\.sh")
_BUILDER_LIB_PARENTS = ("payload", "deps", "${runtime_root}", "status")
_CONVERGENCE_LIB_PARENTS = ("payload", "${RUNTIME_ROOT}")
_APPLIANCE_DIR = re.compile(r"(?<!\w)\$\{?APPLIANCE_DIR\b")
_APPLIANCE_DIR_LITERAL = re.compile(r'"\$\{APPLIANCE_DIR\}/([A-Za-z][\w./-]*)"(?![\w"\'$])')
_APPLIANCE_DIR_DEPS_ARG = re.compile(r'deps_\w+ "\$APPLIANCE_DIR"')


def _uncommented(body: str) -> str:
    """Full-line comments removed: the builder says in prose that the writer
    is not installed, and naming it there is not installing it."""
    return "\n".join(l for l in body.splitlines() if not l.lstrip().startswith("#"))


def _writer_violations(body: str) -> list[str]:
    return [f"writer marker {m!r}" for m in _WRITER_MARKERS if m in body]


def _reader_only_violations(body: str) -> list[str]:
    """The builder may reach the status directory only for canonical D4.0
    status.py and lib.sh files."""
    code = _uncommented(body)
    found = []
    if ')/status/lib.sh' in code:
        found.append("script-relative status writer source")
    # 1. Every status/ continuation is one of the two canonical files, whole.
    for m in _STATUS_SUBPATH.finditer(code):
        if not re.match(r"status/(status\.py|lib\.sh)(?![\w./-])", code[m.start():]):
            found.append(f"status/ continues to an unauthorized file: {code[m.start():m.start() + 40]!r}")
    # 2. The bare status directory is only ever the in-image destination, never
    #    a source handle that could be copied whole or joined with lib.sh.
    for m in _STATUS_DIR_END.finditer(code):
        if not code[:m.start()].endswith(_IN_IMAGE_STATUS_PARENTS):
            found.append(f"bare status directory outside the image library: {code[max(0, m.start() - 40):m.end()]!r}")
    # 3. Every lib.sh has a known parent directory, not a variable, split
    #    string or expansion that could resolve to status/.
    found += [f"lib.sh under an unknown parent {p!r}"
              for p in _unknown_lib_parents(code, _BUILDER_LIB_PARENTS)]
    # 4. The source tree is only ever named as one literal path, so the status
    #    directory cannot be reached through an alias or a spliced string.
    covered = {m.end() - len('$APPLIANCE_DIR"') for m in _APPLIANCE_DIR_DEPS_ARG.finditer(code)}
    for m in _APPLIANCE_DIR_LITERAL.finditer(code):
        covered.add(m.start() + 1)  # past the opening quote, where the $ is
        if m.group(1).split("/")[0] == "status" and m.group(1) not in (_READER, "status/lib.sh"):
            found.append(f"source status path outside D4.0: {m.group(1)!r}")
    for m in _APPLIANCE_DIR.finditer(code):
        if m.start() not in covered:
            found.append(f"non-literal APPLIANCE_DIR use: {code[m.start():m.start() + 40]!r}")
    return found


def _unknown_lib_parents(body: str, allowed: tuple[str, ...]) -> list[str]:
    """Parent segments of every lib.sh not in `allowed`. A variable, a split
    string or an expansion in front of lib.sh is unknown, so a composed path
    to status/lib.sh cannot pass as some other library."""
    return [m.group(1) for m in _LIB_SH.finditer(body) if m.group(1) not in allowed]


def test_only_convergence_uses_the_status_primitive_on_the_accepted_path():
    firstboot = REPO_ROOT / "scripts" / "appliance" / "firstboot"
    files = sorted(p for p in firstboot.iterdir() if p.is_file())
    files += [REPO_ROOT / "install.sh"]
    assert firstboot / "nodegarden-appliance-converge" in files
    converge = (firstboot / "nodegarden-appliance-converge").read_text()
    assert 'STATUS_LIB="${NODEGARDEN_APPLIANCE_STATUS_LIB:-/usr/lib/nodegarden-appliance/status/lib.sh}"' in converge
    assert "source \"$STATUS_LIB\"" in converge
    assert "ng_status_publish" in converge
    for path in files:
        if path.name == "nodegarden-appliance-converge":
            continue
        body = path.read_text(encoding="utf-8", errors="replace")
        assert _accepted_path_findings(body) == [], path.relative_to(REPO_ROOT)


def test_the_builder_installs_exact_reader_and_writer_without_publication_authority():
    body = STAGES_SH.read_text(encoding="utf-8", errors="replace")
    assert _writer_violations(body) == []
    assert _reader_only_violations(body) == []
    code = _uncommented(body)
    # Both canonical files are installed exactly once; the builder never calls
    # the writer or creates either runtime tier.
    assert code.count('"${APPLIANCE_DIR}/status/status.py"') == 1
    assert code.count('"${library_root}/status/status.py"') == 1
    assert code.count('"${APPLIANCE_DIR}/status/lib.sh"') == 1
    assert code.count('"${library_root}/status/lib.sh"') == 1
    assert "ng_status_publish" not in code
    assert 'mkdir -p "${ROOT_MNT}/run/nodegarden-appliance"' not in code


# Each is a way to reach D4.0's writer from the builder that a literal
# "status/lib.sh" check does not see. The guard must name every one.
_WRITER_BYPASSES = {
    "split-string": 'install -m 0644 "${APPLIANCE_DIR}/sta""tus/lib.sh" "${runtime_root}/writer.sh"',
    "split-basename": 'install -m 0644 "${APPLIANCE_DIR}/status/"lib.sh "${runtime_root}/writer.sh"',
    "directory-alias": 'local writer_dir="${APPLIANCE_DIR}/status"\n'
                       'install -m 0644 "${writer_dir}/lib.sh" "${runtime_root}/writer.sh"',
    "reader-dirname": 'install -m 0644 "${status_source%/*}/lib.sh" "${runtime_root}/writer.sh"',
    "unbraced-root": 'install -m 0644 "$APPLIANCE_DIR"/status/lib.sh "${runtime_root}/writer.sh"',
    "root-alias": 'local tree="${APPLIANCE_DIR}"\ninstall -m 0644 "${tree}/status/lib.sh" "${runtime_root}/w.sh"',
    "whole-directory": 'cp -r "${APPLIANCE_DIR}/status" "${library_root}/"',
    "directory-contents": 'cp -r "${APPLIANCE_DIR}/status/." "${library_root}/status/"',
    "glob": 'install -m 0644 "${APPLIANCE_DIR}"/status/* "${library_root}/status/"',
    "script-relative": 'install -m 0644 "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/status/lib.sh" '
                       '"${runtime_root}/writer.sh"',
}
_PUBLICATION_ATTEMPTS = {
    "helper": 'ng_status_publish ready',
    "tier-name": 'install -m 0644 x "${library_root}/nodegarden-appliance-status"',
    "runtime-record": 'mkdir -p "${ROOT_MNT}/run/nodegarden-appliance"',
}


def _with_stage_line(line: str) -> str:
    body = STAGES_SH.read_text(encoding="utf-8", errors="replace")
    anchor = '  install -o 0 -g 0 -m 0644 "$status_source" "${library_root}/status/status.py"\n'
    assert body.count(anchor) == 1
    return body.replace(anchor, anchor + line + "\n")


@pytest.mark.parametrize("bypass", list(_WRITER_BYPASSES))
def test_the_reader_only_guard_rejects_a_composed_writer_install(bypass):
    assert _reader_only_violations(_with_stage_line(_WRITER_BYPASSES[bypass])), bypass


@pytest.mark.parametrize("attempt", list(_PUBLICATION_ATTEMPTS))
def test_the_builder_guard_rejects_status_publication(attempt):
    assert _writer_violations(_with_stage_line(_PUBLICATION_ATTEMPTS[attempt])), attempt


def test_the_status_file_guard_accepts_only_the_canonical_pair():
    assert _reader_only_violations(STAGES_SH.read_text()) == []
    again = 'install -m 0644 "${APPLIANCE_DIR}/status/status.py" "${library_root}/status/status.py"'
    assert _reader_only_violations(_with_stage_line(again)) == []


def test_the_first_boot_stage_lands_source_identical_reader_and_writer(tmp_path: Path):
    real_install = shutil.which("install")
    host_sysusers = shutil.which("systemd-sysusers")
    if real_install is None or shutil.which("bash") is None or host_sysusers is None:
        pytest.skip("bash, GNU install and systemd-sysusers are required to run the stage")
    shim = tmp_path / "bin"
    shim.mkdir()
    # Root ownership is for the privileged build; an unprivileged test drops
    # -o/-g and keeps everything else install was asked to do.
    (shim / "install").write_text(
        "#!/usr/bin/env bash\nargs=()\n"
        'while [ $# -gt 0 ]; do case "$1" in -o|-g) shift 2 ;; *) args+=("$1"); shift ;; esac; done\n'
        f'exec {shlex.quote(real_install)} "${{args[@]}}"\n'
    )
    (shim / "install").chmod(0o755)
    root, boot = tmp_path / "root", tmp_path / "boot"
    root.mkdir()
    boot.mkdir()
    (root / "etc").mkdir()
    (root / "etc/passwd").write_text("root:x:0:0:root:/root:/bin/bash\n")
    (root / "etc/group").write_text("root:x:0:\n")
    # The base image's NetworkManager keyfile directory, which the stage requires
    # and makes root-only but never creates (stages.sh). This fixture models an
    # existing Raspberry Pi OS directory as upstream ships it (0755); refusing a
    # missing, symlinked or non-directory one stays the job of
    # test_appliance_firstboot.py::test_d4_5_2a_3_refuses_a_base_without_a_real_connections_directory.
    connections = root / "etc/NetworkManager/system-connections"
    connections.mkdir(parents=True)
    connections.chmod(0o755)
    chroot_log = tmp_path / "appliance-chroot.log"
    script = (
        f"source {shlex.quote(str(REPO_ROOT / 'scripts/appliance/lib.sh'))}\n"
        f"source {shlex.quote(str(STAGES_SH))}\n"
        "appliance_chroot() {\n"
        f"  printf '%s\\n' \"$@\" >> {shlex.quote(str(chroot_log))}\n"
        "  [ \"$#\" -eq 2 ] || return 97\n"
        "  [ \"$1\" = /usr/bin/systemd-sysusers ] || return 98\n"
        "  case \"$2\" in\n"
        "    /usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf) ;;\n"
        "    /usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf) ;;\n"
        "    *) return 99 ;;\n"
        "  esac\n"
        "  config=\"${ROOT_MNT}$2\"\n"
        "  [ -f \"$config\" ] && [ ! -L \"$config\" ] || return 96\n"
        f"  {shlex.quote(host_sysusers)} --root=\"$ROOT_MNT\" \"$config\"\n"
        "}\n"
        f"ROOT_MNT={shlex.quote(str(root))}\nBOOT_MNT={shlex.quote(str(boot))}\n"
        "FIRSTBOOT=1\nPAYLOAD_STAGED=yes\nstage_install_firstboot\n"
    )
    env = {**os.environ, "PATH": f"{shim}{os.pathsep}{os.environ.get('PATH', '')}"}
    result = subprocess.run(["bash", "-c", script], text=True, capture_output=True, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    # D4.4.2.1 adds the retry bridge account: one named config per call.
    assert chroot_log.read_text().splitlines() == [
        "/usr/bin/systemd-sysusers",
        "/usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf",
        "/usr/bin/systemd-sysusers",
        "/usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf",
    ]

    library = root / "usr/lib/nodegarden-appliance/status"
    installed = sorted(p.name for p in library.iterdir())
    assert installed == ["lib.sh", "status.py"]
    assert (library / "status.py").read_bytes() == (STATUS_DIR / "status.py").read_bytes()
    writer = LIB.read_bytes()
    assert (library / "lib.sh").read_bytes() == writer
    writer_copies = [
        p.relative_to(root) for p in root.rglob("*")
        if p.is_file() and not p.is_symlink() and p.read_bytes() == writer
    ]
    assert writer_copies == [Path("usr/lib/nodegarden-appliance/status/lib.sh")]
    assert not os.path.lexists(root / "run")
    assert not os.path.lexists(root / "var/lib/nodegarden-appliance")
    # The modelled directory was used in place: made root-only, still empty.
    assert connections.is_dir() and not connections.is_symlink()
    assert stat.S_IMODE(connections.lstat().st_mode) == 0o700
    assert list(connections.iterdir()) == []


def _accepted_path_findings(body: str) -> list[str]:
    """The convergence worker and install.sh: no status marker, no status
    directory in any spelling, no lib.sh but the payload library."""
    found = [f"marker {m!r}" for m in _STATUS_MARKERS if m in body]
    found += [f"status directory {p.pattern!r}" for p in (_STATUS_SUBPATH, _STATUS_DIR_END) if p.search(body)]
    found += [f"lib.sh under an unknown parent {p!r}"
              for p in _unknown_lib_parents(body, _CONVERGENCE_LIB_PARENTS)]
    return found


# The reader is D4.1b's for the bootstrap service only; the rest is D4.2's.
_CONVERGENCE_BYPASSES = {
    "reader": "python3 /usr/lib/nodegarden-appliance/status/status.py",
    "composed-writer": 'source "${RUNTIME_ROOT}/status/lib.sh"',
    "split-writer": 'source "${RUNTIME_ROOT}/sta""tus/lib.sh"',
    "helper": "ng_status_publish ready",
    "runtime-record": "printf ready > /run/nodegarden-appliance/status",
}


@pytest.mark.parametrize("path", ["install.sh"])
@pytest.mark.parametrize("bypass", list(_CONVERGENCE_BYPASSES))
def test_the_accepted_path_guard_rejects_status_use(path, bypass):
    body = (REPO_ROOT / path).read_text(encoding="utf-8", errors="replace")
    assert _accepted_path_findings(body) == []
    assert _accepted_path_findings(body + "\n" + _CONVERGENCE_BYPASSES[bypass] + "\n"), bypass


def test_converge_has_one_guarded_finalizer_and_no_independent_writer_unit():
    body = (REPO_ROOT / "scripts/appliance/firstboot/nodegarden-appliance-converge").read_text()
    assert body.count("trap exit_finalizer EXIT") == 1
    assert body.count("finalize_nominal()") == 1
    firstboot = REPO_ROOT / "scripts/appliance/firstboot"
    assert not any("status" in path.name for path in firstboot.glob("*.service"))
    assert not any("status" in path.name for path in firstboot.glob("*.timer"))
