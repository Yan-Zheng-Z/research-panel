CREATE TABLE briefings (day TEXT PRIMARY KEY, status TEXT NOT NULL, created_at TEXT NOT NULL,
  window_start TEXT NOT NULL, window_end TEXT NOT NULL, model TEXT, prompt_tokens INTEGER,
  completion_tokens INTEGER, template_json TEXT NOT NULL, sources_json TEXT NOT NULL,
  content_json TEXT NOT NULL, error TEXT);
CREATE TABLE briefing_versions (id INTEGER PRIMARY KEY, day TEXT NOT NULL, archived_at TEXT NOT NULL,
  payload_json TEXT NOT NULL);
CREATE TABLE templates (id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL,
  params_json TEXT NOT NULL, builtin INTEGER NOT NULL, updated_at TEXT NOT NULL);
