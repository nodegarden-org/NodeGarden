#!/usr/bin/env bash
set -u

# Manual live-stack diagnostic: capture representative frontend-facing API
# responses. This is intentionally not exhaustive and does not replace the
# package.json contract tests. By default it writes Markdown to stdout; set
# OUT=/path/to/report.md when a persistent report is explicitly wanted.
BASE="${BASE:-http://127.0.0.1:8080/api}"

NODE="${NODE:-ngtest1}"
CAM_NODE="${CAM_NODE:-ngcamtest}"
OTA_NODE="${OTA_NODE:-ngotatest}"

OUT="${OUT:-}"

check() {
  local label="$1"
  local path="$2"

  echo
  echo "## $label"
  echo
  echo "\`GET $path\`"
  echo

  local tmp
  tmp="$(mktemp)"

  local code
  code="$(curl -sS -o "$tmp" -w "%{http_code}" "$BASE$path" || true)"

  echo "HTTP $code"
  echo
  echo '```json'

  if jq . "$tmp" >/dev/null 2>&1; then
    jq . "$tmp" | sed -n '1,80p'
  else
    sed -n '1,40p' "$tmp"
  fi

  echo '```'

  rm -f "$tmp"
}

run_checks() {
  echo "# NodeGarden Frontend Contract Smoke"
  echo
  echo "Generated: $(date -Is)"
  echo "BASE: $BASE"
  echo "NODE: $NODE"
  echo "CAM_NODE: $CAM_NODE"
  echo "OTA_NODE: $OTA_NODE"

  check "Health" "/health"
  check "Garden Health" "/garden-health"

  check "Gardens" "/gardens"
  check "Nodes" "/nodes"
  check "Discovered Nodes" "/nodes/discovered"
  check "Node Detail" "/nodes/$NODE"
  check "Node Config" "/nodes/$NODE/config"
  check "Node Wiring Plan" "/nodes/$NODE/wiring-plan/current"
  check "Node Commands" "/nodes/$NODE/commands?limit=10"

  check "Latest Sensor Readings" "/data/sensors/latest"
  check "Node Sensor History" "/data/sensors?node_id=$NODE"

  check "Settings" "/settings"
  check "Notification Global" "/settings/notifications/global"
  check "Notification Channels" "/settings/notifications"
  check "Broker Credentials" "/settings/broker"

  check "Alert Rules" "/alerts/rules"
  check "Alert Events Open" "/alerts/events?lifecycle_status=open"
  check "Alert Events All" "/alerts/events"

  check "Flash Context" "/flash"
  check "Board Profiles" "/board-profiles"
  check "OTA Status" "/ota"

  check "Camera Snapshots" "/nodes/$CAM_NODE/camera/snapshots"
  check "Camera Timelapses" "/nodes/$CAM_NODE/camera/timelapse"
  check "Camera Storage" "/nodes/$CAM_NODE/camera/storage"

}

if [[ -n "$OUT" ]]; then
  run_checks > "$OUT"
  echo "Wrote $OUT"
else
  run_checks
fi
