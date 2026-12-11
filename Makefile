.PHONY: dev

dev:
	./.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 6660 --reload --reload-dir app
