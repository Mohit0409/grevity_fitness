from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest
from unittest import mock

from server.gravity.admin import AdminService
from server.gravity.biometric import BiometricService
from server.gravity.config import Settings
from server.gravity.database import Database
from server.gravity.stage3_batch import queue_armed_batch

ROOT = Path(__file__).resolve().parents[2]
SECRET = "s" * 48


class Stage3BatchDispatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        self.settings = Settings.load(root_dir=ROOT, environ={
            "SECRET_KEY": SECRET,
            "GRAVITY_DATA_DIR": str(root / "data"),
            "GRAVITY_LOG_DIR": str(root / "logs"),
            "GRAVITY_BACKUP_DIR": str(root / "backups"),
        })
        self.settings.ensure_directories()
        self.database = Database(self.settings.database_path, self.settings.migrations_dir)
        self.database.migrate()
        self.admin = AdminService(self.database, self.settings)
        with self.database.session() as c:
            c.execute(
                "INSERT INTO admin_users(id,username,password_hash,role,status,encrypted_totp_secret,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                ("owner-1", "owner", "x", "owner", "active", "x", 1, 1),
            )
            c.execute(
                "INSERT INTO biometric_devices(id,name,vendor,model,device_identifier,device_serial,connection_mode,timezone,enabled,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                ("f09", "Gravity Entrance F09", "zkteco", "F09", "NYU7251400254", "NYU7251400254", "adms", "Asia/Kolkata", 1, "online", 1, 1),
            )
            for pin, person in (("201", "p201"), ("202", "p202")):
                c.execute(
                    "INSERT INTO customers(id,display_name,person_type,status,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                    (person, f"Person {pin}", "staff", "active", 1, 1),
                )
                c.execute(
                    "INSERT INTO biometric_access_desired(device_id,person_id,device_user_id,display_name,enabled,valid_from,valid_until,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                    ("f09", person, pin, f"Person {pin}", 1, None, None, 1),
                )
            c.commit()
        self.armed_settings = replace(
            self.settings, biometric_adms_enabled=True,
            biometric_adms_real_outbound_enabled=True,
            biometric_adms_batch_outbound_enabled=True,
            biometric_adms_real_outbound_serials=("NYU7251400254",),
            biometric_adms_real_outbound_pins=("201", "202"),
        )
        self.biometric = BiometricService(self.database, self.armed_settings, self.admin)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def env(self, token: str | None = None):
        values = {"GRAVITY_RUNTIME_DIR": str(Path(self.tmp.name) / "runtime")}
        if token is not None:
            values["GRAVITY_BIOMETRIC_ADMS_BATCH_TOKEN"] = token
        return mock.patch.dict(os.environ, values, clear=False)

    def test_disarmed_startup_is_noop(self) -> None:
        with self.env("t" * 32):
            result = queue_armed_batch(self.database, self.biometric, replace(
                self.armed_settings,
                biometric_adms_real_outbound_enabled=False,
                biometric_adms_batch_outbound_enabled=False,
                biometric_adms_real_outbound_serials=(),
                biometric_adms_real_outbound_pins=(),
            ))
        self.assertIsNone(result)
        with self.database.session() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM biometric_access_commands").fetchone()[0], 0)

    def test_missing_token_queues_nothing(self) -> None:
        with self.env(None):
            with self.assertRaisesRegex(RuntimeError, "fresh 24-128"):
                queue_armed_batch(self.database, self.biometric, self.armed_settings)
        with self.database.session() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM biometric_access_commands").fetchone()[0], 0)

    def test_same_runtime_can_deliver_and_token_cannot_be_reused(self) -> None:
        token = "t" * 32
        with self.env(token):
            result = queue_armed_batch(self.database, self.biometric, self.armed_settings)
            self.assertEqual(result, {"targets": 2, "commandsQueued": 2})
            wire = self.biometric.access_sync.poll_wire_commands("f09")
            self.assertEqual(len(wire), 2)
            with self.database.session() as c:
                c.execute(
                    "UPDATE biometric_access_commands SET state='acked',return_code=0,completed_at=2 WHERE device_id='f09'"
                )
                c.commit()
            with self.assertRaisesRegex(RuntimeError, "already been consumed"):
                queue_armed_batch(self.database, self.biometric, self.armed_settings)

    def test_out_of_batch_mismatch_does_not_abort_exact_batch(self) -> None:
        with self.database.session() as c:
            c.execute("INSERT INTO customers(id,display_name,person_type,status,created_at,updated_at) VALUES (?,?,?,?,?,?)", ("p203", "Person 203", "staff", "active", 1, 1))
            c.execute("INSERT INTO biometric_access_desired(device_id,person_id,device_user_id,display_name,enabled,valid_from,valid_until,updated_at) VALUES (?,?,?,?,?,?,?,?)", ("f09", "p203", "203", "Person 203", 1, None, None, 1))
            c.commit()
        with self.env("c" * 32):
            result = queue_armed_batch(self.database, self.biometric, self.armed_settings)
        self.assertEqual(result, {"targets": 2, "commandsQueued": 2})
        with self.database.session() as c:
            rows = c.execute("SELECT device_user_id FROM biometric_access_commands WHERE state IN ('pending','delivered') ORDER BY rowid").fetchall()
        self.assertEqual({str(row[0]) for row in rows}, {"201", "202"})

    def test_open_commands_block_new_batch_before_token_consumption(self) -> None:
        with self.env("a" * 32):
            queue_armed_batch(self.database, self.biometric, self.armed_settings)
        other = replace(self.armed_settings, biometric_adms_real_outbound_pins=("201",))
        other_service = BiometricService(self.database, other, self.admin)
        with self.env("b" * 32):
            with self.assertRaisesRegex(RuntimeError, "zero open F09 commands"):
                queue_armed_batch(self.database, other_service, other)


if __name__ == "__main__":
    unittest.main()
