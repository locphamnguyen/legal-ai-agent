#!/usr/bin/env python3
"""
Run migration_auth.sql on Supabase database
"""
import os
import sys
from pathlib import Path

import psycopg2
from dotenv import load_dotenv


ROOT_DIR = Path(__file__).resolve().parents[1]
load_dotenv(ROOT_DIR / ".env")


def build_db_config() -> dict:
    return {
        "host": os.getenv("SUPABASE_DB_HOST", os.getenv("DB_HOST", "localhost")),
        "port": int(os.getenv("SUPABASE_DB_PORT", os.getenv("DB_PORT", "5432"))),
        "dbname": os.getenv("DB_NAME", os.getenv("POSTGRES_DB", "postgres")),
        "user": os.getenv("DB_USER", os.getenv("POSTGRES_USER", "postgres")),
        "password": os.getenv(
            "SUPABASE_DB_PASSWORD",
            os.getenv("DB_PASSWORD", os.getenv("POSTGRES_PASSWORD", "")),
        ),
        "sslmode": os.getenv("DB_SSL_MODE", os.getenv("SUPABASE_DB_SSLMODE", "disable")),
    }


def adapt_migration_sql(sql: str, has_auth_schema: bool) -> str:
    if has_auth_schema:
        return sql

    # Local Postgres does not provide Supabase's auth schema/functions.
    local_sql = sql.replace("REFERENCES auth.users(id)", "")

    start_marker = "-- ============================================\n-- RLS POLICIES (Multi-tenant isolation)\n-- ============================================"
    end_marker = "-- ============================================\n-- HELPER FUNCTIONS\n-- ============================================"

    if start_marker in local_sql and end_marker in local_sql:
        before, rest = local_sql.split(start_marker, 1)
        _, after = rest.split(end_marker, 1)
        warning = (
            "-- RLS section skipped by run_migration.py because auth schema is unavailable in local Postgres.\n"
            "-- ============================================\n-- HELPER FUNCTIONS\n-- ============================================"
        )
        return before + warning + after

    return local_sql


def run_migration():
    try:
        db_config = build_db_config()

        # Read migration file
        with open(ROOT_DIR / "scripts" / "migration_auth.sql", "r", encoding="utf-8") as f:
            sql = f.read()

        # Connect and execute
        print(
            f"Connecting to database {db_config['user']}@{db_config['host']}:"
            f"{db_config['port']}/{db_config['dbname']}..."
        )
        conn = psycopg2.connect(**db_config)
        cur = conn.cursor()

        cur.execute("SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'auth')")
        has_auth_schema = cur.fetchone()[0]
        if not has_auth_schema:
            print("⚠️  auth schema not found. Applying local-safe migration mode (skip Supabase RLS/auth FK).")

        sql = adapt_migration_sql(sql, has_auth_schema)

        print("Running migration...")
        cur.execute(sql)
        conn.commit()

        print("✅ Migration completed successfully!")

        # Verify
        cur.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'users' "
            "AND column_name IN ('auth_id', 'password_hash', 'user_settings')"
        )
        results = cur.fetchall()
        print(f"✅ Verified columns added to users table: {[r[0] for r in results]}")

        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_name = 'company_invites'")
        if cur.fetchone():
            print("✅ Verified company_invites table created")

        cur.close()
        conn.close()

    except Exception as e:
        print(f"❌ Migration failed: {e}")
        sys.exit(1)

if __name__ == "__main__":
    run_migration()
