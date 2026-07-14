# tracker_alpha.py — Альфа-версия трекера объявлений iPhone
# Локальная версия: хранение в файле, расчёт маржи, поиск выгодных сделок.
# В будущем сюда подключится скрапер Avito и Telegram-бот,
# но вся логика анализа уже здесь.

import json

FILENAME = "listings.json"

# Рыночная база: сколько реально стоит перепродать модель (руб).
# Позже эти цифры будет обновлять отдельный модуль аналитики.
MARKET_PRICES = {
    "iphone 13": 38000,
    "iphone 13 pro": 51000,
    "iphone 14": 55000,
    "iphone 14 pro": 68000,
}

MIN_MARGIN_PERCENT = 15  # сигналим только если маржа выше этого порога


# ---------- Работа с файлом ----------

def load_listings():
    """Читает список объявлений из файла. Если файла нет — возвращает пустой список."""
    try:
        with open(FILENAME, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def save_listings(listings):
    """Записывает весь список объявлений в файл (перезаписью, как режим "w")."""
    with open(FILENAME, "w", encoding="utf-8") as f:
        json.dump(listings, f, ensure_ascii=False, indent=2)


# ---------- Логика анализа ----------

def get_market_price(model):
    """Возвращает рыночную цену модели или None, если модель нам неизвестна."""
    return MARKET_PRICES.get(model.lower())


def battery_ok(listing, min_bh):
    """Проверяет, что заряд АКБ объявления не ниже заданного порога."""
    return listing["bh"] >= min_bh


def calc_margin(price, market_price):
    """Считает маржу в процентах: сколько заработаем, если купим и перепродадим."""
    profit = market_price - price
    return profit / price * 100


def is_deal(listing):
    """Решает, является ли объявление выгодной сделкой."""
    market_price = get_market_price(listing["model"])
    if market_price is None:
        return False
    margin = calc_margin(listing["price"], market_price)
    return margin >= MIN_MARGIN_PERCENT


# ---------- Действия пользователя ----------

def add_listing(listings):
    """Спрашивает данные у пользователя и добавляет объявление в список."""
    model = input("Модель (например, iPhone 13): ").strip()
    try:
        price = int(input("Цена (руб): "))
        bh = int(input("Заряд батареи (АКБ), %: "))
    except ValueError:
        print("Цена и АКБ должны быть числами. Объявление не добавлено.")
        return
    location = input("Город: ").strip()

    listing = {"model": model, "price": price, "bh": bh, "location": location}
    listings.append(listing)
    save_listings(listings)
    print(f"Добавлено: {model} за {price} руб. (АКБ {bh}%, {location})")

    # Сразу проверяем — вдруг это сделка?
    if is_deal(listing):
        market = get_market_price(model)
        margin = calc_margin(price, market)
        print(f"🔥 СИГНАЛ! Маржа {margin:.1f}% (рынок: {market} руб.)")


def show_all(listings):
    """Показывает все объявления с расчётом маржи, где это возможно."""
    if not listings:
        print("Пока нет ни одного объявления.")
        return

    for i, listing in enumerate(listings, start=1):
        market = get_market_price(listing["model"])
        if market is None:
            info = "модель не в базе"
        else:
            margin = calc_margin(listing["price"], market)
            info = f"маржа {margin:.1f}%"
        print(f"{i}. {listing['model']} — {listing['price']} руб. | АКБ {listing['bh']}% | {listing['location']} ({info})")


def show_deals(listings, min_bh):
    """Показывает только выгодные сделки с АКБ не ниже min_bh."""
    deals = [l for l in listings if is_deal(l) and battery_ok(l, min_bh)]
    if not deals:
        print("Выгодных сделок пока нет.")
        return

    print(f"Найдено сделок: {len(deals)}")
    for listing in deals:
        market = get_market_price(listing["model"])
        margin = calc_margin(listing["price"], market)
        print(f"🔥 {listing['model']} — {listing['price']} руб., маржа {margin:.1f}%, АКБ {listing['bh']}%, {listing['location']}")


# ---------- Главный цикл ----------

def main():
    listings = load_listings()
    print(f"Трекер запущен. Объявлений в базе: {len(listings)}")

    while True:
        print("\n1 — добавить объявление")
        print("2 — показать все")
        print("3 — показать сделки")
        print("4 — выход")
        choice = input("Выбор: ").strip()

        if choice == "1":
            add_listing(listings)
        elif choice == "2":
            show_all(listings)
        elif choice == "3":
            try:
                min_bh = int(input("Минимальный заряд батареи, %: "))
            except ValueError:
                print("АКБ должен быть числом.")
                continue
            show_deals(listings, min_bh)
        elif choice == "4":
            print("Пока!")
            break
        else:
            print("Не понял. Введи 1, 2, 3 или 4.")


if __name__ == "__main__":
    main()