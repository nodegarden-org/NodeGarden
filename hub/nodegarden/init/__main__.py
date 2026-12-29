"""
NodeGarden init container entry point.

Invoked as: python -m nodegarden.init
Runs once on every stack start, then exits.

Exit 0 = success, all downstream services may start.
Exit 1 = failure, stack does not start. Operator must fix
         the issue and re-run docker compose up.

All steps are idempotent — safe to re-run after any failure.
"""

import logging
import os
import sys

from .credentials import bootstrap_credentials, reconcile_credentials
from .influxdb_bootstrap import bootstrap_influxdb
from .migrate import run_migrations
from .mosquitto import generate_password_file
from .seed import run_seed

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [init] %(levelname)s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger(__name__)


def _require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Required environment variable {name} is not set")
    return value


def main() -> None:
    log.info("NodeGarden init starting")

    # Read environment (set in docker-compose.yml)
    db_path = _require_env("NODEGARDEN_SQLITE_PATH")
    password_file = _require_env("MOSQUITTO_PASSWORD_FILE")
    influxdb_url = _require_env("INFLUXDB_URL")
    influxdb_db = _require_env("INFLUXDB_DB")

    # ── Step 1: SQLite migrations ──────────────────────────────
    log.info("Step 1/5: Running SQLite migrations")
    run_migrations(db_path)

    # ── Step 2: Seed reference data ────────────────────────────
    log.info("Step 2/5: Seeding board profiles and hub settings")
    run_seed(db_path)

    # ── Step 3: MQTT credential bootstrap ──────────────────────
    log.info("Step 3/5: Bootstrapping MQTT credentials")
    bootstrap_credentials(db_path)
    # Repair installs whose password_hash holds plaintext (pre-fix
    # rotation). Idempotent and non-rotating — see reconcile_credentials.
    reconcile_credentials(db_path)

    # ── Step 4: Generate Mosquitto password_file ───────────────
    log.info("Step 4/5: Generating Mosquitto password_file")
    generate_password_file(db_path, password_file)

    # ── Step 5: InfluxDB bootstrap ─────────────────────────────
    log.info("Step 5/5: Bootstrapping InfluxDB")
    bootstrap_influxdb(influxdb_url, influxdb_db)

    log.info("NodeGarden init complete — all systems ready")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        # Known config errors get a clean message; unexpected errors
        # get the full traceback for debugging.
        from .credentials import MosquittoPasswdMissingError
        if isinstance(e, MosquittoPasswdMissingError):
            log.error("Init failed: %s", e)
        else:
            log.error("Init failed: %s", e, exc_info=True)
        sys.exit(1)
