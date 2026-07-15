"""
Celery tasks for background scraping, baseline calculation and alerting.

The three tasks form the automation loop:
    scrape_avito_listings  -> pull fresh listings into the DB
    calculate_baselines    -> recompute market baselines from stored listings
    send_telegram_alerts   -> notify subscribers about profitable listings

They are scheduled periodically via Celery beat (see `beat_schedule` below).
"""

import asyncio
import html

from celery import Celery

from config import config
from src.utils.logger import setup_logger
from src.database.connection import get_db_connection, DatabaseConnection
from src.database import queries
from src.scraper.avito_scraper import scrape_and_save
from src.analytics.baseline import calculate_median_baseline, remove_outliers
from src.analytics.margin_calculator import filter_profitable_listings
from bot.templates.messages import PROFITABLE_LISTING

logger = setup_logger(__name__)

# Initialize Celery
app = Celery(
    'iphone_bot_workers',
    broker=config.CELERY_BROKER_URL,
    backend=config.CELERY_BROKER_URL
)

# Periodic schedule (Celery beat). Schedule values are in seconds.
app.conf.beat_schedule = {
    "scrape-every-30-min": {
        "task": "workers.scraper_task.scrape_avito_listings",
        "schedule": 30 * 60,
        "args": (config.AVITO_SEARCH_URL,),
    },
    "recalculate-baselines-hourly": {
        "task": "workers.scraper_task.calculate_baselines",
        "schedule": config.BASELINE_UPDATE_INTERVAL,
    },
    "send-alerts-every-15-min": {
        "task": "workers.scraper_task.send_telegram_alerts",
        "schedule": 15 * 60,
    },
}
app.conf.timezone = "UTC"


def _rub(amount: float) -> str:
    return f"{amount:,.0f} ₽".replace(",", " ")


@app.task(bind=True, max_retries=3)
def scrape_avito_listings(self, search_url: str) -> dict:
    """
    Periodic task to scrape Avito listings and store them.

    Args:
        search_url: Avito search URL

    Returns:
        Task result dict with the number of new listings saved.
    """
    logger.info(f"Starting scrape task for: {search_url}")

    if not search_url or "..." in search_url:
        logger.warning("AVITO_SEARCH_URL not configured; skipping scrape.")
        return {"status": "skipped", "count": 0}

    try:
        saved = asyncio.run(scrape_and_save(search_url))
        return {"status": "success", "count": saved}
    except Exception as exc:  # noqa: BLE001
        logger.error(f"Scrape task failed: {exc}")
        # Retry with a fixed backoff.
        raise self.retry(exc=exc, countdown=60 * 2)


@app.task
def calculate_baselines() -> dict:
    """
    Recalculate price baselines from stored listings.

    For each (model, capacity) group, outliers are removed and the median
    price is used as the baseline, then upserted into `price_baselines`.

    Returns:
        Task result with the number of baselines updated.
    """
    logger.info("Calculating price baselines...")

    conn = get_db_connection()
    updated = 0
    try:
        queries.create_tables(conn)
        for group in queries.get_prices_by_group(conn):
            prices = [p for p in group["prices"] if p is not None]
            baseline = calculate_median_baseline(remove_outliers(prices))
            if baseline is None:
                continue
            queries.upsert_baseline(
                conn,
                model=group["model"],
                capacity=group["capacity"],
                baseline_price=baseline,
                sample_size=len(prices),
            )
            updated += 1
    finally:
        DatabaseConnection.return_connection(conn)

    logger.info(f"Baselines updated: {updated}")
    return {"status": "success", "updated": updated}


@app.task
def send_telegram_alerts() -> dict:
    """
    Send alerts for profitable, not-yet-alerted listings to all subscribers.

    Returns:
        Task result with counts of profitable listings and alerts sent.
    """
    logger.info("Checking for profitable listings...")

    conn = get_db_connection()
    try:
        queries.create_tables(conn)
        listings = queries.get_unalerted_listings(conn)
        baselines = queries.get_all_baselines(conn)
        subscribers = queries.get_subscribers(conn)

        profitable = filter_profitable_listings(
            listings, baselines, config.MIN_PROFIT_MARGIN
        )

        if not profitable:
            logger.info("No new profitable listings.")
            return {"status": "success", "profitable": 0, "alerts_sent": 0}

        alerts_sent = 0
        if subscribers:
            alerts_sent = asyncio.run(_broadcast(profitable, subscribers))

        # Record margins and mark as alerted so each listing is evaluated once.
        for l in profitable:
            queries.update_listing_margin(
                conn, l["id"], l["baseline_price"], l["profit_margin"]
            )
            queries.mark_alerted(conn, l["id"])

        return {
            "status": "success",
            "profitable": len(profitable),
            "alerts_sent": alerts_sent,
        }
    finally:
        DatabaseConnection.return_connection(conn)


async def _broadcast(profitable: list[dict], subscribers: list[int]) -> int:
    """Send each profitable listing to every subscriber. Returns message count."""
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode

    bot = Bot(
        token=config.TELEGRAM_BOT_TOKEN,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML,
            link_preview_is_disabled=True,
        ),
    )
    sent = 0
    try:
        for chat_id in subscribers:
            for l in profitable:
                text = PROFITABLE_LISTING.format(
                    model=l.get("model"),
                    capacity=l.get("capacity"),
                    price=_rub(l["price"]),
                    margin=f"{l['profit_margin']:.1f}%",
                    profit=_rub(l["absolute_profit"]),
                    url=html.escape(l.get("listing_url") or "", quote=True),
                )
                try:
                    await bot.send_message(chat_id, text)
                    sent += 1
                except Exception as exc:  # noqa: BLE001
                    logger.error(f"Failed to alert {chat_id}: {exc}")
    finally:
        await bot.session.close()
    return sent
