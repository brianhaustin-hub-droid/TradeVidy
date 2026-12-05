"""Apply the TradeVidy SQL files to Supabase over a direct Postgres connection.

The Supabase REST API cannot run DDL, so either paste the SQL into the SQL
Editor or set a direct connection string here.

Usage:
    set SUPABASE_DB_URL=postgresql://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres
    python scripts/apply_sql.py
    python scripts/apply_sql.py sql/001_init.sql sql/002_cloud.sql

Get the connection string from:
    Supabase Dashboard -> Project Settings -> Database -> Connection string
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FILES = [
    ROOT / "sql" / "001_init.sql",
    ROOT / "sql" / "002_cloud.sql",
    ROOT / "sql" / "004_markets.sql",
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply TradeVidy SQL to Supabase")
    parser.add_argument("files", nargs="*", help="SQL files (default: 001 + 002)")
    args = parser.parse_args()

    try:
        import psycopg  # type: ignore
    except ImportError:
        print("psycopg is not installed. Run:")
        print("  .\\.venv\\Scripts\\python.exe -m pip install psycopg[binary]")
        return 2

    url = os.getenv("SUPABASE_DB_URL", "").strip()
    if not url:
        print("SUPABASE_DB_URL is not set.")
        print("Add the direct connection string to .env, or paste the SQL into the")
        print("Supabase Dashboard -> SQL Editor instead.")
        return 2

    files = [Path(item) for item in args.files] if args.files else DEFAULT_FILES
    missing = [str(path) for path in files if not path.exists()]
    if missing:
        print("Missing SQL files: " + ", ".join(missing))
        return 2

    with psycopg.connect(url, autocommit=False) as conn:
        for path in files:
            print(f"Applying {path.name} ...")
            conn.execute(path.read_text(encoding="utf-8"))
            conn.commit()
            print(f"  OK {path.name}")

    print("All SQL applied.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
