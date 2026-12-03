from fastapi import APIRouter

router = APIRouter(prefix="/api/v1")


@router.get("/health", tags=["system"], summary="健康检查")
def health_check() -> dict[str, str]:
    return {"status": "状态良好！"}

@router.get("/main", tags=["system"], summary="主路由")
def main() -> dict[str, str]:
    return {"message": "欢迎来到 PyAgent！"}