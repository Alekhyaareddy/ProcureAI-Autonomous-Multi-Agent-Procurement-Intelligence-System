"""Apply SQL migrations transactionally and back up before each schema change."""

from __future__ import annotations

import argparse
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from procureai.config import settings

MIGRATIONS_DIR = Path(__file__).resolve().parent


def create_backup(database: Path) -> Path:
    """Create a verified, non-overwriting SQLite backup beside generated data."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = database.parent / "backups" / f"{database.stem}_{stamp}.sqlite"
    backup.parent.mkdir(parents=True, exist_ok=True)
    with backup.open("xb"):
        pass
    source = sqlite3.connect(f"file:{database.resolve().as_posix()}?mode=ro", uri=True)
    target = sqlite3.connect(backup)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    verification = sqlite3.connect(f"file:{backup.resolve().as_posix()}?mode=ro", uri=True)
    try:
        if verification.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("SQLite backup failed integrity check")
    finally:
        verification.close()
    return backup


def _execute_script_in_transaction(conn: sqlite3.Connection, script: str) -> None:
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            if statement.strip():
                conn.execute(statement)
            statement = ""
    if statement.strip():
        raise ValueError("Incomplete SQL statement in migration")


def apply_migrations(database: Path = settings.database_path) -> list[str]:
    database = Path(database)
    if not database.is_file():
        raise FileNotFoundError(f"Database not found; refusing to initialize an empty replacement: {database}")
    files = sorted(MIGRATIONS_DIR.glob("[0-9]*.sql"))
    if not files:
        return []
    applied: list[str] = []
    for migration in files:
        version = migration.stem
        with closing(sqlite3.connect(database)) as check_conn:
            check_conn.execute("PRAGMA foreign_keys = ON")
            exists = check_conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if exists and check_conn.execute(
                "SELECT 1 FROM schema_migrations WHERE version = ?", (version,)
            ).fetchone():
                continue
        backup = create_backup(database)
        conn = sqlite3.connect(database)
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                         "(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
            if conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone():
                conn.rollback()
                continue
            _execute_script_in_transaction(conn, migration.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (version, datetime.now(timezone.utc).isoformat()),
            )
            fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
            if fk_errors:
                raise RuntimeError(f"Foreign key check failed: {fk_errors}")
            conn.commit()
            applied.append(version)
            print(f"Applied {version}; backup: {backup}")
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    return applied


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=settings.database_path)
    args = parser.parse_args()
    applied = apply_migrations(args.database)
    print("Applied migrations:", applied or "none (already current)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
