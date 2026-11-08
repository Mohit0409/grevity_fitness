-- Diet plan v2: weekly (Rs 100) or monthly (Rs 200) plans, optional BCA report values,
-- and week-by-week generation progress. Existing orders are weekly plans without BCA.
ALTER TABLE ai_diet_orders ADD COLUMN plan_kind TEXT NOT NULL DEFAULT 'weekly' CHECK (plan_kind IN ('weekly', 'monthly'));
ALTER TABLE ai_diet_orders ADD COLUMN bca_used INTEGER NOT NULL DEFAULT 0;
ALTER TABLE ai_diet_orders ADD COLUMN weeks_done INTEGER NOT NULL DEFAULT 0;

-- One row per BCA report read, for cost reporting only. The report image is never stored.
CREATE TABLE ai_diet_bca_reads (
    id TEXT PRIMARY KEY,
    result TEXT NOT NULL CHECK (result IN ('read', 'not_report', 'failed')),
    ai_model TEXT,
    ai_input_tokens INTEGER,
    ai_output_tokens INTEGER,
    ai_cost_microusd INTEGER,
    created_at INTEGER NOT NULL
);

CREATE INDEX ai_diet_bca_reads_created_idx ON ai_diet_bca_reads(created_at);
