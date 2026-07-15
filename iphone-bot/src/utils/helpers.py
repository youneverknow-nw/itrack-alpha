"""
Helper utility functions.
"""

from typing import Any, Optional
from datetime import datetime


def format_price(price: float, currency: str = "₽") -> str:
    """
    Format price for display.
    
    Args:
        price: Price in numbers
        currency: Currency symbol
    
    Returns:
        Formatted price string
    
    Example:
        >>> format_price(50000)
        '50 000 ₽'
    """
    if not isinstance(price, (int, float)):
        return str(price)
    
    formatted = f"{price:,.0f}".replace(",", " ")
    return f"{formatted} {currency}"


def format_margin(margin: float) -> str:
    """
    Format margin percentage for display.
    
    Args:
        margin: Margin percentage
    
    Returns:
        Formatted margin string
    
    Example:
        >>> format_margin(20.5)
        '+20.5%'
        >>> format_margin(-5.2)
        '-5.2%'
    """
    sign = "+" if margin >= 0 else ""
    return f"{sign}{margin:.1f}%"


def timestamp_to_string(ts: datetime) -> str:
    """
    Convert datetime to readable string.
    
    Args:
        ts: Datetime object
    
    Returns:
        Formatted datetime string
    
    Example:
        >>> timestamp_to_string(datetime.now())
        '2024-01-15 14:30:45'
    """
    if isinstance(ts, datetime):
        return ts.strftime("%Y-%m-%d %H:%M:%S")
    return str(ts)


def safe_get_dict(data: dict, *keys, default: Any = None) -> Any:
    """
    Safely get nested dict value.
    
    Args:
        data: Dictionary
        keys: Nested keys
        default: Default value if not found
    
    Returns:
        Value or default
    
    Example:
        >>> safe_get_dict({"a": {"b": 1}}, "a", "b")
        1
        >>> safe_get_dict({"a": {}}, "a", "c", default="not found")
        'not found'
    """
    value = data
    for key in keys:
        if isinstance(value, dict):
            value = value.get(key)
        else:
            return default
    
    return value if value is not None else default
