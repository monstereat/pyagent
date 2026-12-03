from fastapi import FastAPI

from app.api.routes import router as api_router

app = FastAPI(
    title="PyAgent API",
    description="PyAgent 后端 API",
    version="0.1.0",
)

app.include_router(api_router)
