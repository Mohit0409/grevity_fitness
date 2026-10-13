"""Billing report regression tests; no production data and no migrations."""
import sqlite3
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from server.gravity.billing_report import report
from server.gravity.admin_software import AdminSoftwareValidationError

IST = timezone(timedelta(hours=5, minutes=30), name="Asia/Kolkata")


def ts(day):
    return int(datetime.fromisoformat(day + "T12:00:00").replace(tzinfo=IST).timestamp())


class FakeDatabase:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
          CREATE TABLE customers(id TEXT, display_name TEXT, person_type TEXT, status TEXT);
          CREATE TABLE memberships(id TEXT, customer_id TEXT, membership_number TEXT,
             plan_name_snapshot TEXT, plan_price_paise_snapshot INTEGER,
             source TEXT, payment_reference TEXT, status TEXT, created_at INTEGER);
          CREATE TABLE membership_payments(id TEXT, membership_id TEXT,
             amount_paise INTEGER, method TEXT, paid_at INTEGER, status TEXT);
          CREATE TABLE payment_intents(id TEXT, customer_id TEXT, paid_at INTEGER,
             amount_paise INTEGER, receipt_reference TEXT, plan_name_snapshot TEXT, status TEXT);
          CREATE TABLE invoice_records(payment_intent_id TEXT, document_number TEXT);
          CREATE TABLE pool_tables(id TEXT, name TEXT);
          CREATE TABLE pool_sessions(id TEXT, table_id TEXT, customer_id TEXT,
             guest_name TEXT, amount_paise INTEGER, paid_at INTEGER,
             payment_method TEXT, status TEXT, payment_status TEXT);
          CREATE TABLE kitchen_orders(id TEXT, customer_id TEXT, customer_name TEXT,
             total_paise INTEGER, paid_at INTEGER, payment_method TEXT, payment_status TEXT,
             status TEXT);
        """)
        self.conn.executemany("INSERT INTO customers VALUES (?,?,?,?)", [
            ("c1", "Test Member", "member", "active"),
            ("c2", "Online Member", "member", "active"),
        ])
        self.conn.executemany("INSERT INTO memberships VALUES (?,?,?,?,?,?,?,?,?)", [
            ("m1", "c1", "MEM-1", "Annual", 30000, "admin_manual", None, "active", ts("2026-10-09")),
            ("m2", "c2", "MEM-2", "Monthly", 20000, "payment", "ref", "active", ts("2026-10-12")),
            ("m3", "c2", "MEM-3", "Old", 99999, "admin_manual", None, "cancelled", ts("2026-10-09")),
        ])
        self.conn.executemany("INSERT INTO membership_payments VALUES (?,?,?,?,?,?)", [
            ("p1", "m1", 12000, "cash", ts("2026-10-10"), "recorded"),
            ("pvoid", "m1", 9000, "cash", ts("2026-10-10"), "void"),
        ])
        self.conn.executemany("INSERT INTO payment_intents VALUES (?,?,?,?,?,?,?)", [
            ("pi1", "c2", ts("2026-10-12"), 20000, "R-001", "Monthly", "paid"),
            ("pifailed", "c2", ts("2026-10-12"), 3000, "R-002", "Monthly", "failed"),
        ])
        self.conn.execute("INSERT INTO invoice_records VALUES (?,?)", ("pi1", "INV-1"))
        self.conn.execute("INSERT INTO pool_tables VALUES (?,?)", ("t1", "Private Table"))
        self.conn.executemany("INSERT INTO pool_sessions VALUES (?,?,?,?,?,?,?,?,?)", [
            ("pool1", "t1", None, "Pool Guest", 10000, ts("2026-10-11"), "upi", "completed", "paid"),
            ("pool2", "t1", None, "Other", 7000, None, None, "completed", "unpaid"),
        ])
        self.conn.executemany("INSERT INTO kitchen_orders VALUES (?,?,?,?,?,?,?,?)", [
            ("k1", None, "Kitchen Guest", 4000, ts("2026-10-10"), "upi", "paid", "served"),
            ("k2", None, "Kitchen Guest", 3000, None, None, "unpaid", "new"),
            ("kvoid", None, "Kitchen Guest", 5000, ts("2026-10-10"), "cash", "void", "served"),
        ])
        self.conn.commit()

    @contextmanager
    def session(self):
        yield self.conn


class BillingReportTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDatabase()

    def tearDown(self):
        self.db.conn.close()

    def test_monthly_sources_paid_only_and_current_outstanding(self):
        data = report(self.db, period="monthly", anchor="2026-10-13", include_operations=True)
        self.assertEqual(data["summary"]["collectedPaise"], 46000)
        self.assertEqual(data["summary"]["membershipPaise"], 32000)
        self.assertEqual(data["summary"]["poolPaise"], 10000)
        self.assertEqual(data["summary"]["kitchenPaise"], 4000)
        self.assertEqual(data["summary"]["transactions"], 4)
        self.assertEqual(data["summary"]["membershipBilledPaise"], 50000)
        self.assertEqual(data["summary"]["outstandingMembershipPaise"], 18000)
        self.assertEqual(data["summary"]["outstandingPoolPaise"], 7000)
        self.assertEqual(data["summary"]["outstandingKitchenPaise"], 3000)
        self.assertEqual(data["transactions"][0]["reference"], "INV-1")
        self.assertEqual(data["startDate"], "2026-10-01")
        self.assertEqual(data["endDateExclusive"], "2026-11-01")

    def test_gravity_has_no_operations_in_collections(self):
        data = report(self.db, period="monthly", anchor="2026-10-13")
        self.assertEqual(data["summary"]["collectedPaise"], 32000)
        self.assertEqual(data["summary"]["transactions"], 2)
        self.assertEqual(data["summary"]["outstandingPoolPaise"], 0)

    def test_calendar_week_and_year_use_ist(self):
        week = report(self.db, period="weekly", anchor="2026-10-13", include_operations=True)
        self.assertEqual(week["startDate"], "2026-10-12")
        self.assertEqual(week["endDateExclusive"], "2026-10-19")
        self.assertEqual(week["summary"]["collectedPaise"], 20000)
        year = report(self.db, period="yearly", anchor="2026-10-13", include_operations=True)
        self.assertEqual(year["startDate"], "2026-01-01")
        self.assertEqual(year["endDateExclusive"], "2027-01-01")
        self.assertEqual(year["summary"]["collectedPaise"], 46000)

    def test_rejects_invalid_period_dates_and_offset(self):
        for kwargs in [
            {"period": "daily"}, {"anchor": "2026-14-01"},
            {"offset": -1}, {"offset": 1}, {"offset": "no"},
        ]:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(AdminSoftwareValidationError):
                    report(self.db, **kwargs)

    def test_empty_report_keeps_current_dues_visible(self):
        data = report(self.db, anchor="2025-10-13", include_operations=True)
        self.assertEqual(data["summary"]["collectedPaise"], 0)
        self.assertEqual(data["transactions"], [])
        self.assertEqual(data["summary"]["outstandingMembershipPaise"], 18000)


if __name__ == "__main__":
    unittest.main()
