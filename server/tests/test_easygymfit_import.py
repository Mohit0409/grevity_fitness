from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from json import dumps
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from server.gravity.config import CONTROLLED_F09_SERIAL, Settings
from server.gravity.database import Database
from server.gravity.easygymfit_import import EasyGymFitBundle, EasyGymFitImportError, EasyGymFitImporter

ROOT = Path(__file__).resolve().parents[2]
TEST_SECRET = "easygymfit-migration-test-secret-key-that-is-long-enough"


class EasyGymFitImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.bundle_dir = self.root / "bundle"
        self.bundle_dir.mkdir()
        self.settings = Settings.load(root_dir=ROOT, environ={
            "SECRET_KEY": TEST_SECRET,
            "GRAVITY_DATA_DIR": str(self.root / "data"),
            "GRAVITY_LOG_DIR": str(self.root / "logs"),
            "GRAVITY_BACKUP_DIR": str(self.root / "backups"),
            "APP_BASE_URL": "http://127.0.0.1:8787",
        })
        self.database = Database(self.settings.database_path, self.settings.migrations_dir)
        self.database.migrate()
        self.people = [
            {"id":"p1","pin":"101","name":"Member","last_name":"One","join_date":"2026-01-01 09:00:00","locality":"Neemuch"},
            {"id":"p2","pin":"102","name":"Staff","last_name":"One","join_date":"2026-01-01 09:00:00","locality":"Neemuch"},
            {"id":"p3","pin":"103","name":"Review","last_name":"One","join_date":"2026-01-01 09:00:00","locality":"Neemuch"},
        ]
        self.person_types = [
            {"source_person_id":"p1","pin":"101","person_type":"Member"},
            {"source_person_id":"p2","pin":"102","person_type":"Staff"},
            {"source_person_id":"p3","pin":"103","person_type":"master"},
        ]
        self.memberships = [
            {"id":"m1","person_id":"p1","person_pin":"101","starttime":"2026-08-01 00:00:00",
             "endtime":"2026-09-30 23:59:59","status":"Yes","membership_plan":"1","current_person":True},
        ]
        self.payments = [
            {"id":"pay1","payment_id":"group1","person_pin":"101","amount_paid":"1200",
             "pay_day":"2026-08-15 10:00:00","pay_mode":"Cash","membership_plan":"1"},
        ]
        self.attendance = [
            {"id":"a1","pin":"101","event_time":"2026-09-01 08:00:00","verify_mode_no":"1","reader_state":"0"},
            {"id":"a2","pin":"101","event_time":"2026-09-01 08:01:00","verify_mode_no":"15","reader_state":"0"},
            {"id":"a3","pin":"102","event_time":"2026-09-01 09:00:00","verify_mode_no":"4","reader_state":"0"},
            {"id":"a4","pin":"103","event_time":"2026-09-01 10:00:00","verify_mode_no":"15","reader_state":"0"},
        ]
        self._write_bundle()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _write_bundle(self) -> None:
        (self.bundle_dir / "gravity_people.json").write_text(dumps(self.people), encoding="utf-8")
        type_path = self.bundle_dir / "gravity_person_types.json"
        type_path.write_text(dumps(self.person_types), encoding="utf-8")
        (self.bundle_dir / "gravity_memberships.json").write_text(dumps(self.memberships), encoding="utf-8")
        (self.bundle_dir / "gravity_payment_history.json").write_text(dumps(self.payments), encoding="utf-8")
        (self.bundle_dir / "gravity_attendance_success.jsonl").write_text(
            "\n".join(dumps(row) for row in self.attendance) + "\n", encoding="utf-8"
        )
        manifest = {
            "generated_at":"2026-09-05T09:37:29.836Z",
            "f09_serial":CONTROLLED_F09_SERIAL,
            "people":len(self.people),
            "memberships":len(self.memberships),
            "payment_history":len(self.payments),
            "attendance_success":len(self.attendance),
            "biometric_templates_included":False,
            "biometric_photos_included":False,
            "person_types":{
                "file":"gravity_person_types.json",
                "rows":len(self.person_types),
                "sha256":sha256(type_path.read_bytes()).hexdigest(),
            },
        }
        (self.bundle_dir / "gravity_bundle_manifest.json").write_text(dumps(manifest), encoding="utf-8")

    def test_plan_and_apply_match_fail_closed_rules(self) -> None:
        bundle = EasyGymFitBundle.load(self.bundle_dir)
        importer = EasyGymFitImporter(self.database, self.settings, bundle)
        self.assertEqual(importer.plan()["classes"], {"member":1,"staff":1,"review":1})
        self.assertEqual(importer.plan()["membershipsReady"], 1)
        result = importer.apply(create_staging_device=True)
        self.assertEqual(result["customers"], 2)
        self.assertEqual(result["memberships"], 1)
        self.assertEqual(result["payments"], 1)
        self.assertEqual(result["attendance"]["stored"], 4)
        self.assertEqual(result["unmatchedAttendance"], 1)
        self.assertEqual(result["outboundCommands"], 0)
        with self.database.session() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM biometric_access_commands").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM legacy_easygymfit_people").fetchone()[0], 3)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM legacy_easygymfit_memberships").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM legacy_easygymfit_payments").fetchone()[0], 1)

    def test_unsorted_attendance_is_grouped_chronologically(self) -> None:
        self.attendance = [
            {"id":"late","pin":"101","event_time":"2026-09-01 13:00:00","verify_mode_no":"1","reader_state":"0"},
            {"id":"early","pin":"101","event_time":"2026-09-01 08:00:00","verify_mode_no":"1","reader_state":"0"},
            {"id":"early-face","pin":"101","event_time":"2026-09-01 08:01:00","verify_mode_no":"15","reader_state":"0"},
        ]
        self._write_bundle()
        bundle = EasyGymFitBundle.load(self.bundle_dir)
        result = EasyGymFitImporter(self.database, self.settings, bundle).apply(create_staging_device=True)
        self.assertEqual(result["visits"], 2)
        self.assertEqual(result["attendance"]["duplicates"], 1)

    def test_tampered_type_map_is_rejected(self) -> None:
        path = self.bundle_dir / "gravity_person_types.json"
        path.write_text(path.read_text(encoding="utf-8") + " ", encoding="utf-8")
        with self.assertRaises(EasyGymFitImportError):
            EasyGymFitBundle.load(self.bundle_dir)

    def test_outbound_enabled_settings_are_rejected(self) -> None:
        bundle = EasyGymFitBundle.load(self.bundle_dir)
        unsafe = replace(self.settings, biometric_adms_real_outbound_enabled=True)
        with self.assertRaises(EasyGymFitImportError):
            EasyGymFitImporter(self.database, unsafe, bundle)

    def test_existing_customer_requires_explicit_reconciliation(self) -> None:
        bundle = EasyGymFitBundle.load(self.bundle_dir)
        with self.database.session() as connection:
            connection.execute(
                "INSERT INTO customers(id,status,display_name,created_at,updated_at,person_type,joined_at) VALUES(?,?,?,?,?,?,?)",
                ("existing", "active", "Existing", 1, 1, "member", 1),
            )
        with self.assertRaises(EasyGymFitImportError):
            EasyGymFitImporter(self.database, self.settings, bundle).apply(create_staging_device=True)


    def test_reconciliation_reuses_existing_customer_and_mapping_target(self) -> None:
        bundle = EasyGymFitBundle.load(self.bundle_dir)
        with self.database.session() as connection:
            connection.execute(
                "INSERT INTO customers(id,status,display_name,created_at,updated_at,person_type,joined_at) VALUES(?,?,?,?,?,?,?)",
                ("existing-staff", "active", "Local Staff Name", 1, 1, "staff", 1),
            )
        result = EasyGymFitImporter(self.database, self.settings, bundle).apply(
            create_staging_device=True,
            reconciliation_by_pin={"102": "existing-staff"},
        )
        self.assertEqual(result["customers"], 2)
        self.assertEqual(result["reconciledCustomers"], 1)
        self.assertEqual(result["preservedExistingCustomers"], 0)
        with self.database.session() as connection:
            customer = connection.execute(
                "SELECT display_name,person_type FROM customers WHERE id='existing-staff'"
            ).fetchone()
            self.assertEqual(customer["display_name"], "Local Staff Name")
            self.assertEqual(customer["person_type"], "staff")
            mapping = connection.execute(
                "SELECT person_id FROM biometric_person_mappings WHERE device_user_id='102' AND enabled=1"
            ).fetchone()
            self.assertEqual(mapping["person_id"], "existing-staff")

    def test_preserved_gravity_only_customer_is_left_untouched(self) -> None:
        bundle = EasyGymFitBundle.load(self.bundle_dir)
        with self.database.session() as connection:
            connection.execute(
                "INSERT INTO customers(id,status,display_name,created_at,updated_at,person_type,joined_at) VALUES(?,?,?,?,?,?,?)",
                ("gravity-only", "active", "Gravity Only", 1, 1, "member", 1),
            )
        result = EasyGymFitImporter(self.database, self.settings, bundle).apply(
            create_staging_device=True,
            preserve_existing_customer_ids={"gravity-only"},
        )
        self.assertEqual(result["customers"], 2)
        self.assertEqual(result["preservedExistingCustomers"], 1)
        with self.database.session() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM customers").fetchone()[0], 3)
            self.assertEqual(
                connection.execute("SELECT display_name FROM customers WHERE id='gravity-only'").fetchone()[0],
                "Gravity Only",
            )

    def _insert_f09_command_history(self, state: str) -> None:
        with self.database.session() as connection:
            connection.execute(
                "INSERT INTO biometric_devices(id,name,vendor,model,device_serial,device_identifier,host,port,connection_mode,"
                "enabled,status,timezone,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("f09-live", "F09", "zkteco", "F09", CONTROLLED_F09_SERIAL, "live-f09", None, 8088,
                 "adms", 1, "online", "Asia/Kolkata", 1, 1),
            )
            connection.execute(
                "INSERT INTO biometric_access_commands(id,device_id,device_serial,device_user_id,action,payload_json,state,"
                "attempts,return_code,created_at,delivered_at,completed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                ("cmd-history", "f09-live", CONTROLLED_F09_SERIAL, "506", "upsert_user", "{}", state,
                 1, 0 if state == "acked" else None, 1, 1 if state != "pending" else None,
                 1 if state == "acked" else None),
            )

    def test_completed_stage2_command_history_is_preserved(self) -> None:
        self._insert_f09_command_history("acked")
        bundle = EasyGymFitBundle.load(self.bundle_dir)
        result = EasyGymFitImporter(self.database, self.settings, bundle).apply()
        self.assertEqual(result["existingCommandHistory"], 1)
        self.assertEqual(result["outboundCommands"], 0)
        with self.database.session() as connection:
            row = connection.execute(
                "SELECT state,return_code FROM biometric_access_commands WHERE id='cmd-history'"
            ).fetchone()
            self.assertEqual((row["state"], row["return_code"]), ("acked", 0))

    def test_open_stage2_command_blocks_migration(self) -> None:
        self._insert_f09_command_history("pending")
        bundle = EasyGymFitBundle.load(self.bundle_dir)
        with self.assertRaisesRegex(EasyGymFitImportError, "open F09 access commands"):
            EasyGymFitImporter(self.database, self.settings, bundle).apply()


    def test_reconciliation_preserves_disabled_stage2_mapping_history(self) -> None:
        bundle = EasyGymFitBundle.load(self.bundle_dir)
        with self.database.session() as connection:
            connection.execute(
                "INSERT INTO customers(id,status,display_name,created_at,updated_at,person_type,joined_at) VALUES(?,?,?,?,?,?,?)",
                ("existing-staff", "active", "Local Staff", 1, 1, "staff", 1),
            )
            connection.execute(
                "INSERT INTO biometric_devices(id,name,vendor,model,device_serial,device_identifier,host,port,connection_mode,"
                "enabled,status,timezone,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("f09-live", "F09", "zkteco", "F09", CONTROLLED_F09_SERIAL, "live-f09", None, 8088,
                 "adms", 1, "online", "Asia/Kolkata", 1, 1),
            )
            for mapping_id, enabled, verified, created in (("old-map", 0, 10, 1), ("active-map", 1, 20, 2)):
                connection.execute(
                    "INSERT INTO biometric_person_mappings(id,device_id,person_id,device_user_id,device_display_name,enabled,"
                    "enrolled_status,last_verified_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (mapping_id, "f09-live", "existing-staff", "102", "Local Staff", enabled,
                     "registered", verified, created, created),
                )
        result = EasyGymFitImporter(self.database, self.settings, bundle).apply(
            reconciliation_by_pin={"102": "existing-staff"},
        )
        self.assertEqual(result["reconciledCustomers"], 1)
        with self.database.session() as connection:
            rows = connection.execute(
                "SELECT id,enabled,person_id FROM biometric_person_mappings WHERE device_id='f09-live' AND device_user_id='102' ORDER BY id"
            ).fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual(sum(int(row["enabled"]) for row in rows), 1)
            self.assertTrue(all(row["person_id"] == "existing-staff" for row in rows))


if __name__ == "__main__":
    unittest.main()
