from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI

from app.api.database import router as database_router
from app.api.langchain.lesson.simplelangchain.langchain import router as langchain_router
from app.api.routes import router as api_router
from app.db import dispose_database


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        await dispose_database()

app = FastAPI(
    title="PyAgent API",
    description="PyAgent 后端 API",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(api_router)
app.include_router(database_router)
app.include_router(langchain_router)
