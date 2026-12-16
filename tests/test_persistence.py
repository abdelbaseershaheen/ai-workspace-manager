from aiwm.persistence.db import available_migrations, backup, open_db, quick_check, schema_version


def test_migrations_apply_and_are_idempotent(env):
    p = env["home"] / "m.db"
    c = open_db(p)
    v = schema_version(c)
    assert v == available_migrations()[-1][0]
    c.close()
    c = open_db(p)
    assert schema_version(c) == v
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_online_backup_is_consistent(env, conn):
    conn.execute("INSERT INTO settings(key, value) VALUES ('k', 'v')")
    dest = backup(conn, env["home"] / "b" / "x.db")
    b = open_db(dest)
    assert quick_check(b) == "ok" and b.execute("SELECT value FROM settings WHERE key='k'").fetchone()[0] == "v"
