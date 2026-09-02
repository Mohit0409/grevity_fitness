from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.request import urlopen
import unittest

from server.gravity.admin import AdminService
from server.gravity.admin_software import AdminSoftwareService
from server.gravity.biometric import BiometricService
from server.gravity.biometric_adms import (
    GravityBiometricAdmsBridge,
    create_adms_server,
    parse_adms_request,
    parse_attlog_record,
)
from server.gravity.config import Settings
from server.gravity.database import Database
from server.gravity.membership import MembershipService
from server.gravity.notification import NotificationService


ROOT = Path(__file__).resolve().parents[2]
TEST_SECRET = "gravity-adms-integration-test-secret-key-long-enough"


class Clock:
    def __init__(self, value: int) -> None:
        self.value = value

    def __call__(self) -> float:
        return float(self.value)


class BiometricAdmsBridgeTests(unittest.TestCase):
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
        self.biometric = BiometricService(self.database, self.settings, self.admin, clock=self.clock)
        self.device = self.biometric.create_device(
            {
                "name": "Gravity Entrance F09",
                "vendor": "zkteco",
                "model": "F09",
                "deviceIdentifier": "1",
                "deviceSerial": "SIM-F09-ADMS",
                "connectionMode": "adms",
                "timezone": "Asia/Kolkata",
            },
            actor_admin_user_id="admin-1",
        )["device"]
        self.bridge = GravityBiometricAdmsBridge(self.biometric)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _member(self):
        return self.software.create_customer_bundle(
            {
                "displayName": "ADMS Member",
                "phone": "+919876543219",
                "planId": "plan-basic-monthly",
                "amountPaidPaise": 0,
                "paymentMethod": "cash",
            },
            actor_admin_user_id="admin-1",
        )["customer"]

    def test_registration_and_poll_are_admin_portal_device_state(self) -> None:
        status, body = self.bridge.handle(
            parse_adms_request("GET", "/iclock/cdata?SN=SIM-F09-ADMS&options=all")
        )
        self.assertEqual((status, body), (200, "GET OPTION FROM: SIM-F09-ADMS"))
        self.assertEqual(self.biometric.list_devices()[0]["status"], "online")
        status, body = self.bridge.handle(
            parse_adms_request("GET", "/iclock/getrequest?SN=SIM-F09-ADMS")
        )
        self.assertEqual((status, body), (200, "OK"))

    def test_observed_f09_key_value_records_map_fingerprint_and_face(self) -> None:
        finger = parse_attlog_record(
            "time=2026-09-02 17:30:55\tpin=13\teventaddr=1\tevent=0\tinoutstatus=0\tverifytype=1\tindex=91364"
        )
        face = parse_attlog_record(
            "time=2026-09-02 17:26:29\tpin=655\teventaddr=1\tevent=0\tinoutstatus=0\tverifytype=15\tindex=91360"
        )
        system = parse_attlog_record(
            "time=2026-09-02 17:30:53\tpin=0\teventaddr=1\tevent=202\tinoutstatus=2\tverifytype=200\tindex=91362"
        )
        self.assertEqual(finger.verification_type, "fingerprint")
        self.assertEqual(face.verification_type, "face")
        self.assertEqual(finger.device_event_id, "91364")
        self.assertIsNone(system)

    def test_unknown_device_is_rejected(self) -> None:
        status, body = self.bridge.handle(
            parse_adms_request("GET", "/iclock/cdata?SN=UNKNOWN-F09&options=all")
        )
        self.assertEqual((status, body), (403, "device not authorized"))

    def test_fingerprint_and_face_attlog_flow_into_existing_admin_attendance(self) -> None:
        member = self._member()
        self.biometric.create_mapping(
            {"deviceId": self.device["id"], "deviceUserId": "101", "personId": member["id"]},
            actor_admin_user_id="admin-1",
        )
        body = (
            "101\t2026-09-02 15:05:00\t0\t0\t0\t0\n"
            "101\t2026-09-02 15:08:00\t0\t15\t0\t0"
        )
        status, response = self.bridge.handle(
            parse_adms_request(
                "POST",
                "/iclock/cdata?SN=SIM-F09-ADMS&table=ATTLOG",
                body,
            )
        )
        self.assertEqual((status, response), (200, "OK:2"))
        visits = self.biometric.list_attendance(start_date="2026-09-02")["visits"]
        self.assertEqual(len(visits), 1)
        self.assertEqual(visits[0]["personId"], member["id"])
        self.assertEqual(visits[0]["verificationSummary"], "fingerprint,face")
        stats = self.biometric.attendance_stats(date="2026-09-02")
        self.assertEqual(stats["verificationCounts"].get("fingerprint"), 1)
        self.assertEqual(stats["verificationCounts"].get("face"), 1)


    def test_adms_test_connection_is_passive(self) -> None:
        result = self.biometric.test_connection(
            self.device["id"], actor_admin_user_id="admin-1"
        )
        self.assertEqual(result["status"], "offline")


    def test_adms_device_requires_known_serial(self) -> None:
        from server.gravity.biometric import BiometricValidationError

        with self.assertRaises(BiometricValidationError) as caught:
            self.biometric.create_device(
                {
                    "name": "Unbound ADMS F09",
                    "vendor": "zkteco",
                    "model": "F09",
                    "deviceIdentifier": "2",
                    "connectionMode": "adms",
                },
                actor_admin_user_id="admin-1",
            )
        self.assertIn("deviceSerial", caught.exception.fields)


    def test_loopback_http_listener_feeds_same_admin_device_state(self) -> None:
        server = create_adms_server(self.bridge)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = int(server.server_address[1])
            with urlopen(
                f"http://127.0.0.1:{port}/iclock/cdata?SN=SIM-F09-ADMS&options=all",
                timeout=2,
            ) as response:
                body = response.read().decode("utf-8")
            self.assertEqual(body, "GET OPTION FROM: SIM-F09-ADMS")
            self.assertEqual(self.biometric.list_devices()[0]["status"], "online")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
