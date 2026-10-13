# Billing report — weekly, monthly, yearly

This is a read-only admin financial report. It does not create invoices, change
membership plans, debit customers, reconcile payments or update the database.

## Access

The "Billing" navigation item and `GET /api/admin/billing` require the existing
`payments.read` permission. Other roles (such as trainer) cannot access
financial records. The backend is authoritative.

## Periods

- Weekly: Monday 00:00 IST through the following Monday (exclusive).
- Monthly: calendar month in IST.
- Yearly: calendar year in IST.
- `date=YYYY-MM-DD` selects the period containing that date.
- `offset=0,100,200,...` navigates read-only pages of 100 transactions.

Collections reflect recorded manual membership payments and paid Razorpay intents.
Void and failed payments are excluded. NFS additionally counts settled pool
sessions and paid kitchen orders as separate components, without charging the
combined pool/kitchen bill twice.

The collected amount and transaction count are filtered by payment timestamp.
"Membership charges created in period" uses membership creation timestamp.
"Outstanding now" uses current unpaid membership balances, and for NFS the
current unpaid completed pool sessions and current unpaid non-cancelled kitchen
orders. It is **not** a historical closing balance for the selected period.

The CSV download fetches all pages in the chosen period, includes a UTF-8 BOM
for spreadsheet compatibility, and guards cells against spreadsheet formulas.
It is a payment ledger export, not a statutory tax invoice.

## Production safety

No database migration, secret, authentication, attendance, biometric-device,
F09 or public customer-site change. Deployment must be performed independently
against the verified active server version after a validated backup and tests.

## Tests

`py -3.12 -m unittest server.tests.test_admin_software_http -q`
`py -3.12 -m unittest discover -s server/tests -p test_billing_report.py -q`
