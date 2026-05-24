"""
PostgreSQL implementation of BlockStorage with atomic commit safety.
Wraps async logic for synchronous Node compatibility.
"""

import logging
import asyncio
from typing import Iterable, Optional, List
from sqlalchemy import select, delete, update, func, create_engine, text
from sqlalchemy.orm import sessionmaker

from teamchain_shared.schemas.block import Block
from teamchain_shared.schemas.block_encoding import encode_block
from teamchain_shared.schemas.block_decoding import decode_block
from storage.interface import BlockStorage
from auth.models import Block as PostgresBlock, CommitLog as PostgresCommitLog

logger = logging.getLogger(__name__)

class PostgresBlockStorage(BlockStorage):
    """
    PostgreSQL implementation of BlockStorage.
    Synchronous implementation for compatibility with existing Node architecture.
    """

    def __init__(self, db_url: str):
        # Use sync engine for synchronous Node
        sync_url = db_url.replace("asyncpg", "psycopg2")
        self.engine = create_engine(sync_url, pool_pre_ping=True)
        self.SessionLocal = sessionmaker(bind=self.engine)
        self._init_schema()

    def _init_schema(self):
        """Ensure tables exist (though normally handled by Alembic/Migration script)"""
        from database.base import Base
        Base.metadata.create_all(self.engine)

    def begin_commit(self, block: Block) -> None:
        data = encode_block(block)
        with self.SessionLocal() as session:
            # PostgreSQL upsert using raw SQL for simplicity in sync mode
            # or we can use session.merge()
            log_entry = session.query(PostgresCommitLog).filter_by(height=block.header.height).first()
            if log_entry:
                log_entry.data = data
                log_entry.status = 'pending'
            else:
                log_entry = PostgresCommitLog(height=block.header.height, data=data, status='pending')
                session.add(log_entry)
            session.commit()

    def finalize_commit(self, height: int) -> None:
        with self.SessionLocal() as session:
            log_entry = session.query(PostgresCommitLog).filter_by(height=height, status='pending').first()
            if log_entry:
                block_entry = session.query(PostgresBlock).filter_by(height=height).first()
                if block_entry:
                    block_entry.data = log_entry.data
                else:
                    block_entry = PostgresBlock(height=height, data=log_entry.data)
                    session.add(block_entry)
                
                log_entry.status = 'committed'
                session.commit()

    def rollback_commit(self, height: int) -> None:
        with self.SessionLocal() as session:
            session.query(PostgresCommitLog).filter_by(height=height, status='pending').delete()
            session.commit()

    def recover_pending(self) -> List[Block]:
        with self.SessionLocal() as session:
            entries = session.query(PostgresCommitLog).filter_by(status='pending').order_by(PostgresCommitLog.height.asc()).all()
            pending = []
            for entry in entries:
                try:
                    pending.append(decode_block(entry.data))
                except Exception as e:
                    logger.warning(f"Corrupt pending block at {entry.height}: {e}")
            return pending

    def cleanup_committed(self) -> None:
        with self.SessionLocal() as session:
            session.query(PostgresCommitLog).filter_by(status='committed').delete()
            session.commit()

    def put_block(self, block: Block) -> None:
        data = encode_block(block)
        with self.SessionLocal() as session:
            block_entry = session.query(PostgresBlock).filter_by(height=block.header.height).first()
            if block_entry:
                block_entry.data = data
            else:
                block_entry = PostgresBlock(height=block.header.height, data=data)
                session.add(block_entry)
            session.commit()

    def get_block_by_height(self, height: int) -> Optional[Block]:
        with self.SessionLocal() as session:
            entry = session.query(PostgresBlock).filter_by(height=height).first()
            return decode_block(entry.data) if entry else None

    def get_all_blocks(self) -> Iterable[Block]:
        with self.SessionLocal() as session:
            # Use yield_per for memory efficiency
            for entry in session.query(PostgresBlock).order_by(PostgresBlock.height.asc()).yield_per(100):
                yield decode_block(entry.data)

    def highest_block_height(self) -> int:
        with self.SessionLocal() as session:
            res = session.query(func.max(PostgresBlock.height)).scalar()
            return res if res is not None else -1

    def close(self) -> None:
        self.engine.dispose()

    # Reorg support implemented synchronously
    def commit_reorg(self, rollback_above: int, new_block_heights: list) -> None:
        with self.SessionLocal() as session:
            try:
                # 1. Rollback
                session.query(PostgresBlock).filter(PostgresBlock.height > rollback_above).delete()
                session.query(PostgresCommitLog).filter(PostgresCommitLog.height > rollback_above, PostgresCommitLog.status != 'pending').delete()
                
                # 2. Finalize
                for h in new_block_heights:
                    log_entry = session.query(PostgresCommitLog).filter_by(height=h, status='pending').first()
                    if not log_entry:
                        raise RuntimeError(f"No pending WAL entry for {h}")
                    
                    block_entry = PostgresBlock(height=h, data=log_entry.data)
                    session.add(block_entry)
                    log_entry.status = 'committed'
                
                session.commit()
            except Exception:
                session.rollback()
                raise
