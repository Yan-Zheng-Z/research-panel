CREATE TABLE market_reports (day TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL,
  created_at TEXT NOT NULL, window_start TEXT NOT NULL, window_end TEXT NOT NULL, model TEXT,
  prompt_tokens INTEGER, completion_tokens INTEGER, template_json TEXT NOT NULL,
  sources_json TEXT NOT NULL, content_json TEXT NOT NULL, error TEXT,
  PRIMARY KEY (day, kind));
CREATE TABLE market_report_versions (id INTEGER PRIMARY KEY, day TEXT NOT NULL, kind TEXT NOT NULL,
  archived_at TEXT NOT NULL, payload_json TEXT NOT NULL);
CREATE TABLE market_snapshots (id INTEGER PRIMARY KEY, day TEXT NOT NULL, slot TEXT NOT NULL,
  captured_at TEXT NOT NULL, payload_json TEXT NOT NULL);
CREATE INDEX idx_market_snapshots_slot_day ON market_snapshots (slot, day);
