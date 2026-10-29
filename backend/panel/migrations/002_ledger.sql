-- INITIAL rows may have no trade date, so trade_date must become nullable
-- (SQLite cannot drop NOT NULL in place: rebuild the table) and is_dca is added.
CREATE TABLE transactions_new (
  id INTEGER PRIMARY KEY,
  instrument_id INTEGER NOT NULL REFERENCES instruments(id),
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  type TEXT NOT NULL,
  trade_date TEXT,
  quantity TEXT,
  price TEXT,
  amount TEXT,
  fee TEXT,
  ratio TEXT,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  is_dca INTEGER NOT NULL DEFAULT 0
);

INSERT INTO transactions_new
  (id, instrument_id, account_id, type, trade_date, quantity, price, amount, fee, ratio, note, created_at)
  SELECT id, instrument_id, account_id, type, trade_date, quantity, price, amount, fee, ratio, note, created_at
  FROM transactions;

DROP TABLE transactions;
ALTER TABLE transactions_new RENAME TO transactions;
CREATE INDEX idx_transactions_pair ON transactions (instrument_id, account_id);
