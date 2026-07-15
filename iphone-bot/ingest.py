"""
Ingest saved Avito pages into the database.

Live scraping is blocked by Avito's anti-bot, so fresh listings come from
pages you save manually from your own browser. This script accepts Safari
`.webarchive` files or plain `.html` files, parses the listing grid, and
saves new listings (duplicates by URL are skipped automatically).

Usage:
    python ingest.py <file1.webarchive> [file2.html ...]
    python ingest.py --downloads     # scan ~/Downloads for saved Avito pages

After ingesting, price baselines are recalculated automatically.
"""

import json
import plistlib
import sys
from pathlib import Path
from urllib.parse import urljoin

from src.scraper.avito_scraper import (
    parse_listings_html,
    save_listings,
    load_html_from_file,
    AVITO_BASE_URL,
)
from src.parsers.text_parser import extract_all_details
from src.parsers.price_parser import parse_price
from src.utils.logger import setup_logger

logger = setup_logger(__name__)

DOWNLOADS = Path.home() / "Downloads"


def find_avito_saves() -> list[Path]:
    """Find saved Avito pages/exports in ~/Downloads."""
    found = []
    for p in DOWNLOADS.iterdir():
        if p.suffix.lower() not in (".webarchive", ".html", ".json"):
            continue
        name = p.name.lower()
        if "авито" in name or "avito" in name:
            found.append(p)
    return sorted(found)


def parse_json_export(path: Path) -> list[dict]:
    """
    Parse a JSON export of listings [{title, url, price}, ...] — the format
    produced by the in-browser extractor (Claude in Chrome).
    """
    raw = json.loads(path.read_text(encoding="utf-8"))
    listings = []
    for item in raw:
        title = item.get("title", "")
        details = extract_all_details(title)
        href = item.get("url", "")
        listings.append({
            "model": details["model"],
            "capacity": details["capacity"],
            "condition": details["condition"],
            "color": details["color"],
            "price": parse_price(str(item.get("price", ""))),
            "title": title,
            "listing_url": urljoin(AVITO_BASE_URL, href) if href else "",
            "source": "avito",
        })
    return listings


def extract_html(path: str) -> str:
    """Return page HTML from a .webarchive (Safari) or a plain .html file."""
    p = Path(path)
    if p.suffix.lower() == ".webarchive":
        with open(p, "rb") as f:
            plist = plistlib.load(f)
        data = plist["WebMainResource"]["WebResourceData"]
        return data.decode("utf-8", errors="replace")
    return load_html_from_file(str(p))


def ingest_paths(paths: list[Path]) -> dict:
    """
    Ingest a list of saved-page files into the DB and recalc baselines.

    Returns a summary dict: {files, saved, baselines, details: [(name, saved)]}.
    Reusable from the CLI and from the Telegram /refresh command.
    """
    details = []
    total_saved = 0
    for path in paths:
        if path.suffix.lower() == ".json":
            listings = parse_json_export(path)
        else:
            listings = parse_listings_html(extract_html(str(path)))
        saved = save_listings(listings)
        details.append((path.name, saved))
        total_saved += saved

    baselines = 0
    if total_saved:
        # Keep baselines in sync with the fresh data (runs locally, no Celery).
        from workers.scraper_task import calculate_baselines
        baselines = calculate_baselines()["updated"]

    return {
        "files": len(paths),
        "saved": total_saved,
        "baselines": baselines,
        "details": details,
    }


def ingest_downloads() -> dict:
    """Ingest every saved Avito page/export found in ~/Downloads."""
    return ingest_paths(find_avito_saves())


def main() -> None:
    if len(sys.argv) < 2:
        print("usage: python ingest.py <file.webarchive|file.html|file.json> ...")
        print("       python ingest.py --downloads")
        sys.exit(1)

    if sys.argv[1] == "--downloads":
        paths = find_avito_saves()
        if not paths:
            print(f"В {DOWNLOADS} не найдено сохранённых страниц Avito.")
            sys.exit(0)
    else:
        paths = [Path(p) for p in sys.argv[1:]]

    result = ingest_paths(paths)
    for name, saved in result["details"]:
        print(f"{name}: добавлено новых {saved}")
    print(f"Итого новых объявлений в БД: {result['saved']}")
    if result["baselines"]:
        print(f"Бейзлайны пересчитаны: {result['baselines']}")


if __name__ == "__main__":
    main()
