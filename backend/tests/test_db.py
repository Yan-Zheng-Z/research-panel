from panel.db import connect, run_migrations


def test_migrations_idempotent(tmp_path):
    conn = connect(tmp_path / "a.db")
    assert run_migrations(conn) == run_migrations(conn) == 10


def test_connect_pragmas(tmp_path):
    conn = connect(tmp_path / "a.db")
    assert conn.execute("pragma journal_mode").fetchone()[0] == "wal"
    assert conn.execute("pragma foreign_keys").fetchone()[0] == 1


def test_seed_accounts_and_tables(tmp_path):
    conn = connect(tmp_path / "a.db")
    run_migrations(conn)
    names = [r[0] for r in conn.execute("select name from accounts order by id")]
    assert names == ["东兴证券", "支付宝"]
    tables = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
    assert {"settings", "instruments", "watchlist", "accounts", "transactions",
            "universe", "source_status", "schema_version"} <= tables
