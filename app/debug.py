from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
import json
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

_SENSITIVE_KEY_PARTS = (
    "apikey",
    "token",
    "secret",
    "password",
    "authorization",
    "credential",
)
_FORMAT_PLACEHOLDER = re.compile(
    r"%(?:\([^)]+\))?[-+#0 ]*(?:\d+|\*)?(?:\.(?:\d+|\*))?[diouxXeEfFgGcrsa]"
)


class DebugStop(RuntimeError):
    """Raised when log() is asked to stop the current execution path."""


def _get_fields(value: object) -> Mapping[Any, Any]:
    if isinstance(value, Mapping):
        return value

    model_dump = getattr(value, "model_dump", None)
    # 传入模型类本身时 model_dump 是未绑定函数，直接调用会缺 self，这里跳过。
    if callable(model_dump) and not isinstance(value, type):
        fields = model_dump()
        if isinstance(fields, Mapping):
            return fields

    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)

    try:
        return vars(value)
    except TypeError as exc:
        raise TypeError("log() expects a mapping or an object with attributes") from exc


def _normalize_key(key: Any) -> str:
    """将对象名或符号形式的 stop 键归一化为标准字段名。"""
    if isinstance(key, str):
        return key

    name = getattr(key, "__name__", None)
    if isinstance(name, str) and name.rsplit(".", 1)[-1] == "stop":
        return "stop"

    return str(key)


def _is_sensitive(key: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", key.casefold())
    return any(part in normalized for part in _SENSITIVE_KEY_PARTS)


def _safe_value(key: str, value: Any) -> Any:
    if _is_sensitive(key):
        return "<redacted>"

    if isinstance(value, Mapping):
        return {
            str(child_key): _safe_value(str(child_key), child_value)
            for child_key, child_value in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [_safe_value(key, item) for item in value]

    if is_dataclass(value) and not isinstance(value, type):
        return _safe_value(key, asdict(value))

    model_dump = getattr(value, "model_dump", None)
    # 与 _get_fields 相同：模型类本身没有绑定的 model_dump，跳过避免缺 self 报错。
    if callable(model_dump) and not isinstance(value, type):
        fields = model_dump()
        if isinstance(fields, Mapping):
            return _safe_value(key, fields)

    if isinstance(value, (str, int, float, bool, type(None))):
        return value

    return f"<{type(value).__name__}>"


def log(value: object, *, stop: bool = False) -> None:
    """Log object fields at WARNING level; stop when the stop field or flag is True."""
    fields = _get_fields(value)
    should_stop = stop is True
    has_stop_field = False

    for key, field_value in fields.items():
        template = _normalize_key(key)
        if template == "stop":
            has_stop_field = True
            if field_value is True:
                should_stop = True

        placeholders = _FORMAT_PLACEHOLDER.findall(template)
        safe_value = _safe_value(template, field_value)

        if not placeholders:
            # 字典/列表序列化成缩进 JSON 输出，比单行 repr 易读。
            if isinstance(safe_value, (dict, list)):
                logger.warning("%s=%s", template, json.dumps(safe_value, ensure_ascii=False, indent=2))
            else:
                logger.warning("%s=%r", template, safe_value)
            continue

        if _is_sensitive(template):
            if isinstance(field_value, Mapping):
                args = ({str(name): "<redacted>" for name in field_value},)
            elif isinstance(field_value, (list, tuple)) and len(placeholders) > 1:
                args = tuple("<redacted>" for _ in field_value)
            else:
                args = ("<redacted>",)
        elif isinstance(safe_value, Mapping):
            args = (safe_value,)
        elif isinstance(safe_value, (list, tuple)) and len(placeholders) > 1:
            args = tuple(safe_value)
        else:
            args = (safe_value,)

        logger.warning(template, *args)

    if stop is True and not has_stop_field:
        logger.warning("stop=%r", True)

    if should_stop:
        raise DebugStop("调试日志请求停止后续执行")
