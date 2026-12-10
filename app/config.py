"""Настройки приложения: читаются из .env один раз на процесс."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


@dataclass(slots=True)
class Settings:
    """Единый объект настроек, доступный всему приложению."""

    app_title: str = os.getenv("APP_TITLE", "Электив.ИВИТШ")
    db_path: Path = BASE_DIR / os.getenv("DB_PATH", "app.sqlite3")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "admin")
    secret_key: str = os.getenv("SECRET_KEY", "dev-secret-change-me")
    cookie_secure: str = os.getenv("COOKIE_SECURE", "auto")
    max_choices: int = int(os.getenv("MAX_CHOICES", "1"))
    default_capacity: int = int(os.getenv("DEFAULT_CAPACITY", "20"))
    default_min_capacity: int = int(os.getenv("DEFAULT_MIN_CAPACITY", "0"))
    academic_year_start_month: int = int(os.getenv("ACADEMIC_YEAR_START_MONTH", "9"))
    openrouter_key: str = os.getenv("OPENROUTER_API_KEY", "")
    openrouter_url: str = os.getenv("OPENROUTER_URL", "https://openrouter.ai/api/v1")
    openrouter_model: str = os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini")
    ai_timeout: float = float(os.getenv("AI_TIMEOUT", "45"))
    ai_max_tokens: int = int(os.getenv("AI_MAX_TOKENS", "4000"))
    ai_temperature: float = float(os.getenv("AI_TEMPERATURE", "0.2"))
    moodle_url: str = os.getenv("MOODLE_URL", "https://sdo.kosgos.ru").rstrip("/")
    moodle_service: str = os.getenv("MOODLE_SERVICE", "moodle_mobile_app")
    moodle_timeout: float = float(os.getenv("MOODLE_TIMEOUT", "15"))
    moodle_admin_token: str = os.getenv("MOODLE_ADMIN_TOKEN", "")
    moodle_required: bool = os.getenv("MOODLE_REQUIRED", "true").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    moodle_strict_group: bool = os.getenv("MOODLE_STRICT_GROUP", "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    log_level: str = os.getenv("LOG_LEVEL", "INFO")

    @property
    def ai_enabled(self) -> bool:
        """ИИ-разбор включается только при наличии ключа OpenRouter."""
        return bool(self.openrouter_key.strip())


settings = Settings()
