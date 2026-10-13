from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import json
import time
import unittest

from server.gravity.admin import _totp_code
from server.gravity.config import Settings
from server.gravity.http import create_server


ROOT = Path(__file__).resolve().parents[2]
TEST_SECRET = "admin-software-http-secret-key-that-is-long-enough"


@contextmanager
def running_server(require_second_factor=True, additional_origins=()):
    with TemporaryDirectory() as temporary:
        runtime = Path(temporary)
        base = Settings.load(
            root_dir=ROOT,
            environ={
                "SECRET_KEY": TEST_SECRET,
                "GRAVITY_PORT": "0",
                "GRAVITY_LOG_LEVEL": "CRITICAL",
                "ADMIN_REQUIRE_SECOND_FACTOR": "true" if require_second_factor else "false",
                "GRAVITY_ADDITIONAL_ORIGINS": ",".join(additional_origins),
            },
        )
        settings = replace(
            base,
            data_dir=runtime / "data",
            log_dir=runtime / "logs",
            backup_dir=runtime / "backups",
            database_path=runtime / "data" / "gravity.sqlite3",
            host="127.0.0.1",
            port=0,
        )
        server = create_server(settings)
        actual_base = f"http://127.0.0.1:{server.server_port}"
        server.settings = replace(server.settings, app_base_url=actual_base)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server, actual_base
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


def request_json(base, path, *, method="GET", body=None, headers=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    merged = {"Content-Type": "application/json", **(headers or {})}
    request = Request(base + path, data=data, method=method, headers=merged)
    try:
        response = urlopen(request, timeout=5)
        raw = response.read()
        return response.status, json.loads(raw or b"{}")
    except HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def admin_issue(service, username, password, secret):
    challenge = service.begin_login({"username": username, "password": password}, "127.0.0.1")
    code = _totp_code(secret, int(time.time()) // 30)
    return service.verify_second_factor(
        challenge.challenge_token,
        code,
        remote_addr="127.0.0.1",
        user_agent="GravityAdminSoftwareHttpTest/1.0",
        request_id="admin-software-http",
    )


def admin_headers(server, issue, base, *, include_origin=True, include_csrf=True):
    settings = server.settings
    cookie = (
        f"{settings.admin_session_cookie_name}={issue.session_token}; "
        f"{settings.admin_csrf_cookie_name}={issue.csrf_token}"
    )
    headers = {"Cookie": cookie}
    if include_origin:
        headers["Origin"] = base
    if include_csrf:
        headers["X-CSRF-Token"] = issue.csrf_token
    return headers


def prepare_owner(server, base):
    owner = server.admin_service.bootstrap_owner("owner", "Gravity!Owner123")
    for plan_id in ("plan-basic-monthly", "plan-pro-monthly", "plan-elite-monthly"):
        server.membership_service.update_plan(
            plan_id, {"status": "active"}, actor_admin_user_id=owner.admin["id"]
        )
    issue = admin_issue(server.admin_service, "owner", "Gravity!Owner123", owner.totp_secret)
    return issue, admin_headers(server, issue, base)


def customer_payload(phone="+919876543210", paid=30000):
    return {
        "displayName": "Rahul Sharma",
        "phone": phone,
        "planId": "plan-basic-monthly",
        "amountPaidPaise": paid,
        "paymentMethod": "cash",
    }


class AdminSoftwareHttpTests(unittest.TestCase):
    def test_billing_period_reports_auth_and_permissions(self):
        with running_server() as (server, base):
            status, payload = request_json(base, "/api/admin/billing?period=monthly")
            self.assertEqual((status, payload), (401, {"error": "admin_unauthenticated"}))
            owner_issue, owner_headers = prepare_owner(server, base)
            status, payload = request_json(
                base, "/api/admin/billing?period=weekly&date=2026-10-13",
                headers=owner_headers,
            )
            self.assertEqual(status, 200)
            self.assertEqual(payload["startDate"], "2026-10-12")
            self.assertEqual(payload["summary"]["collectedPaise"], 0)
            status, payload = request_json(
                base, "/api/admin/billing?period=invalid", headers=owner_headers,
            )
            self.assertEqual(status, 422)
            status, payload = request_json(
                base, "/api/admin/billing", method="POST", body={}, headers=owner_headers,
            )
            self.assertEqual(status, 405)
            owner = server.admin_service.resolve_session(owner_issue.session_token)
            trainer = server.admin_service.create_admin(
                owner, "billingtrainer", "Gravity!Trainer123", "trainer"
            )
            trainer_issue = admin_issue(
                server.admin_service, "billingtrainer", "Gravity!Trainer123", trainer.totp_secret
            )
            status, payload = request_json(
                base, "/api/admin/billing", headers=admin_headers(server, trainer_issue, base)
            )
            self.assertEqual((status, payload), (403, {"error": "admin_forbidden"}))



    def test_password_only_admin_login_skips_second_factor(self):
        with running_server(require_second_factor=False) as (server, base):
            server.admin_service.bootstrap_owner("owner", "Gravity!Owner123")
            status, payload = request_json(base, "/api/admin/login", method="POST", body={"username": "owner", "password": "Gravity!Owner123"}, headers={"Origin": base})
            self.assertEqual(status, 200)
            self.assertTrue(payload["authenticated"])
            self.assertFalse(payload["secondFactorRequired"])
            self.assertEqual(payload["admin"]["username"], "owner")

    def test_password_only_admin_login_accepts_exact_additional_https_origin(self):
        remote_origin = "https://mypc.tailc3b03f.ts.net"
        with running_server(require_second_factor=False, additional_origins=(remote_origin,)) as (server, base):
            server.admin_service.bootstrap_owner("owner", "Gravity!Owner123")
            status, payload = request_json(
                base,
                "/api/admin/login",
                method="POST",
                body={"username": "owner", "password": "Gravity!Owner123"},
                headers={"Origin": remote_origin},
            )
            self.assertEqual(status, 200)
            self.assertTrue(payload["authenticated"])

            status, payload = request_json(
                base,
                "/api/admin/login",
                method="POST",
                body={"username": "owner", "password": "Gravity!Owner123"},
                headers={"Origin": "https://evil.example"},
            )
            self.assertEqual((status, payload), (403, {"error": "invalid_origin"}))

    def test_biometric_attendance_http_role_and_csrf_boundaries(self):
        with running_server() as (server, base):
            status, payload = request_json(base, "/api/admin/attendance")
            self.assertEqual((status, payload), (401, {"error": "admin_unauthenticated"}))
            owner_issue, owner_headers = prepare_owner(server, base)
            status, created = request_json(
                base, "/api/admin/customers", method="POST", body=customer_payload(), headers=owner_headers
            )
            self.assertEqual(status, 201)
            customer_id = created["customer"]["id"]
            status, device_payload = request_json(
                base,
                "/api/admin/biometric/devices",
                method="POST",
                body={
                    "name": "Test Mock F09",
                    "vendor": "zkteco",
                    "model": "F09",
                    "deviceIdentifier": "mock-http",
                    "connectionMode": "mock",
                },
                headers=owner_headers,
            )
            self.assertEqual(status, 201)
            device_id = device_payload["device"]["id"]
            self.assertFalse(device_payload["device"]["commKeyConfigured"])

            status, payload = request_json(
                base,
                "/api/admin/biometric/mappings",
                method="POST",
                body={"deviceId": device_id, "deviceUserId": "101", "personId": customer_id},
                headers=owner_headers,
            )
            self.assertEqual(status, 201)
            status, payload = request_json(
                base,
                "/api/admin/biometric/simulate",
                method="POST",
                body={"deviceId": device_id, "deviceUserId": "101", "verificationType": "fingerprint"},
                headers=admin_headers(server, owner_issue, base, include_csrf=False),
            )
            self.assertEqual((status, payload), (403, {"error": "admin_forbidden"}))
            status, payload = request_json(
                base,
                "/api/admin/biometric/simulate",
                method="POST",
                body={"deviceId": device_id, "deviceUserId": "101", "verificationType": "fingerprint"},
                headers=owner_headers,
            )
            self.assertEqual(status, 201)
            self.assertEqual(payload["stored"], 1)
            status, payload = request_json(
                base,
                "/api/admin/biometric/simulate",
                method="POST",
                body={
                    "deviceId": device_id,
                    "deviceUserId": "101",
                    "verificationType": "face",
                    "eventTime": int(time.time()) + 180,
                },
                headers=owner_headers,
            )
            self.assertEqual(status, 201)
            self.assertEqual(payload["event"]["verificationType"], "face")
            status, payload = request_json(base, "/api/admin/attendance", headers=owner_headers)
            self.assertEqual(status, 200)
            self.assertEqual(payload["visits"][0]["personId"], customer_id)
            self.assertEqual(payload["visits"][0]["verificationSummary"], "fingerprint,face")
            status, payload = request_json(base, f"/api/admin/attendance/person/{customer_id}", headers=owner_headers)
            self.assertEqual(status, 200)
            self.assertEqual(payload["attendance"]["thisMonth"], 1)

            owner_identity = server.admin_service.resolve_session(owner_issue.session_token)
            trainer = server.admin_service.create_admin(
                owner_identity, "trainer", "Gravity!Trainer123", "trainer"
            )
            trainer_issue = admin_issue(server.admin_service, "trainer", "Gravity!Trainer123", trainer.totp_secret)
            trainer_headers = admin_headers(server, trainer_issue, base)
            status, payload = request_json(base, "/api/admin/attendance/stats", headers=trainer_headers)
            self.assertEqual(status, 200)
            self.assertEqual(payload["stats"]["presentToday"], 1)
            status, payload = request_json(
                base,
                "/api/admin/biometric/devices",
                method="POST",
                body={"name": "Trainer Cannot Create", "connectionMode": "mock", "deviceIdentifier": "deny"},
                headers=trainer_headers,
            )
            self.assertEqual((status, payload), (403, {"error": "admin_forbidden"}))

    def test_owner_customer_payment_fees_and_renewal_workflow(self):
        with running_server() as (server, base):
            status, payload = request_json(base, "/api/admin/customers")
            self.assertEqual((status, payload), (401, {"error": "admin_unauthenticated"}))
            _issue, headers = prepare_owner(server, base)
            status, created = request_json(
                base, "/api/admin/customers", method="POST", body=customer_payload(), headers=headers
            )
            self.assertEqual(status, 201)
            customer_id = created["customer"]["id"]
            membership_id = created["membership"]["id"]
            self.assertEqual(created["paymentSummary"]["pendingPaise"], 90000)

            status, detail = request_json(base, f"/api/admin/customers/{customer_id}", headers=headers)
            self.assertEqual(status, 200)
            self.assertEqual(detail["customer"]["displayName"], "Rahul Sharma")
            self.assertEqual(detail["membership"]["current"]["id"], membership_id)

            payment_headers = {**headers, "Idempotency-Key": "payment-http-key-0001"}
            status, payment = request_json(
                base, f"/api/admin/memberships/{membership_id}/payments", method="POST",
                body={"amountPaise": 20000, "method": "upi"}, headers=payment_headers,
            )
            self.assertEqual(status, 201)
            self.assertEqual(payment["summary"]["pendingPaise"], 70000)
            status, payment_replay = request_json(
                base, f"/api/admin/memberships/{membership_id}/payments", method="POST",
                body={"amountPaise": 20000, "method": "upi"}, headers=payment_headers,
            )
            self.assertEqual(status, 201)
            self.assertEqual(payment_replay["payment"]["id"], payment["payment"]["id"])
            self.assertEqual(payment_replay["summary"]["pendingPaise"], 70000)
            status, fees = request_json(base, "/api/admin/fees?pendingOnly=1", headers=headers)
            self.assertEqual(status, 200)
            self.assertEqual(fees["pendingFeesTotalPaise"], 70000)
            self.assertEqual(len(fees["rows"]), 1)
            status, dashboard = request_json(base, "/api/admin/dashboard", headers=headers)
            self.assertEqual(status, 200)
            periods = dashboard["periods"]
            status, activity = request_json(
                base, f"/api/admin/payment-activity?startAt={periods['todayStart']}&endAt={periods['now']}", headers=headers
            )
            self.assertEqual(status, 200)
            self.assertEqual(sum(item["amountPaise"] for item in activity["payments"]), dashboard["stats"]["paymentsReceivedTodayPaise"])
            status, joined = request_json(base, f"/api/admin/customers?personType=member&joinedFrom={periods['monthStart']}", headers=headers)
            self.assertEqual(status, 200)
            self.assertIn(customer_id, [item["id"] for item in joined["customers"]])

            renewal_headers = {**headers, "Idempotency-Key": "renewal-http-key-0001"}
            renewal_body = {
                "planId": "plan-pro-monthly",
                "amountPaidPaise": 50000,
                "paymentMethod": "cash",
            }
            status, renewed = request_json(
                base, f"/api/admin/customers/{customer_id}/renew", method="POST",
                body=renewal_body,
                headers=renewal_headers,
            )
            self.assertEqual(status, 201)
            self.assertEqual(renewed["membership"]["status"], "scheduled")
            status, renewed_replay = request_json(
                base, f"/api/admin/customers/{customer_id}/renew", method="POST",
                body=renewal_body, headers=renewal_headers,
            )
            self.assertEqual(status, 201)
            self.assertEqual(renewed_replay["membership"]["id"], renewed["membership"]["id"])
            status, memberships = request_json(base, "/api/admin/memberships", headers=headers)
            self.assertEqual(status, 200)
            self.assertEqual(len(memberships["memberships"]), 2)
            membership_number = created["membership"]["membershipNumber"]
            status, searched = request_json(base, f"/api/admin/memberships?q={membership_number}", headers=headers)
            self.assertEqual(status, 200)
            self.assertEqual(len(searched["memberships"]), 1)
            self.assertEqual(searched["memberships"][0]["membership"]["membershipNumber"], membership_number)
            status, searched_by_name = request_json(base, "/api/admin/memberships?q=rahul", headers=headers)
            self.assertEqual(status, 200)
            self.assertEqual(len(searched_by_name["memberships"]), 2)
            status, dashboard = request_json(base, "/api/admin/dashboard", headers=headers)
            self.assertEqual(status, 200)
            self.assertEqual(dashboard["stats"]["totalCustomers"], 1)
            self.assertEqual(dashboard["stats"]["activeMembers"], 1)

            status, staff = request_json(
                base,
                "/api/admin/customers",
                method="POST",
                body={
                    "personType": "staff",
                    "displayName": "Asha Trainer",
                    "phone": "+919876500010",
                    "designation": "trainer",
                    "joinedAt": int(time.time()) - 86400,
                    "note": "Operational record only",
                },
                headers=headers,
            )
            self.assertEqual(status, 201)
            self.assertIsNone(staff["membership"])
            self.assertIsNone(staff["payment"])
            status, staff_rows = request_json(base, "/api/admin/customers?personType=staff", headers=headers)
            self.assertEqual(status, 200)
            self.assertEqual([row["id"] for row in staff_rows["customers"]], [staff["customer"]["id"]])
            status, staff_detail = request_json(
                base, f"/api/admin/customers/{staff['customer']['id']}", headers=headers
            )
            self.assertEqual(status, 200)
            self.assertEqual(set(staff_detail), {"customer"})
            status, dashboard = request_json(base, "/api/admin/dashboard", headers=headers)
            self.assertEqual(dashboard["stats"]["totalCustomers"], 1)
            self.assertEqual(dashboard["stats"]["totalStaff"], 1)

    def test_mutations_require_origin_csrf_and_duplicate_phone_is_conflict(self):
        with running_server() as (server, base):
            issue, headers = prepare_owner(server, base)
            no_origin = admin_headers(server, issue, base, include_origin=False)
            status, payload = request_json(
                base, "/api/admin/customers", method="POST", body=customer_payload(), headers=no_origin
            )
            self.assertEqual((status, payload), (403, {"error": "invalid_origin"}))

            no_csrf = admin_headers(server, issue, base, include_csrf=False)
            status, payload = request_json(
                base, "/api/admin/customers", method="POST", body=customer_payload(), headers=no_csrf
            )
            self.assertEqual((status, payload), (403, {"error": "admin_forbidden"}))

            status, _created = request_json(
                base, "/api/admin/customers", method="POST", body=customer_payload(), headers=headers
            )
            self.assertEqual(status, 201)
            status, duplicate = request_json(
                base, "/api/admin/customers", method="POST", body=customer_payload(), headers=headers
            )
            self.assertEqual(status, 409)
            self.assertEqual(duplicate["error"], "admin_software_conflict")

    def test_reception_operates_customers_but_trainer_cannot_mutate(self):
        with running_server() as (server, base):
            owner_issue, owner_headers = prepare_owner(server, base)
            owner_session = server.admin_service.resolve_session(owner_issue.session_token)
            reception = server.admin_service.create_admin(
                owner_session, "frontdesk", "Gravity!Desk123", "reception"
            )
            trainer = server.admin_service.create_admin(
                owner_session, "trainer1", "Gravity!Train123", "trainer"
            )
            desk_issue = admin_issue(
                server.admin_service, "frontdesk", "Gravity!Desk123", reception.totp_secret
            )
            desk_headers = admin_headers(server, desk_issue, base)
            status, created = request_json(
                base, "/api/admin/customers", method="POST",
                body=customer_payload(phone="+919876500001"), headers=desk_headers,
            )
            self.assertEqual(status, 201)

            trainer_issue = admin_issue(
                server.admin_service, "trainer1", "Gravity!Train123", trainer.totp_secret
            )
            trainer_headers = admin_headers(server, trainer_issue, base)
            status, listed = request_json(base, "/api/admin/customers", headers=trainer_headers)
            self.assertEqual(status, 200)
            self.assertEqual(len(listed["customers"]), 1)
            self.assertNotIn("payment", listed["customers"][0]["membership"])
            customer_id = created["customer"]["id"]
            status, trainer_detail = request_json(
                base, f"/api/admin/customers/{customer_id}", headers=trainer_headers
            )
            self.assertEqual(status, 200)
            self.assertNotIn("payments", trainer_detail)
            self.assertNotIn("notifications", trainer_detail)
            self.assertNotIn("payment", trainer_detail["membership"]["current"])
            status, trainer_memberships = request_json(base, "/api/admin/memberships", headers=trainer_headers)
            self.assertEqual(status, 200)
            self.assertNotIn("payment", trainer_memberships["memberships"][0]["membership"])
            status, trainer_dashboard = request_json(base, "/api/admin/dashboard", headers=trainer_headers)
            self.assertEqual(status, 200)
            self.assertNotIn("pendingFeesTotalPaise", trainer_dashboard["stats"])
            self.assertNotIn("paymentsReceivedTodayPaise", trainer_dashboard["stats"])
            self.assertNotIn("paymentsReceivedThisMonthPaise", trainer_dashboard["stats"])
            self.assertNotIn("pendingFees", trainer_dashboard)
            self.assertNotIn("recentPayments", trainer_dashboard)
            if trainer_dashboard.get("recentCustomers"):
                self.assertNotIn("payment", trainer_dashboard["recentCustomers"][0]["membership"])
            status, denied = request_json(base, "/api/admin/fees", headers=trainer_headers)
            self.assertEqual((status, denied), (403, {"error": "admin_forbidden"}))
            status, denied = request_json(base, "/api/admin/payments", headers=trainer_headers)
            self.assertEqual((status, denied), (403, {"error": "admin_forbidden"}))
            status, denied = request_json(base, "/api/admin/payment-activity", headers=trainer_headers)
            self.assertEqual((status, denied), (403, {"error": "admin_forbidden"}))
            status, desk_fees = request_json(base, "/api/admin/fees", headers=desk_headers)
            self.assertEqual(status, 200)
            self.assertIn("pendingFeesTotalPaise", desk_fees)
            status, denied = request_json(
                base, "/api/admin/customers", method="POST",
                body=customer_payload(phone="+919876500002"), headers=trainer_headers,
            )
            self.assertEqual((status, denied), (403, {"error": "admin_forbidden"}))
            membership_id = created["membership"]["id"]
            status, denied = request_json(
                base, f"/api/admin/memberships/{membership_id}/payments", method="POST",
                body={"amountPaise": 100, "method": "cash"}, headers=trainer_headers,
            )
            self.assertEqual((status, denied), (403, {"error": "admin_forbidden"}))

    def test_team_access_cannot_create_second_owner(self):
        with running_server() as (server, base):
            _issue, headers = prepare_owner(server, base)
            status, denied = request_json(
                base, "/api/admin/admins", method="POST",
                body={"username": "secondowner", "password": "Gravity!Owner456", "role": "owner"},
                headers=headers,
            )
            self.assertEqual(status, 422)
            self.assertEqual(denied["error"], "admin_validation")
            with server.database.session() as connection:
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM admin_users WHERE role='owner'").fetchone()[0],
                    1,
                )

    def test_invalid_customer_and_payment_inputs_fail_closed(self):
        with running_server() as (server, base):
            _issue, headers = prepare_owner(server, base)
            status, invalid = request_json(
                base, "/api/admin/customers", method="POST",
                body={"displayName": "R", "phone": "123", "planId": "missing"}, headers=headers,
            )
            self.assertEqual(status, 422)
            self.assertEqual(invalid["error"], "admin_software_validation")

            status, created = request_json(
                base, "/api/admin/customers", method="POST",
                body=customer_payload(phone="+919876500099", paid=0), headers=headers,
            )
            self.assertEqual(status, 201)
            membership_id = created["membership"]["id"]
            invalid_key_headers = {**headers, "Idempotency-Key": "short"}
            status, invalid = request_json(
                base, f"/api/admin/memberships/{membership_id}/payments", method="POST",
                body={"amountPaise": 100, "method": "cash"}, headers=invalid_key_headers,
            )
            self.assertEqual(status, 422)
            self.assertEqual(invalid["error"], "admin_software_validation")
            self.assertIn("idempotencyKey", invalid["fields"])


    def test_delete_member_tool_is_owner_only_confirmed_and_reversible(self):
        with running_server() as (server, base):
            owner_issue, owner_headers = prepare_owner(server, base)
            status, created = request_json(
                base, "/api/admin/customers", method="POST",
                body=customer_payload(phone="+919876500777", paid=30000), headers=owner_headers,
            )
            self.assertEqual(status, 201)
            customer_id = created["customer"]["id"]

            owner_session = server.admin_service.resolve_session(owner_issue.session_token)
            admin = server.admin_service.create_admin(
                owner_session, "manager1", "Gravity!Manager123", "admin"
            )
            admin_issue_value = admin_issue(
                server.admin_service, "manager1", "Gravity!Manager123", admin.totp_secret
            )
            admin_headers_value = admin_headers(server, admin_issue_value, base)
            status, denied = request_json(base, "/api/admin/deleted-members", headers=admin_headers_value)
            self.assertEqual((status, denied), (403, {"error": "admin_forbidden"}))

            status, invalid = request_json(
                base, f"/api/admin/customers/{customer_id}/delete", method="POST",
                body={"confirmCustomerId": "wrong"}, headers=owner_headers,
            )
            self.assertEqual(status, 422)
            self.assertEqual(invalid["error"], "admin_software_validation")

            no_csrf_headers = admin_headers(server, owner_issue, base, include_csrf=False)
            status, denied = request_json(
                base, f"/api/admin/customers/{customer_id}/delete", method="POST",
                body={"confirmCustomerId": customer_id}, headers=no_csrf_headers,
            )
            self.assertEqual(status, 403)

            status, deleted = request_json(
                base, f"/api/admin/customers/{customer_id}/delete", method="POST",
                body={"confirmCustomerId": customer_id}, headers=owner_headers,
            )
            self.assertEqual(status, 200)
            self.assertEqual(deleted["customer"]["status"], "deleted")
            self.assertTrue(deleted["historyPreserved"])

            status, customers = request_json(
                base, "/api/admin/customers?q=Rahul&personType=member", headers=owner_headers
            )
            self.assertEqual(status, 200)
            self.assertEqual(customers["customers"], [])
            status, archive = request_json(base, "/api/admin/deleted-members?q=Rahul", headers=owner_headers)
            self.assertEqual(status, 200)
            self.assertEqual([row["id"] for row in archive["members"]], [customer_id])

            status, restored = request_json(
                base, f"/api/admin/customers/{customer_id}/restore", method="POST",
                body={"confirmCustomerId": customer_id}, headers=owner_headers,
            )
            self.assertEqual(status, 200)
            self.assertEqual(restored["customer"]["status"], "disabled")
            self.assertEqual(restored["restoredStatus"], "disabled")


    def test_delete_member_http_queues_full_f09_user_delete_for_exact_mapping(self):
        with running_server() as (server, base):
            _issue, headers = prepare_owner(server, base)
            status, created = request_json(
                base, "/api/admin/customers", method="POST",
                body=customer_payload(phone="+919876500778", paid=0), headers=headers,
            )
            self.assertEqual(status, 201)
            customer_id = created["customer"]["id"]
            status, device_payload = request_json(
                base, "/api/admin/biometric/devices", method="POST",
                body={"name": "Delete Test F09", "vendor": "zkteco", "model": "F09",
                      "deviceIdentifier": "SIM-F09-DELETE-HTTP", "deviceSerial": "SIM-F09-DELETE-HTTP",
                      "connectionMode": "adms"}, headers=headers,
            )
            self.assertEqual(status, 201)
            device_id = device_payload["device"]["id"]
            status, _mapping = request_json(
                base, "/api/admin/biometric/mappings", method="POST",
                body={"deviceId": device_id, "deviceUserId": "991", "personId": customer_id}, headers=headers,
            )
            self.assertEqual(status, 201)
            status, deleted = request_json(
                base, f"/api/admin/customers/{customer_id}/delete", method="POST",
                body={"confirmCustomerId": customer_id}, headers=headers,
            )
            self.assertEqual(status, 200)
            self.assertEqual(deleted["customer"]["status"], "deleted")
            self.assertEqual(deleted["f09Delete"]["deviceUserId"], "991")
            self.assertTrue(deleted["f09Delete"]["queued"])
            with server.database.session() as connection:
                command = connection.execute(
                    "SELECT action,payload_json,state FROM biometric_access_commands "
                    "WHERE device_id=? AND device_user_id='991' ORDER BY rowid DESC LIMIT 1", (device_id,),
                ).fetchone()
            self.assertEqual(command["action"], "disable_user")
            self.assertEqual(command["state"], "pending")
            self.assertTrue(json.loads(command["payload_json"])["delete_user"])


if __name__ == "__main__":
    unittest.main()
