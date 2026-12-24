# db/migrate.py
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.database import db_session

SQL_FILES = [
    PROJECT_ROOT / "db" / "001_initial_schema.sql",
    PROJECT_ROOT / "db" / "002_kyc_schema.sql",
]


def _ensure_column(conn, table: str, column: str, definition: str) -> None:
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        print(f"Menambahkan kolom {table}.{column}...")


def run_migrations() -> None:
    print("Memulai proses migrasi...")
    with db_session() as conn:
        try:
            for sql_file in SQL_FILES:
                print(f"Menjalankan {sql_file.name}...")
                conn.executescript(sql_file.read_text(encoding="utf-8"))

            # Hardening kolom user untuk revokasi token & status aktif
            _ensure_column(conn, "users", "is_active", "INTEGER NOT NULL DEFAULT 1")
            _ensure_column(conn, "users", "token_version", "INTEGER NOT NULL DEFAULT 1")

            # Seed tier standar
            conn.executemany(
                "INSERT OR IGNORE INTO tiers (id, name, description) VALUES (?, ?, ?)",
                [
                    (1, "Tier 0", "Pembeli"),
                    (2, "Tier 1", "Penjual Terverifikasi"),
                    (3, "Tier 2", "Trusted Builder"),
                    (4, "Admin", "Administrator Sistem"),
                ],
            )
            conn.commit()
            print("Migrasi selesai dengan sukses!")
        except sqlite3.Error:
            conn.rollback()
            raise


if __name__ == "__main__":
    import sqlite3
    run_migrations()