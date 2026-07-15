"""
Tests for the Avito scraper parsing pipeline.

These test the pure parsing logic against a saved HTML fixture — no network
and no database — so they run fast and deterministically.
"""

from pathlib import Path

import pytest

from src.scraper.avito_scraper import (
    parse_listings_html,
    parse_item_page,
    load_html_from_file,
)

FIXTURE = Path(__file__).parent / "fixtures" / "avito_sample.html"
ITEM_FIXTURE = Path(__file__).parent / "fixtures" / "avito_item_page.html"
# Real saved Avito pages (gitignored; present only on machines that saved one).
REAL_FIXTURE = Path(__file__).parent / "fixtures" / "avito_real.html"
REAL_SEARCH_FIXTURE = Path(__file__).parent / "fixtures" / "avito_search.html"


class TestScraperParsing:
    """Tests for parsing listing cards out of page HTML."""

    def setup_method(self):
        self.html = load_html_from_file(str(FIXTURE))
        self.listings = parse_listings_html(self.html)

    def test_parses_all_cards(self):
        """All 5 data-marker=item cards are parsed into dicts."""
        assert len(self.listings) == 5

    def test_extracts_model_and_capacity(self):
        """Title text is parsed into model + capacity."""
        first = self.listings[0]
        assert first["model"] == "iPhone 15 Pro"
        assert first["capacity"] == "256GB"

    def test_extracts_price_from_meta(self):
        """Price comes from the itemprop=price meta content."""
        assert self.listings[0]["price"] == 72000.0
        assert self.listings[1]["price"] == 55000.0

    def test_builds_absolute_url(self):
        """Relative hrefs are resolved against the Avito base URL."""
        assert self.listings[0]["listing_url"].startswith("https://www.avito.ru/")

    def test_extracts_condition_and_color(self):
        """Condition and color are pulled from the title."""
        assert self.listings[0]["condition"] == "excellent"
        assert self.listings[0]["color"] == "black"

    def test_non_iphone_has_no_model(self):
        """A Samsung card yields no recognized iPhone model."""
        samsung = self.listings[3]
        assert samsung["model"] is None

    def test_missing_price_is_none(self):
        """A card without a price element yields price=None."""
        no_price = self.listings[4]
        assert no_price["price"] is None


class TestItemPageParsing:
    """Tests for parsing a single-item detail page (real Avito markers)."""

    def setup_method(self):
        html = load_html_from_file(str(ITEM_FIXTURE))
        self.listing = parse_item_page(html, url="https://www.avito.ru/item/123")

    def test_extracts_model_and_capacity(self):
        assert self.listing["model"] == "iPhone 15 Pro"
        assert self.listing["capacity"] == "256GB"

    def test_extracts_price(self):
        assert self.listing["price"] == 52900.0

    def test_keeps_supplied_url(self):
        assert self.listing["listing_url"] == "https://www.avito.ru/item/123"


@pytest.mark.skipif(not REAL_FIXTURE.exists(), reason="no real Avito page saved")
class TestRealItemPage:
    """Verifies parsing against a real saved Avito item page, when available."""

    def setup_method(self):
        html = load_html_from_file(str(REAL_FIXTURE))
        self.listing = parse_item_page(html, url="https://www.avito.ru/real")

    def test_real_model_and_capacity(self):
        assert self.listing["model"] == "iPhone 15 Pro"
        assert self.listing["capacity"] == "256GB"

    def test_real_price_handles_nbsp(self):
        # Real Avito price uses a non-breaking space: "52 900 ₽"
        assert self.listing["price"] == 52900.0


@pytest.mark.skipif(
    not REAL_SEARCH_FIXTURE.exists(), reason="no real Avito search page saved"
)
class TestRealSearchPage:
    """Verifies the grid parser against a real saved Avito search page."""

    def setup_method(self):
        html = load_html_from_file(str(REAL_SEARCH_FIXTURE))
        self.listings = parse_listings_html(html)

    def test_parses_many_cards(self):
        # A real search page has a full grid of listings.
        assert len(self.listings) >= 20

    def test_all_have_model_and_price(self):
        for l in self.listings:
            assert l["model"] == "iPhone 15 Pro"
            assert l["price"] is not None

    def test_terabyte_capacity_parsed(self):
        caps = {l["capacity"] for l in self.listings}
        assert "1TB" in caps
