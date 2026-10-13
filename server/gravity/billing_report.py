"""Read-only period billing report for the admin portal.

A reporting period is not a membership billing frequency. All figures use
persisted, settled payments, never browser-calculated payment authority.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .admin_software import AdminSoftwareValidationError

PERIODS = {"weekly", "monthly", "yearly"}


def _window(period: str, anchor: str | None, tz: ZoneInfo):
    if period not in PERIODS:
        raise AdminSoftwareValidationError({"period": "Choose weekly, monthly or yearly"})
    try:
        selected = date.fromisoformat(anchor) if anchor else datetime.now(tz).date()
    except (TypeError, ValueError) as error:
        raise AdminSoftwareValidationError({"date": "Use a valid YYYY-MM-DD date"}) from error
    if not 2000 <= selected.year <= 2100:
        raise AdminSoftwareValidationError({"date": "Date is out of supported range"})
    if period == "weekly":
        start = selected - timedelta(days=selected.weekday())
        end = start + timedelta(days=7)
        previous = start - timedelta(days=7)
        following = end
    elif period == "monthly":
        start = selected.replace(day=1)
        end = date(start.year + 1, 1, 1) if start.month == 12 else date(start.year, start.month + 1, 1)
        previous = (start - timedelta(days=1)).replace(day=1)
        following = end
    else:
        start = date(selected.year, 1, 1)
        end = date(selected.year + 1, 1, 1)
        previous = date(selected.year - 1, 1, 1)
        following = end
    return {
        "period": period,
        "startDate": start.isoformat(),
        "endDateExclusive": end.isoformat(),
        "previousAnchor": previous.isoformat(),
        "nextAnchor": following.isoformat(),
        "startAt": int(datetime.combine(start, time.min, tz).timestamp()),
        "endAt": int(datetime.combine(end, time.min, tz).timestamp()),
    }


def report(database, *, period="monthly", anchor=None, include_operations=False,
           timezone_name="Asia/Kolkata", offset=0):
    zone = (timezone(timedelta(hours=5, minutes=30), name="Asia/Kolkata")
            if timezone_name == "Asia/Kolkata" else ZoneInfo(timezone_name))
    window = _window(str(period), anchor, zone)
    try:
        offset = int(offset)
    except (ValueError, TypeError) as error:
        raise AdminSoftwareValidationError({"offset": "Offset must be a nonnegative integer"}) from error
    if offset < 0 or offset > 100000 or offset % 100:
        raise AdminSoftwareValidationError({"offset": "Use a multiple of 100, at most 100000"})
    first, last = window["startAt"], window["endAt"]

    parts = [
        "SELECT 'membership' source,p.id id,p.paid_at paid_at,p.amount_paise amount_paise,"
        "p.method method,c.display_name customer,m.membership_number reference,"
        "m.plan_name_snapshot detail FROM membership_payments p "
        "JOIN memberships m ON m.id=p.membership_id "
        "JOIN customers c ON c.id=m.customer_id "
        "WHERE p.status='recorded' AND p.paid_at>=? AND p.paid_at<?",
        "SELECT 'online' source,pi.id id,pi.paid_at paid_at,pi.amount_paise amount_paise,"
        "'online' method,c.display_name customer,"
        "COALESCE(ir.document_number,pi.receipt_reference) reference,"
        "pi.plan_name_snapshot detail FROM payment_intents pi "
        "JOIN customers c ON c.id=pi.customer_id "
        "LEFT JOIN invoice_records ir ON ir.payment_intent_id=pi.id "
        "WHERE pi.status='paid' AND pi.paid_at>=? AND pi.paid_at<?",
    ]
    if include_operations:
        parts.extend([
            "SELECT 'pool' source,s.id id,s.paid_at paid_at,s.amount_paise amount_paise,"
            "COALESCE(s.payment_method,'other') method,"
            "COALESCE(c.display_name,s.guest_name,'Walk-in') customer,"
            "t.name reference,'Pool session' detail "
            "FROM pool_sessions s JOIN pool_tables t ON t.id=s.table_id "
            "LEFT JOIN customers c ON c.id=s.customer_id "
            "WHERE s.payment_status='paid' AND s.paid_at>=? AND s.paid_at<?",
            "SELECT 'kitchen' source,k.id id,k.paid_at paid_at,k.total_paise amount_paise,"
            "COALESCE(k.payment_method,'other') method,"
            "COALESCE(c.display_name,k.customer_name,'Walk-in') customer,"
            "substr(k.id,1,12) reference,'Kitchen order' detail "
            "FROM kitchen_orders k LEFT JOIN customers c ON c.id=k.customer_id "
            "WHERE k.payment_status='paid' AND k.status!='cancelled' "
            "AND k.paid_at>=? AND k.paid_at<?",
        ])
    data_sql = " UNION ALL ".join(parts)
    time_params = (first, last) * len(parts)
    with database.session() as conn:
        aggregates = conn.execute(
            "SELECT source,method,COUNT(*) entries,COALESCE(SUM(amount_paise),0) paise "
            f"FROM ({data_sql}) GROUP BY source,method",
            time_params,
        ).fetchall()
        payment_rows = conn.execute(
            f"SELECT * FROM ({data_sql}) ORDER BY paid_at DESC,source,id LIMIT 101 OFFSET ?",
            (*time_params, offset),
        ).fetchall()
        # The membership ledger is the same source as the existing Fees page.
        pending = conn.execute(
            "SELECT COALESCE(SUM(CASE "
            "WHEN m.source='payment' AND m.payment_reference IS NOT NULL THEN 0 "
            "ELSE MAX(0,m.plan_price_paise_snapshot-COALESCE(p.paid,0)) END),0) "
            "FROM memberships m JOIN customers c ON c.id=m.customer_id "
            "LEFT JOIN (SELECT membership_id,SUM(amount_paise) paid "
            "FROM membership_payments WHERE status='recorded' GROUP BY membership_id) p "
            "ON p.membership_id=m.id "
            "WHERE c.person_type='member' AND c.status!='deleted' AND m.status!='cancelled'"
        ).fetchone()[0]
        billed_membership = conn.execute(
            "SELECT COALESCE(SUM(plan_price_paise_snapshot),0) FROM memberships "
            "WHERE status!='cancelled' AND created_at>=? AND created_at<?", (first, last)
        ).fetchone()[0]
        pending_pool = pending_kitchen = 0
        if include_operations:
            pending_pool = conn.execute(
                "SELECT COALESCE(SUM(amount_paise),0) FROM pool_sessions "
                "WHERE status='completed' AND payment_status='unpaid'"
            ).fetchone()[0]
            pending_kitchen = conn.execute(
                "SELECT COALESCE(SUM(total_paise),0) FROM kitchen_orders "
                "WHERE status!='cancelled' AND payment_status='unpaid'"
            ).fetchone()[0]

    channels = {"membership": 0, "online": 0, "pool": 0, "kitchen": 0}
    method_amounts = {}
    count = 0
    for row in aggregates:
        value = int(row["paise"] or 0)
        channels[str(row["source"])] += value
        method = str(row["method"])
        method_amounts[method] = method_amounts.get(method, 0) + value
        count += int(row["entries"])
    items = [
        {
            "id": row["id"], "source": row["source"],
            "paidAt": int(row["paid_at"]), "amountPaise": int(row["amount_paise"]),
            "method": row["method"], "customer": row["customer"],
            "reference": row["reference"], "detail": row["detail"],
        }
        for row in payment_rows[:100]
    ]
    return {
        **window, "timezone": timezone_name, "currency": "INR",
        "summary": {
            "collectedPaise": sum(channels.values()),
            "transactions": count,
            "membershipPaise": channels["membership"] + channels["online"],
            "manualPaise": channels["membership"],
            "onlinePaise": channels["online"],
            "poolPaise": channels["pool"],
            "kitchenPaise": channels["kitchen"],
            "membershipBilledPaise": int(billed_membership or 0),
            "outstandingMembershipPaise": int(pending or 0),
            "outstandingPoolPaise": int(pending_pool or 0),
            "outstandingKitchenPaise": int(pending_kitchen or 0),
        },
        "methods": [
            {"method": method, "amountPaise": value}
            for method, value in sorted(method_amounts.items(), key=lambda v: (-v[1], v[0]))
        ],
        "transactions": items,
        "offset": offset,
        "hasMore": len(payment_rows) > 100,
        "returned": len(items),
        "outstandingAsOfNow": True,
    }
