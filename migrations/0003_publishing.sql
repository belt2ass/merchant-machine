-- M5: publishing state on listings, approvals tied to the exact listing copy.
ALTER TABLE listings ADD COLUMN price REAL;
ALTER TABLE listings ADD COLUMN progress_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE listings ADD COLUMN last_error TEXT;
ALTER TABLE listings ADD COLUMN created_at TEXT;
ALTER TABLE listings ADD COLUMN personalized INTEGER NOT NULL DEFAULT 0;
ALTER TABLE decisions ADD COLUMN listing_id INTEGER REFERENCES listings(id);
ALTER TABLE fulfillments ADD COLUMN names_count INTEGER;
CREATE INDEX ix_listings_hyp ON listings(hypothesis_id, storefront, status);
