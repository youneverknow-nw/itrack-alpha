#!/usr/bin/env python3
"""
Simple test runner without pytest dependency.
Run parsers tests directly.
"""

import sys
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


def test_extract_model():
    """Test extracting model from Russian text."""
    print("🧪 TEST: extract_model")
    
    result = extract_model("Продаю iPhone 15 Pro Max в отличном состоянии")
    expected = "iPhone 15 Pro Max"
    assert result == expected, f"Expected {expected}, got {result}"
    print(f"  ✅ Russian text: {result}")
    
    result = extract_model("Samsung Galaxy S24 для продажи")
    assert result is None, f"Expected None, got {result}"
    print(f"  ✅ Non-iPhone: {result}")


def test_extract_capacity():
    """Test extracting storage capacity."""
    print("\n🧪 TEST: extract_capacity")
    
    result = extract_capacity("iPhone 15 256GB")
    expected = "256GB"
    assert result == expected, f"Expected {expected}, got {result}"
    print(f"  ✅ Format '256GB': {result}")
    
    result = extract_capacity("iPhone 15 256 GB")
    assert result == expected, f"Expected {expected}, got {result}"
    print(f"  ✅ Format '256 GB': {result}")


def test_extract_condition():
    """Test extracting condition."""
    print("\n🧪 TEST: extract_condition")
    
    result = extract_condition("Отличное состояние")
    expected = "excellent"
    assert result == expected, f"Expected {expected}, got {result}"
    print(f"  ✅ Отличное: {result}")
    
    result = extract_condition("Хорошее состояние")
    expected = "good"
    assert result == expected, f"Expected {expected}, got {result}"
    print(f"  ✅ Хорошее: {result}")


def test_extract_color():
    """Test extracting color."""
    print("\n🧪 TEST: extract_color")
    
    result = extract_color("iPhone черный")
    expected = "black"
    assert result == expected, f"Expected {expected}, got {result}"
    print(f"  ✅ Черный: {result}")
    
    result = extract_color("iPhone белый")
    expected = "white"
    assert result == expected, f"Expected {expected}, got {result}"
    print(f"  ✅ Белый: {result}")


def test_parse_price():
    """Test parsing price."""
    print("\n🧪 TEST: parse_price")
    
    result = parse_price("10 500")
    expected = 10500.0
    assert result == expected, f"Expected {expected}, got {result}"
    print(f"  ✅ Space separator: {result}")
    
    result = parse_price("10,500")
    assert result == expected, f"Expected {expected}, got {result}"
    print(f"  ✅ Comma separator: {result}")
    
    result = parse_price("10500")
    assert result == expected, f"Expected {expected}, got {result}"
    print(f"  ✅ No separator: {result}")


def test_validators():
    """Test validation functions."""
    print("\n🧪 TEST: validators")
    
    # Test model validation
    assert is_valid_model("iPhone 15 Pro Max") is True
    print(f"  ✅ Valid model: iPhone 15 Pro Max")
    
    assert is_valid_model("Samsung Galaxy") is False
    print(f"  ✅ Invalid model: Samsung Galaxy")
    
    # Test capacity validation
    assert is_valid_capacity("256GB") is True
    print(f"  ✅ Valid capacity: 256GB")
    
    assert is_valid_capacity("1024GB") is False
    print(f"  ✅ Invalid capacity: 1024GB")
    
    # Test price validation
    assert is_valid_price(50000) is True
    print(f"  ✅ Valid price: 50000₽")
    
    assert is_valid_price(1000) is False
    print(f"  ✅ Invalid price (too low): 1000₽")


def test_extract_all_details():
    """Test extracting all details at once."""
    print("\n🧪 TEST: extract_all_details")
    
    text = "Продаю iPhone 15 Pro 256GB отличное состояние, чёрный цвет"
    result = extract_all_details(text)
    
    print(f"  Input: {text}")
    print(f"  ✅ Model: {result['model']}")
    print(f"  ✅ Capacity: {result['capacity']}")
    print(f"  ✅ Condition: {result['condition']}")
    print(f"  ✅ Color: {result['color']}")


def main():
    """Run all tests."""
    print("=" * 70)
    print("🚀 ЗАПУСК ТЕСТОВ ПАРСЕРОВ")
    print("=" * 70)
    
    try:
        test_extract_model()
        test_extract_capacity()
        test_extract_condition()
        test_extract_color()
        test_parse_price()
        test_validators()
        test_extract_all_details()
        
        print("\n" + "=" * 70)
        print("✅ ВСЕ ТЕСТЫ ПРОШЛИ УСПЕШНО!")
        print("=" * 70)
        return 0
    
    except AssertionError as e:
        print(f"\n❌ ТЕСТ НЕ ПРОШЁЛ: {e}")
        return 1
    except Exception as e:
        print(f"\n❌ ОШИБКА: {e}")
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
