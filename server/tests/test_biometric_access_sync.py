from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from server.gravity.admin import AdminService
from server.gravity.admin_software import AdminSoftwareService
from server.gravity.biometric import BiometricService, BiometricValidationError
from server.gravity.config import Settings
from server.gravity.database import Database
from server.gravity.membership import MembershipService
from server.gravity.notification import NotificationService


ROOT = Path(__file__).resolve().parents[2]
TEST_SECRET = "gravity-biometric-access-sync-test-secret-key-long-enough"


class Clock:
    def __init__(self, value: int) -> None:
        self.value = value

    def __call__(self) -> float:
        return float(self.value)


class BiometricAccessSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = TemporaryDirectory()
        root = Path(self.temporary.name)
        self.settings = Settings.load(
            root_dir=ROOT,
            environ={
                "SECRET_KEY": TEST_SECRET,
                "GRAVITY_DATA_DIR": str(root / "data"),
                "GRAVITY_LOG_DIR": str(root / "logs"),
                "GRAVITY_BACKUP_DIR": str(root / "backups"),
                "APP_BASE_URL": "http://127.0.0.1:8787",
            },
        )
        self.settings.ensure_directories()
        self.database = Database(self.settings.database_path, self.settings.migrations_dir)
        self.database.migrate()
        self.clock = Clock(int(datetime(2026, 9, 2, 9, 30, tzinfo=timezone.utc).timestamp()))
        self.admin = AdminService(self.database, self.settings, clock=self.clock)
        self.memberships = MembershipService(self.database, clock=self.clock)
        self.notifications = NotificationService(self.database, self.memberships, self.settings, clock=self.clock)
        with self.database.session() as connection:
            connection.execute(
                "INSERT INTO admin_users(id,username,password_hash,role,status,encrypted_totp_secret,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("admin-1", "owner", "x", "owner", "active", "x", self.clock.value, self.clock.value),
            )
        for plan_id in ("plan-basic-monthly", "plan-pro-monthly", "plan-elite-monthly"):
            self.memberships.update_plan(plan_id, {"status": "active"}, actor_admin_user_id="admin-1")
        self.software = AdminSoftwareService(
            self.database, self.memberships, self.admin, self.notifications, clock=self.clock
        )
        self.biometric = BiometricService(
            self.database, self.settings, self.admin, clock=self.clock
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def create_device(self, serial: str = "SIM-F09-ACCESS") -> dict[str, object]:
        return self.biometric.create_device(
            {
                "name": "Gravity Entrance F09",
                "vendor": "zkteco",
                "model": "F09",
                "deviceIdentifier": serial,
                "deviceSerial": serial,
                "connectionMode": "adms",
                "timezone": "Asia/Kolkata",
            },
            actor_admin_user_id="admin-1",
        )["device"]

    def create_member(self, suffix: str = "20") -> dict[str, object]:
        return self.software.create_customer_bundle(
            {
                "displayName": f"Access Member {suffix}",
                "phone": f"+9198765432{suffix}",
                "planId": "plan-basic-monthly",
                "amountPaidPaise": 0,
                "paymentMethod": "cash",
            },
            actor_admin_user_id="admin-1",
        )["customer"]

    def map_member(self, device: dict[str, object], member: dict[str, object], pin: str = "101") -> dict[str, object]:
        return self.biometric.create_mapping(
            {"deviceId": device["id"], "deviceUserId": pin, "personId": member["id"]},
            actor_admin_user_id="admin-1",
        )["mapping"]

    def test_mapping_queues_simulator_access_and_confirms(self) -> None:
        device = self.create_device()
        member = self.create_member("20")
        self.map_member(device, member)
        rows = self.biometric.access_sync_status(device_id=device["id"])
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["desiredEnabled"])
        self.assertIsNotNone(rows[0]["validFrom"])
        self.assertIsNotNone(rows[0]["validUntil"])
        self.assertEqual(rows[0]["command"]["state"], "pending")
        self.assertEqual(rows[0]["latestStage"], "desired")

        result = self.biometric.simulate_access_command(
            device["id"], actor_admin_user_id="admin-1"
        )
        self.assertTrue(result["processed"])
        self.assertEqual(len(result["wireCommands"]), 2)
        self.assertIn(":DATA UPDATE user ", result["wireCommands"][0])
        self.assertIn(":DATA UPDATE userauthorize ", result["wireCommands"][1])
        rows = self.biometric.access_sync_status(device_id=device["id"])
        self.assertEqual(rows[0]["command"]["state"], "acked")
        self.assertEqual(rows[0]["latestStage"], "device_confirmed")
        with self.database.session() as connection:
            reported = connection.execute(
                "SELECT enabled FROM biometric_device_users WHERE device_id=? AND device_user_id='101'",
                (device["id"],),
            ).fetchone()
        self.assertTrue(bool(reported["enabled"]))

    def test_customer_disable_refresh_queues_disable(self) -> None:
        device = self.create_device("SIM-F09-DISABLE")
        member = self.create_member("21")
        self.map_member(device, member, "102")
        self.biometric.simulate_access_command(device["id"], actor_admin_user_id="admin-1")

        self.software.update_customer(
            member["id"], {"status": "disabled"}, actor_admin_user_id="admin-1"
        )
        refreshed = self.biometric.refresh_person_access(
            member["id"], actor_admin_user_id="admin-1"
        )
        self.assertEqual(refreshed["commandsQueued"], 1)
        rows = self.biometric.access_sync_status(device_id=device["id"])
        self.assertFalse(rows[0]["desiredEnabled"])
        self.assertEqual(rows[0]["command"]["action"], "disable_user")
        disabled = self.biometric.simulate_access_command(device["id"], actor_admin_user_id="admin-1")
        self.assertEqual(len(disabled["wireCommands"]), 1)
        self.assertIn(":DATA DELETE userauthorize Pin=102", disabled["wireCommands"][0])
        self.assertNotIn("DATA DELETE user ", disabled["wireCommands"][0])
        rows = self.biometric.access_sync_status(device_id=device["id"])
        self.assertEqual(rows[0]["latestStage"], "device_confirmed")

    def test_owner_deleted_member_queues_full_f09_user_delete_and_clears_mapping_after_ack(self) -> None:
        device = self.create_device("SIM-F09-DELETE")
        member = self.create_member("35")
        self.map_member(device, member, "135")
        self.biometric.simulate_access_command(device["id"], actor_admin_user_id="admin-1")

        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            deleted = self.software._delete_member_in_connection(
                connection, member["id"], actor_admin_user_id="admin-1"
            )
            queued = self.biometric.access_sync.queue_delete_person_user(
                connection, member["id"], actor_admin_user_id="admin-1"
            )
            connection.commit()
        self.assertEqual(deleted["status"], "deleted")
        self.assertTrue(queued["mapped"])
        self.assertTrue(queued["queued"])
        self.assertEqual(queued["deviceUserId"], "135")

        removed = self.biometric.simulate_access_command(device["id"], actor_admin_user_id="admin-1")
        self.assertEqual(len(removed["wireCommands"]), 1)
        self.assertIn(":DATA DELETE user Pin=135", removed["wireCommands"][0])
        self.assertNotIn("userauthorize", removed["wireCommands"][0])
        with self.database.session() as connection:
            mapping = connection.execute(
                "SELECT enabled,enrolled_status FROM biometric_person_mappings WHERE person_id=?",
                (member["id"],),
            ).fetchone()
            desired = connection.execute(
                "SELECT 1 FROM biometric_access_desired WHERE device_id=? AND device_user_id='135'",
                (device["id"],),
            ).fetchone()
            reported = connection.execute(
                "SELECT 1 FROM biometric_device_users WHERE device_id=? AND device_user_id='135'",
                (device["id"],),
            ).fetchone()
        self.assertEqual((int(mapping["enabled"]), mapping["enrolled_status"]), (0, "registered"))
        self.assertIsNone(desired)
        self.assertIsNone(reported)

    def test_real_adms_serial_never_queues_or_executes(self) -> None:
        device = self.create_device("NYU7251400254")
        member = self.create_member("22")
        self.map_member(device, member, "103")
        rows = self.biometric.access_sync_status(device_id=device["id"])
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["command"])
        self.assertFalse(rows[0]["simulatorOnly"])
        with self.assertRaises(BiometricValidationError):
            self.biometric.simulate_access_command(device["id"], actor_admin_user_id="admin-1")

    def test_real_outbound_audit_metadata_is_not_labeled_simulator_only(self) -> None:
        device = self.create_device("NYU7251400254")
        member = self.create_member("26")
        armed_settings = replace(
            self.settings,
            biometric_adms_enabled=True,
            biometric_adms_real_outbound_enabled=True,
            biometric_adms_real_outbound_serials=("NYU7251400254",),
            biometric_adms_real_outbound_pins=("107",),
        )
        armed = BiometricService(self.database, armed_settings, self.admin, clock=self.clock)
        armed.create_mapping(
            {"deviceId": device["id"], "deviceUserId": "107", "personId": member["id"]},
            actor_admin_user_id="admin-1",
        )
        rows = armed.access_sync_status(device_id=device["id"])
        self.assertEqual(rows[0]["command"]["state"], "pending")
        armed.reconcile_device_access(device["id"], actor_admin_user_id="admin-1")
        with self.database.session() as connection:
            desired = connection.execute(
                "SELECT detail_json FROM biometric_access_sync_audit WHERE device_id=? AND stage='desired' ORDER BY id DESC LIMIT 1",
                (device["id"],),
            ).fetchone()
            audits = connection.execute(
                "SELECT action,metadata_json FROM admin_audit_log WHERE action IN ('biometric_access_refreshed','biometric_access_reconciled') ORDER BY id",
            ).fetchall()
        self.assertFalse(json.loads(desired["detail_json"])["simulatorOnly"])
        self.assertTrue(audits)
        self.assertTrue(all(not json.loads(row["metadata_json"])["simulatorOnly"] for row in audits))
    def test_stage3_batch_queues_only_allowlisted_real_pins(self) -> None:
        device = self.create_device("NYU7251400254")
        armed_settings = replace(
            self.settings,
            biometric_adms_enabled=True,
            biometric_adms_real_outbound_enabled=True,
            biometric_adms_batch_outbound_enabled=True,
            biometric_adms_real_outbound_serials=("NYU7251400254",),
            biometric_adms_real_outbound_pins=("107", "108"),
        )
        armed = BiometricService(self.database, armed_settings, self.admin, clock=self.clock)
        for suffix, pin in (("27", "107"), ("28", "108"), ("29", "109")):
            member = self.create_member(suffix)
            armed.create_mapping(
                {"deviceId": device["id"], "deviceUserId": pin, "personId": member["id"]},
                actor_admin_user_id="admin-1",
            )
        with self.database.session() as connection:
            rows = connection.execute(
                "SELECT device_user_id,state FROM biometric_access_commands WHERE device_id=? ORDER BY device_user_id",
                (device["id"],),
            ).fetchall()
        self.assertEqual([(row["device_user_id"], row["state"]) for row in rows], [("107", "pending"), ("108", "pending")])

    def test_stage3_force_reconcile_queues_enabled_and_disabled_batch_targets(self) -> None:
        device = self.create_device("NYU7251400254")
        member_enabled = self.create_member("30")
        member_disabled = self.create_member("31")
        self.map_member(device, member_enabled, "107")
        self.map_member(device, member_disabled, "108")
        self.software.update_customer(
            member_disabled["id"], {"status": "disabled"}, actor_admin_user_id="admin-1"
        )
        self.biometric.refresh_person_access(member_disabled["id"], actor_admin_user_id="admin-1")
        with self.database.session() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM biometric_access_commands").fetchone()[0], 0
            )
        armed_settings = replace(
            self.settings,
            biometric_adms_enabled=True,
            biometric_adms_real_outbound_enabled=True,
            biometric_adms_batch_outbound_enabled=True,
            biometric_adms_real_outbound_serials=("NYU7251400254",),
            biometric_adms_real_outbound_pins=("107", "108"),
        )
        armed = BiometricService(self.database, armed_settings, self.admin, clock=self.clock)
        result = armed.reconcile_device_access(device["id"], actor_admin_user_id="admin-1")
        self.assertEqual(result["commandsQueued"], 2)
        with self.database.session() as connection:
            rows = connection.execute(
                "SELECT device_user_id,action,state FROM biometric_access_commands WHERE device_id=? ORDER BY device_user_id",
                (device["id"],),
            ).fetchall()
        self.assertEqual(
            [(row["device_user_id"], row["action"], row["state"]) for row in rows],
            [("107", "upsert_user", "pending"), ("108", "disable_user", "pending")],
        )
        with self.assertRaisesRegex(ValueError, "zero open F09 commands"):
            armed.reconcile_device_access(device["id"], actor_admin_user_id="admin-1")

    def test_reconcile_leaves_unmanaged_reported_user_untouched(self) -> None:
        device = self.create_device("SIM-F09-RECON")
        member = self.create_member("23")
        self.map_member(device, member, "104")
        self.biometric.simulate_access_command(device["id"], actor_admin_user_id="admin-1")
        with self.database.session() as connection:
            connection.execute(
                "INSERT INTO biometric_device_users(id,device_id,device_user_id,display_name,enabled,synced_at) "
                "VALUES ('legacy-row',?,'999','Legacy User',1,?)",
                (device["id"], self.clock.value),
            )
            connection.commit()
        result = self.biometric.reconcile_device_access(
            device["id"], actor_admin_user_id="admin-1"
        )
        self.assertEqual(result["unmanagedReported"], 1)
        self.assertEqual(result["commandsQueued"], 0)
        with self.database.session() as connection:
            legacy = connection.execute(
                "SELECT enabled FROM biometric_device_users WHERE id='legacy-row'"
            ).fetchone()
        self.assertTrue(bool(legacy["enabled"]))

    def test_unlink_queues_simulator_disable(self) -> None:
        device = self.create_device("SIM-F09-UNLINK")
        member = self.create_member("24")
        mapping = self.map_member(device, member, "105")
        self.biometric.simulate_access_command(device["id"], actor_admin_user_id="admin-1")
        self.biometric.remove_mapping(mapping["id"], actor_admin_user_id="admin-1")
        rows = self.biometric.access_sync_status(device_id=device["id"])
        self.assertFalse(rows[0]["desiredEnabled"])
        self.assertEqual(rows[0]["command"]["action"], "disable_user")

    def test_recovery_requeues_stale_delivery_then_exhausts(self) -> None:
        device = self.create_device("SIM-F09-RECOVERY")
        member = self.create_member("25")
        self.map_member(device, member, "106")
        with self.database.session() as connection:
            command = connection.execute(
                "SELECT id FROM biometric_access_commands WHERE device_id=?",
                (device["id"],),
            ).fetchone()
            connection.execute(
                "UPDATE biometric_access_commands SET state='delivered',attempts=1,delivered_at=? WHERE id=?",
                (self.clock.value - 300, command["id"]),
            )
            connection.commit()
        result = self.biometric.access_sync.recover_commands(
            actor_admin_user_id="admin-1", retry_after_seconds=60, max_attempts=3
        )
        self.assertEqual(result["requeued"], 1)
        with self.database.session() as connection:
            state = connection.execute(
                "SELECT state FROM biometric_access_commands WHERE id=?", (command["id"],)
            ).fetchone()["state"]
        self.assertEqual(state, "pending")

        with self.database.session() as connection:
            connection.execute(
                "UPDATE biometric_access_commands SET state='delivered',attempts=3,delivered_at=? WHERE id=?",
                (self.clock.value - 300, command["id"]),
            )
            connection.commit()
        result = self.biometric.access_sync.recover_commands(
            actor_admin_user_id="admin-1", retry_after_seconds=60, max_attempts=3
        )
        self.assertEqual(result["exhausted"], 1)


if __name__ == "__main__":
    unittest.main()
