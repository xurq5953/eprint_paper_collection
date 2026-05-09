from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values, load_dotenv, set_key

from .paths import DEFAULT_VAULT, LOCAL_DIR, ensure_local_state


ENV_PATH = LOCAL_DIR / ".env"
DEFAULT_AI_BASE_URL = "https://api.deepseek.com"
DEFAULT_AI_MODEL = "deepseek-v4-flash"
AI_MODEL_OPTIONS = ("deepseek-v4-flash", "deepseek-v4-pro")
AI_MODEL_ALIASES = {
    "DeepSeek-V4-Flash": "deepseek-v4-flash",
    "DeepSeek-V4-Pro": "deepseek-v4-pro",
}
DEFAULT_AI_BATCH_SIZE = 10
DEFAULT_AI_TIMEOUT_SECONDS = 240
DEFAULT_AI_PREFILTER_ENABLED = True
DEFAULT_AI_MAX_PAPERS = 80
DEFAULT_AI_ABSTRACT_MAX_CHARS = 900
DEFAULT_AI_FULL_SCAN = False


@dataclass(frozen=True)
class AppSettings:
    zotero_library_type: str = "user"
    zotero_library_id: str = ""
    zotero_api_key: str = ""
    ai_base_url: str = DEFAULT_AI_BASE_URL
    ai_api_key: str = ""
    ai_model: str = DEFAULT_AI_MODEL
    ai_batch_size: int = DEFAULT_AI_BATCH_SIZE
    ai_timeout_seconds: int = DEFAULT_AI_TIMEOUT_SECONDS
    ai_prefilter_enabled: bool = DEFAULT_AI_PREFILTER_ENABLED
    ai_max_papers: int = DEFAULT_AI_MAX_PAPERS
    ai_abstract_max_chars: int = DEFAULT_AI_ABSTRACT_MAX_CHARS
    ai_full_scan: bool = DEFAULT_AI_FULL_SCAN
    obsidian_vault: str = str(DEFAULT_VAULT)


def _value(config: dict[str, str | None], key: str, default: str = "") -> str:
    return str(os.getenv(key) or config.get(key) or default).strip()


def _int_value(config: dict[str, str | None], key: str, default: int) -> int:
    try:
        return int(_value(config, key, str(default)))
    except ValueError:
        return default


def _bool_value(config: dict[str, str | None], key: str, default: bool) -> bool:
    value = _value(config, key, "true" if default else "false").lower()
    return value in {"1", "true", "yes", "y", "on"}


def normalize_ai_model(model: str) -> str:
    model = str(model or "").strip()
    model = AI_MODEL_ALIASES.get(model, model)
    return model if model in AI_MODEL_OPTIONS else DEFAULT_AI_MODEL


def load_settings(env_path: Path = ENV_PATH) -> AppSettings:
    ensure_local_state()
    load_dotenv(env_path)
    config = dotenv_values(env_path) if env_path.exists() else {}
    return AppSettings(
        zotero_library_type=_value(config, "ZOTERO_LIBRARY_TYPE", "user").lower(),
        zotero_library_id=_value(config, "ZOTERO_LIBRARY_ID"),
        zotero_api_key=_value(config, "ZOTERO_API_KEY"),
        ai_base_url=_value(config, "AI_BASE_URL", DEFAULT_AI_BASE_URL),
        ai_api_key=_value(config, "AI_API_KEY"),
        ai_model=normalize_ai_model(_value(config, "AI_MODEL", DEFAULT_AI_MODEL)),
        ai_batch_size=max(1, _int_value(config, "AI_BATCH_SIZE", DEFAULT_AI_BATCH_SIZE)),
        ai_timeout_seconds=max(30, _int_value(config, "AI_TIMEOUT_SECONDS", DEFAULT_AI_TIMEOUT_SECONDS)),
        ai_prefilter_enabled=_bool_value(config, "AI_PREFILTER_ENABLED", DEFAULT_AI_PREFILTER_ENABLED),
        ai_max_papers=max(1, _int_value(config, "AI_MAX_PAPERS", DEFAULT_AI_MAX_PAPERS)),
        ai_abstract_max_chars=max(200, _int_value(config, "AI_ABSTRACT_MAX_CHARS", DEFAULT_AI_ABSTRACT_MAX_CHARS)),
        ai_full_scan=_bool_value(config, "AI_FULL_SCAN", DEFAULT_AI_FULL_SCAN),
        obsidian_vault=_value(config, "OBSIDIAN_VAULT", str(DEFAULT_VAULT)),
    )


def save_settings(settings: AppSettings, env_path: Path = ENV_PATH) -> None:
    ensure_local_state()
    env_path.touch(exist_ok=True)
    values = {
        "ZOTERO_LIBRARY_TYPE": settings.zotero_library_type,
        "ZOTERO_LIBRARY_ID": settings.zotero_library_id,
        "ZOTERO_API_KEY": settings.zotero_api_key,
        "AI_BASE_URL": settings.ai_base_url.rstrip("/"),
        "AI_API_KEY": settings.ai_api_key,
        "AI_MODEL": normalize_ai_model(settings.ai_model),
        "AI_BATCH_SIZE": str(max(1, settings.ai_batch_size)),
        "AI_TIMEOUT_SECONDS": str(max(30, settings.ai_timeout_seconds)),
        "AI_PREFILTER_ENABLED": "true" if settings.ai_prefilter_enabled else "false",
        "AI_MAX_PAPERS": str(max(1, settings.ai_max_papers)),
        "AI_ABSTRACT_MAX_CHARS": str(max(200, settings.ai_abstract_max_chars)),
        "AI_FULL_SCAN": "true" if settings.ai_full_scan else "false",
        "OBSIDIAN_VAULT": settings.obsidian_vault,
    }
    for key, value in values.items():
        set_key(str(env_path), key, value)
        os.environ[key] = value


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return value[:4] + "*" * (len(value) - 8) + value[-4:]
