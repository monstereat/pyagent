# PyAgent API

基于 FastAPI 的 Python API 起步项目，Swagger UI 已由 FastAPI 自动提供。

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
uvicorn app.main:app --reload
```

服务启动后：

- Swagger UI：<http://127.0.0.1:8000/docs>
- ReDoc：<http://127.0.0.1:8000/redoc>
- OpenAPI JSON：<http://127.0.0.1:8000/openapi.json>

## 示例接口

- `GET /api/v1/health`：返回服务健康状态。

## 语法验证

```bash
python -m compileall -q app
```
