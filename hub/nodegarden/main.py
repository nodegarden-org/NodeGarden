"""
FastAPI application entry point.

Uvicorn command (from docker-compose.yml Dockerfile requirements):
    uvicorn nodegarden.main:app --host 0.0.0.0 --port 8000 \
        --timeout-graceful-shutdown 25

Lifespan manages:
  Startup:  SQLite connection → InfluxDB client → Startup
            reconciliation → MQTT connect
  Shutdown: MQTT disconnect → SQLite close
"""

import asyncio
import logging
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI

from .alerts.api import router as alerts_router
from .alerts.evaluator import AlertEvaluator
from .alerts.notifier import NotificationDispatcher
from .camera.retention import RetentionPruner
from .api.errors import install_error_handlers
from .api.health import router as health_router
from .api.gardens import router as gardens_router
from .api.journal import router as journal_router
from .api.garden_health import router as garden_health_router
from .api.fleet import router as fleet_router
from .api.setup_state import router as setup_state_router
from .api.nodes import router as nodes_router
from .api.data import router as data_router
from .api.commands import router as commands_router
from .calibration.api import router as calibration_router
from .calibration.session import SessionManager as CalibrationSessionManager
from .calibration.timeout import CalibrationTimeoutService
from .analog_scaling.api import router as analog_scaling_router
from .analog_scaling.session import AnalogScalingManager
from .camera.api import router as camera_router
from .camera.image_fetcher import ImageFetcher
from .camera.notification_handler import CameraNotificationHandler
from .ingestion.runtime_status_handler import RuntimeStatusHandler
from .camera.timelapse import TimelapseRenderer
from .commands.ack_handler import AckHandler
from .commands.delivery import DeliveryEngine
from .config import Settings, load_settings
from .db.influxdb import InfluxDBClient
from .db.sqlite import SQLiteManager
from .flash.api import router as flash_router
from .ingestion.processor import IngestionProcessor
from .liveness.service import LivenessService
from .mqtt.client import MQTTClient
from .onboarding.api import router as onboarding_router
from .recipes.api import router as sensor_recipes_router
from .wiring.api import router as wiring_plan_router
from .onboarding.discovery_handler import DiscoveryHandler
from .ota.api import router as ota_router
from .flash.targets import FirmwareTargetRegistry
from .flash.release import seed_firmware_store
from .ota.firmware_store import FirmwareStore
from .ota.notifications import OtaEventPublisher
from .ota.admission import AdmissionService
from .ota.session import SessionHandler
from .settings.api import router as settings_router
from .startup import run_startup_reconciliation
from .ws.handler import router as ws_router
from .ws.manager import ConnectionManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [hub] %(levelname)s  %(name)s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger(__name__)


def _init_sqlite(settings: Settings) -> SQLiteManager:
    db = SQLiteManager(
        settings.sqlite_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
    )
    if not db.check_health():
        raise RuntimeError(
            f"Cannot connect to SQLite at {settings.sqlite_path}"
        )
    log.info("SQLite connected: %s", settings.sqlite_path)
    return db


def _init_influxdb(settings: Settings) -> InfluxDBClient:
    client = InfluxDBClient(settings.influxdb_url, settings.influxdb_db)
    if client.check_health():
        log.info("InfluxDB reachable: %s", settings.influxdb_url)
    else:
        # Not fatal — InfluxDB may still be recovering from WAL replay.
        # Hub operates in degraded mode until it's ready.
        log.warning(
            "InfluxDB not reachable at startup: %s — "
            "operating in degraded mode",
            settings.influxdb_url,
        )
    return client


def _init_mqtt(settings: Settings) -> MQTTClient:
    client = MQTTClient(
        broker_host=settings.mqtt_broker_host,
        broker_port=settings.mqtt_broker_port,
        client_id=settings.mqtt_client_id,
        reconnect_min_delay=settings.mqtt_reconnect_min_delay,
        reconnect_max_delay=settings.mqtt_reconnect_max_delay,
    )
    client.load_credentials(settings.sqlite_path)
    return client


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: startup and shutdown sequences."""
    settings = load_settings()
    log.info("NodeGarden hub starting")

    # ── Startup ────────────────────────────────────────────────

    # 1. SQLite — must succeed, everything depends on it
    db = _init_sqlite(settings)
    app.state.db = db
    app.state.settings = settings

    # 2. InfluxDB — non-fatal if unavailable
    influxdb = _init_influxdb(settings)
    app.state.influxdb = influxdb

    # 3. Startup reconciliation — before MQTT, before traffic
    run_startup_reconciliation(
        db,
        settings.snapshot_storage_path,
        settings.timelapse_storage_path,
    )

    # 4. WebSocket manager — before ingestion (events need it)
    ws_manager = ConnectionManager()
    ws_manager.set_event_loop(asyncio.get_running_loop())
    app.state.ws_manager = ws_manager

    # 5. Calibration session manager — in-memory, before ingestion
    cal_sessions = CalibrationSessionManager()
    app.state.analog_scaling = AnalogScalingManager()
    app.state.calibration_sessions = cal_sessions
    calibration_timeouts = CalibrationTimeoutService(
        db, cal_sessions, ws_manager
    )
    app.state.calibration_timeouts = calibration_timeouts

    # Connectivity service is started after all other dependencies are ready.
    liveness = LivenessService(db, ws_manager=ws_manager)
    app.state.liveness = liveness

    # 6. Ingestion pipeline — registered before MQTT connect
    notifier = NotificationDispatcher(db)
    notifier.start()
    app.state.notifier = notifier
    alert_evaluator = AlertEvaluator(db, ws_manager, notifier)
    ingestion = IngestionProcessor(
        db, influxdb, ws_manager, cal_sessions, alert_evaluator, liveness
    )

    # 7. OTA session handler — node hellos on nodegarden/session/+/hello
    #    (F1-B §5.2: challenge, promotion, grant). It negotiates sessions
    #    only; creation and dispatch stay behind the closed OTA gates. Its
    #    answers are published after each commit through the MQTT client
    #    created in step 10 (hellos only arrive once that client is up).
    ota_sessions = SessionHandler(
        db, lambda *args, **kwargs: app.state.mqtt.publish(*args, **kwargs))
    app.state.ota_sessions = ota_sessions

    # 7a. Ack handler — processes command acks from nodes. OTA operation
    #     state changes are announced from their evidence log on the existing
    #     WebSocket channels (no new event system; nothing enables OTA). A
    #     config ack that finalizes onboarding publishes the recomputed grant.
    ota_events = OtaEventPublisher(db, ws_manager)
    app.state.ota_events = ota_events
    # 7a'. OTA admission (docs/OTA_DURABLE_ADMISSION.md): every v1 status
    #      message (admission_request, durable events, v1 replies), routed by
    #      the ack handler. The production gate stays closed: every request
    #      is refused (gate_closed or earlier) and nothing is created. The
    #      firmware store (A10) is bound in step 9, before MQTT connects.
    ota_admission = AdmissionService(
        db, lambda *args, **kwargs: app.state.mqtt.publish(*args, **kwargs))
    app.state.ota_admission = ota_admission
    ack_handler = AckHandler(db, ws_manager, liveness, ota_events=ota_events,
                             ota_sessions=ota_sessions, ota_admission=ota_admission)

    # 7b. Discovery handler — processes hardware_info from new nodes
    discovery_handler = DiscoveryHandler(db, ws_manager, ota_sessions=ota_sessions)

    # 8. Camera — image fetcher + notification handler + timelapse
    tl_renderer = TimelapseRenderer(
        db, settings.timelapse_storage_path, ws_manager
    )
    app.state.timelapse_renderer = tl_renderer

    # Media retention — daily housekeeping so the SD card never fills.
    retention_pruner = RetentionPruner(db)
    retention_pruner.start()
    app.state.retention_pruner = retention_pruner

    img_fetcher = ImageFetcher(
        db, None, settings.snapshot_storage_path, ws_manager
    )
    app.state.image_fetcher = img_fetcher
    cam_handler = CameraNotificationHandler(
        db, img_fetcher, liveness, ws_manager
    )
    runtime_status_handler = RuntimeStatusHandler(db, ws_manager, liveness)

    # Correct stored connectivity silently before MQTT can deliver traffic;
    # subsequent evaluations run every 30 seconds.
    liveness.start()
    calibration_timeouts.start()

    # 9. Firmware store — for OTA + Flashing
    firmware_store = FirmwareStore(settings.firmware_storage_path)
    app.state.firmware_store = firmware_store
    app.state.settings = settings
    # Keep every firmware an earlier hub version stored addressable by its
    # SHA-256. Copy-only and idempotent; failure leaves serving unchanged.
    firmware_store.migrate()

    # 9a. A fresh install must be able to flash a node without anyone building
    # or uploading firmware first, so the release shipped in the image seeds an
    # empty store. An artifact that is already there always wins — see
    # flash/release.py for the precedence rule.
    seed_firmware_store(firmware_store)
    ota_admission.bind_firmware_store(firmware_store)

    # 9b. Firmware targets — the released factory-flash bundles (bootloader,
    # partition table, otadata) shipped with the hub. Loaded lazily and cached
    # per target; a broken bundle surfaces on the flash page, not mid-flash.
    firmware_targets = FirmwareTargetRegistry(settings.firmware_targets_path or None)
    app.state.firmware_targets = firmware_targets
    installed = firmware_targets.target_ids()
    if installed:
        log.info("Firmware targets installed: %s", ", ".join(installed))
    else:
        log.warning(
            "No firmware target bundles found at %s — factory flashing is "
            "unavailable until they are installed",
            firmware_targets.root,
        )

    # 10. MQTT — register all handlers, then connect
    mqtt_client = _init_mqtt(settings)
    mqtt_client.add_message_handler(ingestion.handle_message)
    mqtt_client.add_message_handler(ack_handler.handle_message)
    mqtt_client.add_message_handler(cam_handler.handle_message)
    mqtt_client.add_message_handler(runtime_status_handler.handle_message)
    mqtt_client.add_message_handler(discovery_handler.handle_message)
    mqtt_client.add_message_handler(ota_sessions.handle_message)
    mqtt_client.connect()
    app.state.mqtt = mqtt_client

    # 11. Delivery engine — picks up pending commands, publishes MQTT
    delivery = DeliveryEngine(
        db, mqtt_client, ws_manager,
        firmware_store=firmware_store,
        hub_base_url=settings.hub_base_url,
        ota_events=ota_events,
    )
    await delivery.start()

    log.info("NodeGarden hub ready")

    yield

    # ── Shutdown ───────────────────────────────────────────────
    log.info("NodeGarden hub shutting down")

    await delivery.stop()
    calibration_timeouts.stop()
    liveness.stop()
    notifier.stop()
    retention_pruner.stop()
    mqtt_client.disconnect()
    img_fetcher.shutdown()
    db.close()

    log.info("NodeGarden hub stopped")


app = FastAPI(
    title="NodeGarden Hub",
    version="0.1.0",
    lifespan=lifespan,
)

# Before any router: a malformed body must reach a structured 422, never a
# 500. See nodegarden.api.errors — the default handler can raise while
# rendering its own error.
install_error_handlers(app)

app.include_router(health_router)
app.include_router(gardens_router)
app.include_router(journal_router)
app.include_router(garden_health_router)
app.include_router(fleet_router)
app.include_router(setup_state_router)
# onboarding_router registered BEFORE nodes_router so /api/nodes/discovered
# doesn't match /api/nodes/{node_id}
app.include_router(onboarding_router)
# Static catalog data — no DB dependency, so ordering against the node routes
# is irrelevant.
app.include_router(sensor_recipes_router)
# Node-scoped, and registered before nodes_router for the same reason
# onboarding is: /api/nodes/{node_id}/wiring-plan must not be swallowed.
app.include_router(wiring_plan_router)
app.include_router(analog_scaling_router)
app.include_router(nodes_router)
app.include_router(data_router)
app.include_router(commands_router)
app.include_router(calibration_router)
app.include_router(camera_router)
app.include_router(alerts_router)
app.include_router(ota_router)
app.include_router(flash_router)
app.include_router(settings_router)
app.include_router(ws_router)
