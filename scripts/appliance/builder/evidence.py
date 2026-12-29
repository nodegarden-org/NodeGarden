#!/usr/bin/env python3
"""evidence.py — what toolchain and what host actually produced ONE Appliance.

    scripts/appliance/builder/evidence.py assemble  --dispatch=D [--builder=F]
                                                    [--emulation=F] [--host=F]
                                                    --profile=P --out=F
    scripts/appliance/builder/evidence.py block     --record=F --dispatch=D
                                                    --inputs-document=N
                                                    --inputs-sha256=S
    scripts/appliance/builder/evidence.py qualify   --evidence=SIDECAR
    scripts/appliance/builder/evidence.py schema

WHAT THIS FILE IS
-----------------
D3.6.2A froze the container the build runs IN. D3.6.2B froze the emulator it
runs THROUGH. D3.6.2C decided which MACHINE may run it. Each of those is an
AUTHORITY: a checked-in document saying what is acceptable, and a gate that
refuses a build on a host that does not satisfy it.

None of them wrote anything down. A finished `.img.xz` and its sidecar could
say which commit, which packages and which upstream image went in, and could
not say which builder object, which QEMU or which machine came out — the
three inputs the whole of D3.6.2 exists to pin.

This file is the passport. It records, for ONE artifact, the identities the
build ACTUALLY VERIFIED on its way to producing that artifact.

THE RULE THIS FILE EXISTS TO ENFORCE
------------------------------------
    EVIDENCE IS WHAT WAS VERIFIED, NEVER WHAT WAS EXPECTED.

A toolchain block assembled by reading appliance-builder.pin.json and copying
its expected values would be a restatement of the repository, true of every
build ever run and evidence of none of them. So nothing here reads a pin to
fill a field in. Every value comes from a RECORD written by the production
gate that verified it, in the same invocation that then used the result:

    builder.py verify --record=F      the config digest and ordered diff_ids
                                      read out of the local object's own
                                      config blob, after that blob was proved
                                      to hash to its own digest

    binfmt.py verify-host --record=F  the same-boot setup record and the live
                                      handler, after both were compared field
                                      for field

    host.py check --record=F          the structured contract result, from the
                                      run whose exit status gated the build

No function here opens a pin or a contract to fill a field in. The only thing
this file reads an authority for is its sha256, which answers a different
question — WHICH RULES APPLIED — and can never stand in for what was found.
`assemble` additionally refuses a record that is missing the parts which exist
only because something ran: the kernel's boot_id, the local Docker object that
was executed, the contract result and its per-check statuses. None of those is
derivable from the checked-in authorities, so a block built out of pin values
cannot reach the shape this file accepts.

WHAT D3.6.3 ADDED
-----------------
A passport now names the document that says what went IN. D3.6.3 freezes one
canonical input manifest per invocation, before the image is touched, and this
file records the sha256 of those exact bytes:

    inputs.document   the manifest's basename, for an operator
    inputs.sha256     the CRYPTOGRAPHIC binding, for everything else

The basename is UX. The digest is the join: an image, its inputs manifest and
its build evidence are one artifact set precisely because the sidecar names
the image's bytes and the manifest's bytes, and swapping either for another
build's breaks the arithmetic rather than merely looking odd.

That changed what a sidecar MEANS, so the schema moved to v2. A v1 sidecar is
not corrupt and is not rewritten — it was written when there was no canonical
input manifest to name, and it says so by carrying the older schema.

AUTHORITY AND IDENTITY ARE DIFFERENT FACTS
------------------------------------------
Both are recorded, and they answer different questions:

    authority.sha256      WHICH RULES APPLIED — the sha256 of the exact
                          checked-in bytes of the pin or contract the gate
                          read. A later generation changes this.

    verified.*            WHAT WAS ACTUALLY THERE — measured from the running
                          object, the live kernel and the real daemon.

ACCEPTANCE-CRITICAL, AND EVIDENCE-ONLY
--------------------------------------
The distinction is structural, not editorial. Acceptance-critical identity
lives under `verified` and under `handler`, and a missing or malformed one
fails the build. Descriptive observation lives under `evidence`, and its
absence never fails anything:

    kernel release, kernel version, Docker engine and API, containerd, runc,
    the storage driver, the cgroup mode, the QEMU version string

Those are recorded so a human has them when something disagrees, and compared
against nothing. A host that updates its kernel does not invalidate an
artifact; D3.6.2C decides whether a host is acceptable, by capability, and
this file only writes down what it decided.

WHAT IS DELIBERATELY NOT RECORDED
---------------------------------
Build evidence is meant to be read by somebody who did not run the build, and
may become public. So: no hostname, no username, no machine-id, no IP or MAC,
no credential path, and no absolute path on the build host. The C preflight's
per-check `detail` strings and probe diagnostics are dropped for the same
reason — they name temporary probe directories and the invoking UID, and they
add nothing a status field does not already say.

The kernel boot_id IS recorded. It is already the spine of D3.6.2B's same-boot
model, and it is ephemeral rather than persistent machine identity.

WHAT THIS FILE DELIBERATELY CANNOT DO
-------------------------------------
Verify anything itself, and repair anything at all. It registers no binfmt
handler, starts no container, pulls no image, reads no live Docker daemon and
never touches the host's binfmt table. Evidence generation that could change
what it is describing would not be evidence. Everything here is a pure
function of records other files wrote.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

# tarfile, shutil, tempfile and gzip are NOT imported, at module level or
# anywhere else. This file runs inside the frozen runner container, whose
# Python is Debian's python3-minimal and has none of them. See the same note
# in binfmt.py, which shares the constraint for the same reason.

SCHEMA = "nodegarden/appliance-build-toolchain/v1"

# The sidecar as a whole. Absent from every sidecar written before D3.6.2D,
# which is exactly how a pre-D artifact is recognised rather than declared
# corrupt.
#
# v2 is D3.6.3's: the same document, plus the canonical input manifest it is
# bound to. The bump is deliberate. v1 promised toolchain evidence and nothing
# about inputs, so silently redefining it would make every historical sidecar
# retroactively incomplete — and a schema that means two things is a schema
# that means neither.
EVIDENCE_SCHEMA = "nodegarden/appliance-build-evidence/v2"
LEGACY_EVIDENCE_SCHEMAS = ("nodegarden/appliance-build-evidence/v1",)

# The input manifest this evidence is bound to. Its model lives in
# manifest.py; what is recorded here is which document, and the digest of its
# exact bytes.
INPUTS_SCHEMA = "nodegarden/appliance-build-inputs/v1"

BUILDER_RECORD_SCHEMA = "nodegarden/appliance-builder-verified/v1"
EMULATION_RECORD_SCHEMA = "nodegarden/appliance-binfmt-verified/v1"
HOST_RECORD_SCHEMA = "nodegarden/appliance-builder-host/v1"

# How the transformation was dispatched. Not a preference: the two differ in
# what can honestly be recorded at all.
#
#   privileged-runner  the qualified factory path. The frozen A1 builder was
#                      verified and run, and the C host contract was proved
#                      before anything was mutated. All three blocks present.
#
#   native             `--native` as root on the host itself. There is no
#                      builder object and no container to hold the contract
#                      to, so those two blocks are null and say so. B is still
#                      verified, because the build still emulates ARM64.
DISPATCHES = ("privileged-runner", "native")

# Every field of the builder's identity, in the pin's own order.
BUILDER_IDENTITY = ("architecture", "os", "config_digest", "diff_ids")

# Every field of the emulator's identity that the same-boot record fixes.
EMULATION_IDENTITY = ("image_digest", "config_digest", "qemu_path",
                      "qemu_bytes", "qemu_sha256")

# What the live handler is compared on, in binfmt.py's own order.
HANDLER_FIELDS = ("name", "enabled", "flags", "magic", "mask",
                  "interpreter", "offset")

# The host observations worth carrying, in the order the contract lists them.
# docker_root_dir is deliberately absent: it is an absolute path on the build
# host, and "the daemon stores images somewhere" is not provenance.
HOST_EVIDENCE = ("kernel_release", "kernel_version", "host_architecture",
                 "docker_client_version", "docker_engine_version",
                 "docker_api_version", "containerd_version", "runc_version",
                 "storage_driver", "storage_driver_type", "cgroup_driver",
                 "cgroup_version", "operating_system", "security_options",
                 "boot_id")

# Fields that exist only because something ran. None of them is derivable from
# the checked-in pins or the contract, so a record without its own could not
# have come from a gate — and a document the authorities alone could produce
# says nothing about a build.
RUNTIME_ONLY = {
    "builder": ("local_object_id",),
    "emulation": ("boot_id",),
    "host": ("result", "checks"),
}

HEX64 = re.compile(r"^[0-9a-f]{64}$")
SHA256 = re.compile(r"^sha256:[0-9a-f]{64}$")
QEMU_VERSION = re.compile(r"version ([0-9][0-9A-Za-z.+~-]*)")


class EvidenceError(Exception):
    """A refusal with an operator-facing explanation.

    Same three-part shape as app_fail and as builder.py's, binfmt.py's and
    host.py's errors — what happened, why it matters, what to do."""

    def __init__(self, what: str, why: str = "", fix: str = ""):
        super().__init__(what)
        self.what, self.why, self.fix = what, why, fix


# ══ Authority ══════════════════════════════════════════════════
# WHICH RULES APPLIED, as opposed to what was found. Derived from the exact
# checked-in bytes the gate read, and reduced to a basename: the directory a
# pin sits in is the build host's filesystem layout, which is precisely what
# build evidence must not describe.

def authority(schema: str, path) -> dict:
    path = Path(path)
    return {
        "schema": schema,
        "document": path.name,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


# ══ Records, as written by the gates ═══════════════════════════

def builder_record(handle: str, identity: dict, pin_path) -> dict:
    """What builder.py verified, in the invocation that then ran it."""
    return {
        "schema": BUILDER_RECORD_SCHEMA,
        "authority": authority("nodegarden/appliance-builder/v1", pin_path),
        "identity": {field: identity.get(field) for field in BUILDER_IDENTITY},
        # The local Docker object that was actually executed. Storage-driver
        # dependent and therefore NOT identity — A1 refused it as identity for
        # exactly that reason, and recording it here does not resurrect it as
        # one. It is evidence, and what it is evidence OF is narrow: which
        # local object this machine ran. The semantic identity is `verified`
        # above, measured from the config blob after that blob was proved to
        # hash to its own digest.
        "local_object_id": handle,
    }


def emulation_record(result: dict, pin_path) -> dict:
    """What binfmt.py's build-time gate verified for THIS boot."""
    state = result["state"]
    return {
        "schema": EMULATION_RECORD_SCHEMA,
        "authority": authority("nodegarden/appliance-binfmt/v1", pin_path),
        "setup_record_schema": state.get("schema"),
        "boot_id": result["boot_id"],
        "identity": {f: state["identity"].get(f) for f in EMULATION_IDENTITY},
        "handler": {f: result["handler"].get(f) for f in HANDLER_FIELDS},
        "setup_evidence": state.get("evidence") or {},
        "limitation": state.get("limitation") or "",
    }


def host_record(result: dict, contract_path) -> dict:
    """The C preflight result, from the run whose exit status gated the build."""
    return {
        "schema": HOST_RECORD_SCHEMA,
        "authority": authority(result["schema"], contract_path),
        "profile": result["profile"],
        "result": result["result"],
        "checks": [{"id": c["id"], "kind": c["kind"],
                    "required": bool(c.get("required", True)),
                    "status": c["status"]}
                   for c in result["checks"]],
        "evidence": {k: v for k, v in (result.get("evidence") or {}).items()
                     if k in HOST_EVIDENCE},
    }


def write_record(path, document: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")


def _read_record(path, schema: str, what: str) -> dict:
    try:
        document = json.loads(Path(path).read_text())
    except FileNotFoundError as exc:
        raise EvidenceError(
            f"The {what} verification record is missing: {Path(path).name}",
            "Build evidence records what a gate actually verified. With no "
            "record there is nothing to record, and a block invented from the "
            "checked-in pin would be a restatement of the repository rather "
            "than evidence of this build.",
            "",
        ) from exc
    except (json.JSONDecodeError, OSError) as exc:
        raise EvidenceError(
            f"The {what} verification record is not readable JSON: {Path(path).name}",
            str(exc), "") from exc
    if document.get("schema") != schema:
        raise EvidenceError(
            f"Unknown {what} record schema: {document.get('schema')!r}",
            f"This tool implements {schema} and nothing else.", "")
    return document


# ══ Assembling the block ═══════════════════════════════════════

def _require(document: dict, kind: str) -> None:
    missing = [f for f in RUNTIME_ONLY[kind] if not document.get(f)]
    if missing:
        raise EvidenceError(
            f"The {kind} record has no {', '.join(missing)}",
            "Those fields exist only because something ran, and no pin or "
            "contract contains them. A record without them could have been "
            "written from the checked-in authority alone, which would make it "
            "a copy of the repository rather than evidence of a build.",
            "",
        )


def _qemu_version(setup_evidence: dict) -> tuple[str | None, str | None]:
    """The version, and the string it was read out of.

    Evidence only, both of them. QEMU's IDENTITY is its sha256, which is
    pinned and verified before registration; a version string is what the
    binary says about itself and fixes nothing."""
    reported = (setup_evidence or {}).get("qemu_version") or None
    if not reported:
        return None, None
    found = QEMU_VERSION.search(reported)
    return (found.group(1) if found else None), reported


def build_block(*, dispatch: str, builder: dict | None,
                emulation: dict, host: dict | None) -> dict:
    """The toolchain block, from records and from nothing else."""
    if dispatch not in DISPATCHES:
        raise EvidenceError(f"Unknown dispatch mode: {dispatch!r}",
                            f"This tool implements {', '.join(DISPATCHES)}.", "")

    _require(emulation, "emulation")
    setup = emulation.get("setup_evidence") or {}
    version, reported = _qemu_version(setup)

    block: dict = {"schema": SCHEMA, "dispatch": dispatch}

    if builder is None:
        block["builder"] = None
    else:
        _require(builder, "builder")
        block["builder"] = {
            "authority": builder["authority"],
            "verified": builder["identity"],
            "evidence": {"local_object_id": builder["local_object_id"]},
        }

    block["arm64_emulation"] = {
        "authority": emulation["authority"],
        "setup_record_schema": emulation.get("setup_record_schema"),
        "boot_id": emulation["boot_id"],
        "verified": emulation["identity"],
        "handler": emulation["handler"],
        "evidence": {
            "qemu_version": version,
            "qemu_version_reported": reported,
            "setup_kernel_release": setup.get("kernel") or None,
            "setup_source_commit": setup.get("setup_source_commit") or None,
            "arm64_exec_proof": setup.get("arm64_exec_proof") or None,
            # Wall clock, and never an acceptance input. A rebuild whose
            # timestamps differ is the same build; that is A2's lesson and it
            # applies here unchanged.
            "setup_utc": setup.get("setup_timestamp") or None,
        },
        "limitation": emulation.get("limitation") or "",
    }

    if host is None:
        block["host"] = None
    else:
        _require(host, "host")
        block["host"] = {
            "authority": host["authority"],
            "profile": host["profile"],
            "result": host["result"],
            "checks": host["checks"],
            "evidence": {k: host["evidence"].get(k) for k in HOST_EVIDENCE
                         if host["evidence"].get(k) not in (None, "", [])},
        }

    problems = validate(block)
    if problems:
        raise EvidenceError(
            "Refusing to write toolchain evidence that does not hold together",
            "\n\n    ".join(problems),
            "Nothing was written. The build stops here rather than shipping an "
            "artifact whose passport contradicts itself.",
        )
    return block


# ══ Validation ═════════════════════════════════════════════════
# Structural and internal-consistency only. Deliberately NOT a re-measurement:
# qualifying an artifact must not require the machine that built it to still
# exist, still be running that kernel, or still hold that binfmt registration.
# What is checked is that the evidence is complete, self-consistent, and bound
# to a build that its own gates passed.

def _problem(where: str, detail: str) -> str:
    return f"{where}: {detail}"


def _check_authority(block: dict, where: str, schema: str) -> list[str]:
    auth = block.get("authority")
    if not isinstance(auth, dict):
        return [_problem(where, "no authority reference")]
    problems = []
    if auth.get("schema") != schema:
        problems.append(_problem(
            where, f"authority schema is {auth.get('schema')!r}, not {schema!r}"))
    if not auth.get("document"):
        problems.append(_problem(where, "the authority names no document"))
    if "/" in str(auth.get("document") or ""):
        problems.append(_problem(
            where, "the authority document is a path, not a name"))
    if not HEX64.match(str(auth.get("sha256") or "")):
        problems.append(_problem(where, "the authority has no sha256 digest"))
    return problems


def validate(block, *, profile: str | None = None) -> list[str]:
    """Every way this block fails to be complete evidence, reported together."""
    if not isinstance(block, dict):
        return ["toolchain: the evidence is not an object"]
    problems: list[str] = []

    if block.get("schema") != SCHEMA:
        return [f"toolchain: unknown evidence schema {block.get('schema')!r}; "
                f"this tool implements {SCHEMA}"]
    dispatch = block.get("dispatch")
    if dispatch not in DISPATCHES:
        problems.append(f"toolchain: unknown dispatch {dispatch!r}")

    for key in ("builder", "arm64_emulation", "host"):
        if key not in block:
            problems.append(f"toolchain: no {key} block")
    if problems:
        return problems

    problems += _validate_builder(block["builder"], dispatch)
    problems += _validate_emulation(block["arm64_emulation"])
    problems += _validate_host(block["host"], dispatch, profile)

    # The one cross-block fact, and the reason both halves record it: the
    # emulation gate and the host contract must have been looking at the SAME
    # running kernel. A boot_id disagreement means one of the two answers came
    # from somewhere else.
    host = block["host"]
    if isinstance(host, dict):
        observed = (host.get("evidence") or {}).get("boot_id")
        recorded = (block["arm64_emulation"] or {}).get("boot_id")
        if observed and recorded and observed != recorded:
            problems.append(
                f"toolchain: the emulation gate saw boot {recorded} and the "
                f"host contract saw boot {observed} — one of them describes a "
                "different running kernel")
    return problems


def _validate_builder(builder, dispatch) -> list[str]:
    if builder is None:
        if dispatch == "privileged-runner":
            return ["builder: the runner dispatch records no verified builder"]
        return []
    if not isinstance(builder, dict):
        return ["builder: not an object"]
    problems = _check_authority(builder, "builder", "nodegarden/appliance-builder/v1")
    verified = builder.get("verified")
    if not isinstance(verified, dict):
        return problems + ["builder: no verified identity"]
    for field in BUILDER_IDENTITY:
        if not verified.get(field):
            problems.append(_problem("builder", f"the verified identity has no {field}"))
    if not SHA256.match(str(verified.get("config_digest") or "")):
        problems.append(_problem(
            "builder", f"config_digest {verified.get('config_digest')!r} is not a sha256 digest"))
    diff_ids = verified.get("diff_ids")
    if not isinstance(diff_ids, list) or not diff_ids:
        problems.append(_problem("builder", "diff_ids is not a non-empty ordered list"))
    else:
        for index, value in enumerate(diff_ids):
            if not SHA256.match(str(value)):
                problems.append(_problem(
                    "builder", f"diff_ids[{index}] {value!r} is not a sha256 digest"))
    if not str((builder.get("evidence") or {}).get("local_object_id") or ""):
        problems.append(_problem(
            "builder", "no local object id, so nothing names the object that ran"))
    return problems


def _validate_emulation(emulation) -> list[str]:
    if not isinstance(emulation, dict):
        return ["arm64_emulation: no verified emulation"]
    problems = _check_authority(emulation, "arm64_emulation",
                                "nodegarden/appliance-binfmt/v1")
    if not emulation.get("boot_id"):
        problems.append(_problem("arm64_emulation", "no boot_id"))
    verified = emulation.get("verified")
    if not isinstance(verified, dict):
        return problems + ["arm64_emulation: no verified identity"]
    for field in EMULATION_IDENTITY:
        if verified.get(field) in (None, ""):
            problems.append(_problem("arm64_emulation",
                                     f"the verified identity has no {field}"))
    if not SHA256.match(str(verified.get("image_digest") or "")):
        problems.append(_problem(
            "arm64_emulation",
            f"image_digest {verified.get('image_digest')!r} is not a sha256 digest"))
    if not HEX64.match(str(verified.get("qemu_sha256") or "")):
        problems.append(_problem(
            "arm64_emulation",
            f"qemu_sha256 {verified.get('qemu_sha256')!r} is not a sha256 sum"))
    if not isinstance(verified.get("qemu_bytes"), int):
        problems.append(_problem("arm64_emulation", "qemu_bytes is not a number"))
    handler = emulation.get("handler")
    if not isinstance(handler, dict):
        return problems + ["arm64_emulation: no handler"]
    for field in HANDLER_FIELDS:
        if handler.get(field) in (None, ""):
            problems.append(_problem("arm64_emulation", f"the handler has no {field}"))
    if handler.get("enabled") is not True:
        problems.append(_problem("arm64_emulation", "the handler was not enabled"))
    if "F" not in str(handler.get("flags") or ""):
        problems.append(_problem(
            "arm64_emulation",
            f"the handler flags {handler.get('flags')!r} do not carry F"))
    if not emulation.get("limitation"):
        problems.append(_problem(
            "arm64_emulation",
            "the record drops B's stated limitation, which is part of what it means"))
    return problems


def _validate_host(host, dispatch, profile) -> list[str]:
    if host is None:
        if dispatch == "privileged-runner":
            return ["host: the runner dispatch records no host contract result"]
        return []
    if not isinstance(host, dict):
        return ["host: not an object"]
    problems = _check_authority(host, "host", HOST_RECORD_SCHEMA)
    if not host.get("profile"):
        problems.append(_problem("host", "no contract profile"))
    elif profile and host["profile"] != profile:
        problems.append(_problem(
            "host", f"the preflight ran the {host['profile']!r} profile and this "
                    f"build performs {profile!r}"))
    if host.get("result") != "pass":
        problems.append(_problem(
            "host", f"the host contract result is {host.get('result')!r}, not 'pass'"))
    checks = host.get("checks")
    if not isinstance(checks, list) or not checks:
        return problems + ["host: no contract checks"]
    for check in checks:
        if not isinstance(check, dict) or not check.get("id"):
            problems.append(_problem("host", "a check with no id"))
            continue
        if check.get("status") != "pass":
            problems.append(_problem(
                "host", f"check {check['id']!r} is {check.get('status')!r}, not 'pass'"))
    return problems


# ══ The checked-in authority, when it is still the same one ════
# Comparing recorded identity against today's pin is worth doing and must
# never be mandatory. A later builder generation changes the pin, and an
# artifact built under the previous one is not thereby corrupt — it was built
# under different rules, which is exactly what authority.sha256 records. So
# the comparison runs only when the digests say the rules have not moved.

def authority_still_current(auth: dict, path) -> bool:
    try:
        current = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return False
    return current == (auth or {}).get("sha256")


def compare_against_authority(block: dict, builder_dir) -> list[tuple[str, str, str]]:
    """(status, label, detail) for each authority the evidence can be held to."""
    builder_dir = Path(builder_dir)
    rows: list[tuple[str, str, str]] = []

    for key, filename, identity_key, fields in (
        ("builder", "appliance-builder.pin.json", "verified", BUILDER_IDENTITY),
        ("arm64_emulation", "appliance-binfmt.pin.json", "verified", EMULATION_IDENTITY),
    ):
        section = block.get(key)
        if not isinstance(section, dict):
            continue
        path = builder_dir / (section.get("authority") or {}).get("document", filename)
        label = f"{key} identity matches the checked-in authority"
        if not authority_still_current(section.get("authority"), path):
            rows.append(("INFO", label,
                         f"{path.name} has changed since this artifact was built; "
                         "recorded identity kept as-is"))
            continue
        try:
            pinned = json.loads(path.read_text())["identity"]
        except (OSError, json.JSONDecodeError, KeyError):
            rows.append(("FAIL", label, f"{path.name} is not a readable pin"))
            continue
        observed = section.get(identity_key) or {}
        wrong = [f for f in fields if pinned.get(f) != observed.get(f)]
        rows.append(("FAIL" if wrong else "PASS", label,
                     f"{', '.join(wrong)} disagree with {path.name}" if wrong
                     else f"{len(fields)} fields"))

    host = block.get("host")
    if isinstance(host, dict):
        path = builder_dir / (host.get("authority") or {}).get(
            "document", "appliance-host-contract.json")
        label = "host contract profile covers every required check"
        if not authority_still_current(host.get("authority"), path):
            rows.append(("INFO", label,
                         f"{path.name} has changed since this artifact was built; "
                         "recorded result kept as-is"))
        else:
            try:
                required = set(json.loads(path.read_text())["profiles"][host["profile"]])
            except (OSError, json.JSONDecodeError, KeyError):
                rows.append(("FAIL", label, f"{path.name} does not describe "
                                            f"the {host.get('profile')!r} profile"))
            else:
                recorded = {c.get("id") for c in host.get("checks") or []}
                missing = sorted(required - recorded)
                rows.append(("FAIL" if missing else "PASS", label,
                             f"not proved: {', '.join(missing)}" if missing
                             else f"{len(required)} checks"))
    return rows


# ══ The input-manifest binding (D3.6.3) ════════════════════════
# WHICH DOCUMENT SAYS WHAT WENT IN, and the digest that makes the answer
# checkable. Deliberately narrow: this file does not duplicate a single field
# of the manifest, because a copy is a second place for the truth to live.

def inputs_reference(document: str, sha256: str) -> dict:
    problems = validate_inputs({"schema": INPUTS_SCHEMA, "document": document,
                                "sha256": sha256})
    if problems:
        raise EvidenceError(
            "Refusing to bind this artifact to an input manifest it cannot name",
            "\n\n    ".join(problems),
            "Nothing was written.")
    return {"schema": INPUTS_SCHEMA, "document": document, "sha256": sha256}


def validate_inputs(reference) -> list[str]:
    """Every way the binding fails to be one, reported together."""
    if not isinstance(reference, dict):
        return ["inputs: the binding is not an object"]
    problems = []
    if reference.get("schema") != INPUTS_SCHEMA:
        problems.append(_problem(
            "inputs", f"unknown input-manifest schema {reference.get('schema')!r}; "
                      f"this tool implements {INPUTS_SCHEMA}"))
    document = str(reference.get("document") or "")
    if not document:
        problems.append(_problem("inputs", "the binding names no document"))
    elif "/" in document:
        problems.append(_problem(
            "inputs", "the input manifest is named by a path, not a name"))
    elif not document.endswith(".inputs.json"):
        problems.append(_problem(
            "inputs", f"{document!r} is not an input manifest's name"))
    if not HEX64.match(str(reference.get("sha256") or "")):
        problems.append(_problem(
            "inputs", "the binding carries no sha256 of the manifest's bytes"))
    return problems


# ══ Qualification ══════════════════════════════════════════════

def _artifact_binding(document: dict, artifact_sha256: str | None) -> list[tuple[str, str, str]]:
    """Is this passport this artifact's passport?

    A sidecar is found by filename, and a filename is not a binding. What
    makes the toolchain evidence belong to the image being qualified is that
    the sidecar records the compressed artifact's sha256 and it is the sha256
    of the bytes on disk. Without that, evidence could be carried from one
    build to another by copying a file."""
    if not artifact_sha256:
        return []
    recorded = ((document.get("image") or {}).get("sha256_compressed") or "").strip()
    label = "build evidence is bound to this exact artifact"
    if not recorded:
        return [("INFO", label, "the sidecar records no compressed artifact sha256")]
    if recorded != artifact_sha256:
        return [("FAIL", label,
                 f"the sidecar describes {recorded[:16]}… and this artifact is "
                 f"{artifact_sha256[:16]}…")]
    return [("PASS", label, recorded)]


def inputs_binding(document: dict) -> tuple[list[tuple[str, str, str]], str | None]:
    """The rows for the input-manifest binding, and the digest it names.

    The digest is returned so the qualifier can hold the manifest FILE to it.
    This function never opens that file: whether the named bytes exist and
    hash correctly is manifest.py's question, and asking it in two places
    would eventually answer it two ways."""
    reference = document.get("inputs")
    if reference is None:
        return ([("FAIL", "build evidence names its input manifest",
                  "the sidecar declares the D3.6.3 schema and names no "
                  "canonical input manifest")], None)
    problems = validate_inputs(reference)
    if problems:
        return ([("FAIL", "build evidence names its input manifest", p)
                 for p in problems], None)
    return ([("PASS", "build evidence names its input manifest",
              f"{reference['document']} {reference['sha256']}")],
            reference["sha256"])


def qualify(sidecar_path, builder_dir, *, profile: str | None = None,
            artifact_sha256: str | None = None) -> list[tuple[str, str, str]]:
    """Structural qualification of one build sidecar's toolchain evidence.

    Answers "is this evidence complete and bound to this artifact", never
    "does the original build host still exist". Returns (status, label,
    detail) rows for the qualifier to print as its own assertions."""
    return _qualify(sidecar_path, builder_dir, profile=profile,
                    artifact_sha256=artifact_sha256)[0]


def qualify_with_inputs(sidecar_path, builder_dir, *, profile: str | None = None,
                        artifact_sha256: str | None = None):
    """As qualify(), plus the input-manifest digest the sidecar records.

    ``None`` for a legacy sidecar, which names no manifest and is not thereby
    corrupt."""
    return _qualify(sidecar_path, builder_dir, profile=profile,
                    artifact_sha256=artifact_sha256)


def _qualify(sidecar_path, builder_dir, *, profile: str | None = None,
             artifact_sha256: str | None = None):
    path = Path(sidecar_path)
    try:
        document = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        return ([("FAIL", "build evidence is readable JSON", str(exc))], None)

    binding = _artifact_binding(document, artifact_sha256)

    schema = document.get("schema")
    if schema is None:
        # Every sidecar written before D3.6.2D. Explicitly historical, and
        # explicitly not rewritten: an artifact built before the toolchain was
        # recorded is missing that evidence, not corrupted by its absence.
        return (binding + [("INFO", "build evidence schema",
                            "pre-D3.6.2D sidecar: no toolchain evidence was "
                            "recorded when this artifact was built, and none "
                            "is expected")], None)
    if schema in LEGACY_EVIDENCE_SCHEMAS:
        # A D3.6.2D sidecar. It carries complete toolchain evidence and no
        # canonical input manifest, because there was none to carry when it
        # was written. Graded as what it is, and held to everything its own
        # schema promised.
        rows = binding + [("INFO", "build evidence schema",
                           f"{schema}: pre-D3.6.3 sidecar, graded as legacy "
                           "toolchain evidence with no canonical input "
                           "manifest")]
        return (rows + _toolchain_rows(document, builder_dir, profile), None)
    if schema != EVIDENCE_SCHEMA:
        return (binding + [("FAIL", "build evidence schema",
                            f"{schema!r} is not {EVIDENCE_SCHEMA}")], None)

    rows = binding + [("PASS", "build evidence schema", EVIDENCE_SCHEMA)]
    inputs_rows, inputs_sha256 = inputs_binding(document)
    rows += inputs_rows
    return (rows + _toolchain_rows(document, builder_dir, profile), inputs_sha256)


def _toolchain_rows(document: dict, builder_dir, profile) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    block = document.get("toolchain")
    if block is None:
        return rows + [("FAIL", "toolchain evidence present",
                        "the sidecar declares a schema that promises toolchain "
                        "evidence and carries no toolchain block")]

    problems = validate(block, profile=profile)
    if problems:
        return rows + [("FAIL", "toolchain evidence is complete", p) for p in problems]

    dispatch = block["dispatch"]
    rows.append(("PASS", "toolchain evidence is complete",
                 f"dispatch {dispatch}"))
    if dispatch == "privileged-runner":
        rows.append(("PASS", "built by the frozen builder toolchain",
                     block["builder"]["verified"]["config_digest"]))
        rows.append(("PASS", "host contract proved before the build",
                     f"{block['host']['profile']} profile, "
                     f"{len(block['host']['checks'])} checks pass"))
    else:
        rows.append(("INFO", "built by the frozen builder toolchain",
                     "dispatched --native: no builder object and no host "
                     "contract result, and the evidence says so"))
    rows.append(("PASS", "ARM64 emulator identity recorded",
                 block["arm64_emulation"]["verified"]["qemu_sha256"]))
    rows += compare_against_authority(block, builder_dir)
    return rows


# ══ CLI ════════════════════════════════════════════════════════

def sidecar_section(block: dict, inputs: dict, indent: int = 2) -> str:
    """The generated section of a build sidecar, ready to splice.

    The schema declaration and BOTH blocks it promises are rendered by ONE
    call, together, so a sidecar cannot end up claiming the v2 schema while
    carrying only half of what that schema exists to require. stages.sh prints
    what this returns and adds the comma."""
    body = json.dumps({"schema": EVIDENCE_SCHEMA, "inputs": inputs,
                       "toolchain": block}, indent=2)
    pad = " " * indent
    # Drop the wrapper's own braces and re-indent, so the caller can splice
    # the result straight into the sidecar it is printf-ing.
    return "\n".join(pad + line[2:] for line in body.splitlines()[1:-1])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evidence.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("assemble")
    p.add_argument("--dispatch", required=True)
    p.add_argument("--builder")
    p.add_argument("--emulation", required=True)
    p.add_argument("--host")
    p.add_argument("--out", required=True)

    p = sub.add_parser("block")
    p.add_argument("--record", required=True)
    p.add_argument("--indent", type=int, default=2)
    p.add_argument("--profile")
    p.add_argument("--inputs-document", required=True,
                   help="the basename of the canonical input manifest this "
                        "build froze before it mutated anything")
    p.add_argument("--inputs-sha256", required=True,
                   help="the sha256 of that manifest's exact bytes")

    p = sub.add_parser("inputs-sha256")
    p.add_argument("--evidence", required=True)

    p = sub.add_parser("qualify")
    p.add_argument("--evidence", required=True)
    p.add_argument("--profile")
    p.add_argument("--artifact-sha256",
                   help="the sha256 of the artifact being qualified, to prove "
                        "this sidecar describes it")

    sub.add_parser("schema")

    args = parser.parse_args(argv)
    builder_dir = Path(__file__).resolve().parent

    try:
        if args.command == "schema":
            print(json.dumps({"toolchain": SCHEMA, "evidence": EVIDENCE_SCHEMA,
                              "inputs": INPUTS_SCHEMA,
                              "legacy_evidence": list(LEGACY_EVIDENCE_SCHEMAS)},
                             indent=2))
            return 0

        if args.command == "assemble":
            block = build_block(
                dispatch=args.dispatch,
                builder=(_read_record(args.builder, BUILDER_RECORD_SCHEMA, "builder")
                         if args.builder else None),
                emulation=_read_record(args.emulation, EMULATION_RECORD_SCHEMA,
                                       "ARM64 emulation"),
                host=(_read_record(args.host, HOST_RECORD_SCHEMA, "host contract")
                      if args.host else None),
            )
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(block, indent=2) + "\n")
            print(out)
            return 0

        if args.command == "block":
            # An empty path is what an unset NG_APPLIANCE_TOOLCHAIN_EVIDENCE
            # looks like by the time it reaches here, and it means the same
            # thing as a missing file: nothing captured the gates.
            record = Path(args.record) if args.record else None
            try:
                if record is None or not record.is_file():
                    raise FileNotFoundError(args.record)
                block = json.loads(record.read_text())
            except FileNotFoundError as exc:
                raise EvidenceError(
                    "This build has no toolchain evidence to record",
                    "The verified builder, the ARM64 emulation gate and the host "
                    "contract result are captured where they are checked, before "
                    "anything is mutated. Reaching the evidence writer without "
                    "them means the build was dispatched by something that did "
                    "not perform those gates.",
                    "Run the build through its own entry point:\n"
                    "      ./scripts/appliance/build-appliance-image.sh",
                ) from exc
            except (json.JSONDecodeError, OSError) as exc:
                raise EvidenceError(
                    "The captured toolchain evidence is not readable JSON",
                    str(exc), "") from exc
            problems = validate(block, profile=args.profile)
            if problems:
                raise EvidenceError(
                    "Refusing to write an artifact whose toolchain evidence is "
                    "incomplete",
                    "\n\n    ".join(problems),
                    "The image is not evidence of anything its own passport "
                    "cannot account for.",
                )
            print(sidecar_section(
                block,
                inputs_reference(args.inputs_document, args.inputs_sha256),
                args.indent))
            return 0

        if args.command == "inputs-sha256":
            # Which input manifest this sidecar says it is bound to, and
            # nothing else. The qualifier asks this before it can hold the
            # manifest FILE to the digest; asking it as its own question keeps
            # the qualify rows machine-readable as three tab-separated fields.
            #
            # Silent for a legacy sidecar, which names no manifest and is not
            # thereby corrupt.
            try:
                document = json.loads(Path(args.evidence).read_text())
            except (OSError, json.JSONDecodeError):
                return 0
            if document.get("schema") != EVIDENCE_SCHEMA:
                return 0
            reference = document.get("inputs")
            if isinstance(reference, dict) and not validate_inputs(reference):
                print(reference["sha256"])
            return 0

        if args.command == "qualify":
            rows, _ = qualify_with_inputs(
                args.evidence, builder_dir, profile=args.profile,
                artifact_sha256=args.artifact_sha256)
            for status, label, detail in rows:
                print(f"{status}\t{label}\t{detail}")
            return 0

    except EvidenceError as err:
        print(f"\n✗ {err.what}", file=sys.stderr)
        if err.why:
            print(f"\n  {err.why}", file=sys.stderr)
        if err.fix:
            print(f"\n  {err.fix}", file=sys.stderr)
        print(file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
