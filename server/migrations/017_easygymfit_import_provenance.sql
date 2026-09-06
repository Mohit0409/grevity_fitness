CREATE TABLE legacy_easygymfit_people (
    source_person_id TEXT PRIMARY KEY,
    pin TEXT NOT NULL,
    source_type TEXT NOT NULL,
    classification TEXT NOT NULL CHECK (classification IN ('member','staff','review')),
    imported_customer_id TEXT REFERENCES customers(id) ON DELETE SET NULL,
    note TEXT
);

CREATE TABLE legacy_easygymfit_memberships (
    source_id TEXT PRIMARY KEY,
    person_pin TEXT NOT NULL,
    source_person_id TEXT,
    start_at INTEGER,
    end_at INTEGER,
    source_plan TEXT,
    source_status TEXT,
    current_person INTEGER NOT NULL CHECK (current_person IN (0,1)),
    linked_membership_id TEXT REFERENCES memberships(id) ON DELETE SET NULL,
    note TEXT
);
CREATE TABLE legacy_easygymfit_payments (
    source_id TEXT PRIMARY KEY,
    source_payment_id TEXT,
    person_pin TEXT NOT NULL,
    amount_paise INTEGER,
    paid_at INTEGER,
    method TEXT,
    source_plan TEXT,
    linked_membership_id TEXT REFERENCES memberships(id) ON DELETE SET NULL,
    link_reason TEXT NOT NULL
);

CREATE INDEX idx_legacy_easygymfit_people_pin
    ON legacy_easygymfit_people(pin);
CREATE INDEX idx_legacy_easygymfit_memberships_pin
    ON legacy_easygymfit_memberships(person_pin, start_at);
CREATE INDEX idx_legacy_easygymfit_payments_pin
    ON legacy_easygymfit_payments(person_pin, paid_at);
