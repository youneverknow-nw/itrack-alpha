"""
Tests for analytics and margin calculations.
"""

import pytest
from src.analytics.baseline import (
    calculate_baseline,
    calculate_median_baseline,
    remove_outliers,
    calculate_baseline_object
)
from src.analytics.margin_calculator import (
    calculate_profit_margin,
    calculate_absolute_profit,
    is_profitable,
    calculate_margin_object
)


class TestBaseline:
    """Tests for baseline calculations."""
    
    def test_calculate_baseline_mean(self):
        """Test calculating mean baseline."""
        prices = [40000, 50000, 60000]
        assert calculate_baseline(prices) == 50000.0
    
    def test_calculate_baseline_empty(self):
        """Test baseline with empty list."""
        assert calculate_baseline([]) is None
    
    def test_calculate_median_baseline(self):
        """Test median calculation (robust to outliers)."""
        prices = [40000, 45000, 100000]
        # Median is 45000, not skewed by 100000
        assert calculate_median_baseline(prices) == 45000.0
    
    def test_remove_outliers(self):
        """Test removing outliers."""
        prices = [40000, 45000, 50000, 1000000]
        cleaned = remove_outliers(prices)
        assert 1000000 not in cleaned
        assert len(cleaned) == 3


class TestMarginCalculation:
    """Tests for profit margin calculations."""
    
    def test_calculate_profit_margin_positive(self):
        """Test calculating profit margin (positive case)."""
        # Buy at 50k, sell at 60k = 20% profit
        margin = calculate_profit_margin(50000, 60000)
        assert margin == 20.0
    
    def test_calculate_profit_margin_negative(self):
        """Test calculating profit margin (loss case)."""
        # Buy at 60k, sell at 50k = loss
        margin = calculate_profit_margin(60000, 50000)
        assert margin < 0
    
    def test_absolute_profit(self):
        """Test absolute profit calculation."""
        profit = calculate_absolute_profit(50000, 60000)
        assert profit == 10000.0
    
    def test_is_profitable_above_threshold(self):
        """Test profitability check above threshold."""
        assert is_profitable(20.0, min_threshold=15) is True
    
    def test_is_profitable_below_threshold(self):
        """Test profitability check below threshold."""
        assert is_profitable(10.0, min_threshold=15) is False
    
    def test_margin_calculation_object(self):
        """Test creating margin calculation object."""
        calc = calculate_margin_object(50000, 60000, min_threshold=15)
        assert calc.profit_margin == 20.0
        assert calc.absolute_profit == 10000.0
        assert calc.is_profitable is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
