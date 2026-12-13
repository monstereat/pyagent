# 这里把本目录的实验接入主应用，实际请求从 demo.py 进入。
"""DeepAgents learning demo."""

# 用基础示例的路由作为总入口，其他示例共用它的路径前缀。
from .demo import router
# 引入需要保存进度和等待审批的接口。
from .advanced import router as advanced_router
# 引入命令执行和远程任务示例。
from .extra import router as extra_router
# 引入验收、工具配置和历史压缩实验。
from .quality import router as quality_router
# 引入跨会话共享与子任务回写实验。
from .patterns import router as patterns_router

# 周报、权限、后台管理和缓存都可以在本机独立实验。
from . import background, cache, complete, permissions

# 将开始和恢复放在同一个 DeepAgents 分组。
router.include_router(advanced_router)
# 让 Swagger 可以单独测试命令和后台任务。
router.include_router(extra_router)
# 让验收和压缩实验沿用主路由前缀。
router.include_router(quality_router)
# 接入最后两个状态实验。
router.include_router(patterns_router)

# 统一挂在 /api/v1/deepagents 下，避免学习时切换分组。
router.include_router(permissions.router)
router.include_router(complete.router)
router.include_router(background.router)
router.include_router(cache.router)

# 明确这个包只对外公开 router，其他实现留在模块内部。
__all__ = ["router"]
