from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from server.gravity.config import Settings

ROOT = Path(__file__).resolve().parents[2]
SECRET = "x" * 40


class BiometricAdmsConfigTests(unittest.TestCase):
    def test_adms_and_real_outbound_are_disabled_by_default(self) -> None:
        settings = Settings.load(root_dir=ROOT, environ={"SECRET_KEY": SECRET})
        self.assertFalse(settings.biometric_adms_enabled)
        self.assertEqual(settings.biometric_adms_host, "127.0.0.1")
        self.assertEqual(settings.biometric_adms_port, 8088)
        self.assertEqual(settings.biometric_adms_allowed_ips, ())
        self.assertFalse(settings.biometric_adms_real_outbound_enabled)
        self.assertFalse(settings.biometric_adms_operational_outbound_enabled)
        self.assertFalse(settings.biometric_adms_batch_outbound_enabled)
        self.assertEqual(settings.biometric_adms_real_outbound_serials, ())
        self.assertEqual(settings.biometric_adms_real_outbound_pins, ())

    def test_real_outbound_requires_listener_exactly_one_serial_and_one_user_id(self) -> None:
        with self.assertRaises(ValueError):
            Settings.load(root_dir=ROOT, environ={
                "SECRET_KEY": SECRET,
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED": "true",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_SERIALS": "NYU7251400254",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_PINS": "299",
            })
        with self.assertRaises(ValueError):
            Settings.load(root_dir=ROOT, environ={
                "SECRET_KEY": SECRET,
                "GRAVITY_BIOMETRIC_ADMS_ENABLED": "true",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED": "true",
            })
        with self.assertRaises(ValueError):
            Settings.load(root_dir=ROOT, environ={
                "SECRET_KEY": SECRET,
                "GRAVITY_BIOMETRIC_ADMS_ENABLED": "true",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED": "true",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_SERIALS": "NYU7251400254",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_PINS": "299,300",
            })
        with self.assertRaises(ValueError):
            Settings.load(root_dir=ROOT, environ={
                "SECRET_KEY": SECRET,
                "GRAVITY_BIOMETRIC_ADMS_ENABLED": "true",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED": "true",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_SERIALS": "NYU7251400254,OTHER-F09",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_PINS": "299",
            })
        with self.assertRaises(ValueError):
            Settings.load(root_dir=ROOT, environ={
                "SECRET_KEY": SECRET,
                "GRAVITY_BIOMETRIC_ADMS_ENABLED": "true",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED": "true",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_SERIALS": "OTHER-F09",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_PINS": "299",
            })
        armed = Settings.load(root_dir=ROOT, environ={
            "SECRET_KEY": SECRET,
            "GRAVITY_BIOMETRIC_ADMS_ENABLED": "true",
            "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED": "true",
            "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_SERIALS": "NYU7251400254",
            "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_PINS": "299",
        })
        self.assertEqual(armed.biometric_adms_real_outbound_serials, ("NYU7251400254",))
        self.assertEqual(armed.biometric_adms_real_outbound_pins, ("299",))

    def test_stage3_batch_outbound_is_explicit_and_capped(self) -> None:
        base = {
            "SECRET_KEY": SECRET,
            "GRAVITY_BIOMETRIC_ADMS_ENABLED": "true",
            "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_ENABLED": "true",
            "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_SERIALS": "NYU7251400254",
        }
        with self.assertRaises(ValueError):
            Settings.load(root_dir=ROOT, environ={**base,
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_PINS": "299,300",
            })
        armed = Settings.load(root_dir=ROOT, environ={**base,
            "GRAVITY_BIOMETRIC_ADMS_BATCH_OUTBOUND_ENABLED": "true",
            "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_PINS": "299,300,301",
        })
        self.assertTrue(armed.biometric_adms_batch_outbound_enabled)
        self.assertEqual(armed.biometric_adms_real_outbound_pins, ("299", "300", "301"))
        too_many = ",".join(str(value) for value in range(1, 52))
        with self.assertRaises(ValueError):
            Settings.load(root_dir=ROOT, environ={**base,
                "GRAVITY_BIOMETRIC_ADMS_BATCH_OUTBOUND_ENABLED": "true",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_PINS": too_many,
            })
        with self.assertRaises(ValueError):
            Settings.load(root_dir=ROOT, environ={**base,
                "GRAVITY_BIOMETRIC_ADMS_BATCH_OUTBOUND_ENABLED": "true",
                "GRAVITY_BIOMETRIC_ADMS_REAL_OUTBOUND_PINS": "299,299",
            })

    def test_production_lan_listener_requires_source_ip_allowlist(self) -> None:
        with TemporaryDirectory() as temporary:
            base = {
                "GRAVITY_ENV": "production",
                "APP_BASE_URL": "https://gravity.example.com",
                "SECRET_KEY": SECRET,
                "GRAVITY_DATA_DIR": str(Path(temporary) / "data"),
                "GRAVITY_LOG_DIR": str(Path(temporary) / "logs"),
                "GRAVITY_BACKUP_DIR": str(Path(temporary) / "backups"),
                "GRAVITY_BIOMETRIC_ADMS_ENABLED": "true",
                "GRAVITY_BIOMETRIC_ADMS_HOST": "0.0.0.0",
            }
            settings = Settings.load(root_dir=ROOT, environ=base)
            with self.assertRaises(RuntimeError):
                settings.ensure_directories()

            allowed = dict(base)
            allowed["GRAVITY_BIOMETRIC_ADMS_ALLOWED_IPS"] = "192.168.1.201"
            Settings.load(root_dir=ROOT, environ=allowed).ensure_directories()


if __name__ == "__main__":
    unittest.main()
