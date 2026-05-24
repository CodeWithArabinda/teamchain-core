import sqlite3
import asyncio
import os
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy import insert
from database.base import Base
from auth.models import User, Wallet, MarketplaceListing, Block, CommitLog

# Configuration
SQLITE_AUTH_DB = "data/auth/auth.db"
SQLITE_CHAIN_DB = "data/node/chain.db"
POSTGRES_URL = os.getenv("DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/teamchain")

engine = create_async_engine(POSTGRES_URL)
AsyncSessionLocal = async_sessionmaker(bind=engine, class_=AsyncSession)

def get_sqlite_rows(db_path, table_name):
    if not os.path.exists(db_path):
        print(f"⚠️ SQLite DB not found: {db_path}")
        return []
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    try:
        cursor.execute(f"SELECT * FROM {table_name}")
        rows = [dict(row) for row in cursor.fetchall()]
        return rows
    except sqlite3.OperationalError as e:
        print(f"⚠️ Error reading table {table_name} from {db_path}: {e}")
        return []
    finally:
        conn.close()

async def migrate_table(session, model, rows, label):
    if not rows:
        print(f"ℹ️ No rows found for {label}")
        return
    print(f"📤 Migrating {len(rows)} rows to {label}...")
    # Use bulk insert for efficiency
    await session.execute(insert(model), rows)
    print(f"✅ Migrated {label}")

async def main():
    print("🚀 Starting TeamChain Migration: SQLite -> PostgreSQL")
    
    # Create tables in Postgres
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    
    async with AsyncSessionLocal() as session:
        # 1. Users
        users = get_sqlite_rows(SQLITE_AUTH_DB, "users")
        await migrate_table(session, User, users, "users")
        
        # 2. Wallets
        wallets = get_sqlite_rows(SQLITE_AUTH_DB, "wallets")
        await migrate_table(session, Wallet, wallets, "wallets")
        
        # 3. Marketplace
        listings = get_sqlite_rows(SQLITE_AUTH_DB, "marketplace_listings")
        await migrate_table(session, MarketplaceListing, listings, "marketplace_listings")
        
        # 4. Blocks
        blocks = get_sqlite_rows(SQLITE_CHAIN_DB, "blocks")
        await migrate_table(session, Block, blocks, "blocks")
        
        # 5. Commit Log
        commit_log = get_sqlite_rows(SQLITE_CHAIN_DB, "commit_log")
        await migrate_table(session, CommitLog, commit_log, "commit_log")
        
        await session.commit()

    print("🎉 Migration Complete!")
    await engine.dispose()

if __name__ == "__main__":
    asyncio.run(main())
