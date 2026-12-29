"""
InfluxDB line protocol builders.

Builds line protocol strings for the four InfluxDB measurements:
  sensor_data          — from MEASUREMENT payloads
  node_diagnostics     — from diagnostics object (all except calibration)
  node_battery         — from battery/usb_present fields
  calibration_stream   — from CALIBRATION payloads

Line protocol format:
  measurement,tag=val,tag=val field=val,field=val timestamp_ns

All timestamps are Unix nanoseconds. InfluxDB 1.8 expects this
precision by default.

Escaping rules (InfluxDB line protocol):
  - Tag values: escape spaces, commas, equals
  - Field string values: double-quote, escape inner quotes
  - Integers: append 'i' suffix
  - Booleans: true/false (no quotes)
"""


def _escape_tag(value: str) -> str:
    """Escape a tag value for line protocol."""
    return (
        value.replace("\\", "\\\\")
        .replace(" ", "\\ ")
        .replace(",", "\\,")
        .replace("=", "\\=")
    )


def _ts_nanoseconds(ts: int | float) -> int:
    """Convert a Unix timestamp (seconds) to nanoseconds."""
    return int(ts * 1_000_000_000)


def build_sensor_data(
    node_id: str,
    measurement_id: str,
    payload: dict,
    ts_ns: int,
    generation_id: str | None = None,
    *,
    receipt_time: bool = False,
) -> str | None:
    """Build line protocol for sensor_data measurement.

    Tags: node_id, measurement_id, unit (when known), power_policy
    Fields: value (only when semantic), raw (optional), uncalibrated,
            unscaled, receipt_time, runtime_mode

    Raw-vs-semantic truth: when the node reports no ``value`` the point is
    written WITHOUT a ``value`` field. Storing raw ADC in ``value`` would make
    every history query return an ADC count under a pH/µS/cm/% unit. Absence is
    the honest representation; ``raw`` preserves the durable evidence.

    Returns None when the payload carries nothing worth storing.
    """
    # Tags
    tags = [
        f"node_id={_escape_tag(node_id)}",
        f"measurement_id={_escape_tag(measurement_id)}",
    ]
    unit = payload.get("unit")
    if isinstance(unit, str) and unit.strip():
        # An unscaled analog device has no unit to claim yet; omitting the tag
        # is truthful and keeps the series free of a placeholder unit.
        tags.append(f"unit={_escape_tag(unit)}")
    if generation_id:
        tags.append(f"registration_generation={_escape_tag(generation_id)}")
    if payload.get("power_policy") in ("wired", "battery", "backup"):
        tags.append(
            f"power_policy={_escape_tag(str(payload['power_policy']))}"
        )

    # Fields
    fields = []
    value = payload.get("value")
    if value is not None:
        fields.append(f"value={float(value)}")

    raw = payload.get("raw")
    if raw is not None:
        fields.append(f"raw={int(raw)}i")

    if not fields:
        return None

    # uncalibrated/unscaled: always present, default false. `uncalibrated` is
    # also the anchor selector for the "latest reading" query — it is the one
    # field guaranteed on every sensor_data point, old and new alike, so
    # LAST("uncalibrated") finds the true newest point even when it has no
    # `value`. Do not stop writing it unconditionally.
    fields.append(
        f"uncalibrated={'true' if payload.get('uncalibrated', False) else 'false'}"
    )
    fields.append(
        f"unscaled={'true' if payload.get('unscaled', False) else 'false'}"
    )
    fields.append(f"receipt_time={'true' if receipt_time else 'false'}")

    runtime_mode = payload.get("runtime_mode")
    if runtime_mode in (
        "continuous", "sleep_cycle", "conservation", "on_demand", "safe_mode"
    ):
        fields.append(f'runtime_mode="{runtime_mode}"')

    return f"sensor_data,{','.join(tags)} {','.join(fields)} {ts_ns}"


def build_node_diagnostics(
    node_id: str,
    diagnostics: dict,
    rssi: int | None,
    ts_ns: int,
    generation_id: str | None = None,
) -> str | None:
    """Build line protocol for node_diagnostics measurement.

    Tags: node_id
    Fields: rssi, heap_free, heap_min, i2c_resets, wifi_reconnects,
            mqtt_reconnects, watchdog_resets
    """
    fields = []

    if rssi is not None:
        fields.append(f"rssi={int(rssi)}i")

    for key in [
        "heap_free", "heap_min", "i2c_resets",
        "wifi_reconnects", "mqtt_reconnects", "watchdog_resets",
    ]:
        val = diagnostics.get(key)
        if val is not None:
            fields.append(f"{key}={int(val)}i")

    if not fields:
        return None

    tags = f"node_id={_escape_tag(node_id)}"
    if generation_id:
        tags += f",registration_generation={_escape_tag(generation_id)}"
    return f"node_diagnostics,{tags} {','.join(fields)} {ts_ns}"


def build_node_battery(
    node_id: str,
    payload: dict,
    ts_ns: int,
    generation_id: str | None = None,
) -> str | None:
    """Build line protocol for node_battery measurement.

    Tags: node_id
    Fields: voltage, percent, usb_present

    Written when battery object OR usb_present is present.
    """
    fields = []

    battery = payload.get("battery")
    if battery and isinstance(battery, dict):
        if battery.get("voltage") is not None:
            fields.append(f"voltage={float(battery['voltage'])}")
        if battery.get("percent") is not None:
            fields.append(f"percent={int(battery['percent'])}i")

    if payload.get("usb_present") is not None:
        usb = payload["usb_present"]
        fields.append(f"usb_present={'true' if usb else 'false'}")

    if not fields:
        return None

    tags = f"node_id={_escape_tag(node_id)}"
    if generation_id:
        tags += f",registration_generation={_escape_tag(generation_id)}"
    return f"node_battery,{tags} {','.join(fields)} {ts_ns}"


def build_calibration_stream(
    node_id: str,
    measurement_id: str,
    payload: dict,
    ts_ns: int,
    generation_id: str | None = None,
) -> str | None:
    """Build line protocol for calibration_stream measurement.

    Tags: node_id, measurement_id
    Fields: raw (integer ADC 0-4095)
    """
    raw = payload.get("raw")
    if raw is None:
        return None

    tags = (
        f"node_id={_escape_tag(node_id)}"
        f",measurement_id={_escape_tag(measurement_id)}"
    )
    if generation_id:
        tags += f",registration_generation={_escape_tag(generation_id)}"
    return f"calibration_stream,{tags} raw={int(raw)}i {ts_ns}"
