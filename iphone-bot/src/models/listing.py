"""
Data models for iPhone listings.
"""

from dataclasses import dataclass, field
from typing import Optional
from datetime import datetime


@dataclass
class Listing:
    """Represents a single iPhone listing from Avito."""
    
    model: str  # "iPhone 15 Pro Max"
    capacity: str  # "256GB"
    condition: str  # "excellent", "good", etc.
    price: float  # Price in rubles
    color: Optional[str] = None
    title: str = ""  # Original listing title
    description: str = ""  # Full description
    seller_name: Optional[str] = None
    listing_url: str = ""
    image_urls: list[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    
    # Database fields (populated after insert)
    listing_id: Optional[int] = None
    source: str = "avito"  # Platform source
    
    def __repr__(self) -> str:
        return (
            f"Listing({self.model} {self.capacity} - "
            f"₽{self.price:,.0f} ({self.condition})"
        )


@dataclass
class ListingWithMargin(Listing):
    """Listing with calculated profit margin."""
    
    baseline_price: Optional[float] = None  # Average market price
    profit_margin: Optional[float] = None  # Percentage profit
    is_profitable: bool = False
    
    def __repr__(self) -> str:
        margin_str = f" | Margin: {self.profit_margin:.1f}%" if self.profit_margin else ""
        return super().__repr__() + margin_str
