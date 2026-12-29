"""One configured MQTT-speaking simulated node."""

from __future__ import annotations

import json
import random
import threading
import time
from typing import Any, Callable

from .contracts import normalize, validate
from .measurements import ValueGenerator
from .scenario import BrokerConfig, NodeConfig


DIAGNOSTICS = {
    "i2c_resets": 0,
    "heap_free": 180000,
    "heap_min": 150000,
    "wifi_reconnects": 0,
    "mqtt_reconnects": 0,
    "watchdog_resets": 0,
}


def create_mqtt_client(client_id: str):
    try:
        import paho.mqtt.client as mqtt
    except ImportError as exc:
        raise RuntimeError(
            "paho-mqtt is required; run: pip install -r tools/nodesim/requirements.txt"
        ) from exc
    try:
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION1, client_id=client_id)
    except AttributeError:  # paho-mqtt 1.x
        return mqtt.Client(client_id=client_id)


class SimulatedNode:
    def __init__(
        self,
        spec: NodeConfig,
        broker: BrokerConfig,
        *,
        mqtt_client=None,
        clock: Callable[[], float] = time.time,
        rng: random.Random | None = None,
        restart_delay: float = 0.5,
        sleeper: Callable[[float], None] = time.sleep,
    ):
        self.spec = spec
        self.broker = broker
        self.client = mqtt_client or create_mqtt_client(f"nodesim-{spec.node_id}")
        self.clock = clock
        self.generator = ValueGenerator(rng or random.Random(), spec.values)
        self.diagnostics = dict(DIAGNOSTICS)
        self.restart_delay = restart_delay
        self.sleeper = sleeper
        self.next_due: dict[str, float] = {}
        self.connected = False
        self.provisioned = spec.provisioned
        self.config_version = spec.config_version
        # Learned from the first command that carries it, and echoed on every
        # status message afterwards. The hub drops status from a generation it
        # is not expecting, so a node that never echoes one is invisible to it.
        self.node_generation: str | None = spec.node_generation
        self._restart_thread: threading.Thread | None = None
        self._normal_started_at: float | None = None
        self.silent = False
        self._auto_silence_disabled = False
        self._camera_capture_counter = 0
        self._manual_camera_results: dict[str, tuple[str, str | None, str | None]] = {}
        self._manual_camera_this_boot: set[str] = set()
        self.camera_busy = False
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        if broker.username is not None:
            self.client.username_pw_set(broker.username, broker.password)

    @property
    def node_id(self) -> str:
        return self.spec.node_id

    def connect(self) -> None:
        self.client.connect(self.broker.host, self.broker.port, self.broker.keepalive)
        self.client.loop_start()

    def stop(self) -> None:
        self.client.disconnect()
        self.client.loop_stop()

    def _on_connect(self, client, userdata, flags, rc, properties=None) -> None:
        if rc != 0:
            return
        self.connected = True
        if self.provisioned:
            self._enter_normal_operation()
            self.tick()
        else:
            self.client.subscribe(self._unprovisioned_cmd_topic, qos=1)
            self._publish_discovery()

    def _on_disconnect(self, client, userdata, rc, properties=None) -> None:
        self.connected = False

    def tick(self) -> int:
        if not self.connected or not self.provisioned:
            return 0
        now = self.clock()
        if (
            self.spec.silence_after is not None
            and not self._auto_silence_disabled
            and self._normal_started_at is not None
            and now - self._normal_started_at >= self.spec.silence_after
        ):
            self.silent = True
        if self.silent:
            return 0
        due = [device_id for device_id, deadline in self.next_due.items() if now >= deadline]
        if not due:
            return 0
        ts = int(now)
        count = 0
        for device_id in due:
            device = self.spec.config["devices"][device_id]
            # One generator call models one physical read, including multi-output devices.
            readings = self.generator.read_device(device_id, device)
            for measurement_id, value, unit, raw in readings:
                payload = self._payload(value, unit, ts, raw)
                self._publish(f"nodegarden/{self.node_id}/{measurement_id}", payload)
                count += 1
            interval = float(self.spec.config["intervals"][device_id])
            self.next_due[device_id] = now + interval
        return count

    def silence(self) -> None:
        self.silent = True

    def resume(self) -> int:
        self.silent = False
        self._auto_silence_disabled = True
        now = self.clock()
        self.next_due = {device_id: now for device_id in self.spec.config["devices"]}
        return self.tick()

    def emit_error(self, measurement_id: str, reason: str = "read_failed") -> None:
        device_id = self._device_for_measurement(measurement_id)
        if device_id is None:
            raise ValueError(f"unknown measurement_id {measurement_id!r}")
        payload = self._status_payload(int(self.clock()))
        payload.update({"error": reason, "device": device_id})
        self._publish(f"nodegarden/{self.node_id}/{measurement_id}", payload)

    def drift(self, measurement_id: str, target: float) -> int:
        if self._device_for_measurement(measurement_id) is None:
            raise ValueError(f"unknown measurement_id {measurement_id!r}")
        self.generator.force_value(measurement_id, target)
        device_id = self._device_for_measurement(measurement_id)
        assert device_id is not None
        self.next_due[device_id] = self.clock()
        return self.tick()

    def status(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "connected": self.connected,
            "provisioned": self.provisioned,
            "silent": self.silent,
            "config_version": self.config_version,
            "power_policy": self.spec.config["power_policy"],
            "restart_in_progress": bool(
                self._restart_thread and self._restart_thread.is_alive()
            ),
            "garden": self.spec.garden,
            "system": self.spec.system,
            "ip": self.spec.ip,
            "camera_state": self.spec.camera_state,
        }

    def publish_runtime_status(self) -> None:
        if not self.connected or not self.provisioned or not self.node_generation:
            return
        self._publish(
            f"nodegarden/{self.node_id}/runtime_status",
            {
                "node_generation": self.node_generation,
                "ip": self.spec.ip,
                "camera": {
                    "state": self.spec.camera_state,
                    "sensor": self.spec.camera_sensor,
                    "failure_code": self.spec.camera_failure_code,
                },
            },
        )

    def emit_camera(
        self,
        capture_id: str,
        *,
        resolution: str = "svga",
        ts: int | None = None,
        trigger_type: str = "scheduled",
    ) -> None:
        if self.spec.camera_state != "ready":
            raise RuntimeError("simulated camera is not ready")
        if not self.node_generation:
            raise RuntimeError("simulated node generation is unknown")
        self._publish(
            f"nodegarden/{self.node_id}/camera",
            {
                "node_generation": self.node_generation,
                "capture_id": capture_id,
                "snapshot_resolution": resolution,
                "trigger_type": trigger_type,
                "ts": int(self.clock()) if ts is None else ts,
            },
        )

    def set_ip(self, ip: str) -> None:
        self.spec.ip = ip
        self.publish_runtime_status()

    def set_camera_state(
        self,
        state: str,
        failure_code: str | None = None,
    ) -> None:
        if state not in {"not_supported", "ready", "failed"}:
            raise ValueError(f"invalid camera state {state!r}")
        self.spec.camera_state = state
        self.spec.camera_failure_code = failure_code
        self.spec.camera_sensor = None if state == "not_supported" else "OV2640"
        self.publish_runtime_status()

    def _device_for_measurement(self, measurement_id: str) -> str | None:
        from .contracts import derive_measurement_ids

        for device_id, device in self.spec.config["devices"].items():
            ids = derive_measurement_ids(device_id, device["type"]) or []
            if measurement_id in ids:
                return device_id
        return None

    @property
    def _unprovisioned_cmd_topic(self) -> str:
        return f"nodegarden/unprovisioned/{self.node_id}/cmd"

    @property
    def _hardware_info_topic(self) -> str:
        return f"nodegarden/unprovisioned/{self.node_id}/hardware_info"

    def _on_message(self, client, userdata, message) -> None:
        try:
            payload = json.loads(message.payload)
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
            self._ack("unknown", "rejected", "invalid_json", unprovisioned=not self.provisioned)
            return
        if not isinstance(payload, dict):
            self._ack("unknown", "rejected", "invalid_json", unprovisioned=not self.provisioned)
            return
        generation = payload.get("node_generation")
        # Generation is learned only from the config authority. An operative
        # command from an old registration must never move the node into that
        # registration merely because it named one.
        if payload.get("cmd") == "config" and isinstance(generation, str) and generation:
            self.node_generation = generation
        if not self.provisioned and payload.get("cmd") == "config":
            self._apply_initial_config(payload)
            return
        self._handle_command(payload, unprovisioned=not self.provisioned)

    def _apply_initial_config(self, command: dict[str, Any]) -> None:
        command_id = command.get("command_id")
        config = normalize(command)
        errors = validate(
            config,
            # BOARD capability, as the firmware checks it. Validating against a
            # `camera_module` flag the firmware never sends made the simulator
            # reject the camera config of the one board Alpha supports.
            has_camera=self.spec.camera_capable,
            psram_size=int(self.spec.hardware.get("psram_size", 0)),
        )
        if errors:
            self._ack(
                "config", "rejected", errors[0]["code"],
                unprovisioned=True, command_id=command_id,
            )
            return
        if self.spec.reject_config:
            self._ack(
                "config", "rejected", self.spec.reject_config,
                unprovisioned=True, command_id=command_id,
            )
            return
        version = command.get("config_version")
        if not isinstance(version, int):
            self._ack("config", "rejected", "config_version_required",
                      unprovisioned=True, command_id=command_id)
            return
        self.spec.config = config
        self.config_version = version
        self._ack("config", "applied", config_version=version,
                  unprovisioned=True, command_id=command_id)
        self.client.unsubscribe(self._unprovisioned_cmd_topic)
        # Empty retained publish removes the broker registration ghost.
        self.client.publish(self._hardware_info_topic, b"", qos=1, retain=True)
        self.provisioned = True
        self._enter_normal_operation()
        self.tick()

    def _handle_command(self, payload: dict[str, Any], *, unprovisioned: bool) -> None:
        cmd = payload.get("cmd")
        command_id = payload.get("command_id")
        if not isinstance(cmd, str):
            self._ack("unknown", "rejected", "unknown_command",
                      unprovisioned=unprovisioned, command_id=command_id)
            return
        if cmd == "config":
            if unprovisioned:
                self._apply_initial_config(payload)
            else:
                self._apply_live_config(payload)
        elif cmd == "camera_capture":
            self._manual_camera_capture(payload, unprovisioned=unprovisioned)
        elif cmd in {"find", "on_demand", "sleep"}:
            self._ack(cmd, "applied", unprovisioned=unprovisioned,
                      command_id=command_id)
        elif cmd in {"calibrate", "calibrate_save", "calibrate_abort", "ota", "image_ack"}:
            self._ack(
                cmd, "rejected", "not_supported_by_simulator",
                unprovisioned=unprovisioned, command_id=command_id,
            )
        else:
            self._ack(cmd, "rejected", "unknown_command",
                      unprovisioned=unprovisioned, command_id=command_id)

    def _manual_camera_capture(
        self, command: dict[str, Any], *, unprovisioned: bool
    ) -> None:
        command_id = command.get("command_id")
        generation = command.get("node_generation")
        if not isinstance(command_id, str) or not command_id:
            self._ack(
                "camera_capture", "rejected", "invalid_command",
                unprovisioned=unprovisioned,
            )
            return
        previous = self._manual_camera_results.get(command_id)
        if previous is not None:
            status, reason, capture_id = previous
            if command_id not in self._manual_camera_this_boot and status == "captured":
                # Firmware journals the command across reboot, but its RAM
                # frame cache is gone. Fail closed rather than taking a second
                # physical frame and presenting it as the old command.
                status, reason, capture_id = "rejected", "capture_failed", None
                self._manual_camera_results[command_id] = (status, reason, capture_id)
            self._ack(
                "camera_capture", status, reason,
                extra={"capture_id": capture_id} if capture_id else None,
                command_id=command_id, unprovisioned=unprovisioned,
            )
            return

        reason = None
        capture_id = None
        if unprovisioned or generation != self.node_generation:
            status, reason = "rejected", "invalid_command"
        elif self.spec.camera_state != "ready" or not self.spec.config.get("camera"):
            status, reason = "rejected", "camera_not_ready"
        elif self.camera_busy:
            status, reason = "rejected", "camera_busy"
        else:
            self._camera_capture_counter += 1
            capture_id = f"0badf00d:{self._camera_capture_counter}"
            status = "captured"
            self.emit_camera(capture_id, trigger_type="manual")
        self._manual_camera_results[command_id] = (status, reason, capture_id)
        self._manual_camera_this_boot.add(command_id)
        self._ack(
            "camera_capture", status, reason,
            extra={"capture_id": capture_id} if capture_id else None,
            command_id=command_id, unprovisioned=unprovisioned,
        )

    def _apply_live_config(self, command: dict[str, Any]) -> None:
        command_id = command.get("command_id")
        version = command.get("config_version")
        if not isinstance(version, int):
            self._ack("config", "rejected", "config_version_required",
                      command_id=command_id)
            return
        if version <= self.config_version:
            self._ack("config", "rejected", "stale_config_version",
                      command_id=command_id)
            return
        if self.spec.reject_config:
            self._ack("config", "rejected", self.spec.reject_config,
                      command_id=command_id)
            return
        config = normalize(command)
        errors = validate(
            config,
            # BOARD capability, as the firmware checks it. Validating against a
            # `camera_module` flag the firmware never sends made the simulator
            # reject the camera config of the one board Alpha supports.
            has_camera=self.spec.camera_capable,
            psram_size=int(self.spec.hardware.get("psram_size", 0)),
        )
        if errors:
            self._ack("config", "rejected", errors[0]["code"],
                      command_id=command_id)
            return
        self.spec.config = config
        self.config_version = version
        self._ack("config", "applied", config_version=version,
                  extra={"restart": True}, command_id=command_id)
        self.restart()

    def restart(self) -> None:
        """Start the contract restart path without blocking MQTT's callback thread."""
        if self._restart_thread and self._restart_thread.is_alive():
            return
        self._restart_thread = threading.Thread(
            target=self._perform_restart,
            name=f"nodesim-restart-{self.node_id}",
            daemon=True,
        )
        self._restart_thread.start()

    def wait_for_restart(self, timeout: float = 5.0) -> None:
        thread = self._restart_thread
        if thread:
            thread.join(timeout)
            if thread.is_alive():
                raise TimeoutError(f"restart timed out for {self.node_id}")

    def _perform_restart(self) -> None:
        self.connected = False
        self.client.disconnect()
        self.client.loop_stop()
        self.sleeper(self.restart_delay)
        # A full boot rebuilds runtime state; it cannot preserve a simulator-only
        # silence latch and must perform the contract's immediate first read.
        self.silent = False
        self._auto_silence_disabled = False
        self._normal_started_at = None
        self._manual_camera_this_boot.clear()
        self.diagnostics["mqtt_reconnects"] += 1
        self.client.connect(self.broker.host, self.broker.port, self.broker.keepalive)
        self.client.loop_start()

    def _enter_normal_operation(self) -> None:
        now = self.clock()
        if self._normal_started_at is None:
            self._normal_started_at = now
        self.next_due = {device_id: now for device_id in self.spec.config["devices"]}
        self.client.subscribe(f"nodegarden/{self.node_id}/cmd", qos=1)
        # Reconnect ordering mirrors firmware: accepted address/runtime truth
        # is announced before any subsequent Camera capture event.
        self.publish_runtime_status()

    def _publish_discovery(self) -> None:
        hardware = {
            "node_id": self.node_id,
            # Board identity is a flash-time declaration the firmware reports
            # back verbatim, and the hub's only source for which board this is.
            # Omitting it left every simulated node's board "unknown", which
            # meant no scenario ever exercised a board-specific decision.
            "board_profile_id": self.spec.board_profile,
            "ip": self.spec.ip,
            "fw_version": self.spec.fw_version,
            "fw_build_hash": "nodesim",
            "chip_model": "ESP32-D0WDQ6",
            "psram_size": 0,
            "flash_size": 4194304,
            "microsd": False,
            "rssi": -48,
            "discovered": self._discovered_devices(),
        }
        # The camera's RUNTIME state, exactly as the firmware publishes it: an
        # object, in the first hardware_info, before any camera config exists.
        # Deliberately NOT a `camera_module` boolean — the firmware has never
        # published one, and a simulator that invents it hides the very defect
        # that made the hub record `camera: false` for a real ESP32-CAM.
        hardware["camera"] = {
            "state": self.spec.camera_state,
            "sensor": self.spec.camera_sensor,
            "failure_code": self.spec.camera_failure_code,
        }
        hardware.update(self.spec.hardware)
        self.client.publish(
            self._hardware_info_topic,
            json.dumps(hardware, separators=(",", ":")),
            qos=1,
            retain=True,
        )

    def _discovered_devices(self) -> dict[str, Any]:
        types = [device["type"] for device in self.spec.config["devices"].values()]
        i2c = sorted({dev_type for dev_type in types if dev_type in {"bme280", "bmp280", "bh1750"}})
        onewire_count = types.count("ds18b20")
        onewire = {
            "ds18b20": [f"28:FF:00:00:00:{index:02X}" for index in range(1, onewire_count + 1)]
        }
        return {"i2c": i2c, "onewire": onewire}

    def _ack(
        self,
        cmd: str,
        status: str,
        reason: str | None = None,
        *,
        config_version: Any = None,
        unprovisioned: bool = False,
        extra: dict[str, Any] | None = None,
        command_id: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {"cmd": cmd, "status": status}
        # The hub correlates an ack by command_id and nothing else, and drops
        # one carrying the wrong generation. Both are echoed straight back from
        # the command, exactly as firmware/src/config/config_handler.cpp does.
        if command_id:
            payload["command_id"] = command_id
        if self.node_generation:
            payload["node_generation"] = self.node_generation
        if reason:
            payload["reason"] = reason
        if config_version is not None:
            payload["config_version"] = config_version
        if extra:
            payload.update(extra)
        topic = (
            f"nodegarden/unprovisioned/{self.node_id}/status"
            if unprovisioned
            else f"nodegarden/{self.node_id}/status"
        )
        self._publish(topic, payload)

    def _payload(self, value: float, unit: str, ts: int, raw: int | None) -> dict[str, Any]:
        payload = self._status_payload(ts)
        payload.update({
            "value": value,
            "unit": unit,
        })
        if raw is not None:
            payload["raw"] = raw
        return payload

    def _status_payload(self, ts: int) -> dict[str, Any]:
        power_policy = self.spec.config["power_policy"]
        payload: dict[str, Any] = {
            "ts": ts,
            "power_policy": power_policy,
            **({"node_generation": self.node_generation}
               if self.node_generation else {}),
            "runtime_mode": "continuous" if power_policy == "wired" else "sleep_cycle",
            "fw_version": self.spec.fw_version,
            "rssi": -48,
            "diagnostics": dict(self.diagnostics),
        }
        power_io = self.spec.config.get("power_io") or {}
        if "usb_detect_pin" in power_io:
            payload["usb_present"] = power_policy != "battery"
        if "battery_adc_pin" in power_io:
            payload["battery"] = {"voltage": 3.86, "percent": 72}
        return payload

    def _publish(self, topic: str, payload: dict[str, Any]) -> None:
        result = self.client.publish(topic, json.dumps(payload, separators=(",", ":")), qos=1)
        rc = getattr(result, "rc", 0)
        if rc != 0:
            raise RuntimeError(f"MQTT publish failed for {topic}: rc={rc}")
