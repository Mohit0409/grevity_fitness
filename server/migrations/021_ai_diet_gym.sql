-- Diet plans are sold on madebymj44.com for both gyms; each order and review request
-- remembers which gym's website the buyer came from (it brands the plan and the PDF).
ALTER TABLE ai_diet_orders ADD COLUMN gym TEXT NOT NULL DEFAULT 'gravity' CHECK (gym IN ('gravity', 'nfs', 'mj44'));
ALTER TABLE ai_diet_review_requests ADD COLUMN gym TEXT NOT NULL DEFAULT 'gravity' CHECK (gym IN ('gravity', 'nfs', 'mj44'));
