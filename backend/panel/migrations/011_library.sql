-- Phase 5a: library (items, chunks, FTS, vectors, facts) and AI workspace conversations.
CREATE TABLE library_items (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,
  instrument_id INTEGER REFERENCES instruments(id), industry TEXT, doc_date TEXT,
  source_url TEXT, origin TEXT NOT NULL, origin_ref TEXT NOT NULL, sha256 TEXT, ext TEXT,
  size INTEGER, text_source TEXT, status TEXT NOT NULL, error TEXT,
  ai_generated INTEGER NOT NULL DEFAULT 0, added_at TEXT NOT NULL, indexed_at TEXT,
  extracted_at TEXT, UNIQUE (origin, origin_ref));
CREATE TABLE library_item_events (
  id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES library_items(id),
  at TEXT NOT NULL, via TEXT NOT NULL);
CREATE TABLE library_chunks (
  id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES library_items(id),
  seq INTEGER NOT NULL, header TEXT NOT NULL, body TEXT NOT NULL, page INTEGER,
  heading TEXT, block_kind TEXT NOT NULL, ocr INTEGER NOT NULL DEFAULT 0,
  start INTEGER, end INTEGER, UNIQUE (item_id, seq));
CREATE VIRTUAL TABLE library_fts USING fts5(body, tokenize='trigram');
CREATE TABLE library_vectors (
  chunk_id INTEGER NOT NULL REFERENCES library_chunks(id), model TEXT NOT NULL,
  vec BLOB NOT NULL, PRIMARY KEY (chunk_id, model));
CREATE TABLE library_facts (
  id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES library_items(id),
  chunk_id INTEGER REFERENCES library_chunks(id), metric TEXT NOT NULL, value TEXT NOT NULL,
  unit TEXT, period TEXT, subject TEXT, quote TEXT NOT NULL, page INTEGER,
  model TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE conversations (
  id INTEGER PRIMARY KEY, instrument_id INTEGER REFERENCES instruments(id),
  title TEXT NOT NULL, context_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE chat_messages (
  id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL REFERENCES conversations(id),
  role TEXT NOT NULL, content TEXT NOT NULL, sources_json TEXT,
  deleted_count INTEGER NOT NULL DEFAULT 0, prompt_tokens INTEGER, completion_tokens INTEGER,
  edited INTEGER NOT NULL DEFAULT 0, excluded INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL);
