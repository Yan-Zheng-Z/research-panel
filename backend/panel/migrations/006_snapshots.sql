CREATE TABLE snapshots (kind TEXT NOT NULL, code TEXT NOT NULL, dataset TEXT NOT NULL, day TEXT NOT NULL,
  payload_json TEXT NOT NULL, source TEXT NOT NULL, recorded_at TEXT NOT NULL,
  PRIMARY KEY (kind, code, dataset, day));
