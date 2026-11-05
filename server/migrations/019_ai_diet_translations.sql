-- Hindi (and later other) versions of a ready diet plan, translated once on the buyer's request.
-- The plan text is stored encrypted like the English plan; AI usage is kept for cost reporting.
CREATE TABLE ai_diet_translations (
    order_id TEXT NOT NULL REFERENCES ai_diet_orders(id) ON DELETE CASCADE,
    language TEXT NOT NULL CHECK (language IN ('hi')),
    status TEXT NOT NULL CHECK (status IN ('translating', 'ready', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    lease_until INTEGER,
    last_error_code TEXT,
    plan_encrypted TEXT,
    ai_model TEXT,
    ai_input_tokens INTEGER,
    ai_output_tokens INTEGER,
    ai_cost_microusd INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (order_id, language)
);
