-- Paid AI diet plans sold on the public site for a fixed price.
-- One order is one paid entitlement to exactly one generated plan.
-- Buyer inputs are stored encrypted; health screening answers are never stored on orders.
CREATE TABLE ai_diet_orders (
    id TEXT PRIMARY KEY,
    reference TEXT NOT NULL UNIQUE,
    access_token_hash TEXT NOT NULL UNIQUE,
    idempotency_hash TEXT NOT NULL UNIQUE,
    payload_fingerprint TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('paid', 'admin_test')),
    status TEXT NOT NULL CHECK (status IN (
        'awaiting_payment', 'payment_failed', 'paid', 'generating',
        'ready', 'generation_failed', 'cancelled'
    )),
    buyer_name TEXT NOT NULL,
    buyer_phone_e164 TEXT NOT NULL,
    customer_id TEXT REFERENCES customers(id) ON DELETE SET NULL,
    goal TEXT NOT NULL,
    diet_type TEXT NOT NULL,
    input_encrypted TEXT NOT NULL,
    targets_json TEXT NOT NULL,
    amount_paise INTEGER NOT NULL CHECK (amount_paise >= 0),
    currency TEXT NOT NULL DEFAULT 'INR',
    provider TEXT,
    provider_order_id TEXT UNIQUE,
    provider_payment_id TEXT UNIQUE,
    payment_status_confirmed INTEGER NOT NULL DEFAULT 0,
    paid_at INTEGER,
    generation_attempts INTEGER NOT NULL DEFAULT 0,
    generation_lease_until INTEGER,
    last_error_code TEXT,
    ai_model TEXT,
    ai_input_tokens INTEGER,
    ai_output_tokens INTEGER,
    ai_cost_microusd INTEGER,
    plan_encrypted TEXT,
    generated_at INTEGER,
    refund_status TEXT NOT NULL DEFAULT 'none' CHECK (refund_status IN ('none', 'requested', 'refunded')),
    refund_reference TEXT,
    refunded_at INTEGER,
    created_by_admin_id TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    retention_expires_at INTEGER NOT NULL
);

CREATE INDEX ai_diet_orders_status_idx ON ai_diet_orders(status, created_at);
CREATE INDEX ai_diet_orders_created_idx ON ai_diet_orders(created_at);
CREATE INDEX ai_diet_orders_phone_idx ON ai_diet_orders(buyer_phone_e164);

-- Payment, generation and admin events. event_key makes every write idempotent.
CREATE TABLE ai_diet_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT REFERENCES ai_diet_orders(id) ON DELETE CASCADE,
    event_key TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL
);

CREATE INDEX ai_diet_events_order_idx ON ai_diet_events(order_id, created_at);

-- Buyers who need a professional instead of an automatic plan. No payment is taken.
CREATE TABLE ai_diet_review_requests (
    id TEXT PRIMARY KEY,
    reference TEXT NOT NULL UNIQUE,
    idempotency_hash TEXT NOT NULL UNIQUE,
    buyer_name TEXT NOT NULL,
    buyer_phone_e164 TEXT NOT NULL,
    reasons_encrypted TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'contacted', 'closed')),
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    retention_expires_at INTEGER NOT NULL
);

CREATE INDEX ai_diet_review_status_idx ON ai_diet_review_requests(status, created_at);

CREATE TABLE ai_diet_rate_limits (
    scope TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    window_started_at INTEGER NOT NULL,
    request_count INTEGER NOT NULL,
    blocked_until INTEGER,
    PRIMARY KEY (scope, key_hash)
);
