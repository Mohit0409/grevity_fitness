from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from hashlib import sha256
from urllib.parse import parse_qs, urlsplit

from .biometric import BiometricScanEvent, BiometricService, _verification_label


@dataclass(frozen=True, slots=True)
class AdmsRequest:
    method: str
    path: str
    query: dict[str, str]
    body: str = ""
    remote_ip: str = ""


def parse_adms_request(method: str, target: str, body: str = "", remote_ip: str = "") -> AdmsRequest:
    parts = urlsplit(target)
    query = {key: values[-1] for key, values in parse_qs(parts.query).items() if values}
    return AdmsRequest(method.upper(), parts.path, query, body, remote_ip)


def _timestamp(value: str) -> datetime:
    return datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S")


def parse_attlog_record(line: str) -> BiometricScanEvent | None:
    fields = line.strip().split("\t")
    if fields and "=" in fields[0]:
        values = {}
        for field in fields:
            key, sep, value = field.partition("=")
            if sep:
                values[key.strip().casefold()] = value.strip()
        pin = values.get("pin", "")
        event_time = values.get("time", "")
        verify = values.get("verifytype", "")
        status = values.get("inoutstatus") or values.get("event") or ""
        event_id = values.get("index") or None
        raw = {
            "verifyCode": verify,
            "eventNo": values.get("event"),
            "eventAddr": values.get("eventaddr"),
            "inoutStatus": values.get("inoutstatus"),
            "index": values.get("index"),
        }
    else:
        if len(fields) < 4:
            raise ValueError("ATTLOG record requires PIN, time, status and verify mode")
        pin, event_time, status, verify = fields[:4]
        event_id = None
        raw = {"verifyCode": verify}
    pin = pin.strip()
    if not pin:
        raise ValueError("ATTLOG PIN is required")
    try:
        verify_code = int(verify)
    except ValueError as error:
        raise ValueError("ATTLOG verify mode must be numeric") from error
    if pin == "0" and verify_code == 200:
        return None
    raw["verifyCode"] = verify_code
    return BiometricScanEvent(
        device_user_id=pin, event_time=_timestamp(event_time),
        verification_type=_verification_label(verify_code),
        attendance_state=status.strip() or None,
        device_event_id=event_id, raw=raw,
    )


def _security_push_ids(serial: str) -> tuple[str, str]:
    registry = sha256(("gravity-registry:" + serial).encode("utf-8")).hexdigest()[:16]
    session = sha256(("gravity-session:" + serial).encode("utf-8")).hexdigest()[:32]
    return registry, session


def _security_push_config(serial: str, *, registered: bool) -> str:
    registry, session = _security_push_ids(serial)
    lines = []
    if registered:
        lines.extend(("registry=ok", "RegistryCode=" + registry, "PushProtVer=3.0.1"))
    lines.extend(("ServerVersion=3.0.1", "ServerName=Gravity", "ErrorDelay=30",
                  "RequestDelay=2", "TransTimes=00:00;23:59", "TransInterval=1",
                  "TransTables=User Transaction", "Realtime=1",
                  "SessionID=" + session, "TimeoutSec=10"))
    return "\n".join(lines)


class GravityBiometricAdmsBridge:
    """Push receiver logic that feeds the existing Gravity Admin biometric service."""

    def __init__(self, service: BiometricService) -> None:
        self.service = service
        self.database = service.database

    def _device(self, serial: str):
        with self.database.session() as connection:
            rows = connection.execute(
                "SELECT * FROM biometric_devices "
                "WHERE connection_mode='adms' AND enabled=1 AND device_serial=? LIMIT 2",
                (serial,),
            ).fetchall()
        return rows[0] if len(rows) == 1 else None

    def _touch(self, device_id: str) -> None:
        now = self.service._now()
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE biometric_devices SET status='online',last_seen_at=?,updated_at=? WHERE id=?",
                (now, now, device_id),
            )
            connection.commit()

    def handle(self, request: AdmsRequest) -> tuple[int, str]:
        allowed_ips = tuple(self.service.settings.biometric_adms_allowed_ips)
        if allowed_ips and request.remote_ip not in allowed_ips:
            return 403, "source not authorized"
        serial = str(request.query.get("SN") or "").strip()
        if not serial:
            return 400, "missing SN"
        device = self._device(serial)
        if device is None:
            return 403, "device not authorized"
        self._touch(device["id"])

        if request.path == "/iclock/cdata" and request.method == "GET":
            if str(request.query.get("DeviceType") or "").casefold() == "acc":
                return 200, _security_push_config(serial, registered=True)
            return 200, "\n".join((
                "GET OPTION FROM: " + serial,
                "ErrorDelay=30", "Delay=10", "TransTimes=00:00;23:59",
                "TransInterval=1", "TransFlag=1111000000", "Realtime=1",
                "Encrypt=0", "PushProtVer=3.0.1",
            ))

        if request.path == "/iclock/registry" and request.method == "POST":
            registry, _session = _security_push_ids(serial)
            return 200, "RegistryCode=" + registry

        if request.path == "/iclock/push" and request.method == "POST":
            return 200, _security_push_config(serial, registered=False)

        if request.path == "/iclock/ping" and request.method == "GET":
            return 200, "OK"

        if request.path == "/iclock/getrequest" and request.method == "GET":
            if not self.service.access_sync.outbound_device_allowed(device):
                return 200, "OK"
            commands = self.service.access_sync.poll_wire_commands(device["id"])
            return 200, "\n".join(commands) if commands else "OK"

        if request.path == "/iclock/devicecmd" and request.method == "POST":
            if not self.service.access_sync.outbound_device_allowed(device):
                return 200, "OK"
            try:
                self.service.access_sync.acknowledge_wire_commands(device["id"], request.body)
            except ValueError as error:
                return 400, str(error)
            return 200, "OK"

        if request.path == "/iclock/cdata" and request.method == "POST":
            if str(request.query.get("type") or "").casefold() == "biodata":
                lines = [line for line in request.body.splitlines() if line.strip()]
                if len(lines) > 20:
                    return 413, "too many biometric registration records"
                accepted = 0
                for line in lines:
                    safe = {}
                    for field in line.split("\t"):
                        key, sep, value = field.partition("=")
                        key = key.strip().upper()
                        if sep and key in {"TYPE", "PIN", "NO", "INDEX", "MAJOR_VER", "MINOR_VER"}:
                            safe[key] = value.strip()[:128]
                    try:
                        bio_type = int(safe.get("TYPE", ""))
                    except ValueError:
                        return 400, "invalid BioData biometric type"
                    pin = safe.get("PIN", "").strip()
                    if bio_type not in {1, 9} or not pin:
                        return 400, "unsupported BioData enrollment record"
                    try:
                        self.service.access_sync.record_biodata_receipt(device["id"], pin, bio_type)
                    except ValueError as error:
                        return 400, str(error)
                    accepted += 1
                return 200, f"OK:{accepted}"
            table = str(request.query.get("table") or "").upper()
            if table in {"OPTIONS", "RTSTATE"}:
                return 200, "OK"
            if table == "TABLEDATA":
                table_name = str(request.query.get("tablename") or "").casefold()
                if str(request.query.get("type") or "").casefold() == "registry":
                    return 200, "OK"
                if table_name == "biodata":
                    # Security PUSH 3.x automatically uploads unified templates as
                    # table=tabledata&tablename=biodata. This is not the command-bound
                    # type=BioData enrollment callback. ACK/discard it so an old template
                    # cannot block the device PUSH queue; never persist template content.
                    lines = [line for line in request.body.splitlines() if line.strip()]
                    if len(lines) > 20:
                        return 413, "too many automatic biodata records"
                    return 200, f"biodata={len(lines)}"
                if table_name == "biophoto":
                    # ACK/discard automatic face-photo uploads so the F09 PUSH queue can advance.
                    lines = [line for line in request.body.splitlines() if line.strip()]
                    if len(lines) > 20:
                        return 413, "too many automatic biophoto records"
                    return 200, f"biophoto={len(lines)}"
            if table == "OPERLOG":
                # F09 uploads USER/FP/FACE operation records after enrollment/user changes.
                # ACK them so Security PUSH can advance, but deliberately do not persist
                # user secrets, biometric templates, or photos in Gravity.
                lines = [line for line in request.body.splitlines() if line.strip()]
                return 200, f"OK:{len(lines)}"
            if table not in {"ATTLOG", "TRANSACTION", "RTLOG"}:
                return 400, "unsupported table"
            lines = [line for line in request.body.splitlines() if line.strip()]
            if len(lines) > 500:
                return 413, "too many attendance records"
            try:
                parsed = [parse_attlog_record(line) for line in lines]
            except ValueError as error:
                return 400, str(error)
            events = [event for event in parsed if event is not None]
            for event in events:
                self.service.record_event(device["id"], event, source="adms")
            return 200, f"OK:{len(lines)}"

        return 404, "not found"


MAX_ADMS_BODY_BYTES = 512 * 1024


def _handler_factory(bridge: GravityBiometricAdmsBridge) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _reply(self, status: int, body: str, *, session_id: str = "") -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            if session_id:
                self.send_header("Set-Cookie", f"JSESSIONID={session_id}; Path=/; HttpOnly")
            self.end_headers()
            self.wfile.write(data)

        def _dispatch(self) -> None:
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except ValueError:
                self._reply(400, "invalid content length")
                return
            if length < 0 or length > MAX_ADMS_BODY_BYTES:
                self._reply(413, "request body too large")
                return
            raw = self.rfile.read(length) if length else b""
            request = parse_adms_request(
                self.command, self.path, raw.decode("utf-8", errors="replace"),
                remote_ip=str(self.client_address[0]),
            )
            status, body = bridge.handle(request)
            if request.method == "POST" or status != 200:
                table = str(request.query.get("table") or "-").upper()
                table_name = str(request.query.get("tablename") or "-").casefold()
                data_type = str(request.query.get("type") or "-").casefold()
                count = str(request.query.get("count") or "-")[:16]
                serial = str(request.query.get("SN") or "-").strip()
                print(
                    "Gravity F09 ADMS trace "
                    f"method={request.method} path={request.path} serial={serial} "
                    f"table={table} tablename={table_name} type={data_type} count={count} "
                    f"status={status} bytes={len(raw)}",
                    flush=True,
                )
            session_id = ""
            serial = str(request.query.get("SN") or "").strip()
            if status == 200 and serial and (request.path in {"/iclock/registry", "/iclock/push"} or
                                              str(request.query.get("DeviceType") or "").casefold() == "acc"):
                _registry, session_id = _security_push_ids(serial)
            self._reply(status, body, session_id=session_id)

        do_GET = _dispatch
        do_POST = _dispatch

        def log_message(self, _format: str, *_args: object) -> None:
            return

    return Handler


class GravityAdmsHttpServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def create_adms_server(
    bridge: GravityBiometricAdmsBridge,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
) -> ThreadingHTTPServer:
    """Create an ADMS listener. Defaults are loopback-only for safe development."""
    if not 0 <= int(port) <= 65535:
        raise ValueError("ADMS port must be between 0 and 65535")
    return GravityAdmsHttpServer((host, int(port)), _handler_factory(bridge))
