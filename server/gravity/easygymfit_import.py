from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from json import loads
from pathlib import Path
from typing import Any, Mapping
import re

from .admin import AdminService
from .biometric import BiometricScanEvent, BiometricService
from .config import CONTROLLED_F09_SERIAL, Settings
from .database import Database

INDIA_OFFSET_SECONDS = 5 * 3600 + 30 * 60
PLAN_MAP = {
    "1": ("plan-basic-monthly", "1 Month", 120000, 1),
    "3": ("plan-pro-monthly", "3 Months", 300000, 3),
    "12": ("plan-elite-monthly", "1 Year", 1000000, 12),
}


class EasyGymFitImportError(RuntimeError):
    pass


def _stable_id(prefix: str, *parts: str) -> str:
    digest = sha256("\0".join(parts).encode("utf-8")).hexdigest()[:28]
    return prefix + digest
def _json(path: Path) -> Any:
    return loads(path.read_text(encoding="utf-8-sig"))


def _sha256(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _parse_ist(value: object) -> int | None:
    text = str(value or "").strip()
    match = re.match(
        r"^(\d{4})-(\d{1,2})-(\d{1,2})[ T](\d{1,2}):(\d{1,2}):(\d{1,2})(?:\.(\d+))?",
        text,
    )
    if not match:
        return None
    year, month, day, hour, minute, second = map(int, match.groups()[:6])
    utc_value = datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
    return int(utc_value.timestamp()) - INDIA_OFFSET_SECONDS


def _paise(value: object) -> int:
    try:
        return round(float(str(value or "0").strip() or "0") * 100)
    except ValueError:
        return 0


def _method(value: object) -> str:
    text = str(value or "").strip().casefold()
    return "cash" if text == "cash" else "upi" if text == "upi" else "other"
@dataclass(frozen=True, slots=True)
class EasyGymFitBundle:
    root: Path
    manifest: dict[str, Any]
    people: list[dict[str, Any]]
    person_types: list[dict[str, Any]]
    memberships: list[dict[str, Any]]
    payment_history: list[dict[str, Any]]
    attendance: list[dict[str, Any]]

    @classmethod
    def load(cls, root: Path) -> "EasyGymFitBundle":
        manifest = _json(root / "gravity_bundle_manifest.json")
        if manifest.get("f09_serial") != CONTROLLED_F09_SERIAL:
            raise EasyGymFitImportError("bundle is not for the controlled F09 serial")
        if manifest.get("biometric_templates_included") is not False:
            raise EasyGymFitImportError("bundle must not contain biometric templates")
        if manifest.get("biometric_photos_included") is not False:
            raise EasyGymFitImportError("bundle must not contain biometric photos")
        type_meta = manifest.get("person_types") or {}
        type_file = root / str(type_meta.get("file") or "gravity_person_types.json")
        if not type_file.is_file() or _sha256(type_file) != str(type_meta.get("sha256") or ""):
            raise EasyGymFitImportError("person classification map is missing or changed")
        people = _json(root / "gravity_people.json")
        person_types = _json(type_file)
        memberships = _json(root / "gravity_memberships.json")
        payment_history = _json(root / "gravity_payment_history.json")
        attendance_path = root / "gravity_attendance_success.jsonl"
        attendance = [loads(line) for line in attendance_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        expected = {
            "people": len(people),
            "memberships": len(memberships),
            "payment_history": len(payment_history),
            "attendance_success": len(attendance),
        }
        for key, actual in expected.items():
            if int(manifest.get(key, -1)) != actual:
                raise EasyGymFitImportError(f"bundle count mismatch for {key}")
        if int(type_meta.get("rows", -1)) != len(person_types) or len(person_types) != len(people):
            raise EasyGymFitImportError("person classification row count mismatch")
        return cls(root, manifest, people, person_types, memberships, payment_history, attendance)

    def type_by_pin(self) -> dict[str, str]:
        result: dict[str, str] = {}
        for row in self.person_types:
            pin = str(row.get("pin") or "")
            source_type = str(row.get("person_type") or "")
            if pin in result:
                raise EasyGymFitImportError(f"duplicate PIN in classification map: {pin}")
            result[pin] = source_type
        return result

    @property
    def generated_at(self) -> int:
        value = datetime.fromisoformat(str(self.manifest["generated_at"]).replace("Z", "+00:00"))
        return int(value.timestamp())
class EasyGymFitImporter:
    def __init__(self, database: Database, settings: Settings, bundle: EasyGymFitBundle) -> None:
        if settings.biometric_adms_real_outbound_enabled:
            raise EasyGymFitImportError("real F09 outbound must be disabled during migration")
        self.database = database
        self.settings = settings
        self.bundle = bundle
        self.types = bundle.type_by_pin()
        self.admin = AdminService(database, settings, clock=lambda: float(bundle.generated_at))
        self.biometric = BiometricService(database, settings, self.admin, clock=lambda: float(bundle.generated_at))

    def plan(self) -> dict[str, object]:
        classes = {"member": 0, "staff": 0, "review": 0}
        for person in self.bundle.people:
            raw = self.types.get(str(person.get("pin") or ""), "UNMATCHED")
            cls = "member" if raw == "Member" else "staff" if raw == "Staff" else "review"
            classes[cls] += 1
        imported_memberships = sum(
            1 for row in self.bundle.memberships
            if row.get("current_person") is True and self.types.get(str(row.get("person_pin") or "")) == "Member"
            and str(row.get("membership_plan") or "") in PLAN_MAP
            and (_parse_ist(row.get("starttime")) or 0) < (_parse_ist(row.get("endtime")) or 0)
        )
        verification: dict[str, int] = {}
        for event in self.bundle.attendance:
            label = self._verification(event)
            verification[label] = verification.get(label, 0) + 1
        return {
            "serial": CONTROLLED_F09_SERIAL,
            "classes": classes,
            "membershipsReady": imported_memberships,
            "attendanceEvents": len(self.bundle.attendance),
            "verification": verification,
            "contactsWillBeImported": False,
            "biometricsWillBeImported": False,
        }
    @staticmethod
    def _verification(event: dict[str, Any]) -> str:
        code = str(event.get("verify_mode_no") or "")
        return "fingerprint" if code == "1" else "face" if code == "15" else "card" if code == "4" else "unknown"

    def _device_id(self, connection, *, create_staging_device: bool) -> str:
        rows = connection.execute(
            "SELECT id FROM biometric_devices WHERE device_serial=? AND enabled=1 ORDER BY id",
            (CONTROLLED_F09_SERIAL,),
        ).fetchall()
        if len(rows) > 1:
            raise EasyGymFitImportError("multiple enabled Gravity records have the controlled F09 serial")
        if rows:
            return str(rows[0]["id"])
        if not create_staging_device:
            raise EasyGymFitImportError("controlled F09 device is missing from target database")
        device_id = _stable_id("egfdev_", CONTROLLED_F09_SERIAL)
        now = self.bundle.generated_at
        connection.execute(
            "INSERT INTO biometric_devices(id,name,vendor,model,device_serial,device_identifier,host,port,connection_mode,"
            "enabled,status,timezone,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (device_id, "F09 EasyGymFit Migration Staging", "zkteco", "F09", CONTROLLED_F09_SERIAL,
             f"easygymfit-{CONTROLLED_F09_SERIAL}", None, 8088, "adms", 1, "not_configured", "Asia/Kolkata", now, now),
        )
        return device_id
    def apply(
        self,
        *,
        create_staging_device: bool = False,
        reconciliation_by_pin: Mapping[str, str] | None = None,
        preserve_existing_customer_ids: set[str] | None = None,
    ) -> dict[str, object]:
        now = self.bundle.generated_at
        customer_by_pin: dict[str, str] = {}
        memberships_by_pin: dict[str, list[tuple[str, int, int]]] = {}
        imported_memberships = imported_payments = 0
        reconciliation = {str(pin).strip(): str(customer_id).strip() for pin, customer_id in (reconciliation_by_pin or {}).items()}
        preserve_existing = {str(customer_id).strip() for customer_id in (preserve_existing_customer_ids or set())}
        if not all(reconciliation) or not all(reconciliation.values()) or not all(preserve_existing):
            raise EasyGymFitImportError("reconciliation contains an empty PIN or customer ID")
        if len(set(reconciliation.values())) != len(reconciliation):
            raise EasyGymFitImportError("one Gravity customer cannot reconcile to multiple EasyGymFit PINs")
        if set(reconciliation.values()) & preserve_existing:
            raise EasyGymFitImportError("a Gravity customer cannot be both reconciled and preserved")
        source_by_pin = {str(person.get("pin") or ""): person for person in self.bundle.people}
        if len(source_by_pin) != len(self.bundle.people):
            raise EasyGymFitImportError("duplicate PIN in EasyGymFit people bundle")

        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing_rows = connection.execute(
                "SELECT id,status,display_name,person_type FROM customers ORDER BY id"
            ).fetchall()
            existing_by_id = {str(row["id"]): row for row in existing_rows}
            existing_ids = set(existing_by_id)
            covered_ids = set(reconciliation.values()) | preserve_existing
            unknown_ids = covered_ids - existing_ids
            if unknown_ids:
                raise EasyGymFitImportError("reconciliation references unknown Gravity customer IDs")
            if existing_ids != covered_ids:
                raise EasyGymFitImportError("every existing Gravity customer must be explicitly reconciled or preserved")
            for pin, customer_id in reconciliation.items():
                if pin not in source_by_pin:
                    raise EasyGymFitImportError(f"reconciliation PIN is absent from EasyGymFit bundle: {pin}")
                raw_type = self.types.get(pin, "UNMATCHED")
                source_class = "member" if raw_type == "Member" else "staff" if raw_type == "Staff" else "review"
                if source_class == "review":
                    raise EasyGymFitImportError(f"manual-review EasyGymFit PIN cannot be auto-reconciled: {pin}")
                existing = existing_by_id[customer_id]
                if str(existing["status"]) == "deleted":
                    raise EasyGymFitImportError(f"deleted Gravity customer cannot be reconciled automatically: {customer_id}")
                if str(existing["person_type"]) != source_class:
                    raise EasyGymFitImportError(f"person type mismatch while reconciling EasyGymFit PIN {pin}")

            command_count_before = int(connection.execute("SELECT COUNT(*) FROM biometric_access_commands").fetchone()[0])
            open_commands_before = int(connection.execute(
                "SELECT COUNT(*) FROM biometric_access_commands WHERE state IN ('pending','delivered')"
            ).fetchone()[0])
            if open_commands_before:
                raise EasyGymFitImportError("open F09 access commands must be resolved before migration")

            for source, (plan_id, name, price, duration) in PLAN_MAP.items():
                row = connection.execute(
                    "SELECT id,name,price_paise,duration_months FROM membership_plans WHERE id=?", (plan_id,)
                ).fetchone()
                if row is None or int(row["price_paise"]) != price or int(row["duration_months"]) != duration:
                    raise EasyGymFitImportError(f"Gravity plan mismatch for EasyGymFit plan {source}")
            device_id = self._device_id(connection, create_staging_device=create_staging_device)
            for pin, customer_id in reconciliation.items():
                rows = connection.execute(
                    "SELECT person_id,device_user_id FROM biometric_person_mappings WHERE device_id=? AND (device_user_id=? OR person_id=?)",
                    (device_id, pin, customer_id),
                ).fetchall()
                if any(str(row["person_id"]) != customer_id or str(row["device_user_id"]) != pin for row in rows):
                    raise EasyGymFitImportError(f"existing F09 mapping conflicts with reconciliation for PIN {pin}")
            source_pins = tuple(pin for pin in source_by_pin if pin not in reconciliation)
            if source_pins:
                placeholders = ",".join("?" for _ in source_pins)
                rows = connection.execute(
                    f"SELECT person_id,device_user_id FROM biometric_person_mappings WHERE device_id=? AND enabled=1 AND device_user_id IN ({placeholders})",
                    (device_id, *source_pins),
                ).fetchall()
                if rows:
                    raise EasyGymFitImportError("existing active F09 mapping uses an unreconciled EasyGymFit PIN")

            for person in self.bundle.people:
                pin = str(person.get("pin") or "")
                raw_type = self.types.get(pin, "UNMATCHED")
                cls = "member" if raw_type == "Member" else "staff" if raw_type == "Staff" else "review"
                note = "Manual classification required" if cls == "review" else None
                connection.execute(
                    "INSERT INTO legacy_easygymfit_people(source_person_id,pin,source_type,classification,note) VALUES(?,?,?,?,?)",
                    (str(person["id"]), pin, raw_type, cls, note),
                )
                if cls == "review":
                    continue
                customer_id = reconciliation.get(pin) or _stable_id("egfc_", str(person["id"]))
                name = " ".join(
                    part for part in (str(person.get("name") or "").strip(), str(person.get("last_name") or "").strip()) if part
                )[:120] or f"EasyGymFit {pin}"
                joined = _parse_ist(person.get("join_date")) or now
                if pin not in reconciliation:
                    connection.execute(
                        "INSERT INTO customers(id,status,display_name,email,normalized_email,email_verified,phone_e164,phone_verified,"
                        "photo_url,created_at,updated_at,last_login_at,person_type,joined_at,staff_designation,admin_note) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (customer_id, "active", name, None, None, 0, None, 0, None, joined, now, None, cls, joined,
                         "EasyGymFit Staff" if cls == "staff" else None,
                         f"Imported from EasyGymFit; source={person['id']}; F09 PIN={pin}; encrypted contact fields omitted"),
                    )
                    connection.execute(
                        "INSERT INTO customer_profiles(customer_id,date_of_birth,gender,address,emergency_contact_name,"
                        "emergency_contact_phone,health_notes,completed_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                        (customer_id, None, None, str(person.get("locality") or "").strip() or None, None, None, None, None, now),
                    )
                connection.execute(
                    "UPDATE legacy_easygymfit_people SET imported_customer_id=? WHERE source_person_id=?",
                    (customer_id, str(person["id"])),
                )
                customer_by_pin[pin] = customer_id
            for row in self.bundle.memberships:
                pin = str(row.get("person_pin") or "")
                start = _parse_ist(row.get("starttime"))
                end = _parse_ist(row.get("endtime"))
                source_plan = str(row.get("membership_plan") or "")
                current_person = row.get("current_person") is True
                linked_id = None
                note = None
                plan = PLAN_MAP.get(source_plan)
                if current_person and self.types.get(pin) == "Member" and pin in customer_by_pin and plan and start and end and end > start:
                    plan_id, plan_name, price, duration = plan
                    linked_id = _stable_id("egfm_", str(row["id"]))
                    status = "scheduled" if start > now else "expired" if end < now else "active"
                    membership_number = "EGF-" + sha256(str(row["id"]).encode()).hexdigest()[:16].upper()
                    connection.execute(
                        "INSERT INTO memberships(id,membership_number,customer_id,plan_id,plan_name_snapshot,"
                        "plan_price_paise_snapshot,currency_snapshot,duration_months_snapshot,status,starts_at,ends_at,source,"
                        "payment_reference,created_by_admin_user_id,cancellation_reason,cancelled_at,created_at,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (linked_id, membership_number, customer_by_pin[pin], plan_id, plan_name, price, "INR", duration,
                         status, start, end, "import", None, None, None, None, now, now),
                    )
                    memberships_by_pin.setdefault(pin, []).append((linked_id, start, end))
                    imported_memberships += 1
                else:
                    note = "Historical or unclassified renewal preserved without synthetic membership"
                connection.execute(
                    "INSERT INTO legacy_easygymfit_memberships(source_id,person_pin,source_person_id,start_at,end_at,"
                    "source_plan,source_status,current_person,linked_membership_id,note) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (str(row["id"]), pin, str(row.get("person_id") or ""), start, end, source_plan,
                     str(row.get("status") or ""), 1 if current_person else 0, linked_id, note),
                )
            for values in memberships_by_pin.values():
                values.sort(key=lambda item: item[1])

            for row in self.bundle.payment_history:
                pin = str(row.get("person_pin") or "")
                paid_at = _parse_ist(row.get("pay_day"))
                amount = _paise(row.get("amount_paid"))
                candidates = [item for item in memberships_by_pin.get(pin, []) if paid_at and item[1] <= paid_at <= item[2]]
                linked_membership = candidates[0][0] if len(candidates) == 1 and amount > 0 else None
                reason = "linked_unique_membership_period" if linked_membership else "preserved_unlinked"
                if linked_membership:
                    payment_id = _stable_id("egfp_", str(row["id"]))
                    connection.execute(
                        "INSERT INTO membership_payments(id,membership_id,amount_paise,currency,method,note,paid_at,status,"
                        "recorded_by_admin_user_id,idempotency_key,voided_at,voided_by_admin_user_id,void_reason,created_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (payment_id, linked_membership, amount, "INR", _method(row.get("pay_mode")),
                         f"EasyGymFit historical payment; source={row.get('payment_id') or row['id']}", paid_at,
                         "recorded", None, f"easygymfit:{row['id']}", None, None, None, now),
                    )
                    imported_payments += 1
                connection.execute(
                    "INSERT INTO legacy_easygymfit_payments(source_id,source_payment_id,person_pin,amount_paise,paid_at,method,"
                    "source_plan,linked_membership_id,link_reason) VALUES(?,?,?,?,?,?,?,?,?)",
                    (str(row["id"]), str(row.get("payment_id") or ""), pin, amount, paid_at,
                     _method(row.get("pay_mode")), str(row.get("membership_plan") or ""), linked_membership, reason),
                )

            latest_by_pin: dict[str, int] = {}
            events: list[BiometricScanEvent] = []
            for row in self.bundle.attendance:
                event_time = _parse_ist(row.get("event_time"))
                if event_time is None:
                    raise EasyGymFitImportError(f"invalid attendance time for source event {row.get('id')}")
                pin = str(row.get("pin") or "")
                latest_by_pin[pin] = max(latest_by_pin.get(pin, 0), event_time)
                events.append(BiometricScanEvent(
                    device_user_id=pin,
                    event_time=event_time,
                    verification_type=self._verification(row),
                    attendance_state=str(row.get("reader_state") or "") or None,
                    device_event_id=str(row.get("id") or row.get("log_id") or "") or None,
                    raw={"easygymfitSourceId": str(row.get("id") or ""), "eventNo": str(row.get("event_no") or "")},
                ))
            for pin, customer_id in customer_by_pin.items():
                person = next(item for item in self.bundle.people if str(item.get("pin") or "") == pin)
                name = " ".join(
                    part for part in (str(person.get("name") or "").strip(), str(person.get("last_name") or "").strip()) if part
                )[:120] or f"EasyGymFit {pin}"
                existing_mappings = connection.execute(
                    "SELECT id,person_id,device_user_id,enabled,last_verified_at FROM biometric_person_mappings WHERE device_id=? AND device_user_id=? ORDER BY id",
                    (device_id, pin),
                ).fetchall()
                if existing_mappings:
                    if any(str(row["person_id"]) != customer_id for row in existing_mappings):
                        raise EasyGymFitImportError(f"existing F09 mapping conflicts while importing PIN {pin}")
                    active_mappings = [row for row in existing_mappings if bool(row["enabled"])]
                    if len(active_mappings) != 1:
                        raise EasyGymFitImportError(f"expected exactly one active F09 mapping while importing PIN {pin}")
                    active_mapping = active_mappings[0]
                    current_last = int(active_mapping["last_verified_at"] or 0)
                    imported_last = int(latest_by_pin.get(pin) or 0)
                    connection.execute(
                        "UPDATE biometric_person_mappings SET device_display_name=?,enrolled_status='registered',last_verified_at=?,updated_at=? WHERE id=?",
                        (name, max(current_last, imported_last) or None, now, str(active_mapping["id"])),
                    )
                else:
                    active_for_person = connection.execute(
                        "SELECT device_user_id FROM biometric_person_mappings WHERE device_id=? AND person_id=? AND enabled=1",
                        (device_id, customer_id),
                    ).fetchall()
                    if active_for_person:
                        raise EasyGymFitImportError(f"Gravity customer already has a different active F09 PIN: {customer_id}")
                    connection.execute(
                        "INSERT INTO biometric_person_mappings(id,device_id,person_id,device_user_id,device_display_name,enabled,"
                        "enrolled_status,last_verified_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (_stable_id("egfmap_", CONTROLLED_F09_SERIAL, pin), device_id, customer_id, pin, name, 1,
                         "registered", latest_by_pin.get(pin), now, now),
                    )
            # EasyGymFit exports are not guaranteed to be chronological. Visit/duplicate
            # grouping is order-sensitive, so reproduce the proven staging behavior by
            # sorting events before feeding them into Gravity's attendance engine.
            events.sort(key=lambda event: (int(event.event_time), str(event.device_event_id or "")))
            device = self.biometric._device_row(connection, device_id)
            attendance_result = self.biometric._record_events(connection, device, events, source="manual")
            command_count_after = int(connection.execute("SELECT COUNT(*) FROM biometric_access_commands").fetchone()[0])
            open_commands_after = int(connection.execute(
                "SELECT COUNT(*) FROM biometric_access_commands WHERE state IN ('pending','delivered')"
            ).fetchone()[0])
            if command_count_after != command_count_before or open_commands_after:
                raise EasyGymFitImportError("migration changed F09 command history or created an open command")
            connection.commit()

        with self.database.session() as connection:
            integrity = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
            fk_errors = len(connection.execute("PRAGMA foreign_key_check").fetchall())
            visits = int(connection.execute("SELECT COUNT(*) FROM attendance_visits").fetchone()[0])
            unmatched = int(connection.execute("SELECT COUNT(*) FROM attendance_events WHERE person_id IS NULL").fetchone()[0])
        return {
            "customers": len(customer_by_pin),
            "memberships": imported_memberships,
            "payments": imported_payments,
            "attendance": attendance_result,
            "visits": visits,
            "unmatchedAttendance": unmatched,
            "integrity": integrity,
            "foreignKeyViolations": fk_errors,
            "outboundCommands": 0,
            "existingCommandHistory": command_count_before,
            "reconciledCustomers": len(reconciliation),
            "preservedExistingCustomers": len(preserve_existing),
        }
