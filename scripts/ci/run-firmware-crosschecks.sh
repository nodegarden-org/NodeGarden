#!/usr/bin/env bash
#
# run-firmware-crosschecks.sh — the firmware gate's constants against the
# pinned PlatformIO packages, required to RUN and PASS, not merely to not fail.
#
#   scripts/ci/run-firmware-crosschecks.sh      (no arguments)
#
# Run after `pio pkg install -e esp32-node`. The work, and why each rule
# exists, is in firmware_crosschecks.py next to this file: exact pytest node
# ids, no outside pytest options, NG_REQUIRE_PIO_CROSSCHECKS=1, and a JUnit
# report that must hold exactly the required checks, each once and PASSED.
# The exit status is pytest's when that is nonzero.

set -euo pipefail

exec python "$(dirname "${BASH_SOURCE[0]}")/firmware_crosschecks.py" "$@"
