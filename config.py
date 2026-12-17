"""Конфигурация Telegram-бота и локальной LLM."""
import os
from pathlib import Path
from typing import Any

BOT_DIR = Path(__file__).resolve().parent


def load_env():
    env = dict(os.environ)

    paths = [
        BOT_DIR / ".env",
        Path.home() / ".qwen-bot" / ".env",
        Path("/etc/qwen-bot/.env"),
    ]

    for path in paths:
        if not path.is_file():
            continue

        try:
            for raw_line in path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()

                if not line or line.startswith("#") or "=" not in line:
                    continue

                key, value = line.split("=", 1)
                env.setdefault(key.strip(), value.strip().strip("\"'"))

        except OSError:
            continue

    return env


def get_config() -> dict[str, Any]:
    env = load_env()
    raw_max_tokens = int(env.get("LLM_MAX_TOKENS", "0"))

    return {
        "telegram": {
            "bot_token": env.get("TELEGRAM_BOT_TOKEN", ""),
        },
        "llm": {
            "base_url": env.get(
                "LLM_BASE_URL", "http://127.0.0.1:8080"
            ).rstrip("/"),
            "model": env.get("LLM_MODEL", "qwen3.5-9b"),
            "context_size": int(env.get("CTX_SIZE", "32768")),
            "max_tokens": raw_max_tokens if raw_max_tokens > 0 else None,
            "temperature": float(env.get("LLM_TEMPERATURE", "0.7")),
            "top_p": float(env.get("LLM_TOP_P", "0.9")),
        },
        "logging": {
            "file": env.get(
                "LOG_FILE", str(BOT_DIR / "logs" / "bot.log")
            ),
            "level": env.get("LOG_LEVEL", "INFO").upper(),
        },
    }


def get_telegram_config():
    return get_config()["telegram"]


def get_llm_config():
    return get_config()["llm"]


def check_config():
    cfg = get_config()
    issues = []

    if not cfg["telegram"]["bot_token"]:
        issues.append("TELEGRAM_BOT_TOKEN не задан")

    if not cfg["llm"]["base_url"]:
        issues.append("LLM_BASE_URL не задан")

    if not cfg["llm"]["model"]:
        issues.append("LLM_MODEL не задан")

    return {
        "config": cfg,
        "issues": issues,
        "valid": not issues,
    }


_config = get_config()


def get_config_cached():
    return _config
