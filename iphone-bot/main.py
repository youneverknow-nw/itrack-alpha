"""
iPhone Arbitrage Bot - Main Entry Point

Usage:
    python main.py --mode bot              # Run Telegram bot
    python main.py --mode scraper          # Run one-time scrape
    python main.py --mode workers          # Start Celery workers
"""

import asyncio
import argparse
from src.utils.logger import setup_logger

logger = setup_logger(__name__)


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="iPhone Arbitrage Bot"
    )
    parser.add_argument(
        "--mode",
        choices=["bot", "scraper", "workers"],
        default="bot",
        help="Run mode"
    )
    
    args = parser.parse_args()
    
    logger.info(f"Starting in {args.mode} mode...")
    
    if args.mode == "bot":
        from bot.main import run_polling
        logger.info("Starting Telegram bot (long polling)...")
        asyncio.run(run_polling())
    
    elif args.mode == "scraper":
        logger.info("Starting one-time scraper...")
        # TODO: Implement
        asyncio.run(scrape_once())
    
    elif args.mode == "workers":
        logger.info("Starting Celery workers...")
        from workers.scraper_task import app as celery_app
        celery_app.worker_main([
            "worker",
            "--loglevel=info",
            "--concurrency=4"
        ])


async def scrape_once() -> None:
    """Run scraper once and exit."""
    from src.scraper.avito_scraper import scrape_and_save
    from config import config

    if not config.AVITO_SEARCH_URL or "..." in config.AVITO_SEARCH_URL:
        logger.error("AVITO_SEARCH_URL не задан в .env")
        return

    saved = await scrape_and_save(config.AVITO_SEARCH_URL)
    logger.info(f"Scrape complete: {saved} new listings saved")


if __name__ == "__main__":
    main()
