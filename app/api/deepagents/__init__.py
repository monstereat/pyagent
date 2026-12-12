# 汇总基础、进阶、执行和质量示例的 API 路由。
"""DeepAgents learning demo."""

# 从 `.demo` 导入 `router`。
from .demo import router
# 从 `.advanced` 导入 `router`。
from .advanced import router as advanced_router
# 从 `.extra` 导入 `router`。
from .extra import router as extra_router
# 从 `.quality` 导入 `router`。
from .quality import router as quality_router
# 从 `.patterns` 导入 `router`。
from .patterns import router as patterns_router

# 把该路由器下的接口并入当前路由器。
router.include_router(advanced_router)
# 把该路由器下的接口并入当前路由器。
router.include_router(extra_router)
# 把该路由器下的接口并入当前路由器。
router.include_router(quality_router)
# 把该路由器下的接口并入当前路由器。
router.include_router(patterns_router)

# 将构造列表保存到 `__all__`。
__all__ = ["router"]
