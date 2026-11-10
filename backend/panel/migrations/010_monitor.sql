CREATE TABLE alerts (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, rule TEXT NOT NULL,
  instrument_id INTEGER, day TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
  notified_at TEXT, read_at TEXT, UNIQUE(rule, instrument_id, day));
CREATE TABLE fund_stats (code TEXT PRIMARY KEY, name TEXT, fund_type TEXT, scale_yi REAL,
  inception TEXT, managers TEXT, tenure_years REAL, ret_1w REAL, ret_1m REAL, ret_3m REAL,
  ret_6m REAL, ret_1y REAL, ret_3y REAL, updated_at TEXT NOT NULL, max_dd REAL, sharpe REAL,
  ann_ret_3y REAL, detail_at TEXT, is_exchange INTEGER);
CREATE TABLE screen_schemes (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
  criteria_json TEXT NOT NULL, created_at TEXT NOT NULL, last_run_at TEXT, last_codes_json TEXT);
