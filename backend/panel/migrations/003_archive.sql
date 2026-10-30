CREATE TABLE datasets (kind TEXT NOT NULL, code TEXT NOT NULL, dataset TEXT NOT NULL,
  payload_json TEXT NOT NULL, fetched_at TEXT NOT NULL, source TEXT NOT NULL,
  PRIMARY KEY (kind, code, dataset));
CREATE TABLE documents (id INTEGER PRIMARY KEY, instrument_id INTEGER REFERENCES instruments(id),
  category TEXT NOT NULL, title TEXT NOT NULL, filename TEXT NOT NULL, rel_path TEXT NOT NULL,
  size INTEGER NOT NULL, sha256 TEXT NOT NULL, source_url TEXT, created_at TEXT NOT NULL);
CREATE INDEX idx_documents_instrument ON documents (instrument_id);
CREATE TABLE notes (instrument_id INTEGER PRIMARY KEY REFERENCES instruments(id),
  html TEXT NOT NULL, updated_at TEXT NOT NULL);
