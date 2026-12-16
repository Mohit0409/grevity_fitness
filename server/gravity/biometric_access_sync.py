from __future__ import annotations

from dataclasses import dataclass
from json import dumps, loads
from typing import Mapping
from uuid import uuid4
import time

from .zkteco_adms_wire import (
    encode_enroll_bio, encode_user_authorize_delete, encode_user_authorize_update, encode_user_delete, encode_user_update, parse_command_ack,
)


@dataclass(frozen=True, slots=True)
class AccessRefreshSummary:
    checked: int
    changed: int
    commands_queued: int


@dataclass(frozen=True, slots=True)
class AccessReconcileSummary:
    checked: int
    commands_queued: int
    open_commands: int
    unmanaged_reported: int


class BiometricAccessSyncService:
    """Desired F09 access state with fail-closed outbound execution."""

    def __init__(self, database, admin_service, settings=None, *, clock=time.time) -> None:
        self.database = database
        self.admin_service = admin_service
        self.settings = settings
        self.clock = clock
        # Real F09 commands are scoped to this server runtime. Pending rows from an older
        # armed session must not become deliverable after a restart/re-arm.
        self._real_runtime_command_ids: set[str] = set()
        self._operational_runtime_pins: set[str] = set()

    def _now(self) -> int:
        return int(self.clock())
    @staticmethod
    def _payload_json(payload: Mapping[str, object]) -> str:
        return dumps(dict(payload), sort_keys=True, separators=(",", ":"))

    def _device(self, connection, device_id: str):
        row = connection.execute(
            "SELECT * FROM biometric_devices WHERE id=?", (device_id,)
        ).fetchone()
        if row is None:
            raise LookupError("Biometric device not found")
        return row

    def _audit(
        self,
        connection,
        device_id: str,
        stage: str,
        *,
        person_id: str | None = None,
        device_user_id: str | None = None,
        command_id: str | None = None,
        detail: Mapping[str, object] | None = None,
    ) -> None:
        connection.execute(
            "INSERT INTO biometric_access_sync_audit(device_id,person_id,device_user_id,command_id,stage,detail_json,created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (device_id, person_id, device_user_id, command_id, stage,
             self._payload_json(detail or {}), self._now()),
        )
    def _desired_for_mapping(self, connection, mapping):
        person = connection.execute(
            "SELECT id,display_name,person_type,status FROM customers WHERE id=?",
            (mapping["person_id"],),
        ).fetchone()
        if person is None:
            raise LookupError("Mapped person not found")
        enabled = person["status"] == "active" and str(mapping["enrolled_status"]) == "registered"
        valid_from = None
        valid_until = None
        if person["person_type"] == "member":
            membership = connection.execute(
                "SELECT starts_at,ends_at FROM memberships WHERE customer_id=? AND status='active' "
                "AND starts_at<=? AND ends_at>? ORDER BY ends_at DESC LIMIT 1",
                (person["id"], self._now(), self._now()),
            ).fetchone()
            enabled = enabled and membership is not None
            valid_from = int(membership["starts_at"]) if membership is not None else None
            valid_until = int(membership["ends_at"]) if membership is not None else None
        return {
            "device_id": mapping["device_id"],
            "person_id": person["id"],
            "device_user_id": mapping["device_user_id"],
            "display_name": person["display_name"],
            "enabled": bool(enabled),
            "valid_from": valid_from,
            "valid_until": valid_until,
        }

    @staticmethod
    def _simulator_device(device) -> bool:
        serial = str(device["device_serial"] or "")
        return device["connection_mode"] == "adms" and serial.startswith("SIM-")

    def _retire_stale_open_commands(
        self, connection, device_id: str, *, device_user_id: str | None = None, stale_after_seconds: int = 120
    ) -> int:
        now = self._now()
        sql = (
            "SELECT * FROM biometric_access_commands WHERE device_id=? "
            "AND state IN ('pending','delivered')"
        )
        args: list[object] = [device_id]
        if device_user_id is not None:
            sql += " AND device_user_id=?"
            args.append(device_user_id)
        rows = connection.execute(sql + " ORDER BY rowid", args).fetchall()
        exhausted = 0
        for row in rows:
            anchor = int(row["delivered_at"] or row["created_at"] or 0)
            if anchor <= 0 or now - anchor < stale_after_seconds:
                continue
            connection.execute(
                "UPDATE biometric_access_commands SET state='exhausted',completed_at=? WHERE id=? "
                "AND state IN ('pending','delivered')",
                (now, row["id"]),
            )
            self._real_runtime_command_ids.discard(str(row["id"]))
            self._operational_runtime_pins.discard(str(row["device_user_id"]))
            self._audit(
                connection, device_id, "stale_command_exhausted",
                device_user_id=str(row["device_user_id"]), command_id=str(row["id"]),
                detail={"previousState": str(row["state"]), "staleAfterSeconds": stale_after_seconds},
            )
            exhausted += 1
        return exhausted

    def outbound_device_allowed(self, device, device_user_id: str | None = None) -> bool:
        if self._simulator_device(device):
            return True
        serial = str(device["device_serial"] or "").strip()
        if device["connection_mode"] != "adms" or not serial or self.settings is None:
            return False
        operational = bool(
            self.settings.biometric_adms_operational_outbound_enabled
            and serial == 'NYU7251400254'
        )
        allowed = bool(
            (self.settings.biometric_adms_real_outbound_enabled and serial in self.settings.biometric_adms_real_outbound_serials)
            or operational
        )
        if not allowed or device_user_id is None:
            return allowed
        pin = str(device_user_id).strip()
        return pin in self.settings.biometric_adms_real_outbound_pins or (operational and pin in self._operational_runtime_pins)
    def _allow_operational_pin(self, connection, device_id: str, pin: str) -> None:
        device = self._device(connection, device_id)
        if self._simulator_device(device):
            self._operational_runtime_pins.add(pin); return
        if self.settings is None or not self.settings.biometric_adms_operational_outbound_enabled:
            raise RuntimeError("Operational F09 outbound is disabled")
        if device["connection_mode"] != "adms" or str(device["device_serial"] or "") != "NYU7251400254":
            raise RuntimeError("Operational F09 access is restricted to the controlled F09")
        if str(device["status"]) != "online" or self._now() - int(device["last_seen_at"] or 0) >= 120:
            raise RuntimeError("Controlled F09 is not online and fresh")
        self._retire_stale_open_commands(connection, device_id, device_user_id=pin)
        if connection.execute(
            "SELECT COUNT(*) FROM biometric_access_commands WHERE device_id=? AND device_user_id=? "
            "AND state IN ('pending','delivered')", (device_id, pin),
        ).fetchone()[0]:
            raise RuntimeError("An F09 access command is already pending for this member")
        self._operational_runtime_pins.add(pin)

    def queue_provision_user(self, device_id: str, person_id: str, pin: str, name: str, *, enrollment_mode: str = "both", finger_no: int = 0, actor_admin_user_id: str) -> str:
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._allow_operational_pin(connection, device_id, pin)
            device = self._device(connection, device_id)
            command_id = uuid4().hex
            selected_finger_no = int(finger_no)
            if selected_finger_no < 0 or selected_finger_no > 9:
                raise RuntimeError("F09 fingerprint finger is invalid")
            payload = {"pin": pin, "name": name, "enabled": False, "valid_from": None, "valid_until": None,
                       "provision_only": True, "person_id": person_id, "enrollment_mode": enrollment_mode,
                       "finger_no": selected_finger_no, "enrollment_actor_admin_user_id": actor_admin_user_id}
            connection.execute("INSERT INTO biometric_access_commands(id,device_id,device_serial,device_user_id,action,payload_json,state,created_at) VALUES (?,?,?,?,? ,?,'pending',?)",
                (command_id,device_id,device["device_serial"],pin,"upsert_user",self._payload_json(payload),self._now()))
            if not self._simulator_device(device): self._real_runtime_command_ids.add(command_id)
            self._audit(connection,device_id,"desired",person_id=person_id,device_user_id=pin,command_id=command_id,detail={"action":"provision_user","provisionOnly":True,"simulatorOnly":self._simulator_device(device)})
            self.admin_service._audit(connection,actor_admin_user_id,"biometric_enrollment_provision_queued",target_type="customer",target_id=person_id,metadata={"deviceId":device_id,"deviceUserId":pin,"fingerNo":selected_finger_no})
            connection.commit(); return command_id

    def queue_delete_person_user(self, connection, person_id: str, *, actor_admin_user_id: str) -> dict[str, object]:
        mappings = connection.execute(
            "SELECT m.*,d.device_serial,d.connection_mode,d.enabled AS device_enabled FROM biometric_person_mappings m "
            "JOIN biometric_devices d ON d.id=m.device_id WHERE m.person_id=? AND m.enabled=1 "
            "AND d.enabled=1 AND d.connection_mode='adms' ORDER BY m.created_at,m.device_user_id",
            (person_id,),
        ).fetchall()
        eligible = [row for row in mappings if self._simulator_device(row) or str(row["device_serial"] or "") == "NYU7251400254"]
        if not eligible:
            return {"mapped": False, "queued": False, "deviceUserId": None, "commandId": None}
        if len(eligible) != 1:
            raise RuntimeError("Member deletion requires exactly one controlled F09 mapping")
        mapping = eligible[0]
        if str(mapping["enrolled_status"]) != "registered":
            raise RuntimeError(f"F09 setup for PIN {mapping['device_user_id']} is incomplete")
        pin = str(mapping["device_user_id"])
        existing = connection.execute(
            "SELECT id,state,return_code,payload_json FROM biometric_access_commands WHERE device_id=? AND device_user_id=? "
            "AND action='disable_user' ORDER BY rowid DESC LIMIT 1",
            (mapping["device_id"], pin),
        ).fetchone()
        if existing is not None and str(existing["state"]) in {"pending", "delivered"} and bool(loads(existing["payload_json"] or "{}").get("delete_user")):
            if not self._simulator_device(mapping):
                self._real_runtime_command_ids.add(str(existing["id"]))
            self._operational_runtime_pins.add(pin)
            return {"mapped": True, "queued": False, "deviceUserId": pin, "commandId": str(existing["id"]), "state": str(existing["state"])}
        self._allow_operational_pin(connection, str(mapping["device_id"]), pin)
        command_id = uuid4().hex
        payload = {
            "pin": pin, "person_id": person_id, "delete_user": True,
            "deletion_actor_admin_user_id": actor_admin_user_id,
        }
        connection.execute(
            "INSERT INTO biometric_access_commands(id,device_id,device_serial,device_user_id,action,payload_json,state,created_at) "
            "VALUES (?,?,?,?,?,?,'pending',?)",
            (command_id, mapping["device_id"], mapping["device_serial"], pin, "disable_user",
             self._payload_json(payload), self._now()),
        )
        if not self._simulator_device(mapping):
            self._real_runtime_command_ids.add(command_id)
        self._audit(connection, str(mapping["device_id"]), "user_delete_queued", person_id=person_id,
                    device_user_id=pin, command_id=command_id,
                    detail={"action": "delete_user", "ownerConfirmed": True, "simulatorOnly": self._simulator_device(mapping)})
        self.admin_service._audit(
            connection, actor_admin_user_id, "biometric_user_delete_queued",
            target_type="customer", target_id=person_id,
            metadata={"deviceId": str(mapping["device_id"]), "deviceUserId": pin},
        )
        return {"mapped": True, "queued": True, "deviceUserId": pin, "commandId": command_id, "state": "pending"}

    def _queue_remote_enroll_bio(self, connection, device, *, person_id: str, pin: str, name: str,
                                 biometric_type: int, enrollment_mode: str = "both", finger_no: int = 0, actor_admin_user_id: str) -> str:
        command_id = uuid4().hex
        selected_finger_no = int(finger_no)
        if selected_finger_no < 0 or selected_finger_no > 9:
            raise RuntimeError("F09 fingerprint finger is invalid")
        payload = {"pin": pin, "name": name, "enabled": False, "valid_from": None, "valid_until": None,
                   "remote_enroll_bio_type": int(biometric_type), "person_id": person_id, "enrollment_mode": enrollment_mode,
                   "finger_no": selected_finger_no, "enrollment_actor_admin_user_id": actor_admin_user_id}
        connection.execute(
            "INSERT INTO biometric_access_commands(id,device_id,device_serial,device_user_id,action,payload_json,state,created_at) "
            "VALUES (?,?,?,?,? ,?,'pending',?)",
            (command_id, device["id"], device["device_serial"], pin, "upsert_user",
             self._payload_json(payload), self._now()),
        )
        if not self._simulator_device(device):
            self._real_runtime_command_ids.add(command_id)
        self._audit(connection, str(device["id"]), "remote_enrollment_queued", person_id=person_id,
                    device_user_id=pin, command_id=command_id,
                    detail={"biometricType": int(biometric_type), "fingerNo": selected_finger_no if int(biometric_type) == 1 else None, "templateSuppliedByGravity": False})
        return command_id

    def retry_remote_enrollment_step(self, device_id: str, person_id: str, pin: str, name: str, *, biometric_type: int, enrollment_mode: str = "both", finger_no: int = 0, actor_admin_user_id: str) -> str:
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._allow_operational_pin(connection, device_id, pin)
            device = self._device(connection, device_id)
            mapping = connection.execute(
                "SELECT person_id,enrolled_status FROM biometric_person_mappings WHERE device_id=? AND device_user_id=? AND enabled=1",
                (device_id, pin),
            ).fetchone()
            if mapping is None or str(mapping["person_id"]) != str(person_id) or str(mapping["enrolled_status"]) != "not_registered":
                raise RuntimeError("F09 enrollment retry no longer matches the active member")
            command_id = self._queue_remote_enroll_bio(
                connection, device, person_id=person_id, pin=pin, name=name,
                biometric_type=int(biometric_type), enrollment_mode=enrollment_mode, finger_no=int(finger_no), actor_admin_user_id=actor_admin_user_id,
            )
            self._audit(connection, device_id, "remote_enrollment_retry_queued", person_id=person_id,
                        device_user_id=pin, command_id=command_id, detail={"biometricType": int(biometric_type), "fingerNo": int(finger_no) if int(biometric_type) == 1 else None})
            connection.commit(); return command_id

    def record_biodata_receipt(self, device_id: str, pin: str, biometric_type: int) -> None:
        """Accept matching enrollment BioData in either ACK/data arrival order; never persist template/photo content."""
        pin = str(pin).strip(); biometric_type = int(biometric_type)
        if biometric_type not in {1, 9} or not pin:
            raise ValueError("unsupported F09 BioData enrollment record")
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            device = self._device(connection, device_id)
            rows = connection.execute(
                "SELECT * FROM biometric_access_commands WHERE device_id=? AND device_user_id=? AND state IN ('delivered','acked') ORDER BY rowid DESC LIMIT 8",
                (device_id, pin),
            ).fetchall()
            command = None; payload = {}
            for candidate in rows:
                candidate_payload = loads(candidate["payload_json"] or "{}")
                if int(candidate_payload.get("remote_enroll_bio_type") or 0) == biometric_type:
                    command = candidate; payload = candidate_payload; break
            if command is None:
                raise ValueError("F09 BioData does not match an active enrollment command")
            if not self._simulator_device(device) and str(command["id"]) not in self._real_runtime_command_ids:
                raise ValueError("F09 BioData belongs to a previous server runtime")
            mapping = connection.execute(
                "SELECT person_id FROM biometric_person_mappings WHERE device_id=? AND device_user_id=? AND enabled=1",
                (device_id, pin),
            ).fetchone()
            if mapping is None:
                raise ValueError("F09 BioData mapping is not active")
            duplicate = connection.execute(
                "SELECT 1 FROM biometric_access_sync_audit WHERE device_id=? AND device_user_id=? AND command_id=? AND stage='remote_biodata_received' LIMIT 1",
                (device_id, pin, command["id"]),
            ).fetchone()
            if duplicate is None:
                self._audit(connection, device_id, "remote_biodata_received", person_id=str(mapping["person_id"]),
                            device_user_id=pin, command_id=str(command["id"]),
                            detail={"biometricType": biometric_type, "templateStored": False, "bioPhotoStored": False})
            if command["state"] == "acked" and int(command["return_code"] or 0) == 0:
                self._advance_remote_enrollment(connection, device, command, payload)
            connection.commit()

    def _advance_remote_enrollment(self, connection, device, command, payload: Mapping[str, object]) -> bool:
        pin = str(command["device_user_id"])
        person_id = str(payload.get("person_id") or "")
        actor = str(payload.get("enrollment_actor_admin_user_id") or "")
        already = connection.execute(
            "SELECT 1 FROM biometric_access_sync_audit WHERE command_id=? AND stage='remote_enrollment_advanced' LIMIT 1",
            (command["id"],),
        ).fetchone()
        if already is not None:
            return True
        mapping = connection.execute(
            "SELECT * FROM biometric_person_mappings WHERE device_id=? AND device_user_id=? AND enabled=1",
            (device["id"], pin),
        ).fetchone()
        if mapping is None or not person_id or str(mapping["person_id"]) != person_id:
            raise ValueError("F09 enrollment mapping no longer matches the queued member")
        person = connection.execute("SELECT display_name FROM customers WHERE id=?", (person_id,)).fetchone()
        name = str(person["display_name"] if person is not None else payload.get("name") or pin)
        mode = str(payload.get("enrollment_mode") or "both").strip().casefold()
        if mode not in {"fingerprint", "face", "both"}:
            raise ValueError("F09 enrollment mode is invalid")
        try: finger_no = int(payload.get("finger_no", 0))
        except (TypeError, ValueError): finger_no = -1
        if finger_no < 0 or finger_no > 9:
            raise ValueError("F09 fingerprint finger is invalid")
        if payload.get("provision_only"):
            next_type = 9 if mode == "face" else 1
            next_step = "face" if next_type == 9 else "fingerprint"
            self._queue_remote_enroll_bio(connection, device, person_id=person_id, pin=pin, name=name,
                                          biometric_type=next_type, enrollment_mode=mode, finger_no=finger_no, actor_admin_user_id=actor)
            self._audit(connection, str(device["id"]), "remote_enrollment_advanced", person_id=person_id,
                        device_user_id=pin, command_id=str(command["id"]), detail={"nextStep":next_step,"enrollmentMode":mode})
            return True
        bio_type = int(payload.get("remote_enroll_bio_type") or 0)
        if bio_type in {1, 9}:
            receipt = connection.execute(
                "SELECT 1 FROM biometric_access_sync_audit WHERE device_id=? AND device_user_id=? AND command_id=? AND stage='remote_biodata_received' LIMIT 1",
                (device["id"], pin, command["id"]),
            ).fetchone()
            controlled_f09_ack = (
                device["connection_mode"] == "adms"
                and str(device["device_serial"] or "") == "NYU7251400254"
                and str(command["state"]) == "acked"
                and int(command["return_code"] or 0) == 0
            )
            if receipt is None and not controlled_f09_ack:
                return False
            if receipt is None and controlled_f09_ack:
                evidence = connection.execute(
                    "SELECT 1 FROM biometric_access_sync_audit WHERE command_id=? AND stage='remote_enrollment_ack_completion' LIMIT 1",
                    (command["id"],),
                ).fetchone()
                if evidence is None:
                    self._audit(
                        connection, str(device["id"]), "remote_enrollment_ack_completion",
                        person_id=person_id, device_user_id=pin, command_id=str(command["id"]),
                        detail={"biometricType": bio_type, "returnCode": 0, "bioDataObserved": False},
                    )
        if bio_type == 1 and mode == "both":
            self._queue_remote_enroll_bio(connection, device, person_id=person_id, pin=pin, name=name,
                                          biometric_type=9, enrollment_mode=mode, finger_no=finger_no, actor_admin_user_id=actor)
            self._audit(connection, str(device["id"]), "remote_enrollment_advanced", person_id=person_id,
                        device_user_id=pin, command_id=str(command["id"]), detail={"biometricType":1,"nextStep":"face","enrollmentMode":mode})
            return True
        terminal = (bio_type == 1 and mode == "fingerprint") or (bio_type == 9 and mode in {"face", "both"})
        if terminal:
            if str(mapping["enrolled_status"]) != "not_registered":
                raise ValueError("F09 enrollment mapping is already complete")
            connection.execute("UPDATE biometric_person_mappings SET enrolled_status='registered',updated_at=? WHERE id=?",
                               (self._now(), mapping["id"]))
            mapping = connection.execute("SELECT * FROM biometric_person_mappings WHERE id=?", (mapping["id"],)).fetchone()
            desired = self._desired_for_mapping(connection, mapping)
            if not desired["enabled"]:
                raise ValueError("This person must be active (members also need an active membership) before F09 access can be enabled")
            _changed, queued = self._upsert_desired(connection, device, desired)
            if not queued:
                raise ValueError("F09 access command was not queued after biometric enrollment")
            fingerprint_done = mode in {"fingerprint", "both"}
            face_done = mode in {"face", "both"}
            self._audit(connection, str(device["id"]), "remote_enrollment_completed", person_id=person_id,
                        device_user_id=pin, detail={"fingerprint": fingerprint_done, "face": face_done, "accessQueued": True, "enrollmentMode": mode, "fingerNo": finger_no if fingerprint_done else None})
            self._audit(connection, str(device["id"]), "remote_enrollment_advanced", person_id=person_id,
                        device_user_id=pin, command_id=str(command["id"]), detail={"biometricType":bio_type,"nextStep":"access","enrollmentMode":mode})
            if actor:
                self.admin_service._audit(connection, actor, "biometric_enrollment_completed",
                                          target_type="customer", target_id=person_id,
                                          metadata={"deviceId": str(device["id"]), "deviceUserId": pin,
                                                    "method": f"remote_{mode}", "enrollmentMode": mode, "fingerNo": finger_no if fingerprint_done else None})
            return True
        return False

    def finalize_existing_remote_enrollment(self, device_id: str, person_id: str, pin: str, *, biometric_type: int, actor_admin_user_id: str) -> None:
        if int(biometric_type) != 1:
            raise RuntimeError("Only an existing fingerprint can be finalized without another enrollment step")
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._allow_operational_pin(connection, device_id, pin)
            device = self._device(connection, device_id)
            mapping = connection.execute(
                "SELECT * FROM biometric_person_mappings WHERE device_id=? AND device_user_id=? AND enabled=1",
                (device_id, pin),
            ).fetchone()
            if mapping is None or str(mapping["person_id"]) != str(person_id) or str(mapping["enrolled_status"]) != "not_registered":
                raise RuntimeError("F09 fingerprint-only completion no longer matches the active member")
            rows = connection.execute(
                "SELECT * FROM biometric_access_commands WHERE device_id=? AND device_user_id=? ORDER BY rowid DESC LIMIT 30",
                (device_id, pin),
            ).fetchall()
            command = None
            face_seen = False
            for row in rows:
                try:
                    payload = loads(row["payload_json"] or "{}")
                except ValueError:
                    payload = {}
                bio_type = int(payload.get("remote_enroll_bio_type") or 0)
                if bio_type == 9:
                    face_seen = True
                if bio_type == 1 and command is None:
                    command = row
            if face_seen:
                raise RuntimeError("Face enrollment has already been queued; fingerprint-only completion is no longer safe")
            if command is None or str(command["state"]) != "acked" or int(command["return_code"] or 0) != 0:
                raise RuntimeError("A successful F09 fingerprint enrollment acknowledgement is required")
            controlled_f09 = device["connection_mode"] == "adms" and str(device["device_serial"] or "") == "NYU7251400254"
            biodata = connection.execute(
                "SELECT 1 FROM biometric_access_sync_audit WHERE command_id=? AND stage='remote_biodata_received' LIMIT 1",
                (command["id"],),
            ).fetchone()
            if not controlled_f09 and biodata is None:
                raise RuntimeError("Fingerprint enrollment evidence is incomplete")
            connection.execute("UPDATE biometric_person_mappings SET enrolled_status='registered',updated_at=? WHERE id=?", (self._now(), mapping["id"]))
            mapping = connection.execute("SELECT * FROM biometric_person_mappings WHERE id=?", (mapping["id"],)).fetchone()
            desired = self._desired_for_mapping(connection, mapping)
            if not desired["enabled"]:
                raise RuntimeError("This person must be active (members also need an active membership) before F09 access can be enabled")
            _changed, queued = self._upsert_desired(connection, device, desired)
            if not queued:
                raise RuntimeError("F09 access command was not queued after fingerprint-only completion")
            self._audit(connection, device_id, "remote_enrollment_completed", person_id=person_id, device_user_id=pin,
                        detail={"fingerprint": True, "face": False, "accessQueued": True, "enrollmentMode": "fingerprint", "historicalFingerprintAck": True})
            self.admin_service._audit(connection, actor_admin_user_id, "biometric_enrollment_completed", target_type="customer", target_id=person_id,
                                      metadata={"deviceId": device_id, "deviceUserId": pin, "method": "remote_fingerprint", "enrollmentMode": "fingerprint"})
            connection.commit()

    def allow_operational_access_refresh(self, device_id: str, pin: str) -> None:
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._allow_operational_pin(connection, device_id, pin)
            connection.commit()

    def complete_enrollment_access(self, device_id: str, mapping_id: str, pin: str, *, actor_admin_user_id: str) -> AccessRefreshSummary:
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._allow_operational_pin(connection, device_id, pin)
            mapping = connection.execute("SELECT * FROM biometric_person_mappings WHERE id=? AND device_id=? AND device_user_id=? AND enabled=1", (mapping_id,device_id,pin)).fetchone()
            if mapping is None: raise LookupError("Enrollment mapping not found")
            if mapping["enrolled_status"] != "not_registered": raise RuntimeError("Enrollment is already complete")
            if mapping["last_verified_at"] is None: raise RuntimeError("Fingerprint or face scan has not been verified")
            connection.execute("UPDATE biometric_person_mappings SET enrolled_status='registered',updated_at=? WHERE id=?", (self._now(),mapping_id))
            mapping = connection.execute("SELECT * FROM biometric_person_mappings WHERE id=?", (mapping_id,)).fetchone()
            desired = self._desired_for_mapping(connection,mapping)
            if not desired["enabled"]: raise RuntimeError("This person must be active (members also need an active membership) before F09 access can be enabled")
            changed, queued = self._upsert_desired(connection,self._device(connection,device_id),desired)
            if not queued: raise RuntimeError("F09 access command was not queued")
            self.admin_service._audit(connection,actor_admin_user_id,"biometric_enrollment_completed",target_type="customer",target_id=str(mapping["person_id"]),metadata={"deviceId":device_id,"deviceUserId":pin})
            connection.commit(); return AccessRefreshSummary(1,1 if changed else 0,1)

    def _open_command(self, connection, device_id: str, device_user_id: str, action: str, payload_json: str):
        return connection.execute(
            "SELECT id FROM biometric_access_commands WHERE device_id=? AND device_user_id=? "
            "AND action=? AND payload_json=? AND state IN ('pending','delivered') ORDER BY created_at DESC LIMIT 1",
            (device_id, device_user_id, action, payload_json),
        ).fetchone()

    def _queue(self, connection, device, desired: Mapping[str, object]) -> str | None:
        if not self.outbound_device_allowed(device, str(desired["device_user_id"])):
            return None
        action = "upsert_user" if desired["enabled"] else "disable_user"
        payload = {
            "pin": desired["device_user_id"],
            "name": desired["display_name"],
            "enabled": bool(desired["enabled"]),
            "valid_from": desired.get("valid_from"),
            "valid_until": desired["valid_until"],
        }
        payload_json = self._payload_json(payload)
        existing = self._open_command(
            connection, device["id"], str(desired["device_user_id"]), action, payload_json
        )
        if existing is not None:
            return None
        command_id = uuid4().hex
        connection.execute(
            "INSERT INTO biometric_access_commands(id,device_id,device_serial,device_user_id,action,payload_json,state,created_at) "
            "VALUES (?,?,?,?,?,?,'pending',?)",
            (command_id, device["id"], device["device_serial"], desired["device_user_id"], action, payload_json, self._now()),
        )
        if not self._simulator_device(device):
            self._real_runtime_command_ids.add(command_id)
        self._audit(connection, device["id"], "desired", person_id=str(desired["person_id"]),
                    device_user_id=str(desired["device_user_id"]), command_id=command_id,
                    detail={"action": action, "simulatorOnly": self._simulator_device(device)})
        return command_id
    def _upsert_desired(self, connection, device, desired: Mapping[str, object]) -> tuple[bool, bool]:
        previous = connection.execute(
            "SELECT display_name,enabled,valid_from,valid_until,person_id FROM biometric_access_desired "
            "WHERE device_id=? AND device_user_id=?",
            (device["id"], desired["device_user_id"]),
        ).fetchone()
        changed = (
            previous is None
            or previous["display_name"] != desired["display_name"]
            or bool(previous["enabled"]) != bool(desired["enabled"])
            or previous["valid_from"] != desired.get("valid_from")
            or previous["valid_until"] != desired["valid_until"]
            or previous["person_id"] != desired["person_id"]
        )
        connection.execute(
            "INSERT INTO biometric_access_desired(device_id,person_id,device_user_id,display_name,enabled,valid_from,valid_until,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(device_id,device_user_id) DO UPDATE SET "
            "person_id=excluded.person_id,display_name=excluded.display_name,enabled=excluded.enabled,"
            "valid_from=excluded.valid_from,valid_until=excluded.valid_until,updated_at=excluded.updated_at",
            (device["id"], desired["person_id"], desired["device_user_id"], desired["display_name"],
             1 if desired["enabled"] else 0, desired.get("valid_from"), desired["valid_until"], self._now()),
        )
        queued = bool(self._queue(connection, device, desired)) if changed else False
        return changed, queued

    def refresh_device(self, device_id: str, *, actor_admin_user_id: str) -> AccessRefreshSummary:
        checked = changed = queued = 0
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            device = self._device(connection, device_id)
            mappings = connection.execute(
                "SELECT * FROM biometric_person_mappings WHERE device_id=? AND enabled=1 ORDER BY created_at",
                (device_id,),
            ).fetchall()
            for mapping in mappings:
                checked += 1
                item = self._desired_for_mapping(connection, mapping)
                did_change, did_queue = self._upsert_desired(connection, device, item)
                changed += 1 if did_change else 0
                queued += 1 if did_queue else 0
            self.admin_service._audit(
                connection, actor_admin_user_id, "biometric_access_refreshed",
                target_type="biometric_device", target_id=device_id,
                metadata={"checked": checked, "changed": changed, "commandsQueued": queued, "simulatorOnly": self._simulator_device(device)},
            )
            connection.commit()
        return AccessRefreshSummary(checked, changed, queued)

    def refresh_person(self, person_id: str, *, actor_admin_user_id: str) -> AccessRefreshSummary:
        checked = changed = queued = deferred = 0
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            mappings = connection.execute(
                "SELECT * FROM biometric_person_mappings WHERE person_id=? AND enabled=1 ORDER BY created_at,device_user_id",
                (person_id,),
            ).fetchall()
            for mapping in mappings:
                checked += 1
                device = self._device(connection, str(mapping["device_id"]))
                desired = self._desired_for_mapping(connection, mapping)
                previous = connection.execute(
                    "SELECT person_id,display_name,enabled,valid_from,valid_until FROM biometric_access_desired "
                    "WHERE device_id=? AND device_user_id=?",
                    (device["id"], desired["device_user_id"]),
                ).fetchone()
                differs = (
                    previous is None
                    or previous["person_id"] != desired["person_id"]
                    or previous["display_name"] != desired["display_name"]
                    or bool(previous["enabled"]) != bool(desired["enabled"])
                    or previous["valid_from"] != desired.get("valid_from")
                    or previous["valid_until"] != desired["valid_until"]
                )
                operational_f09 = bool(
                    differs
                    and not self._simulator_device(device)
                    and self.settings is not None
                    and self.settings.biometric_adms_operational_outbound_enabled
                    and device["connection_mode"] == "adms"
                    and str(device["device_serial"] or "") == "NYU7251400254"
                )
                if operational_f09:
                    try:
                        self._allow_operational_pin(connection, str(device["id"]), str(desired["device_user_id"]))
                    except RuntimeError as error:
                        deferred += 1
                        self._audit(
                            connection, str(device["id"]), "operational_refresh_deferred",
                            person_id=str(desired["person_id"]), device_user_id=str(desired["device_user_id"]),
                            detail={"reason": str(error), "personScoped": True},
                        )
                        continue
                did_change, did_queue = self._upsert_desired(connection, device, desired)
                changed += 1 if did_change else 0
                queued += 1 if did_queue else 0
            self.admin_service._audit(
                connection, actor_admin_user_id, "biometric_access_refreshed",
                target_type="customer", target_id=person_id,
                metadata={"checked": checked, "changed": changed, "commandsQueued": queued,
                          "deferred": deferred, "personScoped": True,
                          "simulatorOnly": bool(mappings) and all(
                              self._simulator_device(self._device(connection, str(item["device_id"])))
                              for item in mappings
                          )},
            )
            connection.commit()
        return AccessRefreshSummary(checked, changed, queued)
    def disable_mapping(
        self,
        device_id: str,
        person_id: str,
        device_user_id: str,
        display_name: str,
        *,
        actor_admin_user_id: str,
    ) -> AccessRefreshSummary:
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            device = self._device(connection, device_id)
            desired = {
                "device_id": device_id,
                "person_id": person_id,
                "device_user_id": device_user_id,
                "display_name": display_name or device_user_id,
                "enabled": False,
                "valid_from": None,
                "valid_until": None,
            }
            did_change, did_queue = self._upsert_desired(connection, device, desired)
            self.admin_service._audit(
                connection, actor_admin_user_id, "biometric_access_disabled",
                target_type="customer", target_id=person_id,
                metadata={"deviceId": device_id, "deviceUserId": device_user_id, "simulatorOnly": self._simulator_device(device)},
            )
            connection.commit()
        return AccessRefreshSummary(1, 1 if did_change else 0, 1 if did_queue else 0)

    def _reported_user(self, connection, device_id: str, device_user_id: str):
        return connection.execute(
            "SELECT * FROM biometric_device_users WHERE device_id=? AND device_user_id=?",
            (device_id, device_user_id),
        ).fetchone()
    @staticmethod
    def _reported_matches(desired, reported) -> bool:
        if reported is None:
            return not bool(desired["enabled"])
        if bool(reported["enabled"]) != bool(desired["enabled"]):
            return False
        if desired["enabled"] and (reported["display_name"] or "") != desired["display_name"]:
            return False
        return True

    def _latest_stage(self, connection, device_id: str, device_user_id: str) -> str | None:
        row = connection.execute(
            "SELECT stage FROM biometric_access_sync_audit WHERE device_id=? AND device_user_id=? "
            "ORDER BY id DESC LIMIT 1",
            (device_id, device_user_id),
        ).fetchone()
        return str(row["stage"]) if row else None

    def reconcile_device(self, device_id: str, *, actor_admin_user_id: str) -> AccessReconcileSummary:
        checked = queued = open_commands = 0
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            device = self._device(connection, device_id)
            desired_rows = connection.execute(
                "SELECT * FROM biometric_access_desired WHERE device_id=? ORDER BY device_user_id",
                (device_id,),
            ).fetchall()
            desired_pins = {str(row["device_user_id"]) for row in desired_rows}
            force_batch = bool(
                not self._simulator_device(device)
                and self.settings is not None
                and self.settings.biometric_adms_real_outbound_enabled
                and self.settings.biometric_adms_batch_outbound_enabled
                and self.outbound_device_allowed(device)
            )
            batch_pins = set(self.settings.biometric_adms_real_outbound_pins) if force_batch else set()
            if force_batch:
                open_rows = connection.execute(
                    "SELECT device_user_id FROM biometric_access_commands WHERE device_id=? "
                    "AND state IN ('pending','delivered') ORDER BY rowid",
                    (device_id,),
                ).fetchall()
                if open_rows:
                    raise ValueError("Stage 3 batch reconcile requires zero open F09 commands")
                missing = batch_pins - desired_pins
                if missing:
                    raise ValueError("Stage 3 batch allowlist contains PIN without desired access state")
            for desired in desired_rows:
                checked += 1
                pin = str(desired["device_user_id"])
                if force_batch and pin in batch_pins:
                    payload = {
                        "device_id": device_id,
                        "person_id": desired["person_id"],
                        "device_user_id": desired["device_user_id"],
                        "display_name": desired["display_name"],
                        "enabled": bool(desired["enabled"]),
                        "valid_from": desired["valid_from"],
                        "valid_until": desired["valid_until"],
                    }
                    if not self._queue(connection, device, payload):
                        raise RuntimeError("Stage 3 batch target did not queue deterministically")
                    queued += 1
                    continue
                reported = self._reported_user(connection, device_id, pin)
                if self._reported_matches(desired, reported):
                    if self._latest_stage(connection, device_id, str(desired["device_user_id"])) != "device_confirmed":
                        self._audit(
                            connection, device_id, "device_confirmed",
                            person_id=str(desired["person_id"]),
                            device_user_id=str(desired["device_user_id"]),
                            detail={"enabled": bool(desired["enabled"])},
                        )
                    continue
                payload = {
                    "device_id": device_id,
                    "person_id": desired["person_id"],
                    "device_user_id": desired["device_user_id"],
                    "display_name": desired["display_name"],
                    "enabled": bool(desired["enabled"]),
                    "valid_from": desired["valid_from"],
                    "valid_until": desired["valid_until"],
                }
                before = connection.total_changes
                command_id = self._queue(connection, device, payload)
                if command_id:
                    queued += 1
                elif connection.total_changes == before:
                    open_commands += 1
            unmanaged = 0
            for row in connection.execute(
                "SELECT device_user_id FROM biometric_device_users WHERE device_id=?",
                (device_id,),
            ).fetchall():
                if str(row["device_user_id"]) not in desired_pins:
                    unmanaged += 1
            self.admin_service._audit(
                connection, actor_admin_user_id, "biometric_access_reconciled",
                target_type="biometric_device", target_id=device_id,
                metadata={"checked": checked, "commandsQueued": queued,
                          "openCommands": open_commands, "unmanagedReported": unmanaged,
                          "forcedBatch": force_batch, "batchTargets": len(batch_pins),
                          "simulatorOnly": self._simulator_device(device)},
            )
            connection.commit()
        return AccessReconcileSummary(checked, queued, open_commands, unmanaged)

    @staticmethod
    def _wire_preview(command, payload: Mapping[str, object]) -> list[str]:
        base = int(command["protocol_id"]) * 10
        pin = payload.get("pin")
        if payload.get("delete_user"):
            return [encode_user_delete(base + 1, pin=pin)]
        if command["action"] == "upsert_user" and payload.get("provision_only"):
            return [encode_user_update(base + 1, pin=pin, name=payload.get("name"), valid_from=None, valid_until=None)]
        if command["action"] == "upsert_user" and payload.get("remote_enroll_bio_type"):
            bio_type = int(payload["remote_enroll_bio_type"])
            finger_no = int(payload.get("finger_no", 0)) if bio_type == 1 else 0
            return [encode_enroll_bio(base + 1, pin=pin, biometric_type=bio_type,
                                      no=finger_no, retry=3, overwrite=True, mode=1)]
        if command["action"] == "upsert_user":
            return [
                encode_user_update(base + 1, pin=pin, name=payload.get("name"),
                                   valid_from=payload.get("valid_from"), valid_until=payload.get("valid_until")),
                encode_user_authorize_update(base + 2, pin=pin),
            ]
        return [encode_user_authorize_delete(base + 1, pin=pin)]

    @staticmethod
    def _wire_id(command_text: str) -> int:
        prefix, command_id, _ = command_text.split(":", 2)
        if prefix != "C":
            raise ValueError("invalid F09 wire command")
        return int(command_id)

    @staticmethod
    def _expected_ack_verb(command_text: str) -> str:
        body = command_text.split(":", 2)[2].strip().upper()
        if body.startswith("ENROLL_BIO"):
            return "ENROLL_BIO"
        if body.startswith("DATA DELETE"):
            return "DATA DELETE"
        if body.startswith("DATA UPDATE"):
            return "DATA UPDATE"
        raise ValueError("unsupported F09 outbound command")

    def _wire_commands(self, command, payload: Mapping[str, object]) -> list[str]:
        return self._wire_preview(command, payload)

    def _queue_next_operational_lifecycle_delta(self, connection, device) -> bool:
        if self.settings is None or not self.settings.biometric_adms_operational_outbound_enabled:
            return False
        if device["connection_mode"] != "adms" or str(device["device_serial"] or "") != "NYU7251400254":
            return False
        if connection.execute("SELECT COUNT(*) FROM biometric_access_commands WHERE state IN ('pending','delivered')").fetchone()[0]:
            return False
        for runtime_pin in tuple(self._operational_runtime_pins):
            active_enrollment = connection.execute(
                "SELECT 1 FROM biometric_person_mappings WHERE device_id=? AND device_user_id=? AND enabled=1 AND enrolled_status='not_registered' LIMIT 1",
                (device["id"], runtime_pin),
            ).fetchone()
            if active_enrollment is not None:
                return False
        mappings = connection.execute(
            "SELECT * FROM biometric_person_mappings WHERE device_id=? AND enabled=1 AND enrolled_status='registered' ORDER BY created_at,device_user_id",
            (device["id"],),
        ).fetchall()
        for mapping in mappings:
            desired = self._desired_for_mapping(connection, mapping)
            previous = connection.execute(
                "SELECT person_id,display_name,enabled,valid_from,valid_until FROM biometric_access_desired WHERE device_id=? AND device_user_id=?",
                (device["id"], desired["device_user_id"]),
            ).fetchone()
            matches = previous is not None and previous["person_id"] == desired["person_id"] and previous["display_name"] == desired["display_name"] and bool(previous["enabled"]) == bool(desired["enabled"]) and previous["valid_from"] == desired.get("valid_from") and previous["valid_until"] == desired["valid_until"]
            retry_failed = False
            repair_current = False
            if matches:
                expected_action = "upsert_user" if bool(desired["enabled"]) else "disable_user"
                expected_payload = self._payload_json({
                    "pin": desired["device_user_id"], "name": desired["display_name"],
                    "enabled": bool(desired["enabled"]),
                    "valid_from": desired.get("valid_from"), "valid_until": desired["valid_until"],
                })
                latest = connection.execute(
                    "SELECT action,state,return_code,completed_at,payload_json FROM biometric_access_commands WHERE device_id=? AND device_user_id=? ORDER BY rowid DESC LIMIT 1",
                    (device["id"], desired["device_user_id"]),
                ).fetchone()
                current = bool(latest is not None and latest["action"] == expected_action
                               and latest["payload_json"] == expected_payload)
                if current and latest["state"] == "acked" and latest["return_code"] is not None and int(latest["return_code"]) == 0:
                    continue
                if current and latest["state"] == "failed":
                    if int(latest["return_code"] or 0) != 0 and self._now() - int(latest["completed_at"] or 0) >= 300:
                        retry_failed = True
                    else:
                        continue
                elif current and latest["state"] in {"pending", "delivered"}:
                    continue
                else:
                    repair_current = True
            if previous is None and not desired["enabled"]:
                continue
            self._allow_operational_pin(connection, str(device["id"]), str(desired["device_user_id"]))
            if retry_failed or repair_current:
                changed, queued = False, bool(self._queue(connection, device, desired))
            else:
                changed, queued = self._upsert_desired(connection, device, desired)
            if queued:
                self._audit(connection, str(device["id"]), "operational_lifecycle", person_id=str(desired["person_id"]), device_user_id=str(desired["device_user_id"]), detail={"enabled": bool(desired["enabled"]), "retryFailed": retry_failed, "repairCurrent": repair_current})
                return True
        return False

    def poll_wire_commands(self, device_id: str) -> list[str]:
        """Deliver only explicitly scoped simulator or controlled real-F09 commands."""
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            device = self._device(connection, device_id)
            if not self.outbound_device_allowed(device):
                connection.commit()
                return []
            self._retire_stale_open_commands(connection, device_id)
            if connection.execute(
                "SELECT 1 FROM biometric_access_commands WHERE device_id=? AND state='delivered' LIMIT 1",
                (device_id,),
            ).fetchone() is not None:
                connection.commit()
                return []
            self._queue_next_operational_lifecycle_delta(connection, device)
            command = connection.execute(
                "SELECT rowid AS protocol_id,* FROM biometric_access_commands "
                "WHERE device_id=? AND state='pending' ORDER BY rowid LIMIT 1",
                (device_id,),
            ).fetchone()
            if command is None:
                connection.commit()
                return []
            if not self.outbound_device_allowed(device, str(command["device_user_id"])):
                connection.commit()
                return []
            if not self._simulator_device(device) and str(command["id"]) not in self._real_runtime_command_ids:
                connection.commit()
                return []
            payload = loads(command["payload_json"])
            wire_commands = self._wire_commands(command, payload)
            expected_ids = [self._wire_id(text) for text in wire_commands]
            acked_ids = {int(value) for value in loads(command["wire_acked_ids_json"] or "[]")}
            missing = [
                text for text in wire_commands
                if self._wire_id(text) not in acked_ids
            ]
            if not missing:
                connection.execute(
                    "UPDATE biometric_access_commands SET state='acked',completed_at=? WHERE id=?",
                    (self._now(), command["id"]),
                )
                connection.commit()
                return []
            now = self._now()
            connection.execute(
                "UPDATE biometric_access_commands SET state='delivered',attempts=attempts+1,"
                "delivered_at=?,wire_expected_ids_json=? WHERE id=?",
                (now, dumps(expected_ids, separators=(",", ":")), command["id"]),
            )
            self._audit(
                connection, device_id, "sent", device_user_id=command["device_user_id"],
                command_id=command["id"],
                detail={"attempt": int(command["attempts"]) + 1, "wireIds": expected_ids},
            )
            connection.commit()
            return missing

    def acknowledge_wire_commands(self, device_id: str, body: str) -> dict[str, object]:
        """Accept acknowledgements only for devices explicitly allowed to receive outbound commands."""
        lines = [line.strip() for line in str(body).splitlines() if line.strip()]
        if not lines:
            raise ValueError("F09 acknowledgement body is empty")
        acknowledgements = [parse_command_ack(line) for line in lines]
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            device = self._device(connection, device_id)
            if not self.outbound_device_allowed(device):
                raise ValueError("F09 outbound acknowledgement is disabled for this device")
            command = connection.execute(
                "SELECT rowid AS protocol_id,* FROM biometric_access_commands "
                "WHERE device_id=? AND state='delivered' ORDER BY delivered_at,rowid LIMIT 1",
                (device_id,),
            ).fetchone()
            if command is None:
                raise ValueError("no delivered F09 command is awaiting acknowledgement")
            if not self.outbound_device_allowed(device, str(command["device_user_id"])):
                raise ValueError("F09 outbound acknowledgement target is not allowed")
            if not self._simulator_device(device) and str(command["id"]) not in self._real_runtime_command_ids:
                raise ValueError("F09 acknowledgement belongs to a previous server runtime")
            payload = loads(command["payload_json"])
            wire_commands = self._wire_commands(command, payload)
            by_id = {self._wire_id(text): text for text in wire_commands}
            expected_ids = set(by_id)
            acked_ids = {int(value) for value in loads(command["wire_acked_ids_json"] or "[]")}
            for ack in acknowledgements:
                if ack.command_id not in expected_ids:
                    raise ValueError("F09 acknowledgement ID does not match delivered command")
                expected_verb = self._expected_ack_verb(by_id[ack.command_id])
                if ack.command.strip().upper() != expected_verb:
                    raise ValueError("F09 acknowledgement command does not match delivered command")
                if ack.return_code != 0:
                    connection.execute(
                        "UPDATE biometric_access_commands SET state='failed',return_code=?,completed_at=?,wire_acked_ids_json=? WHERE id=?",
                        (ack.return_code, self._now(), dumps(sorted(acked_ids), separators=(",", ":")), command["id"]),
                    )
                    self._audit(
                        connection, device_id, "failed", device_user_id=command["device_user_id"],
                        command_id=command["id"], detail={"wireId": ack.command_id, "returnCode": ack.return_code},
                    )
                    connection.commit()
                    self._operational_runtime_pins.discard(str(command["device_user_id"]))
                    return {"state": "failed", "commandId": command["id"], "returnCode": ack.return_code}
                acked_ids.add(ack.command_id)
            complete = expected_ids.issubset(acked_ids)
            now = self._now()
            connection.execute(
                "UPDATE biometric_access_commands SET wire_acked_ids_json=?,state=?,return_code=?,completed_at=? WHERE id=?",
                (dumps(sorted(acked_ids), separators=(",", ":")), "acked" if complete else "delivered",
                 0 if complete else None, now if complete else None, command["id"]),
            )
            keep_operational_pin = False
            if complete:
                command = connection.execute(
                    "SELECT * FROM biometric_access_commands WHERE id=?", (command["id"],)
                ).fetchone()
                self._audit(
                    connection, device_id, "acknowledged", device_user_id=command["device_user_id"],
                    command_id=command["id"], detail={"wireIds": sorted(acked_ids), "returnCode": 0},
                )
                if payload.get("provision_only"):
                    keep_operational_pin = self._advance_remote_enrollment(connection, device, command, payload)
                elif payload.get("remote_enroll_bio_type"):
                    keep_operational_pin = True
                    self._advance_remote_enrollment(connection, device, command, payload)
                elif payload.get("delete_user"):
                    person_id = str(payload.get("person_id") or "")
                    connection.execute(
                        "UPDATE biometric_person_mappings SET enabled=0,updated_at=? WHERE device_id=? AND device_user_id=? AND person_id=?",
                        (now, device_id, command["device_user_id"], person_id),
                    )
                    connection.execute(
                        "DELETE FROM biometric_access_desired WHERE device_id=? AND device_user_id=?",
                        (device_id, command["device_user_id"]),
                    )
                    connection.execute(
                        "DELETE FROM biometric_device_users WHERE device_id=? AND device_user_id=?",
                        (device_id, command["device_user_id"]),
                    )
                    self._audit(connection, device_id, "user_deleted", person_id=person_id or None,
                                device_user_id=command["device_user_id"], command_id=command["id"],
                                detail={"returnCode": 0, "fullUserDeleted": True})
                    actor_id = str(payload.get("deletion_actor_admin_user_id") or "")
                    if actor_id:
                        self.admin_service._audit(connection, actor_id, "biometric_user_deleted",
                                                  target_type="customer", target_id=person_id or None,
                                                  metadata={"deviceId": device_id, "deviceUserId": str(command["device_user_id"])})
                if self._simulator_device(device) and not payload.get("remote_enroll_bio_type") and not payload.get("delete_user"):
                    enabled = bool(payload.get("enabled"))
                    connection.execute(
                        "INSERT INTO biometric_device_users(id,device_id,device_user_id,display_name,privilege,enabled,synced_at,raw_payload_json) "
                        "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(device_id,device_user_id) DO UPDATE SET "
                        "display_name=excluded.display_name,enabled=excluded.enabled,synced_at=excluded.synced_at,raw_payload_json=excluded.raw_payload_json",
                        (uuid4().hex, device_id, command["device_user_id"], payload.get("name"), None,
                         1 if enabled else 0, now, self._payload_json({"source": "simulated-adms-wire"})),
                    )
                    desired = connection.execute(
                        "SELECT person_id FROM biometric_access_desired WHERE device_id=? AND device_user_id=?",
                        (device_id, command["device_user_id"]),
                    ).fetchone()
                    self._audit(
                        connection, device_id, "device_confirmed",
                        person_id=str(desired["person_id"]) if desired else None,
                        device_user_id=command["device_user_id"], command_id=command["id"],
                        detail={"enabled": enabled, "simulatorOnly": True},
                    )
            connection.commit()
        if complete and not keep_operational_pin:
            self._operational_runtime_pins.discard(str(command["device_user_id"]))
        return {
            "state": "acked" if complete else "delivered",
            "commandId": command["id"],
            "ackedWireIds": sorted(acked_ids),
            "expectedWireIds": sorted(expected_ids),
        }

    def simulate_next(self, device_id: str, *, actor_admin_user_id: str) -> dict[str, object]:
        """Simulator uses the same delivery/ACK state machine as the real ADMS bridge."""
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            device = self._device(connection, device_id)
            if not self._simulator_device(device):
                raise ValueError("Access command execution is simulator-only")
            command = connection.execute(
                "SELECT rowid AS protocol_id,* FROM biometric_access_commands WHERE device_id=? AND state='pending' ORDER BY rowid LIMIT 1",
                (device_id,),
            ).fetchone()
            if command is None:
                connection.commit(); return {"processed": False, "state": "idle"}
            payload = loads(command["payload_json"] or "{}")
            wire_commands = self._wire_commands(command, payload)
            expected_ids = [self._wire_id(text) for text in wire_commands]
            now = self._now()
            connection.execute(
                "UPDATE biometric_access_commands SET state='delivered',attempts=attempts+1,delivered_at=?,wire_expected_ids_json=? WHERE id=?",
                (now, dumps(expected_ids, separators=(",", ":")), command["id"]),
            )
            self._audit(connection, device_id, "sent", device_user_id=command["device_user_id"],
                        command_id=command["id"], detail={"attempt": int(command["attempts"]) + 1, "simulatorOnly": True})
            connection.commit()
        bio_type = int(payload.get("remote_enroll_bio_type") or 0)
        if bio_type in {1, 9}:
            self.record_biodata_receipt(device_id, str(command["device_user_id"]), bio_type)
        ack_body = "\n".join(
            f"ID={self._wire_id(text)}&Return=0&CMD={self._expected_ack_verb(text)}" for text in wire_commands
        )
        self.acknowledge_wire_commands(device_id, ack_body)
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self.admin_service._audit(connection, actor_admin_user_id, "biometric_access_command_simulated",
                                      target_type="biometric_device", target_id=device_id,
                                      metadata={"commandId": command["id"], "action": command["action"]})
            connection.commit()
        reconciliation = self.reconcile_device(device_id, actor_admin_user_id=actor_admin_user_id)
        return {"processed": True, "commandId": command["id"], "action": command["action"],
                "state": "acked", "wireCommands": wire_commands,
                "reconciliation": {"checked": reconciliation.checked, "commandsQueued": reconciliation.commands_queued,
                                   "openCommands": reconciliation.open_commands, "unmanagedReported": reconciliation.unmanaged_reported}}

    def retire_previous_runtime_commands(self) -> dict[str, int]:
        """Retire real-ADMS commands that cannot be safely acknowledged after restart."""
        now = self._now()
        exhausted = 0
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT c.*,d.connection_mode,d.device_serial FROM biometric_access_commands c "
                "JOIN biometric_devices d ON d.id=c.device_id "
                "WHERE c.state IN ('pending','delivered') AND d.connection_mode='adms' "
                "AND COALESCE(d.device_serial,'') NOT LIKE 'SIM-%' ORDER BY c.created_at,c.rowid"
            ).fetchall()
            for row in rows:
                previous_state = str(row["state"])
                connection.execute(
                    "UPDATE biometric_access_commands SET state='exhausted',completed_at=? WHERE id=? "
                    "AND state IN ('pending','delivered')",
                    (now, row["id"]),
                )
                self._audit(
                    connection, str(row["device_id"]), "runtime_orphan_exhausted",
                    device_user_id=str(row["device_user_id"]), command_id=str(row["id"]),
                    detail={"previousState": previous_state, "startupRecovery": True},
                )
                exhausted += 1
            connection.commit()
        return {"exhausted": exhausted}

    def recover_commands(
        self,
        *,
        actor_admin_user_id: str,
        retry_after_seconds: int = 60,
        max_attempts: int = 3,
    ) -> dict[str, int]:
        now = self._now()
        requeued = exhausted = 0
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT * FROM biometric_access_commands WHERE state IN ('delivered','failed')"
            ).fetchall()
            for row in rows:
                if row["state"] == "delivered" and (
                    row["delivered_at"] is None or now - int(row["delivered_at"]) < retry_after_seconds
                ):
                    continue
                if int(row["attempts"]) >= max_attempts:
                    connection.execute(
                        "UPDATE biometric_access_commands SET state='exhausted',completed_at=? WHERE id=?",
                        (now, row["id"]),
                    )
                    self._audit(connection, row["device_id"], "exhausted",
                                device_user_id=row["device_user_id"], command_id=row["id"])
                    exhausted += 1
                else:
                    connection.execute(
                        "UPDATE biometric_access_commands SET state='pending',delivered_at=NULL WHERE id=?",
                        (row["id"],),
                    )
                    self._audit(connection, row["device_id"], "requeued",
                                device_user_id=row["device_user_id"], command_id=row["id"])
                    requeued += 1
            self.admin_service._audit(
                connection, actor_admin_user_id, "biometric_access_recovery",
                target_type="system", target_id="biometric_access",
                metadata={"requeued": requeued, "exhausted": exhausted},
            )
            connection.commit()
        return {"requeued": requeued, "exhausted": exhausted}

    def list_status(self, *, device_id: str = "") -> list[dict[str, object]]:
        clauses = []
        args: list[object] = []
        if device_id:
            clauses.append("d.device_id=?")
            args.append(device_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.database.session() as connection:
            rows = connection.execute(
                "SELECT d.*,c.display_name AS person_name,c.person_type,b.name AS device_name,b.device_serial,b.connection_mode "
                "FROM biometric_access_desired d JOIN customers c ON c.id=d.person_id "
                "JOIN biometric_devices b ON b.id=d.device_id "
                f"{where} ORDER BY b.name,c.display_name COLLATE NOCASE,d.device_user_id",
                args,
            ).fetchall()
            result = []
            for row in rows:
                command = connection.execute(
                    "SELECT id,action,payload_json,state,attempts,return_code,created_at,completed_at FROM biometric_access_commands "
                    "WHERE device_id=? AND device_user_id=? ORDER BY rowid DESC LIMIT 1",
                    (row["device_id"], row["device_user_id"]),
                ).fetchone()
                stage = self._latest_stage(connection, row["device_id"], row["device_user_id"])
                expected_action = "upsert_user" if bool(row["enabled"]) else "disable_user"
                expected_payload = self._payload_json({
                    "pin": row["device_user_id"], "name": row["display_name"],
                    "enabled": bool(row["enabled"]),
                    "valid_from": row["valid_from"], "valid_until": row["valid_until"],
                })
                command_current = bool(command is not None and command["action"] == expected_action
                                       and command["payload_json"] == expected_payload)
                current_ack = bool(command_current and command["state"] == "acked"
                                   and command["return_code"] is not None
                                   and int(command["return_code"]) == 0)
                safe_command = dict(command) if command is not None else None
                if safe_command is not None:
                    safe_command.pop("payload_json", None)
                result.append({
                    "deviceId": row["device_id"], "deviceName": row["device_name"],
                    "deviceSerial": row["device_serial"], "deviceUserId": row["device_user_id"],
                    "personId": row["person_id"], "personName": row["person_name"],
                    "personType": row["person_type"], "desiredEnabled": bool(row["enabled"]),
                    "validFrom": int(row["valid_from"]) if row["valid_from"] is not None else None,
                    "validUntil": int(row["valid_until"]) if row["valid_until"] is not None else None,
                    "latestStage": stage, "simulatorOnly": str(row["device_serial"] or "").startswith("SIM-"),
                    "commandCurrent": command_current, "currentAccessAcked": current_ack,
                    "command": safe_command,
                })
        return result

