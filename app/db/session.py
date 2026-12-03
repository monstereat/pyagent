from collections.abc import AsyncIterator
from os import getenv
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def _get_database() -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    global _engine, _session_factory

    if _engine is None or _session_factory is None:
        load_dotenv(_PROJECT_ROOT / ".env", override=False)
        provider = getenv("RELATIONAL_DB_PROVIDER", "postgres").strip().lower()
        if provider != "postgres":
            raise RuntimeError("PyAgent currently supports the RAG PostgreSQL provider")

        database_url = getenv("POSTGRES_URL")
        if not database_url:
            raise RuntimeError("POSTGRES_URL is required to connect to the RAG database")

        url = make_url(database_url)
        if url.drivername in {"postgres", "postgresql"}:
            url = url.set(drivername="postgresql+asyncpg")
        elif url.drivername != "postgresql+asyncpg":
            raise RuntimeError("POSTGRES_URL must use a PostgreSQL URL")

        _engine = create_async_engine(url, pool_pre_ping=True)
        _session_factory = async_sessionmaker(
            _engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

    return _engine, _session_factory


async def get_db_session() -> AsyncIterator[AsyncSession]:
    _, session_factory = _get_database()
    async with session_factory() as session:
        yield session


async def check_database_connection() -> None:
    engine, _ = _get_database()
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def dispose_database() -> None:
    global _engine, _session_factory

    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None
