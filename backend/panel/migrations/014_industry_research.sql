-- Phase 5b part 2: industry research report versions and the stock -> industry map.
CREATE TABLE industry_reports (
  id INTEGER PRIMARY KEY, target_kind TEXT NOT NULL, target TEXT NOT NULL,
  status TEXT NOT NULL, created_at TEXT NOT NULL, model TEXT,
  prompt_tokens INTEGER, completion_tokens INTEGER,
  template_json TEXT NOT NULL, sources_json TEXT NOT NULL, content_json TEXT NOT NULL,
  error TEXT);
CREATE INDEX idx_industry_reports_target ON industry_reports(target_kind, target);
CREATE TABLE stock_industries (
  code TEXT PRIMARY KEY, industry TEXT NOT NULL, origin TEXT NOT NULL,
  source_name TEXT, updated_at TEXT NOT NULL);
