from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from server.gravity import zkteco_adms_wire as wire


class ZKTecoAdmsWireTests(unittest.TestCase):
    def test_user_update_matches_observed_f09_shape(self) -> None:
        zone = timezone(timedelta(hours=5, minutes=30))
        start = int(datetime(2026, 8, 25, 0, 0, tzinfo=zone).timestamp())
        end = int(datetime(2026, 9, 25, 23, 59, tzinfo=zone).timestamp())
        command = wire.encode_user_update(
            15551,
            pin="101",
            name="TEST MEMBER",
            valid_from=start,
            valid_until=end,
        )
        self.assertEqual(
            command,
            "C:15551:DATA UPDATE user CardNo=\tPin=101\tPassword=\tGroup=0\t"
            "StartTime=20260825\tEndTime=20260925\tName=TEST MEMBER\tPrivilege=0",
        )

    def test_user_authorization_commands_match_observed_shape(self) -> None:
        self.assertEqual(
            wire.encode_user_authorize_update(15554, pin="101"),
            "C:15554:DATA UPDATE userauthorize Pin=101\tAuthorizeTimezoneId=1\tAuthorizeDoorId=1",
        )
        self.assertEqual(
            wire.encode_user_authorize_delete(15582, pin="101"),
            "C:15582:DATA DELETE userauthorize Pin=101",
        )
        self.assertEqual(
            wire.encode_user_delete(15583, pin="101"),
            "C:15583:DATA DELETE user Pin=101",
        )

    def test_acknowledgement_parser_matches_observed_device_return(self) -> None:
        ack = wire.parse_command_ack("ID=15551&Return=0&CMD=DATA UPDATE")
        self.assertEqual(ack.command_id, 15551)
        self.assertEqual(ack.return_code, 0)
        self.assertEqual(ack.command, "DATA UPDATE")

    def test_wire_encoder_rejects_control_characters(self) -> None:
        with self.assertRaises(ValueError):
            wire.encode_user_update(
                1, pin="101", name="BAD\tNAME", valid_from=None, valid_until=None
            )

    def test_remote_enrollment_encoder_is_capture_only(self) -> None:
        self.assertEqual(wire.encode_enroll_bio(395, pin="101", biometric_type=1),
                         "C:395:ENROLL_BIO TYPE=1\tNO=0\tPIN=101\tRETRY=3\tOVERWRITE=1\tMODE=1")
        self.assertEqual(wire.encode_enroll_bio(396, pin="101", biometric_type=9),
                         "C:396:ENROLL_BIO TYPE=9\tNO=0\tPIN=101\tRETRY=3\tOVERWRITE=1\tMODE=1")
        self.assertEqual(wire.encode_enroll_bio(398, pin="101", biometric_type=1, no=6),
                         "C:398:ENROLL_BIO TYPE=1\tNO=6\tPIN=101\tRETRY=3\tOVERWRITE=1\tMODE=1")
        with self.assertRaises(ValueError): wire.encode_enroll_bio(397, pin="101", biometric_type=2)

    def test_biometric_template_upload_encoders_do_not_exist(self) -> None:
        self.assertFalse(hasattr(wire, "encode_biodata_update"))
        self.assertFalse(hasattr(wire, "encode_biophoto_update"))


if __name__ == "__main__":
    unittest.main()
