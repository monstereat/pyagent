# Pi 的四个练习都从这里接入主应用。
"""在 Swagger 里找到 Pi 分组，先跟着 demo.py 的 prompt 走一遍。"""
from .demo import router  # 主应用只要挂上这个路由，就能接收四种请求。

__all__ = ["router"]  # 其他模块需要使用 Pi 接口时，直接取 router 即可。
