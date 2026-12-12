"""DeepAgents learning demo."""

from .demo import router
from .advanced import router as advanced_router
from .extra import router as extra_router
from .quality import router as quality_router
from .patterns import router as patterns_router

router.include_router(advanced_router)
router.include_router(extra_router)
router.include_router(quality_router)
router.include_router(patterns_router)

__all__ = ["router"]
