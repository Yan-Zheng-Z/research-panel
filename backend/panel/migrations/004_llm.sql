CREATE TABLE llm_usage (id INTEGER PRIMARY KEY, at TEXT NOT NULL, scene TEXT NOT NULL, model TEXT NOT NULL,
  prompt_tokens INTEGER, completion_tokens INTEGER, estimated INTEGER NOT NULL, cached INTEGER NOT NULL);
CREATE TABLE llm_cache (key TEXT PRIMARY KEY, model TEXT NOT NULL, text TEXT NOT NULL,
  prompt_tokens INTEGER, completion_tokens INTEGER, created_at TEXT NOT NULL);
