"""
MQTT credential bootstrap.

On first boot: generates random passwords for both broker roles,
stores plaintext in hub_secrets (for recovery/flashing) and
Mosquitto-compatible hashes in broker_credentials.

On subsequent boots: validates that active credentials exist
for both roles. Missing credentials are fatal (operator must
restore from backup or reset).

Requires the `mosquitto_passwd` binary (from the `mosquitto`
package) when bootstrapping is needed. Missing binary is fatal —
no plaintext fallback. Production images must include it.
"""

import logging
import os
import secrets
import shutil
import sqlite3
import string
import subprocess
import tempfile
from datetime import datetime, timezone

log = logging.getLogger(__name__)

# Credential roles and their fixed usernames (from DOCKER_COMPOSE.md)
ROLES = {
    "node_shared": "nodegarden_nodes",
    "hub_internal": "nodegarden_hub",
}


class MosquittoPasswdMissingError(RuntimeError):
    """Raised when mosquitto_passwd is required but not available."""


class CredentialMissingError(RuntimeError):
    """Raised when a canonical plaintext secret is absent."""


def secret_key_for_role(role: str) -> str:
    """hub_secrets.secret_key holding the canonical plaintext for a role.

    Single source of the key convention — bootstrap, rotation, the
    password_file generator and the flash config blob all resolve the
    canonical secret through this function.
    """
    return f"mqtt:{role}:password"


def is_mosquitto_hash(value: str) -> bool:
    """True if `value` looks like a mosquitto_passwd hash rather than plaintext.

    mosquitto_passwd emits crypt-style records ("$7$..." for PBKDF2-SHA512,
    "$6$" for the older SHA512 format). Generated plaintext passwords are
    alphanumeric/URL-safe and never start with "$", so this cleanly
    separates a derived hash from a plaintext value stored by mistake.
    """
    return value.startswith("$")


def read_plaintext_secret(conn: sqlite3.Connection, role: str) -> str:
    """Read the canonical plaintext MQTT secret for a broker role.

    This is the ONLY credential a node may be provisioned with — the
    ESP32 performs MQTT AUTH with it. Never hand out
    broker_credentials.password_hash: that is the derived broker-side
    representation and is not a usable password.
    """
    row = conn.execute(
        "SELECT secret_blob FROM hub_secrets "
        "WHERE secret_key = ? AND status = 'active'",
        (secret_key_for_role(role),),
    ).fetchone()
    if row is None:
        raise CredentialMissingError(
            f"No active plaintext MQTT secret for role '{role}'. "
            "The credential store is incomplete — restore from backup "
            "or re-run the init container to re-bootstrap."
        )
    return row[0]


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _generate_password(length: int = 32) -> str:
    """Generate a cryptographically random password.

    URL-safe characters only — no quoting issues in config files
    or MQTT connection strings.
    """
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _generate_credential_id() -> str:
    return f"bc_{secrets.token_hex(8)}"


def _generate_secret_id() -> str:
    return f"sec_{secrets.token_hex(8)}"


def _check_mosquitto_passwd_available() -> None:
    """Verify mosquitto_passwd is on PATH before any DB writes.

    Raises MosquittoPasswdMissingError with an actionable message
    if missing. Called at the start of bootstrap_credentials() when
    new credentials need to be generated.
    """
    if shutil.which("mosquitto_passwd") is None:
        raise MosquittoPasswdMissingError(
            "mosquitto_passwd binary not found on PATH. "
            "The hub Docker image must include the 'mosquitto' package "
            "(not just 'mosquitto-clients'). Check your Dockerfile."
        )


def _compute_mosquitto_hash(username: str, password: str) -> str:
    """Compute a Mosquitto-compatible password hash.

    Shells out to mosquitto_passwd. The binary must be available
    (checked upfront by _check_mosquitto_passwd_available).
    Any failure here is fatal — no fallback.
    """
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".pw", delete=False
        ) as tmp:
            tmp_path = tmp.name

        subprocess.run(
            ["mosquitto_passwd", "-b", "-c", tmp_path, username, password],
            check=True,
            capture_output=True,
            text=True,
        )

        with open(tmp_path, "r") as f:
            line = f.readline().strip()

        # Line format: "username:$7$hash..."
        if ":" in line:
            return line.split(":", 1)[1]
        return line
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _has_active_credential(
    conn: sqlite3.Connection, role: str
) -> bool:
    row = conn.execute(
        "SELECT 1 FROM broker_credentials "
        "WHERE role = ? AND status = 'active'",
        (role,),
    ).fetchone()
    return row is not None


def _bootstrap_role(
    conn: sqlite3.Connection, role: str, username: str
) -> None:
    """Generate and store credentials for one broker role."""
    password = _generate_password()
    now = _now_iso()

    # Store plaintext in hub_secrets (for recovery/flashing)
    secret_id = _generate_secret_id()
    conn.execute(
        """
        INSERT INTO hub_secrets (
            secret_id, secret_key, secret_type,
            secret_blob, label, status,
            created_at, updated_at
        ) VALUES (?, ?, 'mqtt_password', ?, ?, 'active', ?, ?)
        """,
        (
            secret_id,
            secret_key_for_role(role),
            password,
            f"MQTT password for {role} ({username})",
            now,
            now,
        ),
    )

    # Compute Mosquitto-compatible hash
    password_hash = _compute_mosquitto_hash(username, password)

    # Store hash in broker_credentials
    credential_id = _generate_credential_id()
    conn.execute(
        """
        INSERT INTO broker_credentials (
            broker_credential_id, role, username,
            password_hash, status, created_at, updated_at
        ) VALUES (?, ?, ?, ?, 'active', ?, ?)
        """,
        (credential_id, role, username, password_hash, now, now),
    )

    log.info("Bootstrapped %s credentials (username: %s)", role, username)


def bootstrap_credentials(db_path: str) -> None:
    """Ensure active MQTT credentials exist for both roles.

    First boot: generates credentials for any missing role.
    Subsequent boots: validates both roles have active credentials.

    Raises MosquittoPasswdMissingError if new credentials need to be
    generated but mosquitto_passwd is not on PATH.
    """
    conn = sqlite3.connect(db_path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")

    try:
        missing = [
            role for role in ROLES
            if not _has_active_credential(conn, role)
        ]

        if not missing:
            log.info("MQTT credentials valid for both roles")
            return

        # Pre-flight: fail fast with a clear message before any DB writes
        _check_mosquitto_passwd_available()

        conn.execute("BEGIN")
        try:
            for role in missing:
                _bootstrap_role(conn, role, ROLES[role])
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


def reconcile_credentials(db_path: str) -> list[str]:
    """Repair broker_credentials rows that hold plaintext instead of a hash.

    A hub that ran the pre-fix rotation endpoint wrote a *new plaintext*
    into broker_credentials.password_hash while leaving hub_secrets and the
    Mosquitto password_file untouched. Such an install has a password_hash
    that is neither a hash nor the credential the broker actually accepts.

    This repairs the derived representation from the canonical plaintext in
    hub_secrets. It deliberately does NOT rotate: the existing secret keeps
    working, so no already-flashed node is locked out without user action.
    Safe to run on every start — a correct install is a no-op.

    Returns the list of roles that were repaired.
    """
    conn = sqlite3.connect(db_path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")

    repaired: list[str] = []
    try:
        stale = []
        for role in ROLES:
            row = conn.execute(
                "SELECT username, password_hash FROM broker_credentials "
                "WHERE role = ? AND status = 'active'",
                (role,),
            ).fetchone()
            # No row: bootstrap_credentials owns that case, not this one.
            if row is None or is_mosquitto_hash(row[1]):
                continue
            stale.append((role, row[0]))

        if not stale:
            return repaired

        # Pre-flight before any DB write, mirroring bootstrap.
        _check_mosquitto_passwd_available()

        # Compute every hash before opening the transaction so a
        # mosquitto_passwd failure cannot leave a half-repaired state.
        rehashed = []
        for role, username in stale:
            plaintext = read_plaintext_secret(conn, role)
            rehashed.append(
                (role, _compute_mosquitto_hash(username, plaintext))
            )

        now = _now_iso()
        conn.execute("BEGIN")
        try:
            for role, password_hash in rehashed:
                conn.execute(
                    "UPDATE broker_credentials "
                    "SET password_hash = ?, updated_at = ? "
                    "WHERE role = ? AND status = 'active'",
                    (password_hash, now, role),
                )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

        repaired = [role for role, _ in rehashed]
        log.warning(
            "Repaired plaintext-in-password_hash for role(s): %s. "
            "The existing credential was preserved — no node was locked "
            "out. Re-run rotation if a new credential was intended.",
            ", ".join(repaired),
        )
        return repaired
    finally:
        conn.close()
