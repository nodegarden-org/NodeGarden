"""D4.5.1c — HUB provisioning-seed provenance and guarded correction.

HUB_ADDRESS is the persisted node-provisioning seed: the address baked into
every node's factory NVS at flash time. It is NOT current LAN truth, which is
boot-scoped and owned by D4.5.1b. The seed goes stale when DHCP moves the
appliance, and every node flashed afterwards is mis-provisioned.

Correcting it automatically is only safe if NodeGarden can tell its own value
from one a human chose. The invariant under test is absolute:

    an operator who edits .env with an editor, knowing nothing about the
    provenance record, must never have that edit silently overwritten.

A mode flag alone cannot deliver that — the operator does not know to change
it. So the record binds an explicit mode AND the last value NodeGarden
actually wrote, which makes the mechanism self-arming: any edit makes .env
disagree with the record, and disagreement means operator-owned.

These drive the shipped install.sh functions directly. `ip` is the only thing
faked; candidate enumeration is the real D4.5.1 primitive, so the ng-*
exclusion is inherited rather than restated.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALLER = REPO_ROOT / "install.sh"

SEED = "192.168.4.31"
SEED_URL = f"http://{SEED}:80"
MOVED = "192.168.9.77"
MOVED_URL = f"http://{MOVED}:80"
STAMP = "2026-10-01T10:00:00Z"

ONE_LAN = f"2: eth0    inet {MOVED}/24 scope global eth0\n"
SEED_LAN = f"2: eth0    inet {SEED}/24 scope global eth0\n"
TWO_LAN = ONE_LAN + "3: wlan0    inet 192.168.8.192/24 scope global wlan0\n"
SETUP_ONLY = "9: ng-setup0 inet 10.42.0.1/24 scope global ng-setup0\n"

PROVENANCE = ".hub-seed-provenance"


def _record(**over: str) -> str:
    values = {
        "schema": "nodegarden-hub-seed-provenance/1",
        "mode": "auto",
        "mode_source": "installer_derived",
        "managed_address": SEED,
        "managed_base_url": SEED_URL,
        "managed_base_url_derived": "true",
        "managed_http_port": "80",
        "managed_utc": STAMP,
        "pending_address": "",
        "pending_base_url": "",
        "pending_utc": "",
    }
    values.update(over)
    return "# test record\n" + "".join(f"{k}={v}\n" for k, v in values.items())


class Appliance:
    """One $BASE with a .env, an optional provenance record and a fake `ip`."""

    def __init__(self, tmp_path: Path):
        self.base = tmp_path / "base"
        self.base.mkdir()
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.addr = tmp_path / "ip-addr"
        self.route = tmp_path / "ip-route"
        self.addr.write_text(ONE_LAN)
        self.route.write_text("")
        ip = self.bin / "ip"
        ip.write_text(
            "#!/usr/bin/env bash\ncase \"$*\" in\n"
            '  "-o -4 addr show scope global") cat "$FAKE_IP_ADDR" ;;\n'
            '  "-4 route show default") cat "$FAKE_IP_ROUTE" ;;\nesac\n'
        )
        ip.chmod(0o755)
        self.env_path = self.base / ".env"
        self.env(HUB_ADDRESS=SEED, HUB_BASE_URL=SEED_URL)

    def env(self, **values: str) -> None:
        body = "".join(f'{k}="{v}"\n' for k, v in values.items())
        self.env_path.write_text(body + "CUSTOM_SETTING=keep-me\n")

    def env_raw(self, text: str) -> None:
        self.env_path.write_text(text)

    def provenance(self, **over: str) -> None:
        (self.base / PROVENANCE).write_text(_record(**over))

    def provenance_raw(self, text: str) -> None:
        (self.base / PROVENANCE).write_text(text)

    def lan(self, addresses: str, routes: str = "") -> None:
        self.addr.write_text(addresses)
        self.route.write_text(routes)

    def run(self, body: str, *, check: bool = True) -> subprocess.CompletedProcess:
        script = (
            f"set -euo pipefail\n"
            f"source {shlex.quote(str(INSTALLER))} >/dev/null\n"
            f"BASE={shlex.quote(str(self.base))}\n{body}\n"
        )
        env = dict(os.environ)
        env.update({
            "PATH": f"{self.bin}:{env['PATH']}",
            "FAKE_IP_ADDR": str(self.addr),
            "FAKE_IP_ROUTE": str(self.route),
        })
        return subprocess.run(
            ["bash", "-c", script], text=True, capture_output=True,
            check=check, env=env,
        )

    def correct(self) -> str:
        out = self.run(
            f'maybe_correct_hub_seed {shlex.quote(str(self.env_path))} || true'
        )
        return out.stdout.strip()

    def read_env(self, key: str) -> str:
        for line in self.env_path.read_text().splitlines():
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip('"')
        return ""

    def read_provenance(self) -> dict[str, str]:
        path = self.base / PROVENANCE
        if not path.exists():
            return {}
        return dict(
            line.split("=", 1)
            for line in path.read_text().splitlines()
            if line and not line.startswith("#")
        )


@pytest.fixture
def appliance(tmp_path: Path) -> Appliance:
    return Appliance(tmp_path)


# ── Fresh install: what provenance gets created ────────────────

@pytest.mark.parametrize("origin_args,expected_mode,expected_source", [
    # override_set previous resolved non_interactive
    (("1", "", SEED, "1"), "pinned", "explicit_override"),
    (("0", "", SEED, "1"), "auto", "installer_derived"),
    (("0", SEED, SEED, "1"), None, None),          # preserved: records nothing
    (("0", "", SEED, "0"), "pinned", "explicit_override"),  # interactive
])
def test_origin_classification_decides_mode(
    appliance, origin_args, expected_mode, expected_source
):
    """Only an address the installer derived unattended may become auto."""
    (appliance.base / PROVENANCE).unlink(missing_ok=True)
    args = " ".join(shlex.quote(a) for a in origin_args)
    result = appliance.run(f"""
NG_HUB_ADDRESS_ORIGIN="$(classify_hub_address_origin {args})"
NG_HUB_BASE_URL_ORIGIN=derived
record_hub_seed_provenance {SEED} {SEED_URL} 80
printf 'origin=%s\\n' "$NG_HUB_ADDRESS_ORIGIN"
""")
    assert "origin=" in result.stdout
    record = appliance.read_provenance()
    if expected_mode is None:
        assert record == {}, "a preserved legacy seed must record nothing"
    else:
        assert record["mode"] == expected_mode
        assert record["mode_source"] == expected_source
        assert record["managed_address"] == SEED


def test_explicit_base_url_with_derived_address_is_pinned(appliance):
    """An explicit URL is operator intent even when the address was derived."""
    (appliance.base / PROVENANCE).unlink(missing_ok=True)
    appliance.run(f"""
NG_HUB_ADDRESS_ORIGIN=derived
NG_HUB_BASE_URL_ORIGIN=override
record_hub_seed_provenance {SEED} https://garden.example 80
""")
    record = appliance.read_provenance()
    assert record["mode"] == "pinned"
    assert record["managed_base_url_derived"] == "false"


def test_derived_record_marks_the_url_as_derived(appliance):
    (appliance.base / PROVENANCE).unlink(missing_ok=True)
    appliance.run(f"""
NG_HUB_ADDRESS_ORIGIN=derived
NG_HUB_BASE_URL_ORIGIN=derived
record_hub_seed_provenance {SEED} {SEED_URL} 80
""")
    record = appliance.read_provenance()
    assert (record["mode"], record["managed_base_url_derived"]) == ("auto", "true")
    assert record["pending_address"] == ""


def test_provenance_file_is_private_and_root_shaped(appliance):
    (appliance.base / PROVENANCE).unlink(missing_ok=True)
    appliance.run(f"""
NG_HUB_ADDRESS_ORIGIN=derived
NG_HUB_BASE_URL_ORIGIN=derived
record_hub_seed_provenance {SEED} {SEED_URL} 80
""")
    mode = (appliance.base / PROVENANCE).stat().st_mode & 0o777
    assert mode == 0o600, "provenance must not be readable by the service account"


# ── Installer re-run over an existing seed ─────────────────────
# A re-run keeps HUB_ADDRESS (`preserved`) but may still change the URL: a new
# HTTP_PORT re-derives it, an explicit HUB_BASE_URL overrides it. The record
# must then describe what is actually in .env, or a later correction strands
# the URL on a dead address (re-derived) or ignores operator intent (override).
#
# These run the REAL resolution block out of install.sh's main flow, byte for
# byte, rather than a copy of it: resolve_hub_address, resolve_hub_base_url
# and both origin classifiers, in the order the installer uses them.

_RESOLUTION_START = 'PRE_EXISTING_HUB_ADDRESS="$(read_env_value'
_RESOLUTION_END = '"$FORCE_DERIVE_HUB_URL" "$PRE_EXISTING_HUB_BASE_URL")"'
_RECORD_CALL = (
    'record_hub_seed_provenance "$HUB_ADDRESS_VALUE" "$HUB_BASE_URL_VALUE" "$HTTP_PORT_VALUE"'
)


def _main_flow_resolution() -> str:
    source = INSTALLER.read_text()
    start = source.index(_RESOLUTION_START)
    end = source.index(_RESOLUTION_END, start) + len(_RESOLUTION_END)
    return source[start:end]


def _rerun(appliance: Appliance, *, http_port: str = "80",
           http_port_set: bool = False, base_url: str | None = None) -> str:
    """One installer re-run's seed handling: real resolution, then the .env
    seed lines, then the real provenance record call."""
    body = f"""
NON_INTERACTIVE=1
WAIT_FOR_NETWORK=0
HUB_ADDRESS_INPUT_SET=0; HUB_ADDRESS_INPUT=""
HTTP_PORT_INPUT_SET={1 if http_port_set else 0}
HTTP_PORT_VALUE={shlex.quote(http_port)}
HUB_BASE_URL_INPUT_SET={0 if base_url is None else 1}
HUB_BASE_URL_INPUT={shlex.quote(base_url or "")}
{_main_flow_resolution()}
rewrite_env_hub_seed "$BASE/.env" "$HUB_ADDRESS_VALUE" "$HUB_BASE_URL_VALUE"
{_RECORD_CALL}
printf 'origins=%s/%s\\n' "$NG_HUB_ADDRESS_ORIGIN" "$NG_HUB_BASE_URL_ORIGIN"
"""
    return appliance.run(body).stdout.strip()


def test_rerun_harness_matches_the_installer_main_flow():
    """The harness is only honest while install.sh still makes this call."""
    assert _RECORD_CALL in INSTALLER.read_text()


def test_rerun_with_changed_port_refreshes_an_owned_derived_url(appliance):
    """Audit M1-A: the URL must move with the seed after HTTP_PORT changes."""
    appliance.provenance()
    assert _rerun(appliance, http_port="8080", http_port_set=True) == "origins=preserved/derived"
    assert appliance.read_env("HUB_BASE_URL") == f"http://{SEED}:8080"
    record = appliance.read_provenance()
    assert record["mode"] == "auto"
    assert record["mode_source"] == "installer_derived"
    assert record["managed_address"] == SEED
    assert record["managed_base_url"] == f"http://{SEED}:8080"
    assert record["managed_base_url_derived"] == "true"
    assert record["managed_http_port"] == "8080"
    assert record["pending_address"] == ""
    # Then DHCP moves the appliance: address AND URL both follow.
    assert appliance.correct() == f"corrected {MOVED}"
    assert appliance.read_env("HUB_ADDRESS") == MOVED
    assert appliance.read_env("HUB_BASE_URL") == f"http://{MOVED}:8080"


def test_rerun_with_explicit_url_pins_an_owned_seed(appliance):
    """Audit M1-B: explicit HUB_BASE_URL is operator intent on a re-run too."""
    appliance.provenance()
    assert _rerun(appliance, base_url="https://garden.example") == "origins=preserved/override"
    record = appliance.read_provenance()
    assert record["mode"] == "pinned"
    assert record["mode_source"] == "explicit_override"
    assert record["managed_address"] == SEED
    assert record["managed_base_url"] == "https://garden.example"
    assert record["managed_base_url_derived"] == "false"
    assert record["pending_address"] == ""
    # Then the LAN moves: a pinned seed is never auto-corrected.
    assert appliance.correct() == "skipped mode_pinned"
    assert appliance.read_env("HUB_ADDRESS") == SEED
    assert appliance.read_env("HUB_BASE_URL") == "https://garden.example"


def test_rerun_with_preserved_url_leaves_provenance_untouched(appliance):
    appliance.provenance()
    before = (appliance.base / PROVENANCE).read_bytes()
    assert _rerun(appliance) == "origins=preserved/preserved"
    assert (appliance.base / PROVENANCE).read_bytes() == before


def test_rerun_keeps_a_pinned_seed_pinned_when_the_url_is_re_derived(appliance):
    """Refreshing our own derived metadata never infers new intent."""
    appliance.provenance(mode="pinned", mode_source="explicit_override")
    _rerun(appliance, http_port="8080", http_port_set=True)
    record = appliance.read_provenance()
    assert (record["mode"], record["mode_source"]) == ("pinned", "explicit_override")
    assert record["managed_base_url"] == f"http://{SEED}:8080"
    assert record["managed_http_port"] == "8080"
    assert appliance.correct() == "skipped mode_pinned"
    assert appliance.read_env("HUB_ADDRESS") == SEED


def test_rerun_without_provenance_gains_no_ownership(appliance):
    """A legacy seed stays operator-owned whatever the re-run does to the URL."""
    (appliance.base / PROVENANCE).unlink(missing_ok=True)
    _rerun(appliance, http_port="8080", http_port_set=True)
    assert not (appliance.base / PROVENANCE).exists()
    _rerun(appliance, base_url="https://garden.example")
    assert not (appliance.base / PROVENANCE).exists()


@pytest.mark.parametrize("kwargs", [
    {"http_port": "8080", "http_port_set": True},
    {"base_url": "https://garden.example"},
], ids=["re-derived-url", "explicit-url"])
def test_rerun_over_unprovable_ownership_never_mutates_provenance(appliance, kwargs):
    """Malformed record, operator-edited address, unresolved journal: the
    re-run must leave the record byte-identical in every case."""
    cases = [
        ("malformed", lambda: appliance.provenance_raw(_record() + "extra_key=1\n")),
        ("operator-edit", lambda: (
            appliance.provenance(),
            appliance.env(HUB_ADDRESS="10.0.0.9", HUB_BASE_URL="http://10.0.0.9:80"),
        )),
        ("pending-journal", lambda: appliance.provenance(
            pending_address=MOVED, pending_base_url=MOVED_URL, pending_utc=STAMP,
        )),
    ]
    for name, arrange in cases:
        appliance.env(HUB_ADDRESS=SEED, HUB_BASE_URL=SEED_URL)
        arrange()
        before = (appliance.base / PROVENANCE).read_bytes()
        _rerun(appliance, **kwargs)
        assert (appliance.base / PROVENANCE).read_bytes() == before, name


# ── Correction: the six preconditions ──────────────────────────

def test_correction_moves_a_dead_seed_to_the_sole_candidate(appliance):
    appliance.provenance()
    assert appliance.correct() == f"corrected {MOVED}"
    assert appliance.read_env("HUB_ADDRESS") == MOVED
    assert appliance.read_env("HUB_BASE_URL") == MOVED_URL
    assert appliance.read_env("CUSTOM_SETTING") == "keep-me"
    record = appliance.read_provenance()
    assert record["managed_address"] == MOVED
    assert record["managed_base_url"] == MOVED_URL
    assert record["mode"] == "auto"
    assert record["pending_address"] == ""


def test_seed_still_present_is_not_corrected(appliance):
    appliance.provenance()
    appliance.lan(SEED_LAN)
    assert appliance.correct() == "skipped seed_still_present"
    assert appliance.read_env("HUB_ADDRESS") == SEED


def test_zero_candidates_is_not_corrected(appliance):
    appliance.provenance()
    appliance.lan("")
    assert appliance.correct() == "skipped candidates_0"
    assert appliance.read_env("HUB_ADDRESS") == SEED


def test_two_candidates_is_not_corrected(appliance):
    """Two candidates means the seed choice is a decision. This does not decide."""
    appliance.provenance()
    appliance.lan(TWO_LAN)
    assert appliance.correct() == "skipped candidates_2"
    assert appliance.read_env("HUB_ADDRESS") == SEED


def test_setup_interface_alone_is_not_a_candidate(appliance):
    """The D4.5.1 ng-* exclusion is inherited, not restated here."""
    appliance.provenance()
    appliance.lan(SETUP_ONLY, "default dev ng-setup0 metric 1\n")
    assert appliance.correct() == "skipped candidates_0"
    assert appliance.read_env("HUB_ADDRESS") == SEED
    assert "10.42.0.1" not in appliance.env_path.read_text()


def test_pinned_is_never_corrected(appliance):
    appliance.provenance(mode="pinned", mode_source="explicit_override")
    assert appliance.correct() == "skipped mode_pinned"
    assert appliance.read_env("HUB_ADDRESS") == SEED


def test_missing_provenance_is_never_corrected(appliance):
    (appliance.base / PROVENANCE).unlink(missing_ok=True)
    assert appliance.correct() == "skipped provenance_absent"
    assert appliance.read_env("HUB_ADDRESS") == SEED


def test_operator_edited_address_is_never_overwritten(appliance):
    """The invariant. The operator never touched the provenance record."""
    appliance.provenance()
    appliance.env(HUB_ADDRESS="10.0.0.9", HUB_BASE_URL=SEED_URL)
    assert appliance.correct() == "skipped operator_edited_address"
    assert appliance.read_env("HUB_ADDRESS") == "10.0.0.9"


def test_repeated_correction_is_idempotent(appliance):
    appliance.provenance()
    assert appliance.correct() == f"corrected {MOVED}"
    # The seed is now the sole candidate, so the next review declines.
    assert appliance.correct() == "skipped seed_still_present"
    assert appliance.read_env("HUB_ADDRESS") == MOVED


# ── HUB_BASE_URL: derived moves, custom survives ───────────────

def test_custom_base_url_survives_an_address_correction(appliance):
    appliance.env(HUB_ADDRESS=SEED, HUB_BASE_URL="https://garden.example")
    appliance.provenance(managed_base_url="https://garden.example",
                         managed_base_url_derived="false")
    assert appliance.correct() == f"corrected {MOVED}"
    assert appliance.read_env("HUB_ADDRESS") == MOVED
    assert appliance.read_env("HUB_BASE_URL") == "https://garden.example"
    assert appliance.read_provenance()["managed_base_url_derived"] == "false"


def test_url_edited_away_from_the_derived_form_is_preserved(appliance):
    """Flagged derived, but the operator has since changed it: leave it."""
    appliance.env(HUB_ADDRESS=SEED, HUB_BASE_URL="http://nodegarden.local:80")
    appliance.provenance()
    assert appliance.correct() == f"corrected {MOVED}"
    assert appliance.read_env("HUB_BASE_URL") == "http://nodegarden.local:80"


def test_derived_url_moves_with_the_managed_address(appliance):
    appliance.provenance()
    appliance.correct()
    assert appliance.read_env("HUB_BASE_URL") == MOVED_URL


def test_non_default_port_is_preserved_in_the_derived_url(appliance):
    appliance.env(HUB_ADDRESS=SEED, HUB_BASE_URL=f"http://{SEED}:8080")
    appliance.provenance(managed_base_url=f"http://{SEED}:8080",
                         managed_http_port="8080")
    assert appliance.correct() == f"corrected {MOVED}"
    assert appliance.read_env("HUB_BASE_URL") == f"http://{MOVED}:8080"


# ── Crash journal ──────────────────────────────────────────────

def test_prepared_journal_whose_apply_landed_is_committed(appliance):
    """Crash between apply and commit: .env is new, provenance still pending."""
    appliance.env(HUB_ADDRESS=MOVED, HUB_BASE_URL=MOVED_URL)
    appliance.provenance(pending_address=MOVED, pending_base_url=MOVED_URL,
                         pending_utc=STAMP)
    # The seed is now the sole candidate, so after commit the review declines.
    assert appliance.correct() == "skipped seed_still_present"
    record = appliance.read_provenance()
    assert record["managed_address"] == MOVED
    assert record["managed_base_url"] == MOVED_URL
    assert record["pending_address"] == ""


def test_prepared_journal_whose_apply_never_landed_is_abandoned(appliance):
    """Crash between prepare and apply: .env still old. Intent is dropped."""
    appliance.provenance(pending_address=MOVED, pending_base_url=MOVED_URL,
                         pending_utc=STAMP)
    appliance.lan(SEED_LAN)  # seed still live, so no new correction either
    assert appliance.correct() == "skipped seed_still_present"
    record = appliance.read_provenance()
    assert record["managed_address"] == SEED
    assert record["pending_address"] == ""


def test_abandoned_journal_then_a_fresh_correction_proceeds(appliance):
    """Dropping the intent must not pin the seed forever."""
    appliance.provenance(pending_address="10.0.0.5",
                         pending_base_url="http://10.0.0.5:80",
                         pending_utc=STAMP)
    assert appliance.correct() == f"corrected {MOVED}"
    assert appliance.read_env("HUB_ADDRESS") == MOVED


def test_unresolved_journal_blocks_any_further_correction(appliance):
    """.env matches neither managed nor pending: a human intervened mid-flight."""
    appliance.env(HUB_ADDRESS="10.0.0.9", HUB_BASE_URL=SEED_URL)
    appliance.provenance(pending_address=MOVED, pending_base_url=MOVED_URL,
                         pending_utc=STAMP)
    assert appliance.correct() == "skipped unresolved_journal"
    assert appliance.read_env("HUB_ADDRESS") == "10.0.0.9"
    # And it stays blocked: the journal is not silently cleared.
    assert appliance.correct() == "skipped unresolved_journal"
    assert appliance.read_provenance()["pending_address"] == MOVED


def test_partial_journal_fields_are_refused_as_malformed(appliance):
    appliance.provenance(pending_address=MOVED)  # url and utc still empty
    assert appliance.correct() == "skipped provenance_invalid_pending_base_url"
    assert appliance.read_env("HUB_ADDRESS") == SEED


# ── Parser: closed schema, no shell evaluation ─────────────────

@pytest.mark.parametrize("mutate,error", [
    ({"schema": "nodegarden-hub-seed-provenance/2"}, "unknown_schema"),
    ({"mode": "maybe"}, "invalid_mode"),
    ({"mode_source": "guessed"}, "invalid_mode_source"),
    ({"managed_address": "not a host"}, "invalid_managed_address"),
    ({"managed_base_url": "ftp://x"}, "invalid_managed_base_url"),
    ({"managed_base_url_derived": "yes"}, "invalid_derived_flag"),
    ({"managed_http_port": "eighty"}, "invalid_managed_http_port"),
    ({"managed_utc": "yesterday"}, "invalid_managed_utc"),
])
def test_invalid_field_values_are_refused(appliance, mutate, error):
    appliance.provenance(**mutate)
    assert appliance.correct() == f"skipped provenance_{error}"
    assert appliance.read_env("HUB_ADDRESS") == SEED


@pytest.mark.parametrize("text,error", [
    (_record() + "extra_key=1\n", "unknown_key"),
    (_record() + "mode=auto\n", "duplicate_key"),
    (_record().replace("mode=auto\n", ""), "missing_or_out_of_order_key"),
    # Two distinct keys swapped: ordering alone, with no duplicate to catch
    # first. A fixed order is what lets the whole record be validated as one
    # shape rather than key by key.
    (_record().replace(
        "mode=auto\nmode_source=installer_derived\n",
        "mode_source=installer_derived\nmode=auto\n",
    ), "missing_or_out_of_order_key"),
    ("not a record at all\n", "malformed_line"),
    ("", "missing_or_out_of_order_key"),
    (_record().replace("\n", "\r\n"), "malformed_line"),
])
def test_malformed_records_are_refused_whole(appliance, text, error):
    appliance.provenance_raw(text)
    assert appliance.correct() == f"skipped provenance_{error}"
    assert appliance.read_env("HUB_ADDRESS") == SEED


def test_oversize_record_is_refused(appliance):
    appliance.provenance_raw(_record() + "# " + "x" * 5000 + "\n")
    assert appliance.correct() == "skipped provenance_oversize"


def test_provenance_is_never_executed_as_shell(appliance, tmp_path):
    """A hostile record must be data, not code."""
    canary = tmp_path / "canary"
    appliance.provenance_raw(
        _record(managed_address=f"$(touch {canary})").replace(
            "# test record\n", "# test record\n"
        )
    )
    appliance.correct()
    assert not canary.exists(), "provenance was evaluated by the shell"
    assert appliance.read_env("HUB_ADDRESS") == SEED


def test_symlinked_provenance_is_refused(appliance, tmp_path):
    target = tmp_path / "elsewhere"
    target.write_text(_record())
    path = appliance.base / PROVENANCE
    path.unlink(missing_ok=True)
    path.symlink_to(target)
    assert appliance.correct() == "skipped provenance_not_a_regular_file"
    assert appliance.read_env("HUB_ADDRESS") == SEED
    assert target.read_text() == _record(), "the symlink target was modified"


def test_symlinked_env_is_not_rewritten_through(appliance, tmp_path):
    target = tmp_path / "real-env"
    target.write_text(f'HUB_ADDRESS="{SEED}"\n')
    appliance.env_path.unlink()
    appliance.env_path.symlink_to(target)
    appliance.provenance()
    assert appliance.correct() == "skipped env_write_failed"
    assert target.read_text() == f'HUB_ADDRESS="{SEED}"\n'


# ── Separation of authorities ──────────────────────────────────

def test_correction_never_consults_or_writes_current_lan_truth(appliance):
    """The seed and .appliance-network are different questions."""
    appliance.provenance()
    appliance.correct()
    assert not (appliance.base / ".appliance-network").exists(), (
        "seed correction must not write current-boot LAN truth"
    )


def test_seed_correction_does_not_duplicate_candidate_selection():
    """One enumeration algorithm, and the correction reuses it by name."""
    source = INSTALLER.read_text()
    start = source.index("maybe_correct_hub_seed() {")
    body = source[start:source.index("\n}\n", start)]
    assert "list_hub_candidates" in body
    for forbidden in ("ip -o -4 addr", "ip -4 route", "ng-setup", "10.42.0",
                      "detect_hub_address", "hostname -I"):
        assert forbidden not in body, forbidden
