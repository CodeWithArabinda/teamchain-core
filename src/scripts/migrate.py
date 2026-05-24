import sqlite3
import psycopg2
import os
import sys
from dotenv import load_dotenv

# Ensure we can import from project root
sys.path.append(os.getcwd())

load_dotenv()

# Configuration
SQLITE_AUTH_DB = "data/auth/auth.db"
SQLITE_CHAIN_DB = "data/node/chain.db"
# Use sync driver for migration script
SYNC_URL = os.getenv("SYNC_DATABASE_URL", "postgresql+psycopg2://postgres:postgress@localhost:5432/teamchain")
# Convert SQLAlchemy URL to psycopg2 DSN if needed
DB_DSN = SYNC_URL.replace("postgresql+psycopg2://", "postgres://")

def get_sqlite_rows(db_path, table_name):
    if not os.path.exists(db_path):
        print(f"⚠️ SQLite DB not found: {db_path}")
        return []
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    try:
        cursor.execute(f"SELECT * FROM {table_name}")
        return [dict(row) for row in cursor.fetchall()]
    except Exception as e:
        print(f"⚠️ Error reading {table_name}: {e}")
        return []
    finally:
        conn.close()

def migrate():
    print("🚀 Starting Production Migration: SQLite -> PostgreSQL")
    
    try:
        pg_conn = psycopg2.connect(DB_DSN)
        pg_conn.autocommit = False
        cur = pg_conn.cursor()
    except Exception as e:
        print(f"❌ Could not connect to PostgreSQL: {e}")
        print("Make sure PostgreSQL is installed and running on localhost:5432")
        return

    try:
        # 1. Users
        users = get_sqlite_rows(SQLITE_AUTH_DB, "users")
        if users:
            print(f"📤 Migrating {len(users)} users...")
            for u in users:
                cur.execute(
                    "INSERT INTO users (id, email, password_hash, role, created_at) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                    (u['id'], u['email'], u['password_hash'], u.get('role', 'normal_user'), u['created_at'])
                )

        # 2. Wallets
        wallets = get_sqlite_rows(SQLITE_AUTH_DB, "wallets")
        if wallets:
            print(f"📤 Migrating {len(wallets)} wallets...")
            for w in wallets:
                cur.execute(
                    "INSERT INTO wallets (id, user_id, address, public_key, encrypted_private_key, created_at) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                    (w['id'], w['user_id'], w['address'], w['public_key'], w['encrypted_private_key'], w['created_at'])
                )

        # 3. Blocks
        blocks = get_sqlite_rows(SQLITE_CHAIN_DB, "blocks")
        if blocks:
            print(f"📤 Migrating {len(blocks)} blocks...")
            for b in blocks:
                cur.execute(
                    "INSERT INTO blocks (height, data) VALUES (%s, %s) ON CONFLICT (height) DO NOTHING",
                    (b['height'], b['data'])
                )

        pg_conn.commit()
        print("🎉 Migration Successful!")

    except Exception as e:
        pg_conn.rollback()
        print(f"❌ Migration Failed: {e}")
    finally:
        cur.close()
        pg_conn.close()

if __name__ == "__main__":
    migrate()
