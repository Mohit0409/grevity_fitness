from __future__ import annotations

from dataclasses import replace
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
        self.assertEqual(status, 200)
        self.assertIn("GET OPTION FROM: SIM-F09-ADMS", body)
        self.assertIn("Realtime=1", body)
        self.assertIn("TransInterval=1", body)
        self.assertIn("PushProtVer=3.0.1", body)
        self.assertEqual(self.biometric.list_devices()[0]["status"], "online")
        status, body = self.bridge.handle(
            parse_adms_request("GET", "/iclock/getrequest?SN=SIM-F09-ADMS")
        )
        self.assertEqual((status, body), (200, "OK"))

    def test_security_push_acc_registration_flow(self) -> None:
        status, body = self.bridge.handle(parse_adms_request(
            "GET", "/iclock/cdata?SN=SIM-F09-ADMS&options=all&pushver=3.1.2&DeviceType=acc&PushOptionsFlag=1"))
        self.assertEqual(status, 200)
        self.assertIn("registry=ok", body)
        self.assertIn("RegistryCode=", body)
        self.assertIn("PushProtVer=3.0.1", body)
        self.assertIn("Realtime=1", body)
        status, registry = self.bridge.handle(parse_adms_request(
            "POST", "/iclock/registry?SN=SIM-F09-ADMS", "DeviceType=acc,~DeviceName=F09"))
        self.assertEqual(status, 200)
        self.assertTrue(registry.startswith("RegistryCode="))
        status, config = self.bridge.handle(parse_adms_request(
            "POST", "/iclock/push?SN=SIM-F09-ADMS"))
        self.assertEqual(status, 200)
        self.assertIn("TransTables=User Transaction", config)
        self.assertIn("Realtime=1", config)
        self.assertEqual(self.bridge.handle(parse_adms_request(
            "POST", "/iclock/cdata?SN=SIM-F09-ADMS&table=options", "DeviceName=F09")), (200, "OK"))
        self.assertEqual(self.bridge.handle(parse_adms_request(
            "POST", "/iclock/cdata?SN=SIM-F09-ADMS&table=rtstate", "time=2026-09-05 20:00:00")), (200, "OK"))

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

    def test_rtlog_table_accepts_live_f09_access_records(self) -> None:
        member = self._member()
        self.biometric.create_mapping({"deviceId": self.device["id"], "deviceUserId": "506", "personId": member["id"]}, actor_admin_user_id="admin-1")
        body = ("time=2026-09-05 19:20:00\tpin=506\tcardno=0\teventaddr=1\tevent=0\tinoutstatus=0\tverifytype=1\tindex=93001\n"
                "time=2026-09-05 19:21:00\tpin=506\tcardno=0\teventaddr=1\tevent=0\tinoutstatus=0\tverifytype=15\tindex=93002\n"
                "time=2026-09-05 19:21:01\tpin=0\tcardno=0\teventaddr=1\tevent=202\tinoutstatus=2\tverifytype=200\tindex=93003")
        status, response = self.bridge.handle(parse_adms_request("POST", "/iclock/cdata?SN=SIM-F09-ADMS&table=rtlog", body))
        self.assertEqual((status, response), (200, "OK:3"))
        with self.database.session() as connection:
            rows = connection.execute("SELECT device_user_id,verification_type,is_duplicate FROM attendance_events ORDER BY event_time").fetchall()
        self.assertEqual([(r["device_user_id"], r["verification_type"], r["is_duplicate"]) for r in rows], [("506", "fingerprint", 0), ("506", "face", 1)])

    def test_transaction_table_accepts_observed_f09_access_records(self) -> None:
        member = self._member()
        self.biometric.create_mapping({"deviceId": self.device["id"], "deviceUserId": "506", "personId": member["id"]}, actor_admin_user_id="admin-1")
        body = ("time=2026-09-05 18:40:00\tpin=506\teventaddr=1\tevent=0\tinoutstatus=0\tverifytype=1\tindex=92001\n"
                "time=2026-09-05 18:41:00\tpin=506\teventaddr=1\tevent=0\tinoutstatus=0\tverifytype=15\tindex=92002\n"
                "time=2026-09-05 18:41:01\tpin=506\teventaddr=1\tevent=0\tinoutstatus=0\tverifytype=15\tindex=92003\n"
                "time=2026-09-05 18:41:02\tpin=0\teventaddr=1\tevent=202\tinoutstatus=2\tverifytype=200\tindex=92004")
        status, response = self.bridge.handle(parse_adms_request("POST", "/iclock/cdata?SN=SIM-F09-ADMS&table=transaction", body))
        self.assertEqual((status, response), (200, "OK:4"))
        with self.database.session() as connection:
            rows = connection.execute("SELECT device_user_id,verification_type,is_duplicate FROM attendance_events ORDER BY event_time").fetchall()
            visits = connection.execute("SELECT COUNT(*) FROM attendance_visits").fetchone()[0]
        self.assertEqual([(r["device_user_id"], r["verification_type"], r["is_duplicate"]) for r in rows], [("506", "fingerprint", 0), ("506", "face", 1), ("506", "face", 1)])
        self.assertEqual(visits, 1)

    def test_operlog_is_acked_discarded_and_does_not_block_following_attendance(self) -> None:
        member = self._member()
        self.biometric.create_mapping(
            {"deviceId": self.device["id"], "deviceUserId": "506", "personId": member["id"]},
            actor_admin_user_id="admin-1",
        )
        marker = "OPERLOG-TEMPLATE-MUST-NOT-PERSIST-917"
        operlog = (
            "USER PIN=506\tName=ADMS Member\tPasswd=secret\tCard=0\n"
            f"FP PIN=506\tFID=6\tSize=680\tValid=1\tTMP={marker}\n"
            f"FACE PIN=506\tSize=3052\tValid=1\tTMP={marker}"
        )
        status, response = self.bridge.handle(parse_adms_request(
            "POST", "/iclock/cdata?SN=SIM-F09-ADMS&table=OPERLOG", operlog
        ))
        self.assertEqual((status, response), (200, "OK:3"))
        with self.database.session() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM attendance_events").fetchone()[0], 0)
            for table_row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                table = str(table_row[0])
                for column in connection.execute(f'PRAGMA table_info("{table}")').fetchall():
                    if "TEXT" not in str(column[2]).upper():
                        continue
                    name = str(column[1]).replace('"', '""')
                    found = connection.execute(
                        f'SELECT 1 FROM "{table}" WHERE CAST("{name}" AS TEXT) LIKE ? LIMIT 1',
                        (f"%{marker}%",),
                    ).fetchone()
                    self.assertIsNone(found, f"OPERLOG biometric payload leaked into {table}.{column[1]}")
        attendance = "time=2026-09-05 19:20:00\tpin=506\teventaddr=1\tevent=0\tinoutstatus=0\tverifytype=1\tindex=93001"
        status, response = self.bridge.handle(parse_adms_request(
            "POST", "/iclock/cdata?SN=SIM-F09-ADMS&table=RTLOG", attendance
        ))
        self.assertEqual((status, response), (200, "OK:1"))
        with self.database.session() as connection:
            row = connection.execute(
                "SELECT device_user_id,verification_type,processing_status FROM attendance_events"
            ).fetchone()
        self.assertEqual((row["device_user_id"], row["verification_type"], row["processing_status"]),
                         ("506", "fingerprint", "stored"))

    def test_security_push_tabledata_biodata_is_acked_discarded_and_does_not_block_attendance(self) -> None:
        member = self._member()
        self.biometric.create_mapping(
            {"deviceId": self.device["id"], "deviceUserId": "506", "personId": member["id"]},
            actor_admin_user_id="admin-1",
        )
        marker = "TABLEDATA-BIODATA-TEMPLATE-MUST-NOT-PERSIST-918"
        biodata = (
            "biodata pin=506\tno=6\tindex=0\tvalid=1\tduress=0\ttype=1\t"
            f"majorver=10\tminorver=0\tformat=0\ttmp={marker}"
        )
        status, response = self.bridge.handle(parse_adms_request(
            "POST",
            "/iclock/cdata?SN=SIM-F09-ADMS&table=tabledata&tablename=biodata&count=1",
            biodata,
        ))
        self.assertEqual((status, response), (200, "biodata=1"))
        with self.database.session() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM attendance_events").fetchone()[0], 0)
            for table_row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                table = str(table_row[0])
                for column in connection.execute(f'PRAGMA table_info("{table}")').fetchall():
                    if "TEXT" not in str(column[2]).upper():
                        continue
                    name = str(column[1]).replace('"', '""')
                    found = connection.execute(
                        f'SELECT 1 FROM "{table}" WHERE CAST("{name}" AS TEXT) LIKE ? LIMIT 1',
                        (f"%{marker}%",),
                    ).fetchone()
                    self.assertIsNone(found, f"automatic biodata leaked into {table}.{column[1]}")
        attendance = "time=2026-09-05 19:20:00\tpin=506\teventaddr=1\tevent=0\tinoutstatus=0\tverifytype=1\tindex=93001"
        status, response = self.bridge.handle(parse_adms_request(
            "POST", "/iclock/cdata?SN=SIM-F09-ADMS&table=RTLOG", attendance
        ))
        self.assertEqual((status, response), (200, "OK:1"))
        with self.database.session() as connection:
            row = connection.execute(
                "SELECT device_user_id,verification_type,processing_status FROM attendance_events"
            ).fetchone()
        self.assertEqual(
            (row["device_user_id"], row["verification_type"], row["processing_status"]),
            ("506", "fingerprint", "stored"),
        )

    def test_lan_source_ip_allowlist_is_enforced(self) -> None:
        protected_settings = replace(
            self.settings,
            biometric_adms_enabled=True,
            biometric_adms_allowed_ips=("192.168.1.201",),
        )
        protected = BiometricService(self.database, protected_settings, self.admin, clock=self.clock)
        bridge = GravityBiometricAdmsBridge(protected)
        denied = bridge.handle(parse_adms_request(
            "GET", "/iclock/cdata?SN=SIM-F09-ADMS&options=all", remote_ip="192.168.1.202"
        ))
        allowed = bridge.handle(parse_adms_request(
            "GET", "/iclock/cdata?SN=SIM-F09-ADMS&options=all", remote_ip="192.168.1.201"
        ))
        self.assertEqual(denied, (403, "source not authorized"))
        self.assertEqual(allowed[0], 200)
        self.assertIn("GET OPTION FROM: SIM-F09-ADMS", allowed[1])
        self.assertIn("Realtime=1", allowed[1])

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


    def test_simulator_getrequest_delivers_real_wire_commands_and_acks(self) -> None:
        member = self._member()
        self.biometric.create_mapping(
            {"deviceId": self.device["id"], "deviceUserId": "201", "personId": member["id"]},
            actor_admin_user_id="admin-1",
        )
        status, body = self.bridge.handle(
            parse_adms_request("GET", "/iclock/getrequest?SN=SIM-F09-ADMS")
        )
        self.assertEqual(status, 200)
        commands = body.splitlines()
        self.assertEqual(len(commands), 2)
        self.assertIn("DATA UPDATE user ", commands[0])
        self.assertIn("Pin=201", commands[0])
        self.assertIn("DATA UPDATE userauthorize ", commands[1])
        ids = [int(command.split(":", 2)[1]) for command in commands]
        status, response = self.bridge.handle(
            parse_adms_request(
                "POST", "/iclock/devicecmd?SN=SIM-F09-ADMS",
                f"ID={ids[0]}&Return=0&CMD=DATA UPDATE",
            )
        )
        self.assertEqual((status, response), (200, "OK"))
        state = self.biometric.access_sync_status(device_id=self.device["id"])[0]
        self.assertEqual(state["command"]["state"], "delivered")
        status, response = self.bridge.handle(
            parse_adms_request(
                "POST", "/iclock/devicecmd?SN=SIM-F09-ADMS",
                f"ID={ids[1]}&Return=0&CMD=DATA UPDATE",
            )
        )
        self.assertEqual((status, response), (200, "OK"))
        state = self.biometric.access_sync_status(device_id=self.device["id"])[0]
        self.assertEqual(state["command"]["state"], "acked")
        self.assertEqual(state["latestStage"], "device_confirmed")
        with self.database.session() as connection:
            reported = connection.execute(
                "SELECT enabled FROM biometric_device_users WHERE device_id=? AND device_user_id='201'",
                (self.device["id"],),
            ).fetchone()
        self.assertTrue(bool(reported["enabled"]))

    def test_simulator_retry_sends_only_missing_wire_ack(self) -> None:
        member = self._member()
        self.biometric.create_mapping(
            {"deviceId": self.device["id"], "deviceUserId": "202", "personId": member["id"]},
            actor_admin_user_id="admin-1",
        )
        _, body = self.bridge.handle(
            parse_adms_request("GET", "/iclock/getrequest?SN=SIM-F09-ADMS")
        )
        commands = body.splitlines()
        ids = [int(command.split(":", 2)[1]) for command in commands]
        self.bridge.handle(
            parse_adms_request(
                "POST", "/iclock/devicecmd?SN=SIM-F09-ADMS",
                f"ID={ids[0]}&Return=0&CMD=DATA UPDATE",
            )
        )
        with self.database.session() as connection:
            connection.execute(
                "UPDATE biometric_access_commands SET delivered_at=? WHERE device_id=? AND state='delivered'",
                (self.clock.value - 120, self.device["id"]),
            )
            connection.commit()
        recovered = self.biometric.access_sync.recover_commands(
            actor_admin_user_id="admin-1", retry_after_seconds=60, max_attempts=3
        )
        self.assertEqual(recovered["requeued"], 1)
        _, retry_body = self.bridge.handle(
            parse_adms_request("GET", "/iclock/getrequest?SN=SIM-F09-ADMS")
        )
        self.assertEqual(retry_body.splitlines(), [commands[1]])

    def test_duplicate_enabled_adms_serial_is_rejected(self) -> None:
        for identifier in ("dup-a", "dup-b"):
            self.biometric.create_device(
                {
                    "name": f"Duplicate {identifier}", "vendor": "zkteco", "model": "F09",
                    "deviceIdentifier": identifier, "deviceSerial": "NYU7251400254",
                    "connectionMode": "adms", "timezone": "Asia/Kolkata",
                }, actor_admin_user_id="admin-1",
            )
        status, body = self.bridge.handle(
            parse_adms_request("GET", "/iclock/getrequest?SN=NYU7251400254")
        )
        self.assertEqual((status, body), (403, "device not authorized"))

    def test_real_f09_getrequest_stays_hard_blocked(self) -> None:
        real = self.biometric.create_device(
            {
                "name": "Live Gym F09", "vendor": "zkteco", "model": "F09",
                "deviceIdentifier": "2", "deviceSerial": "NYU7251400254",
                "connectionMode": "adms", "timezone": "Asia/Kolkata",
            },
            actor_admin_user_id="admin-1",
        )["device"]
        with self.database.session() as connection:
            connection.execute(
                "INSERT INTO biometric_access_commands(id,device_id,device_serial,device_user_id,action,payload_json,state,created_at) "
                "VALUES ('manual-live-block',?,?,?,?,?,'pending',?)",
                (real["id"], "NYU7251400254", "999", "disable_user",
                 '{"enabled":false,"name":"Blocked","pin":"999","valid_from":null,"valid_until":null}',
                 self.clock.value),
            )
            connection.commit()
        status, body = self.bridge.handle(
            parse_adms_request("GET", "/iclock/getrequest?SN=NYU7251400254")
        )
        self.assertEqual((status, body), (200, "OK"))
        with self.database.session() as connection:
            state = connection.execute(
                "SELECT state,attempts FROM biometric_access_commands WHERE id='manual-live-block'"
            ).fetchone()
        self.assertEqual((state["state"], int(state["attempts"])), ("pending", 0))


    def test_real_outbound_requires_explicit_exact_serial_arm(self) -> None:
        real = self.biometric.create_device(
            {
                "name": "Armed Test F09", "vendor": "zkteco", "model": "F09",
                "deviceIdentifier": "3", "deviceSerial": "NYU7251400254",
                "connectionMode": "adms", "timezone": "Asia/Kolkata",
            }, actor_admin_user_id="admin-1",
        )["device"]
        armed_settings = replace(
            self.settings,
            biometric_adms_enabled=True,
            biometric_adms_real_outbound_enabled=True,
            biometric_adms_real_outbound_serials=("NYU7251400254",),
            biometric_adms_real_outbound_pins=("299",),
        )
        armed = BiometricService(self.database, armed_settings, self.admin, clock=self.clock)
        bridge = GravityBiometricAdmsBridge(armed)
        member = self._member()
        armed.create_mapping(
            {"deviceId": real["id"], "deviceUserId": "299", "personId": member["id"]},
            actor_admin_user_id="admin-1",
        )
        status, body = bridge.handle(parse_adms_request("GET", "/iclock/getrequest?SN=NYU7251400254"))
        self.assertEqual(status, 200)
        commands = body.splitlines()
        self.assertEqual(len(commands), 2)
        self.assertTrue(all(command.startswith("C:") for command in commands))
        for command in commands:
            command_id = int(command.split(":", 2)[1])
            ack_status, _ = bridge.handle(parse_adms_request(
                "POST", "/iclock/devicecmd?SN=NYU7251400254",
                f"ID={command_id}&Return=0&CMD=DATA UPDATE",
            ))
            self.assertEqual(ack_status, 200)
        access = armed.access_sync_status(device_id=real["id"])[0]
        self.assertEqual(access["command"]["state"], "acked")
        self.assertEqual(access["latestStage"], "acknowledged")
        with self.database.session() as connection:
            reported = connection.execute(
                "SELECT 1 FROM biometric_device_users WHERE device_id=? AND device_user_id='299'",
                (real["id"],),
            ).fetchone()
        self.assertIsNone(reported)

        other = self.software.create_customer_bundle(
            {
                "displayName": "Out-of-scope ADMS Member", "phone": "+919876543218",
                "planId": "plan-basic-monthly", "amountPaidPaise": 0, "paymentMethod": "cash",
            },
            actor_admin_user_id="admin-1",
        )["customer"]
        armed.create_mapping(
            {"deviceId": real["id"], "deviceUserId": "300", "personId": other["id"]},
            actor_admin_user_id="admin-1",
        )
        status, body = bridge.handle(parse_adms_request("GET", "/iclock/getrequest?SN=NYU7251400254"))
        self.assertEqual((status, body), (200, "OK"))
        by_pin = {row["deviceUserId"]: row for row in armed.access_sync_status(device_id=real["id"])}
        self.assertIsNone(by_pin["300"]["command"])

        wrong_serial = armed.create_device(
            {
                "name": "Wrong Serial F09", "vendor": "zkteco", "model": "F09",
                "deviceIdentifier": "4", "deviceSerial": "OTHER-F09",
                "connectionMode": "adms", "timezone": "Asia/Kolkata",
            }, actor_admin_user_id="admin-1",
        )["device"]
        wrong_member = self.software.create_customer_bundle(
            {
                "displayName": "Wrong Serial Member", "phone": "+919876543217",
                "planId": "plan-basic-monthly", "amountPaidPaise": 0, "paymentMethod": "cash",
            },
            actor_admin_user_id="admin-1",
        )["customer"]
        armed.create_mapping(
            {"deviceId": wrong_serial["id"], "deviceUserId": "299", "personId": wrong_member["id"]},
            actor_admin_user_id="admin-1",
        )
        status, body = bridge.handle(parse_adms_request("GET", "/iclock/getrequest?SN=OTHER-F09"))
        self.assertEqual((status, body), (200, "OK"))
        wrong_status = armed.access_sync_status(device_id=wrong_serial["id"])[0]
        self.assertIsNone(wrong_status["command"])

    def test_real_outbound_disarm_blocks_previously_queued_command(self) -> None:
        real = self.biometric.create_device(
            {
                "name": "Disarm Test F09", "vendor": "zkteco", "model": "F09",
                "deviceIdentifier": "5", "deviceSerial": "NYU7251400254",
                "connectionMode": "adms", "timezone": "Asia/Kolkata",
            }, actor_admin_user_id="admin-1",
        )["device"]
        armed_settings = replace(
            self.settings, biometric_adms_enabled=True,
            biometric_adms_real_outbound_enabled=True,
            biometric_adms_real_outbound_serials=("NYU7251400254",),
            biometric_adms_real_outbound_pins=("299",),
        )
        armed = BiometricService(self.database, armed_settings, self.admin, clock=self.clock)
        member = self._member()
        armed.create_mapping(
            {"deviceId": real["id"], "deviceUserId": "299", "personId": member["id"]},
            actor_admin_user_id="admin-1",
        )
        disarmed_settings = replace(armed_settings, biometric_adms_real_outbound_enabled=False)
        disarmed = BiometricService(self.database, disarmed_settings, self.admin, clock=self.clock)
        bridge = GravityBiometricAdmsBridge(disarmed)
        status, body = bridge.handle(parse_adms_request("GET", "/iclock/getrequest?SN=NYU7251400254"))
        self.assertEqual((status, body), (200, "OK"))
        with self.database.session() as connection:
            row = connection.execute(
                "SELECT state,attempts FROM biometric_access_commands WHERE device_id=? AND device_user_id='299'",
                (real["id"],),
            ).fetchone()
        self.assertEqual((row["state"], int(row["attempts"])), ("pending", 0))

    def test_real_outbound_rearm_does_not_deliver_previous_runtime_command(self) -> None:
        real = self.biometric.create_device(
            {
                "name": "Rearm Test F09", "vendor": "zkteco", "model": "F09",
                "deviceIdentifier": "7", "deviceSerial": "NYU7251400254",
                "connectionMode": "adms", "timezone": "Asia/Kolkata",
            }, actor_admin_user_id="admin-1",
        )["device"]
        armed_settings = replace(
            self.settings, biometric_adms_enabled=True,
            biometric_adms_real_outbound_enabled=True,
            biometric_adms_real_outbound_serials=("NYU7251400254",),
            biometric_adms_real_outbound_pins=("299",),
        )
        first_runtime = BiometricService(self.database, armed_settings, self.admin, clock=self.clock)
        member = self._member()
        first_runtime.create_mapping(
            {"deviceId": real["id"], "deviceUserId": "299", "personId": member["id"]},
            actor_admin_user_id="admin-1",
        )
        # Simulate a restart/re-arm: a new service instance must not inherit delivery
        # authority for pending real-device commands created by the prior runtime.
        rearmed = BiometricService(self.database, armed_settings, self.admin, clock=self.clock)
        bridge = GravityBiometricAdmsBridge(rearmed)
        status, body = bridge.handle(parse_adms_request("GET", "/iclock/getrequest?SN=NYU7251400254"))
        self.assertEqual((status, body), (200, "OK"))
        with self.database.session() as connection:
            row = connection.execute(
                "SELECT state,attempts FROM biometric_access_commands WHERE device_id=? AND device_user_id='299'",
                (real["id"],),
            ).fetchone()
        self.assertEqual((row["state"], int(row["attempts"])), ("pending", 0))

    def test_real_outbound_rearm_rejects_previous_runtime_acknowledgement(self) -> None:
        real = self.biometric.create_device(
            {
                "name": "Stale ACK Test F09", "vendor": "zkteco", "model": "F09",
                "deviceIdentifier": "8", "deviceSerial": "NYU7251400254",
                "connectionMode": "adms", "timezone": "Asia/Kolkata",
            }, actor_admin_user_id="admin-1",
        )["device"]
        armed_settings = replace(
            self.settings, biometric_adms_enabled=True,
            biometric_adms_real_outbound_enabled=True,
            biometric_adms_real_outbound_serials=("NYU7251400254",),
            biometric_adms_real_outbound_pins=("299",),
        )
        first_runtime = BiometricService(self.database, armed_settings, self.admin, clock=self.clock)
        member = self._member()
        first_runtime.create_mapping(
            {"deviceId": real["id"], "deviceUserId": "299", "personId": member["id"]},
            actor_admin_user_id="admin-1",
        )
        first_bridge = GravityBiometricAdmsBridge(first_runtime)
        status, body = first_bridge.handle(parse_adms_request("GET", "/iclock/getrequest?SN=NYU7251400254"))
        self.assertEqual(status, 200)
        command_id = int(body.splitlines()[0].split(":", 2)[1])

        rearmed = BiometricService(self.database, armed_settings, self.admin, clock=self.clock)
        rearmed_bridge = GravityBiometricAdmsBridge(rearmed)
        status, body = rearmed_bridge.handle(parse_adms_request(
            "POST", "/iclock/devicecmd?SN=NYU7251400254",
            f"ID={command_id}&Return=0&CMD=DATA UPDATE",
        ))
        self.assertEqual(status, 400)
        self.assertIn("previous server runtime", body)
        with self.database.session() as connection:
            row = connection.execute(
                "SELECT state,wire_acked_ids_json,return_code,completed_at FROM biometric_access_commands "
                "WHERE device_id=? AND device_user_id='299'",
                (real["id"],),
            ).fetchone()
        self.assertEqual(row["state"], "delivered")
        self.assertEqual(row["wire_acked_ids_json"], "[]")
        self.assertIsNone(row["return_code"])
        self.assertIsNone(row["completed_at"])

    def test_real_outbound_does_not_deliver_pending_command_for_other_pin(self) -> None:
        real = self.biometric.create_device(
            {
                "name": "Wrong PIN Test F09", "vendor": "zkteco", "model": "F09",
                "deviceIdentifier": "6", "deviceSerial": "NYU7251400254",
                "connectionMode": "adms", "timezone": "Asia/Kolkata",
            }, actor_admin_user_id="admin-1",
        )["device"]
        armed_settings = replace(
            self.settings, biometric_adms_enabled=True,
            biometric_adms_real_outbound_enabled=True,
            biometric_adms_real_outbound_serials=("NYU7251400254",),
            biometric_adms_real_outbound_pins=("299",),
        )
        armed = BiometricService(self.database, armed_settings, self.admin, clock=self.clock)
        bridge = GravityBiometricAdmsBridge(armed)
        with self.database.session() as connection:
            connection.execute(
                "INSERT INTO biometric_access_commands(id,device_id,device_serial,device_user_id,action,payload_json,state,created_at) "
                "VALUES ('manual-wrong-pin',?,?,?,?,?,'pending',?)",
                (real["id"], "NYU7251400254", "300", "disable_user",
                 '{"enabled":false,"name":"Wrong PIN","pin":"300","valid_from":null,"valid_until":null}',
                 self.clock.value),
            )
            connection.commit()
        status, body = bridge.handle(parse_adms_request("GET", "/iclock/getrequest?SN=NYU7251400254"))
        self.assertEqual((status, body), (200, "OK"))
        with self.database.session() as connection:
            row = connection.execute(
                "SELECT state,attempts FROM biometric_access_commands WHERE id='manual-wrong-pin'"
            ).fetchone()
        self.assertEqual((row["state"], int(row["attempts"])), ("pending", 0))

    def test_failed_wire_ack_retries_only_failed_part(self) -> None:
        member = self._member()
        self.biometric.create_mapping(
            {"deviceId": self.device["id"], "deviceUserId": "203", "personId": member["id"]},
            actor_admin_user_id="admin-1",
        )
        _, body = self.bridge.handle(
            parse_adms_request("GET", "/iclock/getrequest?SN=SIM-F09-ADMS")
        )
        commands = body.splitlines()
        ids = [int(command.split(":", 2)[1]) for command in commands]
        self.bridge.handle(
            parse_adms_request(
                "POST", "/iclock/devicecmd?SN=SIM-F09-ADMS",
                f"ID={ids[0]}&Return=0&CMD=DATA UPDATE",
            )
        )
        status, _ = self.bridge.handle(
            parse_adms_request(
                "POST", "/iclock/devicecmd?SN=SIM-F09-ADMS",
                f"ID={ids[1]}&Return=-1&CMD=DATA UPDATE",
            )
        )
        self.assertEqual(status, 200)
        state = self.biometric.access_sync_status(device_id=self.device["id"])[0]
        self.assertEqual(state["command"]["state"], "failed")
        recovered = self.biometric.access_sync.recover_commands(
            actor_admin_user_id="admin-1", retry_after_seconds=60, max_attempts=3
        )
        self.assertEqual(recovered["requeued"], 1)
        _, retry_body = self.bridge.handle(
            parse_adms_request("GET", "/iclock/getrequest?SN=SIM-F09-ADMS")
        )
        self.assertEqual(retry_body.splitlines(), [commands[1]])

    def test_disabling_member_only_removes_door_authorization(self) -> None:
        member = self._member()
        self.biometric.create_mapping(
            {"deviceId": self.device["id"], "deviceUserId": "204", "personId": member["id"]},
            actor_admin_user_id="admin-1",
        )
        _, body = self.bridge.handle(
            parse_adms_request("GET", "/iclock/getrequest?SN=SIM-F09-ADMS")
        )
        commands = body.splitlines()
        ack_body = "\n".join(
            f"ID={int(command.split(':', 2)[1])}&Return=0&CMD=DATA UPDATE"
            for command in commands
        )
        self.bridge.handle(
            parse_adms_request("POST", "/iclock/devicecmd?SN=SIM-F09-ADMS", ack_body)
        )
        self.software.update_customer(
            member["id"], {"status": "disabled"}, actor_admin_user_id="admin-1"
        )
        refreshed = self.biometric.refresh_person_access(
            member["id"], actor_admin_user_id="admin-1"
        )
        self.assertEqual(refreshed["commandsQueued"], 1)
        status, disable_body = self.bridge.handle(
            parse_adms_request("GET", "/iclock/getrequest?SN=SIM-F09-ADMS")
        )
        self.assertEqual(status, 200)
        self.assertIn("DATA DELETE userauthorize Pin=204", disable_body)
        self.assertNotIn("DATA DELETE user Pin=204", disable_body)
        self.assertNotIn("biodata", disable_body.casefold())
        self.assertNotIn("biophoto", disable_body.casefold())


    def test_security_push_registry_sets_session_cookie(self) -> None:
        server = create_adms_server(self.bridge)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = int(server.server_address[1])
            with urlopen(f"http://127.0.0.1:{port}/iclock/registry?SN=SIM-F09-ADMS",
                         data=b"DeviceType=acc,~DeviceName=F09", timeout=2) as response:
                body = response.read().decode("utf-8")
                cookie = response.headers.get("Set-Cookie", "")
            self.assertTrue(body.startswith("RegistryCode="))
            self.assertIn("JSESSIONID=", cookie)
            self.assertIn("HttpOnly", cookie)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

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
            self.assertIn("GET OPTION FROM: SIM-F09-ADMS", body)
            self.assertIn("Realtime=1", body)
            self.assertEqual(self.biometric.list_devices()[0]["status"], "online")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
