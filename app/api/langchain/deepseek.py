"""Shared DeepSeek model configuration for LangChain examples."""

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model


PROJECT_ROOT = Path(__file__).resolve().parents[3]


@lru_cache(maxsize=4)
def get_deepseek_model(temperature: float = 0, http_client=None):
    """Return a cached DeepSeek chat model configured from the project .env."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise RuntimeError("缺少 DEEPSEEK_API_KEY 环境变量，请在项目根目录 .env 中配置")

    model_name = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
    model_kwargs = {
        "model": f"deepseek:{model_name}",
        "api_key": api_key,
        "temperature": temperature,
    }
    base_url = os.getenv("DEEPSEEK_BASE_URL")
    if base_url:
        model_kwargs["base_url"] = base_url
    if http_client is not None:
        model_kwargs["http_client"] = http_client

    return init_chat_model(**model_kwargs)
