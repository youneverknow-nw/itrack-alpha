"""
Tests for text and price parsers.
"""

import pytest
from src.parsers.text_parser import (
    extract_model,
    extract_capacity,
    extract_condition,
    extract_color,
    extract_all_details
)
from src.parsers.price_parser import parse_price, extract_and_normalize
from src.parsers.validators import (
    is_valid_model,
    is_valid_capacity,
    is_valid_price,
    is_complete_listing
)


class TestTextParser:
    """Tests for text parsing functions."""
    
    def test_extract_model_russian(self):
        """Test extracting model from Russian text."""
        text = "Продаю iPhone 15 Pro Max в отличном состоянии"
        assert extract_model(text) == "iPhone 15 Pro Max"
    
    def test_extract_model_not_found(self):
        """Test when model not found."""
        text = "Samsung Galaxy S24 для продажи"
        assert extract_model(text) is None
    
    def test_extract_capacity(self):
        """Test extracting storage capacity."""
        assert extract_capacity("iPhone 15 256GB") == "256GB"
        assert extract_capacity("iPhone 15 256 GB") == "256GB"

    def test_extract_capacity_terabytes(self):
        """Test extracting terabyte capacity (real Avito uses 'ТБ')."""
        assert extract_capacity("iPhone 15 Pro, 1 ТБ, SIM + eSIM") == "1TB"
        assert extract_capacity("iPhone 15 Pro 1TB") == "1TB"
    
    def test_extract_condition(self):
        """Test extracting condition."""
        assert extract_condition("Отличное состояние") == "excellent"
        assert extract_condition("Хорошее состояние") == "good"
    
    def test_extract_color(self):
        """Test extracting color."""
        assert extract_color("iPhone черный") == "black"
        assert extract_color("iPhone белый") == "white"


class TestPriceParser:
    """Tests for price parsing."""
    
    def test_parse_price_with_space(self):
        """Test parsing price with space separator."""
        assert parse_price("10 500") == 10500.0
    
    def test_parse_price_with_comma(self):
        """Test parsing price with comma."""
        assert parse_price("10,500") == 10500.0
    
    def test_parse_price_simple(self):
        """Test parsing simple price."""
        assert parse_price("10500") == 10500.0


class TestValidators:
    """Tests for validation functions."""
    
    def test_is_valid_model(self):
        """Test model validation."""
        assert is_valid_model("iPhone 15 Pro Max") is True
        assert is_valid_model("Samsung Galaxy") is False
        assert is_valid_model(None) is False
    
    def test_is_valid_capacity(self):
        """Test capacity validation."""
        assert is_valid_capacity("256GB") is True
        assert is_valid_capacity("1024GB") is False
    
    def test_is_valid_price(self):
        """Test price validation."""
        assert is_valid_price(50000) is True
        assert is_valid_price(1000) is False  # Too low
        assert is_valid_price(500000) is True
        assert is_valid_price(600000) is False  # Too high


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
