"""
Profit margin calculator module.
Calculates profit margins and identifies profitable listings.
"""

from typing import Optional
from src.models.margin import MarginCalculation


def calculate_profit_margin(listing_price: float, baseline_price: float) -> float:
    """
    Calculate profit margin as percentage.
    
    Formula: ((Baseline - ListingPrice) / ListingPrice) * 100
    
    Args:
        listing_price: Purchase price (our buying price)
        baseline_price: Market baseline (our resale price)
    
    Returns:
        Profit margin as percentage (positive = profit, negative = loss)
    
    Example:
        >>> calculate_profit_margin(50000, 60000)  # Buy at 50k, sell at 60k
        20.0  # 20% profit
        >>> calculate_profit_margin(60000, 50000)  # Buy at 60k, sell at 50k
        -16.67  # 16.67% loss
    """
    if listing_price <= 0:
        return 0.0
    
    return ((baseline_price - listing_price) / listing_price) * 100


def calculate_absolute_profit(listing_price: float, baseline_price: float) -> float:
    """
    Calculate absolute profit in rubles.
    
    Args:
        listing_price: Purchase price
        baseline_price: Market baseline
    
    Returns:
        Absolute profit in rubles
    
    Example:
        >>> calculate_absolute_profit(50000, 60000)
        10000.0
    """
    return baseline_price - listing_price


def is_profitable(margin: float, min_threshold: float = 15.0) -> bool:
    """
    Check if profit margin exceeds minimum threshold.
    
    Args:
        margin: Profit margin percentage
        min_threshold: Minimum acceptable margin (default 15%)
    
    Returns:
        True if margin >= threshold, False otherwise
    
    Example:
        >>> is_profitable(20.0, min_threshold=15)
        True
        >>> is_profitable(10.0, min_threshold=15)
        False
    """
    return margin >= min_threshold


def calculate_margin_object(
    listing_price: float,
    baseline_price: float,
    min_threshold: float = 15.0
) -> MarginCalculation:
    """
    Create full MarginCalculation object.
    
    Args:
        listing_price: Purchase price
        baseline_price: Market baseline
        min_threshold: Minimum profit margin threshold
    
    Returns:
        MarginCalculation object
    
    Example:
        >>> calc = calculate_margin_object(50000, 60000)
        >>> calc.profit_margin
        20.0
        >>> calc.is_profitable
        True
    """
    margin = calculate_profit_margin(listing_price, baseline_price)
    absolute = calculate_absolute_profit(listing_price, baseline_price)
    profitable = is_profitable(margin, min_threshold)
    
    return MarginCalculation(
        listing_price=listing_price,
        baseline_price=baseline_price,
        profit_margin=margin,
        absolute_profit=absolute,
        is_profitable=profitable
    )


def filter_profitable_listings(
    listings: list[dict],
    baseline_prices: dict,  # model+capacity -> price
    min_threshold: float = 15.0
) -> list[dict]:
    """
    Filter listings that meet profitability threshold.
    
    Args:
        listings: List of listing dicts with model, capacity, price
        baseline_prices: Dict mapping (model, capacity) to baseline price
        min_threshold: Minimum profit margin threshold
    
    Returns:
        List of profitable listings with margin info added
    
    Example:
        >>> listings = [{"model": "iPhone 15", "capacity": "256GB", "price": 50000}]
        >>> baselines = {("iPhone 15", "256GB"): 60000}
        >>> profitable = filter_profitable_listings(listings, baselines)
    """
    result = []
    
    for listing in listings:
        model = listing.get("model")
        capacity = listing.get("capacity")
        price = listing.get("price")
        
        if not all([model, capacity, price]):
            continue
        
        key = (model, capacity)
        baseline = baseline_prices.get(key)
        
        if baseline is None:
            continue
        
        margin = calculate_profit_margin(price, baseline)
        
        if is_profitable(margin, min_threshold):
            listing_copy = listing.copy()
            listing_copy["profit_margin"] = margin
            listing_copy["baseline_price"] = baseline
            listing_copy["absolute_profit"] = calculate_absolute_profit(price, baseline)
            result.append(listing_copy)
    
    return result
