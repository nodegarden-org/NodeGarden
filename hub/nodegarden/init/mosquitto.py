"""
Mosquitto password_file generator.

Reads active MQTT credentials from hub_secrets (plaintext) and
generates the password_file using mosquitto_passwd. Runs on every
stack start — the password_file is a derived artifact that may
be lost if the volume is wiped.

Atomic write: writes to a temp file, then renames. A crash during
write leaves the previous password_file intact.
"""

import logging
import os
import sqlite3
import subprocess
import tempfile
from pathlib import Path

from .credentials import _check_mosquitto_passwd_available

log = logging.getLogger(__name__)

# Maps hub_secrets.secret_key to the broker username
_SECRET_KEY_TO_USERNAME = {
    "mqtt:node_shared:password": "nodegarden_nodes",
    "mqtt:hub_internal:password": "nodegarden_hub",
}


def _read_active_credentials(
    conn: sqlite3.Connection,
) -> list[tuple[str, str]]:
    """Read active MQTT credentials from hub_secrets.

    Returns list of (username, password) pairs.
    Raises if any expected credential is missing.
    """
    credentials = []
    for secret_key, username in _SECRET_KEY_TO_USERNAME.items():
        row = conn.execute(
            "SELECT secret_blob FROM hub_secrets "
            "WHERE secret_key = ? AND status = 'active'",
            (secret_key,),
        ).fetchone()

        if row is None:
            raise RuntimeError(
                f"Missing active MQTT credential: {secret_key}. "
                "Database may be corrupt — restore from backup "
                "or delete the database to re-bootstrap."
            )

        credentials.append((username, row[0]))

    return credentials


def generate_password_file(db_path: str, password_file_path: str) -> None:
    """Generate the Mosquitto password_file from SQLite credentials.

    Uses mosquitto_passwd for hash compatibility. The file is written
    atomically (temp + rename) so a crash never leaves a corrupt file.

    Raises MosquittoPasswdMissingError if the binary is not on PATH.
    """
    # Pre-flight: fail fast with a clear message before reading DB
    _check_mosquitto_passwd_available()

    conn = sqlite3.connect(db_path, isolation_level=None)
    credentials = _read_active_credentials(conn)
    conn.close()

    if not credentials:
        raise RuntimeError("No MQTT credentials found in database")

    # Ensure target directory exists
    Path(password_file_path).parent.mkdir(parents=True, exist_ok=True)

    # Write to temp file in the same directory (for atomic rename)
    target_dir = str(Path(password_file_path).parent)
    fd, tmp_path = tempfile.mkstemp(
        dir=target_dir, prefix=".password_file_", suffix=".tmp"
    )
    os.close(fd)

    try:
        first = True
        for username, password in credentials:
            cmd = ["mosquitto_passwd", "-b"]
            if first:
                # -c creates a new file (overwrites)
                cmd.append("-c")
                first = False
            cmd.extend([tmp_path, username, password])

            result = subprocess.run(
                cmd, capture_output=True, text=True
            )
            if result.returncode != 0:
                raise RuntimeError(
                    f"mosquitto_passwd failed for {username}: "
                    f"{result.stderr.strip()}"
                )

        # Defensive: enforce 0600 before the atomic rename.
        # tempfile.mkstemp already creates with 0600 and mosquitto_passwd
        # preserves it, but pinning this explicitly guards against future
        # behaviour changes and prevents Mosquitto's world-readable warning.
        os.chmod(tmp_path, 0o600)

        # Atomic rename
        os.rename(tmp_path, password_file_path)
        log.info(
            "Generated password_file with %d credential(s) at %s",
            len(credentials),
            password_file_path,
        )

    except Exception:
        # Clean up temp file on failure
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
