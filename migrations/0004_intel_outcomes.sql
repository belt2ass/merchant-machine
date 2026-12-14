-- M6: where review gaps came from; one outcome snapshot per listing+source+day is enough.
ALTER TABLE review_gaps ADD COLUMN source TEXT NOT NULL DEFAULT 'manual';
CREATE INDEX ix_review_gaps_niche ON review_gaps(niche_id, ts);
CREATE INDEX ix_patterns_niche ON winner_patterns(niche_id, created_at);
CREATE INDEX ix_hyp_parent ON hypotheses(parent_id);
