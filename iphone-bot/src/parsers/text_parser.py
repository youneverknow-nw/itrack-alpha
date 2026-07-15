"""
Text parser for extracting iPhone details from listing text.
Extracts: model, capacity, condition, color from raw text.
"""

import re
from typing import Optional
from constants import (
    VALID_IPHONE_MODELS,
    CAPACITY_PATTERN,
    CONDITION_STATES,
    COLOR_PATTERNS,
)


def extract_model(text: str) -> Optional[str]:
    """
    Extract iPhone model from text.
    
    Args:
        text: Raw listing text (title or description)
    
    Returns:
        Model string like "iPhone 15 Pro Max" or None if not found
    
    Example:
        >>> extract_model("Продаю iPhone 15 Pro Max в идеальном состоянии")
        'iPhone 15 Pro Max'
    """
    text_lower = text.lower()
    
    # Search for exact model matches
    # IMPORTANT: Sort by length DESC so we match "iPhone 15 Pro Max" before "iPhone 15"
    sorted_models = sorted(VALID_IPHONE_MODELS, key=len, reverse=True)
    
    for model in sorted_models:
        if model.lower() in text_lower:
            return model
    
    return None


def extract_capacity(text: str) -> Optional[str]:
    """
    Extract storage capacity from text.
    
    Args:
        text: Raw listing text
    
    Returns:
        Capacity like "256GB" or None if not found
    
    Example:
        >>> extract_capacity("iPhone 15 256GB черный")
        '256GB'
    """
    match = CAPACITY_PATTERN.search(text)
    if match:
        capacity_num = match.group(1)
        unit = "TB" if match.group(2).lower() in ("tb", "тб") else "GB"
        return f"{capacity_num}{unit}"
    return None


def extract_condition(text: str) -> Optional[str]:
    """
    Extract condition state from text.
    
    Args:
        text: Raw listing text
    
    Returns:
        Condition key: "ideal", "excellent", "good", "fair", "broken" or None
    
    Example:
        >>> extract_condition("Отличное состояние, без царапин")
        'excellent'
    """
    text_lower = text.lower()
    
    # Map Russian condition keywords to condition keys
    condition_keywords = {
        "идеальное": "ideal",
        "отличное": "excellent",
        "хорошее": "good",
        "удовлетворительное": "fair",
        "неработающее": "broken",
        "битое": "broken",
        "сломанное": "broken",
    }
    
    for keyword, condition in condition_keywords.items():
        if keyword in text_lower:
            return condition
    
    return None


def extract_color(text: str) -> Optional[str]:
    """
    Extract color from text.
    
    Args:
        text: Raw listing text
    
    Returns:
        Color name like "black", "white", or None if not found
    
    Example:
        >>> extract_color("iPhone 15 черный цвет")
        'black'
    """
    text_lower = text.lower()
    
    for color, keywords in COLOR_PATTERNS.items():
        for keyword in keywords:
            if keyword in text_lower:
                return color
    
    return None


def extract_all_details(text: str) -> dict:
    """
    Extract all available details from listing text in one call.
    
    Args:
        text: Raw listing text
    
    Returns:
        Dictionary with keys: model, capacity, condition, color
    
    Example:
        >>> data = extract_all_details("Продаю iPhone 15 Pro 256GB отличное")
        >>> data['model']
        'iPhone 15 Pro'
    """
    return {
        "model": extract_model(text),
        "capacity": extract_capacity(text),
        "condition": extract_condition(text),
        "color": extract_color(text),
    }
