from fastapi import APIRouter, HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.db import check_database_connection

router = APIRouter(prefix="/api/v1/database", tags=["database"])


@router.get("/health", summary="检查 RAG PostgreSQL 连接")
async def database_health() -> dict[str, str]:
    try:
        await check_database_connection()
    except (OSError, RuntimeError, SQLAlchemyError) as exc:
        raise HTTPException(
            status_code=503,
            detail="RAG PostgreSQL is unavailable",
        ) from exc

    return {"provider": "postgres", "status": "connected"}
