from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from server.gravity.admin import AdminService
from server.gravity.admin_software import AdminSoftwareService
from server.gravity.biometric import BiometricService
from server.gravity.config import Settings
from server.gravity.database import Database
from server.gravity.membership import MembershipService
from server.gravity.notification import NotificationService

ROOT = Path(__file__).resolve().parents[2]
TEST_SECRET = "gravity-f09-stale-isolation-test-secret-key-long-enough"
SERIAL = "NYU7251400254"


class Clock:
    def __init__(self, value: int) -> None:
        self.value = value

    def __call__(self) -> float:
        return float(self.value)


class F09StaleIsolationTests(unittest.TestCase):
    def test_stale_member_command_cannot_block_another_member(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            clock = Clock(int(datetime(2026, 10, 3, 6, 30, tzinfo=timezone.utc).timestamp()))
            settings = Settings.load(root_dir=ROOT, environ={
                "SECRET_KEY": TEST_SECRET,
                "GRAVITY_DATA_DIR": str(root / "data"),
                "GRAVITY_LOG_DIR": str(root / "logs"),
                "GRAVITY_BACKUP_DIR": str(root / "backups"),
                "APP_BASE_URL": "http://127.0.0.1:8787",
                "GRAVITY_BIOMETRIC_ADMS_ENABLED": "true",
                "GRAVITY_BIOMETRIC_ADMS_OPERATIONAL_OUTBOUND_ENABLED": "true",
            })
            settings.ensure_directories()
            db = Database(settings.database_path, settings.migrations_dir)
            db.migrate()
            admin = AdminService(db, settings, clock=clock)
            memberships = MembershipService(db, clock=clock)
            notifications = NotificationService(db, memberships, settings, clock=clock)
            with db.session() as c:
                c.execute(
                    "INSERT INTO admin_users(id,username,password_hash,role,status,encrypted_totp_secret,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                    ("admin-1", "owner", "x", "owner", "active", "x", clock.value, clock.value),
                )
            for plan in ("plan-basic-monthly", "plan-pro-monthly", "plan-elite-monthly"):
                memberships.update_plan(plan, {"status": "active"}, actor_admin_user_id="admin-1")
            software = AdminSoftwareService(db, memberships, admin, notifications, clock=clock)
            bio = BiometricService(db, settings, admin, clock=clock)
            device = bio.create_device({
                "name": "Gravity Entrance F09",
                "vendor": "zkteco",
                "model": "F09",
                "deviceIdentifier": SERIAL,
                "deviceSerial": SERIAL,
                "connectionMode": "adms",
                "timezone": "Asia/Kolkata",
            }, actor_admin_user_id="admin-1")["device"]
            with db.session() as c:
                c.execute(
                    "UPDATE biometric_devices SET status='online',last_seen_at=?,updated_at=? WHERE id=?",
                    (clock.value, clock.value, device["id"]),
                )
                c.commit()

            def member(suffix: str):
                return software.create_customer_bundle({
                    "displayName": f"Gravity Member {suffix}",
                    "phone": f"+9198765432{suffix}",
                    "planId": "plan-basic-monthly",
                    "amountPaidPaise": 0,
                    "paymentMethod": "cash",
                }, actor_admin_user_id="admin-1")["customer"]

            def map_member(person, pin: str):
                return bio.create_mapping({
                    "deviceId": device["id"],
                    "deviceUserId": pin,
                    "personId": person["id"],
                    "enrolledStatus": "registered",
                }, actor_admin_user_id="admin-1")["mapping"]

            first = member("40")
            map_member(first, "140")
            self.assertTrue(bio.access_sync.poll_wire_commands(device["id"]))
            with db.session() as c:
                row = c.execute(
                    "SELECT id,state FROM biometric_access_commands WHERE device_user_id='140' ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
                first_command_id = row["id"]
                self.assertEqual(row["state"], "delivered")

            clock.value += 121
            with db.session() as c:
                c.execute(
                    "UPDATE biometric_devices SET status='online',last_seen_at=?,updated_at=? WHERE id=?",
                    (clock.value, clock.value, device["id"]),
                )
                c.commit()

            second = member("41")
            map_member(second, "141")
            with db.session() as c:
                second_state = c.execute(
                    "SELECT state FROM biometric_access_commands WHERE device_user_id='141' ORDER BY rowid DESC LIMIT 1"
                ).fetchone()["state"]
            self.assertEqual(second_state, "pending")

            self.assertTrue(bio.access_sync.poll_wire_commands(device["id"]))
            with db.session() as c:
                first_state = c.execute(
                    "SELECT state FROM biometric_access_commands WHERE id=?", (first_command_id,)
                ).fetchone()["state"]
                second_state = c.execute(
                    "SELECT state FROM biometric_access_commands WHERE device_user_id='141' ORDER BY rowid DESC LIMIT 1"
                ).fetchone()["state"]
            self.assertEqual(first_state, "exhausted")
            self.assertEqual(second_state, "delivered")


if __name__ == "__main__":
    unittest.main()
