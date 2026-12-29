"""The firmware gate's cross-checks, required to PASS — not merely to not fail.

    python scripts/ci/firmware_crosschecks.py      (CI: run-firmware-crosschecks.sh)

scripts/fwimage.py (the OTA slot gate and the release exporter) hard-codes the
pinned bootloader's RAM regions, soc.h's memory map and the partition-table
entry limit. hub/tests/test_firmware_build_provenance.py re-derives each of
them from the pinned framework and toolchain packages and SKIPS where those
are not installed — fine on a developer machine, useless as qualification: a
skipped check proves nothing and still prints green.

So this runner, used after `pio pkg install -e esp32-node`:

  * sets NG_REQUIRE_PIO_CROSSCHECKS=1, which turns a missing or wrong-version
    package into a test FAILURE instead of a skip;
  * runs exactly the REQUIRED tests, by full pytest node id (never a -k
    substring, which also matches a same-named test in another class);
  * takes no pytest options from outside: it refuses arguments,
    PYTEST_ADDOPTS and PYTEST_PLUGINS, disables plugin auto-loading and
    overrides any ini addopts;
  * then reads the JUnit report and fails unless it holds exactly the
    REQUIRED identities (classname, name), each exactly once and PASSED, and
    nothing else — so a check that is skipped, deselected by some other route,
    renamed, duplicated or stood in for by another test still fails;
  * exits with pytest's own status when that is nonzero, else 1 for a report
    that does not qualify, else 0.

The package location is $PLATFORMIO_CORE_DIR when set (CI sets it), else
PlatformIO's default ~/.platformio — see _pinned_package() in the test file.
(Review C1/C2, docs/OTA_F1_A1_FINAL_BLOCK_REMEDIATION.md.)
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

HUB_DIR = Path(__file__).resolve().parents[2] / "hub"
MODULE = "tests/test_firmware_build_provenance.py"
CLASSNAME = "tests.test_firmware_build_provenance"   # module-level functions
REQUIRED = (
    "test_the_boundary_agrees_with_the_pinned_gen_esp32part",
    "test_bootloader_regions_match_the_pinned_bootloader_elf",
    "test_memory_map_matches_the_pinned_soc_header",
)
REFUSED_ENV = ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")
# what a passing <testcase> may contain; anything else is not a plain pass
PASSING_CHILDREN = {"system-out", "system-err", "properties"}


def node_ids():
    return ["%s::%s" % (MODULE, name) for name in REQUIRED]


def check_report(report):
    """Problems with the JUnit report at `report`; empty means it qualifies."""
    try:
        root = ET.parse(report).getroot()
    except (OSError, ET.ParseError) as exc:
        return ["no readable JUnit report (%s)" % exc]
    expected = {(CLASSNAME, name) for name in REQUIRED}
    seen = {}
    problems = []
    for case in root.iter("testcase"):
        identity = (case.get("classname"), case.get("name"))
        verdicts = [child.tag for child in case if child.tag not in PASSING_CHILDREN]
        seen.setdefault(identity, []).append(verdicts[0] if verdicts else "passed")
        if identity not in expected:
            problems.append("unexpected test %s::%s in the report" % identity)
    for name in REQUIRED:
        outcomes = seen.get((CLASSNAME, name), [])
        if not outcomes:
            verdict = "NOT RUN"
        elif len(outcomes) > 1:
            verdict = "REPORTED %d TIMES (%s)" % (len(outcomes), ", ".join(outcomes))
        else:
            verdict = outcomes[0].upper()
        print("crosscheck %-58s %s" % (name, verdict))
        if verdict != "PASSED":
            problems.append("%s::%s %s" % (CLASSNAME, name, verdict))
    return problems


def main(argv):
    if argv:
        print("crosschecks: takes no arguments (got %s)" % " ".join(argv), file=sys.stderr)
        return 2
    present = [name for name in REFUSED_ENV if os.environ.get(name)]
    if present:
        print("crosschecks: refusing to qualify with %s set; the required checks "
              "take no outside pytest options" % ", ".join(present), file=sys.stderr)
        return 2
    print("PLATFORMIO_CORE_DIR=%s" % os.environ.get("PLATFORMIO_CORE_DIR",
                                                    "<unset: ~/.platformio>"),
          flush=True)
    env = dict(os.environ, NG_REQUIRE_PIO_CROSSCHECKS="1",
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    with tempfile.TemporaryDirectory(prefix="nodegarden-crosscheck.") as work:
        report = Path(work) / "crosschecks.xml"
        command = [sys.executable, "-m", "pytest", "-q", "-ra",
                   "-p", "no:cacheprovider", "-o", "addopts=",
                   "--rootdir", str(HUB_DIR), "--junitxml", str(report),
                   *node_ids()]
        status = subprocess.run(command, cwd=HUB_DIR, env=env).returncode
        problems = check_report(report)
    for problem in problems:
        print("crosschecks: %s" % problem, file=sys.stderr)
    if status:
        print("crosschecks: pytest exited %d" % status, file=sys.stderr)
        return status
    if problems:
        print("crosschecks: every required cross-check must have PASSED, "
              "exactly once, and nothing else may stand in for one", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
