#!/usr/bin/env bash
#
# run-firmware-host-tests.sh — compile and run the firmware's host tests.
#
#   scripts/ci/run-firmware-host-tests.sh
#
# The node firmware's unit tests are plain C++ programs that compile the REAL
# src/ files against a small Arduino shim, so they test the shipped code
# rather than a mirror of it. Each file records its own compile line in a
# `// Run:` comment at the top; this script is the same recipes in one place
# so CI and a developer run identically.
#
# HOST-GREEN IS NOT TARGET-GREEN
# ------------------------------
# These build with the host g++ at -std=c++17. The ESP32 target builds with
# the Xtensa toolchain at -std=gnu++11. A test passing here says the logic is
# right; it does NOT say the firmware compiles. Only `pio run` says that, and
# it needs the Espressif toolchain, which is why these two are separate steps.
#
# Some tests additionally need ArduinoJson, and one the pinned espMqttClient
# sources, both from PlatformIO's libdeps. Where those are absent the tests
# are SKIPPED and named, rather than silently not run.

set -uo pipefail

FIRMWARE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../firmware" && pwd)"
cd "$FIRMWARE_DIR" || exit 1

WORK="$(mktemp -d -t nodegarden-fwtest.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

ARDUINOJSON=""
for candidate in .pio/libdeps/*/ArduinoJson/src; do
  [ -d "$candidate" ] && ARDUINOJSON="$candidate" && break
done
ESPMQTTCLIENT=""
for candidate in .pio/libdeps/*/espMqttClient/src; do
  [ -f "$candidate/MqttClient.cpp" ] && ESPMQTTCLIENT="$candidate" && break
done

passed=0; failed=0; skipped=0

run_test() {
  local name="$1"; shift
  local binary="${WORK}/${name}"
  printf '── %s\n' "$name"
  if ! g++ "$@" -o "$binary" 2>"${WORK}/${name}.cc.log"; then
    echo "   COMPILE FAILED"
    sed 's/^/     /' "${WORK}/${name}.cc.log" | head -30
    failed=$((failed + 1))
    return
  fi
  if "$binary" > "${WORK}/${name}.run.log" 2>&1; then
    sed 's/^/     /' "${WORK}/${name}.run.log" | tail -3
    echo "   PASS"
    passed=$((passed + 1))
  else
    sed 's/^/     /' "${WORK}/${name}.run.log" | tail -30
    echo "   FAIL"
    failed=$((failed + 1))
  fi
}

skip_test() {
  printf '── %s\n   SKIPPED — %s\n' "$1" "$2"
  skipped=$((skipped + 1))
}

# ── Tests needing no library dependencies ─────────────────────
run_test analog_scale \
  -I src/drivers test/test_analog_scale.cpp

run_test measurement_payload \
  -I src/runtime test/test_measurement_payload.cpp

run_test mqtt_task_mode \
  -std=c++17 test/test_mqtt_task_mode.cpp

run_test board_identity \
  -std=c++17 -I test/shim -I include -I src \
  test/test_board_identity.cpp src/core/board_profile.cpp

run_test camera_port_ownership \
  -std=c++17 -I test/shim -I include -I src \
  test/test_camera_port_ownership.cpp

run_test hub_endpoint \
  -std=c++17 -I test/shim -I include -I src \
  test/test_hub_endpoint.cpp src/net/hub_endpoint.cpp

# OTA protocol v1 codec against the vectors shared with the Hub codec, then
# deliberately broken copies of it, each of which the test must reject.
run_test ota_protocol \
  -std=c++17 -Wall -Wextra -I src \
  test/test_ota_protocol.cpp \
  src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp

printf '── %s\n' ota_protocol_mutants
if python3 test/ota_protocol_mutations.py > "${WORK}/ota_protocol_mutants.log" 2>&1; then
  tail -1 "${WORK}/ota_protocol_mutants.log" | sed 's/^/     /'
  echo "   PASS"
  passed=$((passed + 1))
else
  sed 's/^/     /' "${WORK}/ota_protocol_mutants.log" | tail -30
  echo "   FAIL"
  failed=$((failed + 1))
fi

# MQTT fragment reassembly and inbound OTA topic routing up to the v1 codec,
# including every cmd/grant vector delivered in every split.
run_test mqtt_reassembly \
  -std=c++17 -Wall -Wextra -I src \
  test/test_mqtt_reassembly.cpp \
  src/net/mqtt_reassembly.cpp src/ota/ota_inbound.cpp \
  src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp

# NGJ1 journal record codec (§7.2, V1-V15) against golden records derived
# independently (struct + zlib); first check that the vector file is current.
printf '── %s\n' journal_record_vectors
if python3 test/journal_record_vectors.py --check > "${WORK}/journal_record_vectors.log" 2>&1; then
  sed 's/^/     /' "${WORK}/journal_record_vectors.log"
  echo "   PASS"
  passed=$((passed + 1))
else
  sed 's/^/     /' "${WORK}/journal_record_vectors.log" | tail -30
  echo "   FAIL"
  failed=$((failed + 1))
fi

run_test journal_record \
  -std=c++17 -Wall -Wextra -I src \
  test/test_journal_record.cpp src/ota/journal_record.cpp

# Dual-journal read and selection S1-S11 (§7.4) over a fake read-only store.
run_test journal_select \
  -std=c++17 -Wall -Wextra -I src \
  test/test_journal_select.cpp src/ota/journal_select.cpp src/ota/journal_record.cpp

# The real ESP-IDF journal adapter over an NVS stub answering as pinned IDF
# 4.4.7 does (test/shim/nvs.h): a key of another type is ReadError, not Missing.
run_test journal_nvs_esp \
  -std=c++17 -Wall -Wextra -I test/shim -I src \
  test/test_journal_nvs_esp.cpp src/ota/journal_nvs_esp.cpp \
  src/ota/journal_select.cpp src/ota/journal_record.cpp

# A/B journal write protocol W1-W5 (§7.3) over a fake store: the gate, the
# committed bytes, every fault and cut, then the selection after a reboot.
run_test journal_write \
  -std=c++17 -Wall -Wextra -I src \
  test/test_journal_write.cpp src/ota/journal_write.cpp \
  src/ota/journal_select.cpp src/ota/journal_record.cpp

# The real ESP-IDF journal write port over the 4.4.7 NVS stub, and the
# writer through it end to end.
run_test journal_nvs_esp_write \
  -std=c++17 -Wall -Wextra -DNG_NVS_SHIM_WRITE -I test/shim -I src \
  test/test_journal_nvs_esp_write.cpp src/ota/journal_nvs_esp_write.cpp \
  src/ota/journal_nvs_esp.cpp src/ota/journal_write.cpp \
  src/ota/journal_select.cpp src/ota/journal_record.cpp

# Derived journal state (§7.4 D1-D6, §5.5.1, local safety) from the selection
# and fixture running evidence; cross-checked against the writer's gate.
run_test journal_state \
  -std=c++17 -Wall -Wextra -I src \
  test/test_journal_state.cpp src/ota/journal_state.cpp src/ota/journal_write.cpp \
  src/ota/journal_select.cpp src/ota/journal_record.cpp

# Operation and baseline authorization (§4.5.4, §5.5.3, T13-T15, C-3, C-4)
# from the derived state and fixture platform, otadata and session evidence.
run_test journal_authorize \
  -std=c++17 -Wall -Wextra -I src \
  test/test_journal_authorize.cpp src/ota/journal_authorize.cpp src/ota/journal_state.cpp \
  src/ota/journal_write.cpp src/ota/journal_select.cpp src/ota/journal_record.cpp

# Pure T01 / I1 record construction (§8.1, §5.5.4, B-3/B-5) against golden
# records derived independently (struct + zlib, the Hub's fingerprint); first
# check that the vector file is current.
printf '── %s\n' journal_build_vectors
if python3 test/journal_build_vectors.py --check > "${WORK}/journal_build_vectors.log" 2>&1; then
  sed 's/^/     /' "${WORK}/journal_build_vectors.log"
  echo "   PASS"
  passed=$((passed + 1))
else
  sed 's/^/     /' "${WORK}/journal_build_vectors.log" | tail -30
  echo "   FAIL"
  failed=$((failed + 1))
fi

run_test journal_build \
  -std=c++17 -Wall -Wextra -I src \
  test/test_journal_build.cpp src/ota/journal_build.cpp src/ota/journal_authorize.cpp \
  src/ota/journal_state.cpp src/ota/journal_write.cpp src/ota/journal_select.cpp \
  src/ota/journal_record.cpp src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp

# Persistence orchestration (§8.1 T01, T13-T15; §7.3 caller rules, §7.7):
# authorize + build + write + check in one step, over a faulting fake store.
# The test compiles src/ota/journal_persist.cpp itself (a test-only writer seam).
run_test journal_persist \
  -std=c++17 -Wall -Wextra -I src \
  test/test_journal_persist.cpp src/ota/journal_build.cpp \
  src/ota/journal_authorize.cpp src/ota/journal_state.cpp src/ota/journal_write.cpp \
  src/ota/journal_select.cpp src/ota/journal_record.cpp src/ota/protocol_v1.cpp \
  src/ota/canonical_json.cpp src/ota/sha256.cpp

# OTA core, first integration path: a routed, codec-checked `ota` through
# the §5.9 gate, steps 1-9 and persistT01 to one disposition (no MQTT).
# The test compiles src/ota/journal_persist.cpp and src/ota/ota_core.cpp
# itself (test-only writer and persistT01 seams).
run_test ota_core \
  -std=c++17 -Wall -Wextra -I src \
  test/test_ota_core.cpp src/ota/ota_inbound.cpp src/ota/journal_build.cpp src/ota/journal_txn.cpp \
  src/ota/journal_authorize.cpp src/ota/journal_state.cpp src/ota/journal_write.cpp \
  src/ota/journal_select.cpp src/ota/journal_record.cpp src/ota/protocol_v1.cpp \
  src/ota/canonical_json.cpp src/ota/sha256.cpp \
  src/ota/ota_exec.cpp src/ota/candidate_image.cpp src/ota/ota_switch.cpp src/ota/post_boot.cpp

# Durable OTA admission (docs/OTA_DURABLE_ADMISSION.md). The accepted
# components plus the transaction records (journal_txn) and the Core's
# admission side, over a faulting fake store, as one transaction set:
# T01 -> T02 / T03, R-A1/R-A2, T05, T11, T16, R-D1, R-I, baselines, receipts,
# the outbound schedules. Then the running-identity parser against images
# built here and the codec's own parser.
OTA_CORE_SRC="src/ota/ota_core.cpp src/ota/journal_txn.cpp src/ota/journal_persist.cpp \
  src/ota/journal_build.cpp src/ota/journal_authorize.cpp \
  src/ota/ota_exec.cpp src/ota/candidate_image.cpp src/ota/ota_switch.cpp src/ota/post_boot.cpp src/ota/restart_budget.cpp"
run_test ota_admission \
  -std=c++17 -Wall -Wextra -I src \
  test/test_ota_admission.cpp $OTA_CORE_SRC src/ota/ota_inbound.cpp src/ota/ota_session.cpp \
  src/ota/journal_state.cpp src/ota/journal_write.cpp src/ota/journal_select.cpp \
  src/ota/journal_record.cpp src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp
RELEASE_BIN=../hub/firmware_targets/esp32/release/firmware.bin
RELEASE_ID=""
if [ -f "$RELEASE_BIN" ]; then
  RELEASE_ID="$(python3 -c "import sys, hashlib; sys.path.insert(0, 'scripts'); import fwimage
b = open('$RELEASE_BIN', 'rb').read(); print(fwimage.inspect_app_image(b)['image_length'], hashlib.sha256(b).hexdigest())" 2>/dev/null)"
fi
printf '── %s\n' image_identity
if g++ -std=c++17 -Wall -Wextra -I src test/test_image_identity.cpp src/ota/image_identity.cpp \
     src/ota/sha256.cpp -o "${WORK}/image_identity" 2>"${WORK}/image_identity.cc.log" &&
   "${WORK}/image_identity" ${RELEASE_ID:+"$RELEASE_BIN" $RELEASE_ID} > "${WORK}/image_identity.run.log" 2>&1; then
  tail -1 "${WORK}/image_identity.run.log" | sed 's/^/     /'
  echo "   PASS"
  passed=$((passed + 1))
else
  sed 's/^/     /' "${WORK}/image_identity.cc.log" "${WORK}/image_identity.run.log" 2>/dev/null | tail -20
  echo "   FAIL"
  failed=$((failed + 1))
fi

# Firmware Execution (docs/OTA_FIRMWARE_EXECUTION.md): the Core's execution
# rows (T02 begin, T04, T05, T06, T07, §5.4, activation), the Transfer
# (D1-D7), the candidate checker (fwimage.py policy port, NGFWID2) and the
# REAL ESP32 executor adapter compiled against the IDF host shim
# (test/idf_shim), over a faulting fake store; then once more as C++11 with
# ASan/UBSan. The shipped release image is checked as a D4 input too.
EXEC_SRC="$OTA_CORE_SRC src/ota/image_identity.cpp src/ota/http_get.cpp src/ota/ota_exec_esp.cpp test/idf_shim/idf_shim.cpp \
  src/ota/ota_inbound.cpp src/ota/ota_session.cpp src/ota/journal_state.cpp src/ota/journal_write.cpp \
  src/ota/journal_select.cpp src/ota/journal_record.cpp src/ota/protocol_v1.cpp src/ota/canonical_json.cpp \
  src/ota/sha256.cpp"
# D5 needs exactly one NGFWID2 marker per image: build_identity.cpp's. No
# other source may compile the 8 marker bytes into rodata (the parser keeps
# it split); checked on every object of src/ that a build compiles.
printf '── %s\n' "ngfwid2_marker_unique"
marker_bad=0
for src in src/*.cpp src/*/*.cpp; do
  [ "$src" = src/build_identity.cpp ] && continue
  obj="${WORK}/marker_$(echo "$src" | tr '/.' '__').o"
  # Objects that do not compile on the host (Arduino-only) are skipped; the
  # OTA sources all do.
  g++ -std=c++17 -O2 -w -I src -I include -I test/shim -I test/idf_shim -DNG_OTA_EXECUTOR_ESP -c "$src" -o "$obj" \
      2>/dev/null || continue
  if grep -q 'NGFWID2|' "$obj"; then echo "     $src compiles the NGFWID2 marker"; marker_bad=1; fi
done
if [ "$marker_bad" -eq 0 ]; then
  echo "   PASS"
  passed=$((passed + 1))
else
  echo "   FAIL"
  failed=$((failed + 1))
fi

for variant in c++17 c++11-sanitized; do
  printf '── %s\n' "ota_execution ($variant)"
  flags="-std=c++17"
  [ "$variant" = c++11-sanitized ] && flags="-std=c++11 -fsanitize=address,undefined -fno-sanitize-recover=all"
  # shellcheck disable=SC2086
  if g++ $flags -Wall -Wextra -DNG_OTA_EXECUTOR_ESP -I src -I test/idf_shim test/test_ota_execution.cpp $EXEC_SRC \
       -o "${WORK}/ota_execution" 2>"${WORK}/ota_execution.cc.log" &&
     "${WORK}/ota_execution" ${RELEASE_ID:+"$RELEASE_BIN"} > "${WORK}/ota_execution.run.log" 2>&1; then
    tail -1 "${WORK}/ota_execution.run.log" | sed 's/^/     /'
    echo "   PASS"
    passed=$((passed + 1))
  else
    sed 's/^/     /' "${WORK}/ota_execution.cc.log" "${WORK}/ota_execution.run.log" 2>/dev/null | grep -E 'FAIL|error' | head -20
    echo "   FAIL"
    failed=$((failed + 1))
  fi
done

# Post-Boot Validation, Confirmation and Recovery (docs/OTA_POST_BOOT_RECOVERY.md):
# the same harness across simulated boots: the pinned bootloader model of the
# IDF shim, a new Core per boot over the same store, the REAL ESP32 trial
# controls (src/ota/ota_boot_esp.cpp, NG_OTA_DEFERRED_VALIDATION) over the
# shim's app_update model; faults at every journal and otadata boundary.
for variant in c++17 c++11-sanitized; do
  printf '── %s\n' "ota_post_boot ($variant)"
  flags="-std=c++17"
  [ "$variant" = c++11-sanitized ] && flags="-std=c++11 -fsanitize=address,undefined -fno-sanitize-recover=all"
  # shellcheck disable=SC2086
  if g++ $flags -Wall -Wextra -DNG_OTA_EXECUTOR_ESP -DNG_OTA_DEFERRED_VALIDATION -I src -I test/idf_shim \
       test/test_ota_post_boot.cpp $EXEC_SRC src/ota/ota_boot_esp.cpp \
       -o "${WORK}/ota_post_boot" 2>"${WORK}/ota_post_boot.cc.log" &&
     "${WORK}/ota_post_boot" > "${WORK}/ota_post_boot.run.log" 2>&1; then
    tail -1 "${WORK}/ota_post_boot.run.log" | sed 's/^/     /'
    echo "   PASS"
    passed=$((passed + 1))
  else
    sed 's/^/     /' "${WORK}/ota_post_boot.cc.log" "${WORK}/ota_post_boot.run.log" 2>/dev/null | grep -E 'FAIL|error' | head -20
    echo "   FAIL"
    failed=$((failed + 1))
  fi
done

# Post-boot local readiness (re-acceptance finding 1): main.cpp's appReady()
# and loop()'s scheduler build, extracted verbatim, with the real scheduler
# whose own parse can fail, through the real Core and trial controls.
printf '── %s\n' app_ready_extract
# shellcheck disable=SC2086
if [ -z "$ARDUINOJSON" ]; then
  skip_test app_ready_extract "ArduinoJson not found (run 'pio pkg install' once)"
elif python3 test/app_ready_extract.py "${WORK}/app-ready" "$ARDUINOJSON" $EXEC_SRC src/ota/ota_boot_esp.cpp \
     > "${WORK}/app-ready.log" 2>&1; then
  tail -1 "${WORK}/app-ready.log" | sed 's/^/     /'
  echo "   PASS"
  passed=$((passed + 1))
else
  grep -E 'FAIL|error|failed' "${WORK}/app-ready.log" | head -20 | sed 's/^/     /'
  echo "   FAIL"
  failed=$((failed + 1))
fi

# The registration identity (issue #48): main.cpp's hello evidence, runtime
# status and stored-config build, config_handler.cpp's camera command check
# and camera_runtime.cpp's event attribution, extracted verbatim, over the
# real config parsing, CameraService, ProvisionedStatus and V1 hello encoder.
printf '── %s\n' registration_identity
if [ -z "$ARDUINOJSON" ]; then
  skip_test registration_identity "ArduinoJson not found (run 'pio pkg install' once)"
elif python3 test/registration_identity_extract.py "${WORK}/registration-identity" "$ARDUINOJSON" \
     > "${WORK}/registration-identity.log" 2>&1; then
  tail -1 "${WORK}/registration-identity.log" | sed 's/^/     /'
  echo "   PASS"
  passed=$((passed + 1))
else
  grep -E 'FAIL|error|failed' "${WORK}/registration-identity.log" | head -20 | sed 's/^/     /'
  echo "   FAIL"
  failed=$((failed + 1))
fi

# The configuration transition barrier and full-length generation validation
# (issue #48, R4 F2 / F5): the real ConfigHandler, ConfigStore and
# ConfigValidate with the extracted main.cpp / camera runtime code.
printf '── %s\n' config_transition
if [ -z "$ARDUINOJSON" ]; then
  skip_test config_transition "ArduinoJson not found (run 'pio pkg install' once)"
elif python3 test/config_transition_extract.py "${WORK}/config-transition" "$ARDUINOJSON" \
     > "${WORK}/config-transition.log" 2>&1; then
  tail -1 "${WORK}/config-transition.log" | sed 's/^/     /'
  echo "   PASS"
  passed=$((passed + 1))
else
  grep -E 'FAIL|error|failed' "${WORK}/config-transition.log" | head -20 | sed 's/^/     /'
  echo "   FAIL"
  failed=$((failed + 1))
fi

# The same two configuration harnesses under ASan / UBSan (issue #48, R4).
printf '── %s\n' config_identity_sanitized
if [ -z "$ARDUINOJSON" ]; then
  skip_test config_identity_sanitized "ArduinoJson not found (run 'pio pkg install' once)"
elif NG_HOST_CXXFLAGS="-g -fsanitize=address,undefined -fno-sanitize-recover=undefined" \
     python3 test/config_transition_extract.py "${WORK}/config-transition-san" "$ARDUINOJSON" \
       > "${WORK}/config-identity-san.log" 2>&1 &&
     NG_HOST_CXXFLAGS="-g -fsanitize=address,undefined -fno-sanitize-recover=undefined" \
     python3 test/registration_identity_extract.py "${WORK}/registration-identity-san" "$ARDUINOJSON" \
       >> "${WORK}/config-identity-san.log" 2>&1; then
  grep -E 'checks' "${WORK}/config-identity-san.log" | sed 's/^/     /'
  echo "   PASS"
  passed=$((passed + 1))
else
  grep -E 'FAIL|error|failed|Sanitizer' "${WORK}/config-identity-san.log" | head -20 | sed 's/^/     /'
  echo "   FAIL"
  failed=$((failed + 1))
fi

# Behavioral post-boot mutations: the unchanged multi-boot suite must pass,
# then each deliberately broken implementation must fail an assertion.
printf '── %s\n' ota_post_boot_mutants
if python3 test/post_boot_mutations.py --output "${WORK}/post-boot-mutants" > "${WORK}/post-boot-mutants.log" 2>&1; then
  tail -1 "${WORK}/post-boot-mutants.log" | sed 's/^/     /'
  echo "   PASS"
  passed=$((passed + 1))
else
  tail -30 "${WORK}/post-boot-mutants.log"
  echo "   FAIL"
  failed=$((failed + 1))
fi

# Session/grant lifecycle, step 1 (§5.9, §4.5.2, §4.5.13, C-5, C-6): the
# live connection's identity, grant and challenge, cleared on disconnect,
# revoked for the connection by a same-rev conflict, fed to the accepted
# authorizer and Core (no MQTT, no journal write).
run_test ota_session \
  -std=c++17 -Wall -Wextra -I src \
  test/test_ota_session.cpp src/ota/ota_session.cpp $OTA_CORE_SRC \
  src/ota/journal_state.cpp src/ota/journal_write.cpp src/ota/journal_select.cpp \
  src/ota/journal_record.cpp src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp

# The H3-B `ota` answer (§4.5.12, P2): exact rejected / protocol_unsupported
# bytes, the identifier domains and the buffer bounds, linked alone.
run_test legacy_ota \
  -std=c++17 -Wall -Wextra -I src \
  test/test_legacy_ota.cpp src/ota/legacy_ota.cpp

# The session hello (§4.5.1): the contract's examples byte for byte, every
# journal state through the real loader, fail-closed values, the
# connect/retry/refresh scheduler. Every hello it builds is then parsed by the
# Hub's own codec (hub/nodegarden/ota/protocol.py).
HELLO_SRC="src/ota/ota_hello.cpp src/ota/journal_state.cpp src/ota/journal_write.cpp \
  src/ota/journal_select.cpp src/ota/journal_record.cpp"
run_test ota_hello \
  -std=c++17 -Wall -Wextra -I src \
  test/test_ota_hello.cpp src/ota/ota_session.cpp $HELLO_SRC \
  src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp
printf '── %s\n' "ota_hello_hub_codec"
if [ -x "${WORK}/ota_hello" ] && "${WORK}/ota_hello" "${WORK}/hello_corpus.txt" > /dev/null 2>&1 &&
   python3 test/session_e2e.py --corpus "${WORK}/hello_corpus.txt" > "${WORK}/hello_corpus.log" 2>&1; then
  tail -1 "${WORK}/hello_corpus.log" | sed 's/^/     /'
  echo "   PASS"
  passed=$((passed + 1))
else
  sed 's/^/     /' "${WORK}/hello_corpus.log" 2>/dev/null | tail -20
  echo "   FAIL"
  failed=$((failed + 1))
fi

# ── Tests needing ArduinoJson ─────────────────────────────────
if [ -n "$ARDUINOJSON" ]; then
  run_test camera_core \
    -std=c++17 -I test/shim -I test -I include -I src -I "$ARDUINOJSON" \
    test/test_camera_core.cpp \
    src/camera/camera_types.cpp src/camera/capture_id.cpp \
    src/camera/capture_cache.cpp src/camera/camera_service.cpp \
    src/camera/camera_config.cpp src/camera/camera_capability.cpp \
    src/camera/manual_capture_journal.cpp \
    src/camera/camera_event.cpp src/camera/camera_http_contract.cpp \
    src/runtime/provisioned_status.cpp

  run_test camera_stream \
    -std=c++17 -I test/shim -I test -I include -I src -I "$ARDUINOJSON" \
    test/test_camera_stream.cpp \
    src/camera/camera_types.cpp src/camera/capture_id.cpp \
    src/camera/capture_cache.cpp src/camera/camera_service.cpp \
    src/camera/camera_stream.cpp src/camera/camera_http_contract.cpp

  # The production MQTT message path (mqtt_client.cpp, offline client stub):
  # OTA-marked payloads never reach the legacy handler as ArduinoJson reads
  # them, v1 messages are validated by the codec, and the legacy handler's
  # H3-B `ota` branch answers protocol_unsupported (§4.5.12).
  run_test mqtt_inbound \
    -std=c++17 -Wall -Wextra -I test/shim -I include -I src -isystem "$ARDUINOJSON" \
    test/test_mqtt_inbound.cpp \
    src/net/mqtt_reassembly.cpp src/ota/ota_inbound.cpp src/ota/legacy_ota.cpp \
    src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp \
    src/ota/ota_session.cpp src/ota/ota_session_link.cpp $HELLO_SRC $OTA_CORE_SRC \
    src/config/config_validate.cpp src/core/board_profile.cpp

  # The session's MQTT connection lifecycle (step 2A): the production hooks
  # in mqtt_client.cpp drive the accepted Tracker with RF-backed ids from a
  # fake RNG. mqtt_client.cpp owns the OTA core, so the core links; the test
  # never calls beginOta (no store: no OTA input is processed).
  run_test mqtt_session_link \
    -std=c++17 -Wall -Wextra -I test/shim -I include -I src -isystem "$ARDUINOJSON" \
    test/test_mqtt_session_link.cpp \
    src/ota/ota_session.cpp src/ota/ota_session_link.cpp $HELLO_SRC $OTA_CORE_SRC \
    src/net/mqtt_reassembly.cpp src/ota/ota_inbound.cpp \
    src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp
else
  skip_test camera_core "ArduinoJson not present (run 'pio pkg install -e esp32-node')"
  skip_test camera_stream "ArduinoJson not present (run 'pio pkg install -e esp32-node')"
  skip_test mqtt_inbound "ArduinoJson not present (run 'pio pkg install -e esp32-node')"
  skip_test mqtt_session_link "ArduinoJson not present (run 'pio pkg install -e esp32-node')"
fi

# The session control plane (docs/OTA_SESSION_CONTROL_PLANE.md): real
# wifi_manager.cpp and mqtt_client.cpp over the REAL espMqttClient 1.7.3
# client and parser with an offline transport (the claims depend on the
# library's ordering): connection lifecycle, Wi-Fi-loss barrier, hello /
# challenge / grant negotiation and timers. Then the same node, driven from
# test/session_e2e.py against the PRODUCTION Hub session handler, discovery,
# removal and quarantine over an isolated SQLite database. That needs a Python
# with the Hub's runtime dependencies: HUB_PYTHON (default python3).
HUB_PYTHON="${HUB_PYTHON:-python3}"
if [ -n "$ARDUINOJSON" ] && [ -n "$ESPMQTTCLIENT" ]; then
  SESSION_SRC="src/net/wifi_manager.cpp src/ota/ota_session.cpp src/ota/ota_session_link.cpp \
    $HELLO_SRC $OTA_CORE_SRC src/net/mqtt_reassembly.cpp src/ota/ota_inbound.cpp \
    src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp \
    $ESPMQTTCLIENT/MqttClient.cpp $ESPMQTTCLIENT/TypeDefs.cpp $ESPMQTTCLIENT/Packets/*.cpp \
    $ESPMQTTCLIENT/Transport/ClientPosixIPAddress.cpp"
  # emc_host_memory.h: the library's own low-memory refusal, made reachable
  # on the host (publication-failure cases of the outbound budget).
  run_test mqtt_session_control \
    -std=c++17 -Wall -Wextra -I test/pinned_mqtt -I test/shim -I include -I src \
    -isystem "$ARDUINOJSON" -isystem "$ESPMQTTCLIENT" -include test/pinned_mqtt/emc_host_memory.h \
    test/test_mqtt_session_control.cpp $SESSION_SRC

  if ! PYTHONDONTWRITEBYTECODE=1 "$HUB_PYTHON" -c "import fastapi" >/dev/null 2>&1; then
    skip_test session_e2e "no Hub runtime dependencies in HUB_PYTHON=$HUB_PYTHON (set HUB_PYTHON)"
  else
    printf '── %s\n' "session_e2e"
    if g++ -std=c++17 -Wall -Wextra -I test/pinned_mqtt -I test/shim -I include -I src \
         -isystem "$ARDUINOJSON" -isystem "$ESPMQTTCLIENT" test/session_e2e_node.cpp $SESSION_SRC \
         -o "${WORK}/session_e2e_node" 2>"${WORK}/session_e2e.cc.log" &&
       PYTHONDONTWRITEBYTECODE=1 TMPDIR="$WORK" "$HUB_PYTHON" test/session_e2e.py "${WORK}/session_e2e_node" \
         > "${WORK}/session_e2e.log" 2>&1; then
      tail -1 "${WORK}/session_e2e.log" | sed 's/^/     /'
      echo "   PASS"
      passed=$((passed + 1))
    else
      sed 's/^/     /' "${WORK}/session_e2e.cc.log" "${WORK}/session_e2e.log" 2>/dev/null | tail -30
      echo "   FAIL"
      failed=$((failed + 1))
    fi
  fi
  # Durable admission (docs/OTA_DURABLE_ADMISSION.md): the same production
  # node with the OTA core installed over a file-backed fake NVS and the
  # host-only test_fake executor, against the PRODUCTION Hub creation,
  # delivery, ack routing, admission and receipt ledger (test gate only).
  if ! PYTHONDONTWRITEBYTECODE=1 "$HUB_PYTHON" -c "import fastapi" >/dev/null 2>&1; then
    skip_test admission_e2e "no Hub runtime dependencies in HUB_PYTHON=$HUB_PYTHON (set HUB_PYTHON)"
    skip_test baseline_e2e "no Hub runtime dependencies in HUB_PYTHON=$HUB_PYTHON (set HUB_PYTHON)"
    skip_test q1_mutations_classifier "no Hub runtime dependencies in HUB_PYTHON=$HUB_PYTHON (set HUB_PYTHON)"
  else
    printf '── %s\n' "admission_e2e"
    # The node is built with the executor adapter over the IDF host shim
    # (NG_OTA_EXECUTOR_ESP); it binds it only when started with an artifact
    # file (execution_e2e.py), so admission_e2e.py runs it executor-less.
    # With NG_OTA_DEFERRED_VALIDATION it also binds the real trial controls
    # (src/ota/ota_boot_esp.cpp), but only when started with a device file
    # (post_boot_e2e.py); the admission and execution runs are unchanged.
    if g++ -std=c++17 -Wall -Wextra -DNG_OTA_TEST_EXECUTOR -DNG_OTA_EXECUTOR_ESP -DNG_OTA_DEFERRED_VALIDATION \
         -I test/pinned_mqtt -I test/shim -I test/idf_shim -I include -I src \
         -isystem "$ARDUINOJSON" -isystem "$ESPMQTTCLIENT" test/admission_e2e_node.cpp $SESSION_SRC \
         src/ota/image_identity.cpp src/ota/http_get.cpp src/ota/ota_exec_esp.cpp test/idf_shim/idf_shim.cpp \
         src/ota/ota_boot_esp.cpp \
         -o "${WORK}/admission_e2e_node" 2>"${WORK}/admission_e2e.cc.log" &&
       PYTHONDONTWRITEBYTECODE=1 TMPDIR="$WORK" "$HUB_PYTHON" test/admission_e2e.py "${WORK}/admission_e2e_node" \
         > "${WORK}/admission_e2e.log" 2>&1; then
      tail -1 "${WORK}/admission_e2e.log" | sed 's/^/     /'
      echo "   PASS"
      passed=$((passed + 1))
    else
      sed 's/^/     /' "${WORK}/admission_e2e.cc.log" "${WORK}/admission_e2e.log" 2>/dev/null | grep -v '^     \s' | tail -30
      echo "   FAIL"
      failed=$((failed + 1))
    fi
    # Firmware Execution, cross-language: the same node with the real
    # executor adapter against the production Hub store, creation, delivery,
    # admission, ledger and H3-B (test gate only).
    printf '── %s\n' "execution_e2e"
    if [ -x "${WORK}/admission_e2e_node" ] &&
       PYTHONDONTWRITEBYTECODE=1 TMPDIR="$WORK" "$HUB_PYTHON" test/execution_e2e.py "${WORK}/admission_e2e_node" \
         > "${WORK}/execution_e2e.log" 2>&1; then
      tail -1 "${WORK}/execution_e2e.log" | sed 's/^/     /'
      echo "   PASS"
      passed=$((passed + 1))
    else
      sed 's/^/     /' "${WORK}/execution_e2e.log" 2>/dev/null | grep -v '^     \s' | tail -30
      echo "   FAIL"
      failed=$((failed + 1))
    fi
    # Post-Boot, cross-language and across boots: the same node over a
    # persistent shim device (the pinned bootloader model at every start) and
    # the real trial controls, against the production ledger, H3-B lifecycle
    # and health verification (test gate only).
    printf '── %s\n' "post_boot_e2e"
    if [ -x "${WORK}/admission_e2e_node" ] &&
       PYTHONDONTWRITEBYTECODE=1 TMPDIR="$WORK" "$HUB_PYTHON" test/post_boot_e2e.py "${WORK}/admission_e2e_node" \
         > "${WORK}/post_boot_e2e.log" 2>&1; then
      tail -1 "${WORK}/post_boot_e2e.log" | sed 's/^/     /'
      echo "   PASS"
      passed=$((passed + 1))
    else
      sed 's/^/     /' "${WORK}/post_boot_e2e.log" 2>/dev/null | grep -v '^     \s' | tail -30
      echo "   FAIL"
      failed=$((failed + 1))
    fi
    # The USB baseline (issue #48): the shipped and the erased otadata
    # through the pinned bootloader model, with the hello's cfg and
    # runtime_status from main.cpp's production code (null and configured
    # camera), to the automatic baseline and OTA eligibility.
    printf '── %s\n' "baseline_e2e"
    mkdir -p "${WORK}/baseline-e2e"
    if PYTHONDONTWRITEBYTECODE=1 TMPDIR="$WORK" "$HUB_PYTHON" test/baseline_e2e.py "${WORK}/baseline-e2e" \
         "$ARDUINOJSON" "$ESPMQTTCLIENT" > "${WORK}/baseline_e2e.log" 2>&1; then
      tail -1 "${WORK}/baseline_e2e.log" | sed 's/^/     /'
      echo "   PASS"
      passed=$((passed + 1))
    else
      sed 's/^/     /' "${WORK}/baseline_e2e.log" 2>/dev/null | grep -v '^     \s' | tail -30
      echo "   FAIL"
      failed=$((failed + 1))
    fi
    # The mutation runner's classifier (issue #48, R4c): an exception, an
    # import failure or an unfinished harness is never counted as a kill.
    printf '── %s\n' "q1_mutations_classifier"
    node_bin=$(command -v node || true)
    if PYTHONDONTWRITEBYTECODE=1 python3 test/q1_mutations.py --self-test --hub-python "$HUB_PYTHON" \
         ${node_bin:+--node "$node_bin"} --require pytest > "${WORK}/q1_classifier.log" 2>&1; then
      tail -1 "${WORK}/q1_classifier.log" | sed 's/^/     /'
      echo "   PASS"
      passed=$((passed + 1))
    else
      grep -v '^ok ' "${WORK}/q1_classifier.log" | sed 's/^/     /' | tail -20
      echo "   FAIL"
      failed=$((failed + 1))
    fi
  fi
else
  skip_test mqtt_session_control "ArduinoJson or espMqttClient not present (run 'pio pkg install -e esp32-node')"
  skip_test session_e2e "ArduinoJson or espMqttClient not present (run 'pio pkg install -e esp32-node')"
  skip_test admission_e2e "ArduinoJson or espMqttClient not present (run 'pio pkg install -e esp32-node')"
  skip_test post_boot_e2e "ArduinoJson or espMqttClient not present (run 'pio pkg install -e esp32-node')"
  skip_test baseline_e2e "ArduinoJson or espMqttClient not present (run 'pio pkg install -e esp32-node')"
  skip_test q1_mutations_classifier "ArduinoJson or espMqttClient not present (run 'pio pkg install -e esp32-node')"
fi

echo
echo "firmware host tests: ${passed} passed, ${failed} failed, ${skipped} skipped"
[ "$failed" -eq 0 ]
