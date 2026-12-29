"""D4.5.2 authority freeze — the Closed-Alpha Wi-Fi onboarding contract.

Authority: docs/distribution/APPLIANCE_WIFI_ONBOARDING.md §14–§21. These
tests pin the frozen names, paths and vocabularies to the code that already
exists — the hardened boot-FAT mount (§12), the v1 codec (§13), the
D4.5.2a-3 owner (§15–§16) and the D4.5.2a-4 SD-prep tool and capability
marker (§19) — so none can drift away from the authority without a test
noticing.
"""

from __future__ import annotations

import importlib.util
import re
import runpy
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
AUTHORITY = REPO_ROOT / "docs/distribution/APPLIANCE_WIFI_ONBOARDING.md"
CODEC_PATH = REPO_ROOT / "scripts/appliance/provisioning/wifi_provision.py"
OWNER_PATH = REPO_ROOT / "scripts/appliance/wifi/wifi_owner.py"
GATE_DROPIN = REPO_ROOT / "scripts/appliance/wifi/nodegarden-wifi-gate.conf"
SAVED_RFKILL_DROPIN = REPO_ROOT / "scripts/appliance/wifi/nodegarden-wifi-rfkill-saved.conf"
SD_PREP_PATH = REPO_ROOT / "scripts/appliance/provisioning/nodegarden-sd-prep"
MARKER_FILE = REPO_ROOT / "scripts/appliance/provisioning/nodegarden-boot.id"
BOOT_FAT = runpy.run_path(str(REPO_ROOT / "scripts/appliance/boot-fat.py"))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


wp = _load("appliance_wifi_provision_contract", CODEC_PATH)
wo = _load("appliance_wifi_owner_contract", OWNER_PATH)
TEXT = AUTHORITY.read_text(encoding="utf-8")

ARTIFACT = "/nodegarden-wifi-provision"
MARKER = "/nodegarden-boot.id"
STAGING = "/nodegarden-wifi-provision.partial"


def _section(heading: str) -> str:
    """One `## ` or `### ` section, up to the next heading of the same or
    higher level. `#` lines inside fenced blocks are comments, not headings."""
    depth = len(heading.split(" ", 1)[0])
    lines = TEXT.splitlines(keepends=True)
    start = lines.index(heading + "\n")
    body, fenced = [lines[start]], False
    for line in lines[start + 1 :]:
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and re.match(r"#{1,%d} " % depth, line):
            break
        body.append(line)
    return "".join(body)


MARKER_SECTION_HEADING = "### 19.3 The NodeGarden boot-FAT capability marker"


# ── §15 — exact names, FAT-root vs runtime ─────────────────────


def test_fat_root_and_runtime_paths_are_frozen_exactly():
    rows = re.findall(r"^\| [^|]+ \| `(/[^`]+)` \| `(/[^`]+)` \|", _section("## 15. File names and paths"), re.M)
    assert dict(rows) == {
        ARTIFACT: "/boot/firmware" + ARTIFACT,
        MARKER: "/boot/firmware" + MARKER,
        STAGING: "/boot/firmware" + STAGING,
    }


def test_runtime_prefix_is_the_hardened_boot_fat_mount():
    # The runtime paths are only root-only because they sit under the exact
    # mount D4.5.2a-1 hardens; a different prefix would escape §12.
    assert BOOT_FAT["MOUNTPOINT"] == b"/boot/firmware"
    assert BOOT_FAT["OPTIONS"] == b"defaults,uid=0,gid=0,fmask=0177,dmask=0077"
    mount_unit = BOOT_FAT["MOUNTPOINT"].decode("ascii").strip("/").replace("/", "-") + ".mount"
    assert f"After=local-fs.target {mount_unit} " in _section("### 16.2 Units and ordering (not implemented in this pass)")


def test_codec_stays_free_of_fat_location():
    # §13.1/§13.8: where the artifact lives belongs to the importer, never to
    # the pure codec. The schema id legitimately shares the artifact's stem.
    source = CODEC_PATH.read_text(encoding="utf-8")
    assert "/boot/firmware" not in source
    assert "nodegarden-boot.id" not in source
    assert ".partial" not in source
    assert re.search(r"nodegarden-wifi-provision(?!/1)", source) is None


# ── §14.4 / decision 5 — v1 grammar unchanged ──────────────────


def test_v1_grammar_is_unchanged_and_wpa_psk_only():
    model = wp.WifiProvision(country="DE", ssid=b"NodeGarden-Test", psk=b"NODEGARDEN_TEST_SECRET_9x7Q")
    keys = [line.split(b"=", 1)[0] for line in wp.encode(model).splitlines()]
    # No hidden flag, no SAE/WPA3 field: those are deferred to a future version.
    assert keys == [b"schema", b"country", b"ssid_b64", b"security", b"psk_b64"]
    assert wp.SCHEMA == "nodegarden-wifi-provision/1"
    assert model.security == wp.SECURITY_WPA_PSK == "wpa-psk"
    boundaries = _section("### 14.4 Support boundaries")
    assert "WPA3-only (SAE-only) home networks | **Deferred.**" in boundaries
    assert "Hidden SSIDs | **Deferred.**" in boundaries


MARKER_SECTION = _section(MARKER_SECTION_HEADING)


def test_marker_declares_exactly_the_codec_schema():
    block = re.search(r"```text\n(.*?)```", MARKER_SECTION, re.S)
    assert block is not None
    assert block.group(1) == (
        "schema=nodegarden-boot-fat-capability/1\n"
        "product=nodegarden-appliance\n"
        f"provisioning={wp.SCHEMA}\n"
    )


def test_the_shipped_marker_and_the_tool_hold_exactly_the_frozen_bytes():
    import importlib.machinery

    frozen = re.search(r"```text\n(.*?)```", MARKER_SECTION, re.S).group(1).encode("ascii")
    assert MARKER_FILE.read_bytes() == frozen
    loader = importlib.machinery.SourceFileLoader("sd_prep_contract", str(SD_PREP_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    tool = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = tool
    saved, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        loader.exec_module(tool)
    finally:
        sys.dont_write_bytecode = saved
    assert tool.expected_marker(wp) == frozen
    assert tool.MARKER_MAX_BYTES == 256 and "at most 256 bytes" in _section("### 19.1 The tool")
    # The tool's FAT names are §15's FAT-root paths.
    assert "/" + tool.ARTIFACT_NAME == ARTIFACT
    assert "/" + tool.STAGING_NAME == STAGING
    assert "/" + tool.MARKER_NAME == MARKER
    assert tool.CODEC_PATH == CODEC_PATH, "the canonical codec, used directly"


def test_the_tool_invocation_is_the_frozen_one():
    tool_section = _section("### 19.1 The tool")
    assert "`nodegarden-sd-prep <FAT-root>`. argv carries only that\n  path (plus `--help` and `--version`)" in tool_section
    assert "fstype\n  `vfat`/`msdos`" in tool_section
    record = _section("### 19.4 Implementation record (D4.5.2a-4)")
    assert "`scripts/appliance/provisioning/nodegarden-sd-prep <FAT-root>`" in record
    assert "| D4.5.2a-4 | **implemented in source**, not physically qualified |" in _section(
        "## 20. D4.5.2 decomposition and roadmap")


def test_marker_is_a_capability_not_an_identity():
    # Clone-safe and non-secret; the `.id` filename never makes it an identity
    # of a Pi or a card, and nothing may trust it for authentication.
    for phrase in (
        "**Clone-safe.**",
        "**Non-secret.**",
        "**Not unique** per Pi, and **not unique** per SD card.",
        "**Not an authentication mechanism.**",
    ):
        assert phrase in MARKER_SECTION
    assert "identity marker" not in TEXT.replace('"FAT identity marker" of earlier planning', "")


# ── §17.1 — logical scrub, never secure erasure ────────────────


def test_scrub_is_logical_removal_not_physical_erasure():
    primitives = _section("### 17.1 Durability primitives")
    assert "**logical\n  scrub**" in primitives
    assert "It is **not**\n  guaranteed secure physical erasure." in primitives
    assert "verify the pathname is absent (`lstat` → `ENOENT`)" in primitives
    assert "**outside the threat model**" in primitives
    assert "securely" not in TEXT and "secure erasure" not in TEXT


def test_pi_side_keyfile_directory_and_staging_are_frozen():
    # Review decision 1: the keyfile directory is root-only, and the keyfile
    # is staged in NodeGarden's own root-only directory, never in one
    # NetworkManager scans.
    rows = dict(re.findall(r"^\| `(/[^`]+)` \| `([0-7]{4})` \|", _section("## 15. File names and paths"), re.M))
    connections = wo.CONNECTIONS_DIR + "/"
    keyfile = f"{wo.CONNECTIONS_DIR}/{wo.KEYFILE_NAME}"
    state_dir = f"{wo.STATE_PARENT}/{wo.OWNER_DIR}/"
    staging = state_dir + wo.KEYFILE_TEMP
    assert rows[connections] == "0700" == f"{wo.CONNECTIONS_DIR_MODE:04o}"
    assert rows[keyfile] == "0600" == f"{wo.KEYFILE_MODE:04o}"
    assert rows[staging] == "0600"
    assert rows[state_dir] == "0700" == f"{wo.OWNER_DIR_MODE:04o}"
    assert [path for path in rows if path.startswith(connections)] == [connections, keyfile]
    assert "nmconnection.tmp" not in "".join(p for p in rows if p.startswith("/etc/"))


def test_radio_reason_vocabulary_is_the_owners():
    status = _section("### 16.7 Status records and reason codes")
    row = next(line for line in status.splitlines() if line.startswith("| `reason` | `none` (with"))
    blocked = re.findall(r"`([a-z_]+)`", row.split("for `blocked`:", 1)[1])
    assert tuple(blocked) == wo.RADIO_BLOCKED_REASONS
    # Review decision 3: an unknown NetworkManager state has its own code.
    assert "nm_state_unknown" in blocked and "nm_already_active" in blocked
    assert "`nm_state_unknown`" in _section("### 16.3 Importer sequence (every boot)")


def test_pi_side_network_owner_gate_files_are_frozen():
    rows = dict(re.findall(r"^\| `(/[^`]+)` \| `([0-7]{4})` \|", _section("## 15. File names and paths"), re.M))
    run_dir = f"{wo.RUN_PARENT}/{wo.OWNER_DIR}/"
    assert rows[run_dir + wo.NM_PERMIT_NAME] == "0600" == f"{wo.RECORD_MODE:04o}"
    assert rows[run_dir + wo.NM_HOLD_NAME] == "0600"
    status = _section("### 16.7 Status records and reason codes")
    assert f"**`nm-hold`**, schema `{wo.NM_HOLD_SCHEMA}`" in status
    assert re.findall(r"and `reason` is\s+`([a-z_]+)` or `([a-z_]+)`", status) == [wo.NM_HOLD_REASONS]
    assert set(wo.NM_HOLD_REASONS) <= set(wo.RADIO_BLOCKED_REASONS)


def test_staging_file_is_secret_residue_never_input():
    paths = _section("## 15. File names and paths")
    assert "It is **never an import source**" in paths
    assert "**secret residue**" in paths


# ── §14.4 / §16.3 — approved additional decisions ──────────────


def test_country_support_distinguishes_capability_from_qualification():
    boundaries = _section("### 14.4 Support boundaries")
    assert "**Implementation-capable:** any codec-valid country value that the running kernel verifies" in boundaries
    assert "**Physically qualified for Closed Alpha: `DE` only.**" in boundaries


def test_nm_state_update_is_surgical_and_not_owned():
    fence = _section("### 16.3 Importer sequence (every boot)")
    assert "the importer neither owns nor regenerates it" in fence
    assert "**surgical**" in fence and "Every other byte stays as" in fence


# ── §9.3 Q4 / §14.1 decision 18 / §16.2 S7 — network-owner gate ──


def test_q4_rfkill_facts_are_recorded_as_measured():
    q4 = next(line for line in _section("### 9.3 D4.5.2 capability spike results (r2–r7) and forensic consolidation")
              .splitlines() if line.startswith("| Q4 (r6) | PASS |"))
    assert "`NM_ENABLE_UNBLOCKS_RFKILL=YES`" in q4
    assert "`RF_ENABLED_AT_BOOT_BEFORE_COUNTRY=YES`" in q4
    s7 = next(line for line in _section("### 16.2 Units and ordering (not implemented in this pass)")
              .splitlines() if line.startswith("| S7 |"))
    assert "`NM_ENABLE_UNBLOCKS_RFKILL=YES`, `RF_ENABLED_AT_BOOT_BEFORE_COUNTRY=YES`" in s7


INVARIANT = (
    "Loss of certainty over NetworkManager ownership/order is a network-stack invariant failure. "
    "To preserve the country-before-RF guarantee, the NetworkManager service is not permitted to "
    "start for that boot."
)


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_network_owner_invariant_is_amended_explicitly_and_kept_apart_from_wifi_failures():
    decisions = _flat(_section("### 14.1 Approved decisions"))
    assert "18. Wi-Fi provisioning failures do not block Ethernet. " + INVARIANT in decisions
    assert "The latter is not classified as a Wi-Fi provisioning failure" in decisions
    units = _section("### 16.2 Units and ordering (not implemented in this pass)")
    s3 = next(line for line in units.splitlines() if line.startswith("| S3 |"))
    s7 = next(line for line in units.splitlines() if line.startswith("| S7 |"))
    assert "**Wi-Fi provisioning failures never block Ethernet.**" in s3
    for failure in ("no artifact", "an invalid, truncated or partial artifact", "bad credential input",
                    "a rejected or unverifiable country", "a profile commit failure"):
        assert failure in s3, failure
    assert "A network-owner invariant failure (S7) is not a Wi-Fi provisioning failure." in s3
    assert INVARIANT in s7 and "not a Wi-Fi provisioning failure (S3)" in s7
    assert "The importer's exit status alone is not the mechanism." in s7


def test_the_authority_names_the_shipped_gate_verbatim():
    units = _section("### 16.2 Units and ordering (not implemented in this pass)")
    block = re.search(r"\*\*`NetworkManager\.service\.d/nodegarden-wifi-gate\.conf`\*\*.*?```ini\n(.*?)```",
                      units, re.S)
    assert block is not None
    shipped = "".join(line + "\n" for line in GATE_DROPIN.read_text().splitlines()
                      if line and not line.startswith("#"))
    assert block.group(1) == shipped
    failures = _section("### 16.5 Failure semantics")
    held = [line for line in failures.splitlines() if "**not started this boot**" in line]
    assert len(held) == 3
    assert any(line.startswith("| NetworkManager active, or its state unknown") for line in held)
    # Every other row starts NetworkManager, bar NetworkManager's own failure.
    rows = [line for line in failures.splitlines()
            if line.startswith("| ") and not line.startswith(("| Condition", "| ---"))]
    for line in rows:
        if line not in held and not line.startswith("| NM fails to start"):
            assert line.split(" | ")[2] in ("starts normally", "starts after the bound (permit already issued)"), line


# ── §16.7 / decision 8 — status carries reason codes only ──────


def test_status_records_have_no_credential_or_location_keys():
    status = _section("### 16.7 Status records and reason codes")
    key_lists = re.findall(r"keys(?: are)?\s+`([a-z_ ]+)`", status)
    assert key_lists == [
        "schema boot_id utc outcome reason codec_reason scrub",
        "schema boot_id utc state reason",
        "schema utc reason",
    ]
    assert tuple(key_lists[2].split()) == wo.NM_HOLD_KEYS
    forbidden = {"ssid", "psk", "password", "country", "bssid", "address", "ip"}
    for keys in key_lists:
        assert not forbidden & set(keys.split())


def test_codec_reason_slot_is_the_registered_codec_vocabulary():
    # The import record's codec_reason is a §13 code verbatim, so it carries
    # no input by construction (§13.6); it must stay a plain identifier set.
    assert "registered §13 `REASONS` code" in _section("### 16.7 Status records and reason codes")
    assert all(re.fullmatch(r"[a-z][a-z0-9_]*", code) for code in wp.REASONS)


# ── §14.2 — superseded, not erased ─────────────────────────────


def test_superseded_decisions_are_amended_not_erased():
    # The historical gate text stays verbatim beside its outcome note.
    assert "### 9.1 Feasibility gate before D4.5.2" in TEXT
    assert "Its outcome decides the onboarding transport." in TEXT
    assert "### 7.3 What this requires of the future onboarding owner" in TEXT
    superseded = _section("### 14.2 Superseded and amended decisions")
    assert "**D5**" in superseded and "**Superseded for Closed Alpha.**" in superseded
    assert "**D4**" in superseded and "**Unchanged, still in force.**" in superseded


def test_roadmap_defines_no_setup_ap_dependency_and_no_new_milestone():
    roadmap = _section("## 20. D4.5.2 decomposition and roadmap")
    assert "D4.5.2 no longer depends on building a setup AP before Closed Alpha." in roadmap
    assert "| D4.5.2b authenticated setup-AP recovery | **deferred, post-Closed-Alpha** |" in roadmap
    assert TEXT.count("D4.5.3") == 1 and "No D4.5.3 is defined" in roadmap


def _shipped(path: Path) -> str:
    return "".join(line + "\n" for line in path.read_text().splitlines()
                   if line and not line.startswith("#"))


def test_the_authority_requires_rf_blocked_before_nodegarden_userspace():
    units = _section("### 16.2 Units and ordering (not implemented in this pass)")
    s8 = next(line for line in units.splitlines() if line.startswith("| S8 |"))
    assert "**RF blocked before NodeGarden userspace.**" in s8
    assert "a restore of saved rfkill state restores \"blocked\", or, if that cannot be proven, does not run" in s8
    assert "remains in force as the second, independent block" in s8
    assert any(line.startswith("| S8 RF blocked before NodeGarden userspace |") for line in units.splitlines())


def test_the_authority_names_the_shipped_systemd_rfkill_drop_in_verbatim():
    hardening = _section("#### 16.2.4 RF blocked before NodeGarden userspace (S8)")
    block = re.search(r"\*\*`systemd-rfkill\.service\.d/nodegarden-wifi-rfkill-saved\.conf`\*\*.*?```ini\n(.*?)```",
                      hardening, re.S)
    assert block is not None
    assert block.group(1) == _shipped(SAVED_RFKILL_DROPIN)
    flat = " ".join(hardening.split())
    # Fail-closed: the proof is an ExecStartPre= of systemd-rfkill itself, and
    # its failure stops the restore, never Ethernet or boot.
    assert ("a failing `ExecStartPre=` without a `-` prefix stops the start: `ExecStart` does not run, "
            "so **nothing is restored**") in flat
    assert "No unit depends on `systemd-rfkill.{service,socket}` beyond ordering." in flat
    assert "Ethernet, NetworkManager, the importer and boot therefore proceed" in flat
    assert "That design was **fail-open**" in flat
    assert "nodegarden-wifi-rfkill-saved.service" not in TEXT
    # systemd.restore_state=0 evaluated and rejected; the exact-source gap recorded.
    assert "*Why not `systemd.restore_state=0`.*" in flat
    assert "so this is not an exact-source proof" in flat
    # The kernel default stays the modprobe.d option; cmdline.txt is untouched,
    # and systemd-rfkill is never masked or disabled.
    assert "A kernel command-line `rfkill.default_state=0` is **not** added" in flat
    assert "It is still never masked or disabled (§3.1)." in flat
    # The sealed r8 REVIEW is not rewritten; the tooling exception is narrow
    # and named; G6's clean-shutdown and power-cut boots stay required.
    assert "That sealed verdict is historical evidence and is not rewritten here." in flat
    assert "(`kernel_default_block_registration`) only when all of these hold" in flat
    assert "Only that ADD is reinterpreted." in flat
    assert "§21 G6 is unchanged. Its clean-shutdown and power-cut boots remain required physical tests." in flat
