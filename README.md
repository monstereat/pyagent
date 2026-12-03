# PyAgent API

基于 FastAPI 的 Python API 起步项目，Swagger UI 已由 FastAPI 自动提供。

## AI 框架

- `langchain`：模型与工具调用的开发接口。
- `langgraph`：状态化图工作流运行时。
- `deepagents`：基于 LangChain 和 LangGraph 的 Agent harness。

安装 `requirements.txt` 后即可导入这些框架。当前未配置模型 API 密钥；实际调用时需按选定的模型供应商配置凭证。

## 环境准备

建议使用 Python 3.11 或更高版本。

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Windows PowerShell 激活虚拟环境：

```powershell
.venv\Scripts\Activate.ps1
```

## 启动

```bash
uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload
```

服务启动后：

- Swagger UI：<http://127.0.0.1:6660/docs>
- ReDoc：<http://127.0.0.1:6660/redoc>
- OpenAPI JSON：<http://127.0.0.1:6660/openapi.json>

## 示例接口

- `GET /api/v1/health`：返回服务健康状态。

## 语法验证

```bash
python -m compileall -q app
```
