#!/usr/bin/env python3
"""
Interactive parser playground.
Try different texts and see how parsers work.
"""

from src.parsers.text_parser import extract_all_details
from src.parsers.price_parser import parse_price, extract_and_normalize
from src.parsers.validators import is_complete_listing
from src.utils.helpers import format_price, format_margin


def demo():
    """Run interactive demo."""
    print("=" * 70)
    print("📱 ИНТЕРАКТИВНЫЙ ПАРСЕР - ЭКСПЕРИМЕНТИРУЙ!")
    print("=" * 70)
    
    # Example listings
    examples = [
        "Продаю iPhone 15 Pro Max 256GB в отличном состоянии, цена 50 000 рублей",
        "iPhone 14 Pro, 128GB, хорошее, 40000",
        "iPhone 13 256 GB, черный, идеальное состояние, 35500",
        "Срочно! iPhone 15 256GB, состояние хорошее, 48 500 ₽",
        "iPhone 12 Pro Max 512GB отличное состояние черный цвет",
    ]
    
    for i, text in enumerate(examples, 1):
        print(f"\n📌 Пример {i}:")
        print(f"Текст: '{text}'")
        print("-" * 70)
        
        # Parse all details
        details = extract_all_details(text)
        
        print(f"  📱 Модель:       {details['model']}")
        print(f"  💾 Ёмкость:      {details['capacity']}")
        print(f"  🎨 Цвет:         {details['color']}")
        print(f"  ✨ Состояние:    {details['condition']}")
        
        # Parse price
        price = parse_price(text)
        if price:
            print(f"  💰 Цена:        {format_price(price)}")
        else:
            print(f"  💰 Цена:        не найдена ❌")
        
        # Check if complete
        is_complete = is_complete_listing(
            details['model'],
            details['capacity'],
            price
        )
        status = "✅ ПОЛНАЯ" if is_complete else "❌ НЕПОЛНАЯ"
        print(f"  📊 Статус:       {status}")


def interactive():
    """Interactive mode - user enters text."""
    print("\n" + "=" * 70)
    print("🔧 ИНТЕРАКТИВНЫЙ РЕЖИМ")
    print("=" * 70)
    print("Введи текст объявления (или 'выход' для завершения):\n")
    
    while True:
        text = input("📝 Текст: ").strip()
        
        if text.lower() == "выход":
            print("\n👋 До свидания!")
            break
        
        if not text:
            print("⚠️  Пожалуйста, введи текст\n")
            continue
        
        # Parse
        details = extract_all_details(text)
        price = parse_price(text)
        
        print("\n" + "-" * 70)
        print("📊 РЕЗУЛЬТАТЫ ПАРСИНГА:")
        print(f"  Модель:    {details['model'] or '❌ не найдена'}")
        print(f"  Ёмкость:   {details['capacity'] or '❌ не найдена'}")
        print(f"  Цвет:      {details['color'] or '❌ не найден'}")
        print(f"  Состояние: {details['condition'] or '❌ не найдено'}")
        print(f"  Цена:      {format_price(price) if price else '❌ не найдена'}")
        
        is_complete = is_complete_listing(
            details['model'],
            details['capacity'],
            price
        )
        status = "✅ ПОЛНАЯ" if is_complete else "❌ НЕПОЛНАЯ"
        print(f"  Статус:    {status}")
        print("-" * 70 + "\n")


def main():
    """Main entry point."""
    import sys
    
    print("\n")
    demo()
    
    if len(sys.argv) > 1 and sys.argv[1] == "--interactive":
        interactive()


if __name__ == "__main__":
    main()
