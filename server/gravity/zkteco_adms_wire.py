from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re


PIN_PATTERN = re.compile(r"^[A-Za-z0-9_.@+-]{1,64}$")
INDIA_TIMEZONE = timezone(timedelta(hours=5, minutes=30))


@dataclass(frozen=True, slots=True)
class AdmsCommandAck:
    command_id: int
    return_code: int
    command: str


def _pin(value: object) -> str:
    text = str(value or "").strip()
    if not PIN_PATTERN.fullmatch(text):
        raise ValueError("invalid F09 PIN")
    return text


def _name(value: object) -> str:
    text = str(value or "").strip()
    if not text or len(text) > 80 or any(ch in text for ch in "\t\r\n"):
        raise ValueError("invalid F09 display name")
    return text


def _command_id(value: object) -> int:
    number = int(value)
    if number <= 0:
        raise ValueError("F09 command id must be positive")
    return number


def _date(value: int | None, timezone_name: str = "Asia/Kolkata") -> str:
    if value in (None, 0):
        return "0"
    if timezone_name not in {"Asia/Kolkata", "Asia/Calcutta"}:
        raise ValueError("unsupported F09 timezone")
    return datetime.fromtimestamp(int(value), tz=INDIA_TIMEZONE).strftime("%Y%m%d")


def encode_user_update(
    command_id: int,
    *,
    pin: object,
    name: object,
    valid_from: int | None,
    valid_until: int | None,
    privilege: int = 0,
    timezone_name: str = "Asia/Kolkata",
) -> str:
    number = _command_id(command_id)
    user_pin = _pin(pin)
    display_name = _name(name)
    privilege_value = int(privilege)
    if privilege_value < 0 or privilege_value > 14:
        raise ValueError("invalid F09 privilege")
    start = _date(valid_from, timezone_name)
    end = _date(valid_until, timezone_name)
    return (
        f"C:{number}:DATA UPDATE user CardNo=\tPin={user_pin}\tPassword=\tGroup=0\t"
        f"StartTime={start}\tEndTime={end}\tName={display_name}\tPrivilege={privilege_value}"
    )


def encode_user_authorize_update(
    command_id: int,
    *,
    pin: object,
    timezone_id: int = 1,
    door_id: int = 1,
) -> str:
    number = _command_id(command_id)
    user_pin = _pin(pin)
    if int(timezone_id) <= 0 or int(door_id) <= 0:
        raise ValueError("invalid F09 authorization target")
    return (
        f"C:{number}:DATA UPDATE userauthorize Pin={user_pin}\t"
        f"AuthorizeTimezoneId={int(timezone_id)}\tAuthorizeDoorId={int(door_id)}"
    )


def encode_user_authorize_delete(command_id: int, *, pin: object) -> str:
    number = _command_id(command_id)
    return f"C:{number}:DATA DELETE userauthorize Pin={_pin(pin)}"


def encode_user_delete(command_id: int, *, pin: object) -> str:
    number = _command_id(command_id)
    return f"C:{number}:DATA DELETE user Pin={_pin(pin)}"


def encode_enroll_bio(
    command_id: int, *, pin: object, biometric_type: int, no: int = 0,
    retry: int = 3, overwrite: bool = True, mode: int = 1,
) -> str:
    number = _command_id(command_id)
    user_pin = _pin(pin)
    bio_type = int(biometric_type)
    if bio_type not in {1, 9}:
        raise ValueError("Gravity remote enrollment supports fingerprint (1) and visible-light face (9) only")
    if int(no) < 0 or int(no) > 9 or int(retry) < 1 or int(retry) > 9 or int(mode) != 1:
        raise ValueError("invalid F09 biometric enrollment parameters")
    return (
        f"C:{number}:ENROLL_BIO TYPE={bio_type}\tNO={int(no)}\tPIN={user_pin}\t"
        f"RETRY={int(retry)}\tOVERWRITE={1 if overwrite else 0}\tMODE=1"
    )


def parse_command_ack(text: str) -> AdmsCommandAck:
    fields: dict[str, str] = {}
    for part in str(text).strip().split("&"):
        key, sep, value = part.partition("=")
        if not sep:
            raise ValueError("malformed F09 command acknowledgement")
        fields[key.strip().upper()] = value.strip()
    try:
        command_id = _command_id(fields["ID"])
        return_code = int(fields["RETURN"])
        command = fields["CMD"]
    except (KeyError, ValueError) as error:
        raise ValueError("malformed F09 command acknowledgement") from error
    if not command:
        raise ValueError("F09 acknowledgement command is required")
    return AdmsCommandAck(command_id, return_code, command)


# Biometric template/image upload encoders remain intentionally absent.
# DATA DELETE user is used only for explicit owner-confirmed member deletion from the F09.
# ENROLL_BIO only tells the F09 to capture locally; Gravity never supplies a biometric template.
