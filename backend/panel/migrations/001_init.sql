CREATE TABLE settings (
  key TEXT PRIMARY KEY,
  value_json TEXT NOT NULL
);

CREATE TABLE instruments (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,
  code TEXT NOT NULL,
  name TEXT NOT NULL,
  exchange TEXT,
  UNIQUE (kind, code)
);

CREATE TABLE watchlist (
  instrument_id INTEGER PRIMARY KEY REFERENCES instruments(id),
  note TEXT NOT NULL DEFAULT '',
  added_at TEXT NOT NULL
);

CREATE TABLE accounts (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE
);

INSERT INTO accounts (name) VALUES ('东兴证券'), ('支付宝');

CREATE TABLE transactions (
  id INTEGER PRIMARY KEY,
  instrument_id INTEGER NOT NULL REFERENCES instruments(id),
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  type TEXT NOT NULL,
  trade_date TEXT NOT NULL,
  quantity TEXT,
  price TEXT,
  amount TEXT,
  fee TEXT,
  ratio TEXT,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

CREATE TABLE universe (
  kind TEXT NOT NULL,
  code TEXT NOT NULL,
  name TEXT NOT NULL,
  exchange TEXT,
  PRIMARY KEY (kind, code)
);

CREATE TABLE source_status (
  source TEXT PRIMARY KEY,
  last_success_at TEXT,
  last_error TEXT,
  last_error_at TEXT
);
