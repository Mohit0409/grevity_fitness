from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import os
import re

from .config import CONTROLLED_F09_SERIAL, Settings
from .database import Database
from .runtime import runtime_dir


def _batch_token() -> str:
    token = os.environ.get("GRAVITY_BIOMETRIC_ADMS_BATCH_TOKEN", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{24,128}", token):
        raise RuntimeError("Stage 3 batch outbound requires a fresh 24-128 character batch token")
    return token


def _consume_token(settings: Settings, token: str) -> Path:
    directory = runtime_dir(settings) / "stage3-batches"
    directory.mkdir(parents=True, exist_ok=True)
    digest = sha256(token.encode("ascii")).hexdigest()
    marker = directory / f"{digest}.queued.json"
    payload = {"tokenHash": digest, "createdAt": datetime.now(timezone.utc).isoformat()}
    try:
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as error:
        raise RuntimeError("Stage 3 batch token has already been consumed") from error
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, sort_keys=True)
        handle.write("\n")
    return marker


def queue_armed_batch(database: Database, biometric_service, settings: Settings) -> dict[str, int] | None:
    if not (settings.biometric_adms_real_outbound_enabled and settings.biometric_adms_batch_outbound_enabled):
        return None
    if settings.biometric_adms_real_outbound_serials != (CONTROLLED_F09_SERIAL,):
        raise RuntimeError("Stage 3 batch dispatch is restricted to the controlled F09 serial")
    pins = tuple(settings.biometric_adms_real_outbound_pins)
    if not 1 <= len(pins) <= 50 or len(set(pins)) != len(pins):
        raise RuntimeError("Stage 3 batch dispatch requires 1-50 unique PINs")
    token = _batch_token()
    with database.session() as connection:
        owner = connection.execute(
            "SELECT id FROM admin_users WHERE role='owner' AND status='active' ORDER BY created_at,id LIMIT 1"
        ).fetchone()
        devices = connection.execute(
            "SELECT id FROM biometric_devices WHERE device_serial=? AND enabled=1 AND connection_mode='adms'",
            (CONTROLLED_F09_SERIAL,),
        ).fetchall()
        open_count = int(connection.execute(
            "SELECT COUNT(*) FROM biometric_access_commands WHERE state IN ('pending','delivered')"
        ).fetchone()[0])
        placeholders = ",".join("?" for _ in pins)
        desired = connection.execute(
            f"SELECT device_user_id FROM biometric_access_desired WHERE device_id=? AND device_user_id IN ({placeholders})",
            (str(devices[0]["id"]) if len(devices) == 1 else "", *pins),
        ).fetchall() if pins else []
    if owner is None or len(devices) != 1:
        raise RuntimeError("Stage 3 batch dispatch requires one active owner and one controlled F09")
    if open_count:
        raise RuntimeError("Stage 3 batch dispatch requires zero open F09 commands")
    if {str(row["device_user_id"]) for row in desired} != set(pins):
        raise RuntimeError("Stage 3 batch PIN allowlist does not exactly match desired access rows")
    marker = _consume_token(settings, token)
    result = biometric_service.reconcile_device_access(
        str(devices[0]["id"]), actor_admin_user_id=str(owner["id"])
    )
    if int(result.get("commandsQueued", -1)) != len(pins) or int(result.get("openCommands", -1)) != 0:
        raise RuntimeError("Stage 3 batch reconcile did not queue the exact allowlisted batch")
    with database.session() as connection:
        rows = connection.execute(
            "SELECT device_user_id FROM biometric_access_commands WHERE state IN ('pending','delivered') ORDER BY rowid"
        ).fetchall()
    if {str(row["device_user_id"]) for row in rows} != set(pins) or len(rows) != len(pins):
        raise RuntimeError("Stage 3 batch open command set does not match the allowlist")
    try:
        marker.chmod(0o600)
    except OSError:
        pass
    return {"targets": len(pins), "commandsQueued": len(rows)}
