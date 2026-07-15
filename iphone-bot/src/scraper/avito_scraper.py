"""
Avito scraper module.

Pipeline: fetch (Playwright) -> parse (BeautifulSoup) -> validate -> save (DB).

Fetching is separated from parsing so the parser can be developed and tested
against a saved HTML page without hitting live Avito (which is JS-rendered and
protected by anti-bot measures).
"""

from typing import Optional, List
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from src.utils.logger import setup_logger
from src.parsers.text_parser import extract_all_details
from src.parsers.price_parser import parse_price
from src.parsers.validators import is_valid_price
from src.database.connection import get_db_connection, DatabaseConnection
from src.database.queries import create_tables, insert_listing
from config import config

logger = setup_logger(__name__)

AVITO_BASE_URL = "https://www.avito.ru"

# Avito marks its listing cards with stable `data-marker` attributes (used by
# their own QA), which change far less often than obfuscated CSS class names.
SELECTOR_ITEM = '[data-marker="item"]'
SELECTOR_TITLE = '[data-marker="item-title"]'
SELECTOR_PRICE = '[data-marker="item-price"]'

# Selectors for a single-item detail page (different layout from the grid).
SELECTOR_ITEM_TITLE = '[data-marker="item-view/title-info"]'
SELECTOR_ITEM_PRICE = '[data-marker="item-view/item-price"]'


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

async def fetch_page_html(url: str, timeout: Optional[int] = None) -> Optional[str]:
    """
    Load a page with a real browser (Playwright) and return its HTML.

    Args:
        url: Page URL to fetch
        timeout: Navigation timeout in seconds (defaults to config value)

    Returns:
        Rendered HTML string, or None on failure
    """
    from playwright.async_api import async_playwright

    timeout_ms = (timeout or config.SCRAPER_TIMEOUT) * 1000
    logger.info(f"Fetching listings from: {url}")

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page(user_agent=config.SCRAPER_USER_AGENT)
            try:
                await page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
                # Give client-side rendering a moment to attach listing cards.
                await page.wait_for_selector(SELECTOR_ITEM, timeout=timeout_ms)
                html = await page.content()
                return html
            finally:
                await browser.close()
    except Exception as exc:  # noqa: BLE001 - network/anti-bot failures are expected
        logger.error(f"Failed to fetch {url}: {exc}")
        return None


def load_html_from_file(filepath: str) -> str:
    """
    Read HTML from a saved file (for offline development/testing).

    Args:
        filepath: Path to a saved .html page

    Returns:
        HTML content as a string
    """
    with open(filepath, "r", encoding="utf-8") as f:
        return f.read()


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _extract_price(price_el) -> Optional[float]:
    """
    Pull a price out of an Avito price element.

    Avito exposes a machine-readable price either as a `content` attribute on
    the element itself (detail pages) or on a nested `<meta itemprop="price">`
    (grid cards); fall back to the visible text otherwise.
    """
    if price_el is None:
        return None

    if price_el.get("content"):
        price = parse_price(price_el["content"])
        if price is not None:
            return price

    meta = price_el.select_one('meta[itemprop="price"]')
    if meta and meta.get("content"):
        price = parse_price(meta["content"])
        if price is not None:
            return price

    return parse_price(price_el.get_text(" ", strip=True))


def parse_raw_listing(card) -> Optional[dict]:
    """
    Parse a single Avito listing card element into a listing dict.

    Args:
        card: BeautifulSoup element for one listing card

    Returns:
        Listing dict with model/capacity/condition/color/price/title/url,
        or None if essential fields are missing.
    """
    title_el = card.select_one(SELECTOR_TITLE)
    if title_el is None:
        return None

    title = title_el.get_text(strip=True)
    href = title_el.get("href", "")
    listing_url = urljoin(AVITO_BASE_URL, href) if href else ""

    price = _extract_price(card.select_one(SELECTOR_PRICE))
    details = extract_all_details(title)

    return {
        "model": details["model"],
        "capacity": details["capacity"],
        "condition": details["condition"],
        "color": details["color"],
        "price": price,
        "title": title,
        "listing_url": listing_url,
        "source": "avito",
    }


def parse_item_page(html: str, url: str = "") -> Optional[dict]:
    """
    Parse a single Avito item *detail* page (not a search grid).

    Args:
        html: Full HTML of an item page
        url: The page's own URL (detail pages don't embed a canonical link)

    Returns:
        Listing dict, or None if the title can't be found.
    """
    soup = BeautifulSoup(html, "lxml")

    title_el = soup.select_one(SELECTOR_ITEM_TITLE)
    if title_el is None:
        return None
    title = title_el.get_text(" ", strip=True)

    price = _extract_price(soup.select_one(SELECTOR_ITEM_PRICE))
    details = extract_all_details(title)

    return {
        "model": details["model"],
        "capacity": details["capacity"],
        "condition": details["condition"],
        "color": details["color"],
        "price": price,
        "title": title,
        "listing_url": url,
        "source": "avito",
    }


def parse_listings_html(html: str) -> List[dict]:
    """
    Parse all listing cards from a page's HTML.

    Args:
        html: Full page HTML

    Returns:
        List of listing dicts (unfiltered).
    """
    soup = BeautifulSoup(html, "lxml")
    cards = soup.select(SELECTOR_ITEM)
    logger.info(f"Found {len(cards)} listing cards")

    listings = []
    for card in cards:
        parsed = parse_raw_listing(card)
        if parsed is not None:
            listings.append(parsed)
    return listings


# ---------------------------------------------------------------------------
# Save pipeline
# ---------------------------------------------------------------------------

def save_listings(listings: List[dict]) -> int:
    """
    Validate and persist listings to the database.

    Args:
        listings: Parsed listing dicts

    Returns:
        Number of listings actually inserted (duplicates are skipped).
    """
    conn = get_db_connection()
    saved = 0
    try:
        create_tables(conn)
        for l in listings:
            # Require the core fields a listing is useless without.
            if not l.get("model") or not l.get("capacity"):
                continue
            if not is_valid_price(l.get("price")):
                continue

            listing_id = insert_listing(
                conn,
                model=l["model"],
                capacity=l["capacity"],
                price=l["price"],
                title=l.get("title", ""),
                condition=l.get("condition"),
                color=l.get("color"),
                listing_url=l.get("listing_url", ""),
            )
            if listing_id is not None:
                saved += 1
    finally:
        DatabaseConnection.return_connection(conn)

    logger.info(f"Saved {saved} new listings")
    return saved


async def scrape_and_save(search_url: str) -> int:
    """
    Full scrape pipeline: fetch -> parse -> validate -> save.

    Args:
        search_url: Avito search URL

    Returns:
        Number of new listings saved.
    """
    logger.info(f"Starting scrape from: {search_url}")
    html = await fetch_page_html(search_url)
    if not html:
        logger.warning("No HTML fetched; aborting scrape.")
        return 0

    listings = parse_listings_html(html)
    return save_listings(listings)


def scrape_file_and_save(filepath: str) -> int:
    """
    Offline pipeline: parse a saved HTML file -> validate -> save.
    Useful for development and testing without hitting live Avito.

    Args:
        filepath: Path to a saved Avito page

    Returns:
        Number of new listings saved.
    """
    logger.info(f"Parsing saved page: {filepath}")
    html = load_html_from_file(filepath)
    listings = parse_listings_html(html)
    return save_listings(listings)
