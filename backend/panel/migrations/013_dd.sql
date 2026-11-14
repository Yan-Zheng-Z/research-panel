-- Phase 5b: fund due diligence subjects, report versions and library links.
CREATE TABLE dd_subjects (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL,
  instrument_id INTEGER REFERENCES instruments(id),
  parent_id INTEGER REFERENCES dd_subjects(id),
  benchmark TEXT, note TEXT, nav_columns_json TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE UNIQUE INDEX idx_dd_subjects_instrument ON dd_subjects(instrument_id)
  WHERE instrument_id IS NOT NULL;
CREATE TABLE dd_reports (
  id INTEGER PRIMARY KEY, subject_id INTEGER NOT NULL REFERENCES dd_subjects(id),
  status TEXT NOT NULL, created_at TEXT NOT NULL, model TEXT,
  prompt_tokens INTEGER, completion_tokens INTEGER,
  template_json TEXT NOT NULL, sources_json TEXT NOT NULL, content_json TEXT NOT NULL,
  error TEXT);
ALTER TABLE library_items ADD COLUMN dd_subject_id INTEGER REFERENCES dd_subjects(id);
ALTER TABLE library_items ADD COLUMN dd_role TEXT;
