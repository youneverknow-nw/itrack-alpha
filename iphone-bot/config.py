"""
Configuration module for iPhone Arbitrage Bot.
Loads environment variables and provides centralized config access.
"""

import os
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()


class Config:
    """Base configuration class."""

    # Database
    DB_HOST = os.getenv("DB_HOST", "localhost")
    DB_PORT = int(os.getenv("DB_PORT", 5432))
    DB_NAME = os.getenv("DB_NAME", "iphone_bot")
    DB_USER = os.getenv("DB_USER", "postgres")
    DB_PASSWORD = os.getenv("DB_PASSWORD", "")

    # Telegram
    TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_API_KEY = os.getenv("TELEGRAM_API_KEY", "")

    # Scraper
    AVITO_SEARCH_URL = os.getenv("AVITO_SEARCH_URL", "")
    SCRAPER_TIMEOUT = int(os.getenv("SCRAPER_TIMEOUT", 30))
    SCRAPER_USER_AGENT = os.getenv(
        "SCRAPER_USER_AGENT",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"
    )

    # Analytics
    MIN_PROFIT_MARGIN = float(os.getenv("MIN_PROFIT_MARGIN", 15.0))
    BASELINE_UPDATE_INTERVAL = int(os.getenv("BASELINE_UPDATE_INTERVAL", 3600))

    # Redis + Celery
    REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
    REDIS_PORT = int(os.getenv("REDIS_PORT", 6379))
    CELERY_BROKER_URL = os.getenv(
        "CELERY_BROKER_URL",
        f"redis://{REDIS_HOST}:{REDIS_PORT}/0"
    )

    # Logging
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
    LOG_FILE = os.getenv("LOG_FILE", "logs/bot.log")

    # Environment
    ENVIRONMENT = os.getenv("ENVIRONMENT", "development")
    DEBUG = os.getenv("DEBUG", "true").lower() == "true"

    @classmethod
    def get_db_connection_string(cls) -> str:
        """Generate PostgreSQL connection string."""
        return (
            f"postgresql://{cls.DB_USER}:{cls.DB_PASSWORD}@"
            f"{cls.DB_HOST}:{cls.DB_PORT}/{cls.DB_NAME}"
        )


# Export config instance
config = Config()
