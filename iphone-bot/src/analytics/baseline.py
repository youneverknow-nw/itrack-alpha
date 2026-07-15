"""
Price baseline calculation module.
Calculates average market price for iPhone model/capacity combinations.
"""

from typing import Optional, Sequence
from src.models.margin import PriceBaseline


def calculate_baseline(prices: Sequence[float]) -> Optional[float]:
    """
    Calculate average baseline price from a list of prices.
    
    Args:
        prices: List of prices in rubles
    
    Returns:
        Average price, or None if list is empty
    
    Example:
        >>> calculate_baseline([40000, 45000, 50000])
        45000.0
    """
    if not prices:
        return None
    
    return sum(prices) / len(prices)


def calculate_median_baseline(prices: Sequence[float]) -> Optional[float]:
    """
    Calculate median baseline price (more robust to outliers).
    
    Args:
        prices: List of prices in rubles
    
    Returns:
        Median price, or None if list is empty
    
    Example:
        >>> calculate_median_baseline([40000, 45000, 100000])
        45000.0  # Ignores outlier 100000
    """
    if not prices:
        return None
    
    sorted_prices = sorted(prices)
    n = len(sorted_prices)
    
    if n % 2 == 0:
        # Even number of elements: average middle two
        return (sorted_prices[n // 2 - 1] + sorted_prices[n // 2]) / 2
    else:
        # Odd number: middle element
        return sorted_prices[n // 2]


def remove_outliers(prices: Sequence[float], std_dev_threshold: float = 2.0) -> list[float]:
    """
    Remove outlier prices (more than N standard deviations from mean).
    
    Args:
        prices: List of prices
        std_dev_threshold: Number of standard deviations (default 2.0)
    
    Returns:
        List without outliers
    
    Example:
        >>> remove_outliers([40000, 45000, 50000, 1000000])
        [40000, 45000, 50000]  # Removes 1000000
    """
    if len(prices) < 3:
        return list(prices)

    result = []
    for i, price in enumerate(prices):
        # Compare each price against the mean/std of the OTHER prices,
        # so a large outlier can't inflate its own bounds and mask itself.
        others = prices[:i] + prices[i + 1:]
        mean = sum(others) / len(others)
        variance = sum((p - mean) ** 2 for p in others) / len(others)
        std_dev = variance ** 0.5

        lower_bound = mean - std_dev_threshold * std_dev
        upper_bound = mean + std_dev_threshold * std_dev

        if lower_bound <= price <= upper_bound:
            result.append(price)

    return result


def calculate_baseline_object(
    model: str,
    capacity: str,
    prices: Sequence[float]
) -> Optional[PriceBaseline]:
    """
    Create PriceBaseline object with calculated baseline.
    
    Args:
        model: iPhone model
        capacity: Storage capacity
        prices: List of prices for baseline calculation
    
    Returns:
        PriceBaseline object, or None if prices is empty
    
    Example:
        >>> baseline = calculate_baseline_object(
        ...     "iPhone 15 Pro",
        ...     "256GB",
        ...     [40000, 45000, 50000]
        ... )
        >>> baseline.baseline_price
        45000.0
    """
    if not prices:
        return None
    
    # Use median for robustness
    baseline = calculate_median_baseline(prices)
    
    if baseline is None:
        return None
    
    return PriceBaseline(
        model=model,
        capacity=capacity,
        baseline_price=baseline,
        sample_size=len(prices)
    )
