"""
Telegram bot message templates.
Text templates for bot responses.
"""


START_MESSAGE = """
Добро пожаловать в iPhone Arbitrage Bot! 🤖

Этот бот помогает найти выгодные iPhone объявления на Avito для перепродажи.

Доступные команды:
/search - Поиск выгодных объявлений
/stats - Ассортимент базы
/refresh - Обновить ассортимент
/settings - Настройки порогов маржи
/history - История найденных объявлений
/help - Справка

Минимальная маржа прибыли: 15%
"""


HELP_MESSAGE = """
📖 Справка

/search [модель] - Найти объявления
  Пример: /search iPhone 15 Pro Max

/stats - Что сейчас в базе (модели, количество)
/refresh - Загрузить свежие страницы из Загрузок
/settings - Настроить минимальную маржу
/history - Посмотреть историю
/help - Эта справка
"""


SEARCH_START_MESSAGE = """
🔍 Начинаю поиск...

Модель: {model}
Ёмкость: {capacity}
"""


NO_LISTINGS_FOUND = """
❌ Объявления не найдены для: {model}
"""


PROFITABLE_LISTING = """
💰 Найдена выгодная покупка!

📱 {model} {capacity}
💵 Цена: {price}
📊 Маржа: {margin}
💹 Прибыль: {profit}

🔗 <a href="{url}">Открыть на Авито</a>
"""
