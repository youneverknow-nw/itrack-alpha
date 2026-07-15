"""
Telegram bot command handlers (aiogram 3.x Router).

Handlers connect to the PostgreSQL storage set up in the database stage:
/search computes a market baseline from stored listings and surfaces the
ones priced below it by at least the configured profit margin.
"""

import asyncio
import html

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from config import config
from src.utils.logger import setup_logger
from src.database.connection import get_db_connection, DatabaseConnection
from src.database.queries import (
    get_listings_by_model,
    get_all_listings,
    get_assortment,
    create_tables,
    add_subscriber,
)
from src.parsers.text_parser import extract_model
from src.analytics.baseline import calculate_median_baseline, remove_outliers
from src.analytics.margin_calculator import filter_profitable_listings
from bot.templates.messages import (
    START_MESSAGE,
    HELP_MESSAGE,
    SEARCH_START_MESSAGE,
    NO_LISTINGS_FOUND,
    PROFITABLE_LISTING,
)

logger = setup_logger(__name__)
router = Router()


def _rub(amount: float) -> str:
    """Format a ruble amount as '55 000 ₽'."""
    return f"{amount:,.0f} ₽".replace(",", " ")


def _link(url: str, label: str) -> str:
    """Build a Telegram-HTML-safe clickable link (escapes & < > in url/label)."""
    if not url:
        return html.escape(label)
    return f'<a href="{html.escape(url, quote=True)}">{html.escape(label)}</a>'


# --- Blocking DB helpers (run in a thread so the event loop stays free) ---

def _fetch_by_model(model: str) -> list[dict]:
    conn = get_db_connection()
    try:
        return get_listings_by_model(conn, model)
    finally:
        DatabaseConnection.return_connection(conn)


def _fetch_recent(limit: int = 10) -> list[dict]:
    conn = get_db_connection()
    try:
        return get_all_listings(conn, limit=limit)
    finally:
        DatabaseConnection.return_connection(conn)


def _register_subscriber(chat_id: int) -> None:
    conn = get_db_connection()
    try:
        create_tables(conn)
        add_subscriber(conn, chat_id)
    finally:
        DatabaseConnection.return_connection(conn)


def _fetch_assortment() -> list[dict]:
    conn = get_db_connection()
    try:
        create_tables(conn)
        return get_assortment(conn)
    finally:
        DatabaseConnection.return_connection(conn)


# --- Handlers ---

@router.message(CommandStart())
async def handle_start(message: Message) -> None:
    """Handle /start command — greet and subscribe the user to alerts."""
    logger.info(f"User {message.from_user.id} started bot")
    await asyncio.to_thread(_register_subscriber, message.chat.id)
    await message.answer(START_MESSAGE)


@router.message(Command("help"))
async def handle_help(message: Message) -> None:
    """Handle /help command."""
    logger.info(f"User {message.from_user.id} requested help")
    await message.answer(HELP_MESSAGE)


@router.message(Command("search"))
async def handle_search(message: Message) -> None:
    """Handle /search <model> — find profitable listings for a model."""
    logger.info(f"User {message.from_user.id} searched: {message.text!r}")

    parts = message.text.split(maxsplit=1)
    query = parts[1].strip() if len(parts) > 1 else ""
    model = extract_model(query) if query else None

    if not model:
        await message.answer(
            "Укажите модель, например:\n"
            "/search iPhone 15 Pro Max"
        )
        return

    await message.answer(SEARCH_START_MESSAGE.format(model=model, capacity="любая"))

    listings = await asyncio.to_thread(_fetch_by_model, model)
    if not listings:
        await message.answer(NO_LISTINGS_FOUND.format(model=model))
        return

    # Build a baseline per capacity, so a 128GB listing is compared against
    # other 128GB prices — not a pool that mixes in pricier 512GB/1TB phones.
    groups: dict[str, list[float]] = {}
    for l in listings:
        cap, price = l.get("capacity"), l.get("price")
        if cap and price:
            groups.setdefault(cap, []).append(price)

    baselines = {}
    for cap, prices in groups.items():
        baseline = calculate_median_baseline(remove_outliers(prices))
        if baseline is not None:
            baselines[(model, cap)] = baseline

    threshold = config.MIN_PROFIT_MARGIN
    profitable = filter_profitable_listings(listings, baselines, threshold)
    profitable.sort(key=lambda x: x["profit_margin"], reverse=True)

    if not profitable:
        summary = "\n".join(
            f"  {cap}: {_rub(b)}" for (m, cap), b in sorted(baselines.items())
        )
        await message.answer(
            f"Выгодных предложений (маржа ≥ {threshold:.0f}%) для {model} не найдено.\n"
            f"Медианные цены рынка по ёмкости:\n{summary}"
        )
        return

    for l in profitable:
        await message.answer(PROFITABLE_LISTING.format(
            model=l.get("model"),
            capacity=l.get("capacity"),
            price=_rub(l["price"]),
            margin=f"{l['profit_margin']:.1f}%",
            profit=_rub(l["absolute_profit"]),
            url=html.escape(l.get("listing_url") or "", quote=True),
        ))


@router.message(Command("history"))
async def handle_history(message: Message) -> None:
    """Handle /history — show the most recent stored listings."""
    logger.info(f"User {message.from_user.id} opened history")

    listings = await asyncio.to_thread(_fetch_recent, 10)
    if not listings:
        await message.answer("История пуста — пока нет сохранённых объявлений.")
        return

    lines = ["🕓 Последние объявления:\n"]
    for l in listings:
        label = f"{l.get('model')} {l.get('capacity')} — {_rub(l.get('price', 0))}"
        lines.append(f"• {_link(l.get('listing_url'), label)}")
    await message.answer("\n".join(lines))


@router.message(Command("settings"))
async def handle_settings(message: Message) -> None:
    """Handle /settings — show current margin threshold."""
    logger.info(f"User {message.from_user.id} opened settings")
    await message.answer(
        "⚙️ Настройки\n\n"
        f"Минимальная маржа прибыли: {config.MIN_PROFIT_MARGIN:.0f}%\n"
        "(меняется через переменную MIN_PROFIT_MARGIN в .env)"
    )


@router.message(Command("stats"))
async def handle_stats(message: Message) -> None:
    """Handle /stats — show the current DB assortment."""
    logger.info(f"User {message.from_user.id} opened stats")

    rows = await asyncio.to_thread(_fetch_assortment)
    if not rows:
        await message.answer("БД пуста — нет объявлений. Обнови ассортимент через /refresh.")
        return

    total = sum(r["count"] for r in rows)
    lines = [f"📦 Ассортимент БД ({total} объявлений):\n"]
    for r in rows:
        lines.append(f"• {r['model']} — {r['count']} шт, от {_rub(r['cheapest'])}")
    await message.answer("\n".join(lines))


@router.message(Command("refresh"))
async def handle_refresh(message: Message) -> None:
    """Handle /refresh — ingest saved Avito pages from ~/Downloads into the DB."""
    logger.info(f"User {message.from_user.id} triggered refresh")
    await message.answer("🔄 Обновляю ассортимент из сохранённых страниц...")

    from ingest import ingest_downloads
    result = await asyncio.to_thread(ingest_downloads)

    if result["files"] == 0:
        await message.answer(
            "В папке Загрузки нет сохранённых страниц Avito.\n"
            "Сохрани страницу поиска (Cmd+S) или попроси Claude собрать модель."
        )
        return

    await message.answer(
        f"✅ Готово\n\n"
        f"Обработано файлов: {result['files']}\n"
        f"Добавлено новых объявлений: {result['saved']}\n"
        f"Бейзлайнов пересчитано: {result['baselines']}"
    )


@router.message()
async def handle_unknown(message: Message) -> None:
    """Fallback for anything that isn't a known command."""
    await message.answer("Неизвестная команда. Отправьте /help для списка команд.")
