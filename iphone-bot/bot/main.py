"""
Telegram bot main module (aiogram 3.x).

Local development runs in long-polling mode (no public URL required).
The FastAPI app is kept for health checks and as a future webhook entrypoint.
"""

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from config import config
from src.utils.logger import setup_logger
from bot.handlers.callbacks import router

logger = setup_logger(__name__)

# aiogram dispatcher with our command router wired in.
dp = Dispatcher()
dp.include_router(router)

# FastAPI app is optional: only needed for the health check / webhook
# deployment path. Local development uses long polling and does not need it.
try:
    from fastapi import FastAPI

    app = FastAPI(title="iPhone Arbitrage Bot")

    @app.get("/")
    async def health_check():
        """Health check endpoint."""
        return {"status": "ok", "bot": "running"}
except ImportError:  # pragma: no cover - FastAPI not installed in local dev
    app = None


async def run_polling() -> None:
    """Run the bot in long-polling mode (local development)."""
    token = config.TELEGRAM_BOT_TOKEN
    if not token or token == "your_token_here":
        raise SystemExit(
            "TELEGRAM_BOT_TOKEN не задан в .env — получите токен у @BotFather "
            "и впишите его в iphone-bot/.env"
        )

    bot = Bot(
        token=token,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML,
            link_preview_is_disabled=True,
        ),
    )
    logger.info("Starting Telegram bot (long polling)...")
    await bot.delete_webhook(drop_pending_updates=True)
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
