#!/usr/bin/env python3
"""
Index all unindexed chunks in law_chunks table
"""
import os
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


def main():
    db_config = build_db_config()
    print("Connecting to database...")
    conn = psycopg2.connect(**db_config)
    cur = conn.cursor()

    # Ensure search column exists in local DBs that have not run search migration yet.
    cur.execute("ALTER TABLE law_chunks ADD COLUMN IF NOT EXISTS tsv tsvector")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_law_chunks_tsv ON law_chunks USING GIN(tsv)"
    )
    conn.commit()
    
    # Check how many chunks need indexing
    cur.execute("SELECT COUNT(*) FROM law_chunks WHERE tsv IS NULL")
    count_before = cur.fetchone()[0]
    print(f"Found {count_before} unindexed chunks")
    
    if count_before == 0:
        print("✅ All chunks are already indexed!")
        conn.close()
        return
    
    # Index them
    print("Indexing chunks...")
    cur.execute("""
        UPDATE law_chunks 
        SET tsv = to_tsvector('simple', coalesce(title, '') || ' ' || content) 
        WHERE tsv IS NULL
    """)
    conn.commit()
    
    # Verify
    cur.execute("SELECT COUNT(*) FROM law_chunks WHERE tsv IS NULL")
    count_after = cur.fetchone()[0]
    
    print(f"✅ Indexed {count_before - count_after} chunks")
    print(f"Remaining unindexed: {count_after}")
    
    conn.close()

if __name__ == "__main__":
    main()
