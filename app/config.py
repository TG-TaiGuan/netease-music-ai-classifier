"""配置持久化 (JSON 文件)。

结构与 Node 版 server.js 的 config.json 一致:
{
  "ai": { "baseUrl": "...", "apiKey": "...", "model": "..." },
  "categories": [...]
}
"""
import json
import threading
from pathlib import Path

from .classifier import DEFAULT_CATEGORIES

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"

_DEFAULT = {
    "ai": {
        "baseUrl": "https://open.bigmodel.cn/api/paas/v4",
        "apiKey": "",
        "model": "glm-5.2",
    },
    "categories": list(DEFAULT_CATEGORIES),
}

_lock = threading.Lock()


def load() -> dict:
    """读取配置,文件缺失或损坏时返回默认配置。"""
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        # 合并默认值,保证字段完整
        merged = {
            "ai": {**_DEFAULT["ai"], **(data.get("ai") or {})},
            "categories": data.get("categories") or list(DEFAULT_CATEGORIES),
        }
        return merged
    except Exception:
        return _deepcopy_default()


def save(cfg: dict) -> None:
    """写配置 (合并写入,apiKey 占位符不覆盖)。"""
    with _lock:
        current = load()
        ai = cfg.get("ai") or {}
        # apiKey 为占位符或未提供时不覆盖
        if ai.get("apiKey") in ("***已设置***", None):
            ai.pop("apiKey", None)
        current["ai"] = {**current["ai"], **ai}
        if isinstance(cfg.get("categories"), list):
            current["categories"] = cfg["categories"]
        CONFIG_PATH.write_text(
            json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def public_view() -> dict:
    """返回给前端的视图 (apiKey 脱敏)。"""
    cfg = load()
    return {
        "ai": {
            "baseUrl": cfg["ai"].get("baseUrl", ""),
            "apiKey": "***已设置***" if cfg["ai"].get("apiKey") else "",
            "model": cfg["ai"].get("model", ""),
        },
        "categories": cfg.get("categories", []),
    }


def real_ai_config() -> dict:
    """返回真实 AI 配置 (含明文 apiKey,仅服务端内部用)。"""
    return load()["ai"]


def _deepcopy_default() -> dict:
    return json.loads(json.dumps(_DEFAULT))
