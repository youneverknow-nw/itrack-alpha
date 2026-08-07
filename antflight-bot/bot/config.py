"""Конфиг из .env. Единственное место, где читаются переменные окружения."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    bot_token: str
    db_path: Path = Path("/data/antflight.db")
    log_level: str = "INFO"

    # Проверка присутствия вида рядом с точкой. Выключено по умолчанию:
    # запросы медленные, а без них бот полностью рабочий.
    gbif_enabled: bool = False

    # Мост в Home Assistant. При false bot/services/mqtt.py не импортируется.
    mqtt_enabled: bool = False
    mqtt_host: str = ""
    mqtt_port: int = 1883
    mqtt_user: str = ""
    mqtt_password: str = ""

    species_path: Path = PROJECT_ROOT / "bot" / "data" / "species.yaml"

    @property
    def mqtt_ready(self) -> bool:
        return self.mqtt_enabled and bool(self.mqtt_host)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
