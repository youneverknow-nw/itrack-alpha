"""
Price parser for extracting and normalizing prices from text.
Handles different formats: "10 500", "10500", "10,500", "$100"
"""

import re
from typing import Optional


def parse_price(text: str) -> Optional[float]:
    """
    Extract numerical price from text and return as float.
    Searches for the LAST number in text (prices are usually at the end).

    Args:
        text: Price string like "10 500 ₽", "100 долларов", etc.

    Returns:
        Price as float in rubles, or None if not found

    Example:
        >>> parse_price("iPhone 13 256 GB, цена 35500")
        35500.0  # Last number, not "13" from model
        >>> parse_price("10 500 ₽")
        10500.0
    """
    # Normalize every kind of Unicode whitespace (incl. the non-breaking \xa0
    # and narrow no-break   that Avito uses as thousands separators) to a
    # plain space, so they group digits like any other space.
    cleaned = re.sub(r"\s", " ", text).strip()

    # Find ALL numbers (patterns like "10 500", "10,500", "10.500", "10500")
    # Then take the LAST one (most likely to be the price)
    matches = re.findall(r"[\d\s,\.]+", cleaned)

    if not matches:
        return None

    # Get the LAST match (prices are usually at the end of listing)
    price_str = matches[-1]

    # Remove spaces and common separators
    price_str = price_str.replace(" ", "")
    price_str = price_str.replace(",", "")
    price_str = price_str.replace(".", "")

    try:
        return float(price_str)
    except ValueError:
        return None


def normalize_to_rubles(price: float, currency: str) -> float:
    """
    Convert price from various currencies to rubles.

    Args:
        price: Price amount
        currency: Currency code ("RUB", "USD", "EUR", etc.)

    Returns:
        Price converted to rubles

    Note:
        Uses approximate fixed rates. In production, fetch from API.

    Example:
        >>> normalize_to_rubles(100, "USD")
        8500.0  # Approx USD to RUB rate
    """
    # Approximate exchange rates (in production, use live rates)
    rates = {
        "RUB": 1.0,
        "USD": 85.0,  # Approximate rate
        "EUR": 95.0,  # Approximate rate
        "GBP": 110.0,  # Approximate rate
    }

    rate = rates.get(currency.upper(), 1.0)
    return price * rate


def extract_and_normalize(text: str) -> Optional[float]:
    """
    Extract price from text and detect currency, normalize to rubles.

    Args:
        text: Text containing price and possibly currency

    Returns:
        Price in rubles, or None if not found

    Example:
        >>> extract_and_normalize("Цена: 100 долларов")
        8500.0
    """
    price = parse_price(text)
    if price is None:
        return None

    # Detect currency in text
    text_lower = text.lower()
    if "доллар" in text_lower or "$" in text or "usd" in text_lower:
        currency = "USD"
    elif "евро" in text_lower or "€" in text or "eur" in text_lower:
        currency = "EUR"
    elif "фунт" in text_lower or "£" in text or "gbp" in text_lower:
        currency = "GBP"
    else:
        currency = "RUB"

    return normalize_to_rubles(price, currency)
