"""
Data models for margin calculations.
"""

from dataclasses import dataclass
from typing import Optional


@dataclass
class MarginCalculation:
    """Represents a profit margin calculation."""
    
    listing_price: float  # Purchase price in rubles
    baseline_price: float  # Market baseline price
    profit_margin: float  # Percentage profit
    absolute_profit: float  # Absolute profit in rubles
    is_profitable: bool  # Whether exceeds minimum margin threshold
    
    def __repr__(self) -> str:
        return (
            f"MarginCalc("
            f"Buy: ₽{self.listing_price:,.0f}, "
            f"Baseline: ₽{self.baseline_price:,.0f}, "
            f"Margin: {self.profit_margin:.1f}%, "
            f"Profit: ₽{self.absolute_profit:,.0f}"
            f")"
        )


@dataclass
class PriceBaseline:
    """Market price baseline for a specific iPhone model/capacity combo."""
    
    model: str  # "iPhone 15 Pro Max"
    capacity: str  # "256GB"
    baseline_price: float  # Average price in rubles
    sample_size: int  # Number of listings used to calculate
    currency: str = "RUB"
    
    def __repr__(self) -> str:
        return (
            f"PriceBaseline("
            f"{self.model} {self.capacity}: "
            f"₽{self.baseline_price:,.0f} "
            f"(n={self.sample_size})"
            f")"
        )
