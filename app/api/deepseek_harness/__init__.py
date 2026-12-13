# 这里把本目录的实验接入主应用，实际请求从 demo.py 进入。
"""DeepSeek Harness architecture learning demo."""

# 对外提供本目录的接口，主应用只需要挂载这一个路由器。
from .demo import router

# 明确这个包只对外公开 router，其他实现留在模块内部。
__all__ = ["router"]
