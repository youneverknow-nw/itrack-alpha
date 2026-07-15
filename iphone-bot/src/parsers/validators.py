"""
Validators for checking data correctness.
"""

from constants import (
    VALID_IPHONE_MODELS,
    VALID_CAPACITIES,
    CONDITION_STATES,
    MIN_PRICE,
    MAX_PRICE,
)
from typing import Optional


def is_valid_model(model: Optional[str]) -> bool:
    """
    Check if model is a valid iPhone model.
    
    Args:
        model: Model string like "iPhone 15 Pro Max"
    
    Returns:
        True if valid, False otherwise
    
    Example:
        >>> is_valid_model("iPhone 15 Pro Max")
        True
        >>> is_valid_model("Samsung Galaxy")
        False
    """
    if model is None:
        return False
    return model in VALID_IPHONE_MODELS


def is_valid_capacity(capacity: Optional[str]) -> bool:
    """
    Check if capacity is valid.
    
    Args:
        capacity: Capacity string like "256GB"
    
    Returns:
        True if valid, False otherwise
    
    Example:
        >>> is_valid_capacity("256GB")
        True
        >>> is_valid_capacity("512GB")
        True
        >>> is_valid_capacity("1000GB")
        False
    """
    if capacity is None:
        return False
    return capacity in VALID_CAPACITIES


def is_valid_condition(condition: Optional[str]) -> bool:
    """
    Check if condition is valid.
    
    Args:
        condition: Condition key like "excellent", "good"
    
    Returns:
        True if valid, False otherwise
    
    Example:
        >>> is_valid_condition("excellent")
        True
        >>> is_valid_condition("unknown")
        False
    """
    if condition is None:
        return False
    return condition in CONDITION_STATES


def is_valid_price(price: Optional[float]) -> bool:
    """
    Check if price is within acceptable range.
    
    Args:
        price: Price in rubles
    
    Returns:
        True if within MIN_PRICE and MAX_PRICE, False otherwise
    
    Example:
        >>> is_valid_price(50000)
        True
        >>> is_valid_price(1000)
        False
    """
    if price is None:
        return False
    return MIN_PRICE <= price <= MAX_PRICE


def is_complete_listing(
    model: Optional[str],
    capacity: Optional[str],
    price: Optional[float],
    condition: Optional[str] = None
) -> bool:
    """
    Check if listing has all required fields.
    
    Args:
        model: iPhone model
        capacity: Storage capacity
        price: Price in rubles
        condition: Condition state (optional)
    
    Returns:
        True if all required fields are valid
    
    Example:
        >>> is_complete_listing("iPhone 15 Pro", "256GB", 50000)
        True
    """
    return (
        is_valid_model(model) and
        is_valid_capacity(capacity) and
        is_valid_price(price)
    )
