# iPhone Arbitrage Bot 📱💰

Телеграм-бот для мониторинга выгодных объявлений iPhone на Avito с расчётом маржи прибыли.

## Проект Структура

```
iphone-bot/
├── src/
│   ├── models/           # Dataclasses для данных
│   ├── parsers/          # Извлечение и парсинг данных
│   ├── scraper/          # Скрепинг Avito
│   ├── analytics/        # Расчёты маржи и базовых цен
│   ├── database/         # PostgreSQL операции
│   └── utils/            # Логирование и вспомогательные функции
│
├── bot/                  # Telegram Bot (FastAPI + aiogram 3.x)
├── workers/              # Celery фоновые задачи
├── tests/                # Pytest тесты
│
├── config.py             # Конфигурация
├── constants.py          # Константы
├── main.py              # Entry point
├── requirements.txt      # Зависимости
└── README.md            # Эта документация
```

## Этапы Разработки

### ✅ Этап 1: Парсеры (функции преобразования данных)
- `src/parsers/text_parser.py` — извлечение модели, ёмкости, состояния, цвета
- `src/parsers/price_parser.py` — парсинг цен
- `src/parsers/validators.py` — валидация данных
- Tests: `tests/test_parsers.py`

### ✅ Этап 2: File I/O + Композиция функций
- `src/scraper/storage.py` — сохранение/загрузка JSON
- Функции вызывают друг друга в цепочке
- Tests: `tests/test_storage.py`

### ✅ Этап 3: Database (вместо JSON → PostgreSQL)
- `src/database/connection.py` — пул соединений
- `src/database/queries.py` — CRUD операции
- Заменяем JSON на PostgreSQL

### ✅ Этап 4: Scraper (парсинг Avito)
- `src/scraper/avito_scraper.py` — fetch + parse + save
- Playwright (реальный браузер) + BeautifulSoup
- Селекторы на стабильных `data-marker` Avito
- Tests: `tests/test_scraper.py`

### ✅ Этап 5: Analytics (расчёты маржи)
- `src/analytics/baseline.py` — средние/медианные цены
- `src/analytics/margin_calculator.py` — расчёт прибыли
- Tests: `tests/test_analytics.py`

### ✅ Этап 6: Telegram Bot
- `bot/main.py` — aiogram (long polling), FastAPI опционален
- `bot/handlers/` — обработчики команд
- `bot/templates/` — шаблоны сообщений

### ✅ Этап 7: Workers (Celery)
- `workers/scraper_task.py` — фоновые задачи
- Автоцикл: скрапинг → пересчёт бейзлайнов → алерты подписчикам
- Расписание через Celery beat (скрапинг каждые 30 минут)

## Установка

### 1. Клонировать/создать проект
```bash
cd /home/claude/iphone-bot
```

### 2. Создать виртуальное окружение (Python 3.12)
```bash
python3.12 -m venv venv
source venv/bin/activate  # или venv\Scripts\activate на Windows
```

### 3. Установить зависимости
```bash
pip install -r requirements.txt
python -m playwright install chromium   # браузер для скрапера
```

### 4. Поднять PostgreSQL и Redis
```bash
# macOS (Homebrew):
brew services start postgresql@16
brew services start redis
createdb iphone_bot
```

### 5. Скопировать и заполнить .env
```bash
cp .env.example .env
# Отредактировать .env: TELEGRAM_BOT_TOKEN, DB_*, AVITO_SEARCH_URL
```

## Запуск

### Запустить парсеры (Этап 1)
```bash
python -m pytest tests/test_parsers.py -v
```

### Запустить хранилище (Этап 2)
```bash
python -m pytest tests/test_storage.py -v
```

### Запустить analytics (Этап 5)
```bash
python -m pytest tests/test_analytics.py -v
```

### Запустить все тесты
```bash
python -m pytest tests/ -v
```

### Запустить Telegram бот (long polling)
```bash
python main.py --mode bot
```

### Запустить скрепер один раз
```bash
python main.py --mode scraper   # берёт AVITO_SEARCH_URL из .env
```

### Запустить Celery workers
```bash
python main.py --mode workers
# для периодических задач по расписанию — отдельный beat-процесс:
celery -A workers.scraper_task beat --loglevel=info
```

## Обучение

Каждый этап включает:
1. **Объяснение концепта** в чате
2. **Написание функций** в коде
3. **Экспериментирование** через независимое тестирование
4. **Интеграция** в следующем этапе

### Принципы
- Одна концепция за раз
- Immediate hands-on практика
- Verification through running code
- Явная связь с проектом

## Команды разработки

```bash
# Форматирование кода
black src/ bot/ workers/

# Линтинг
flake8 src/ bot/ workers/

# Тесты
pytest tests/ -v
pytest tests/test_parsers.py -v  # Только парсеры

# Логирование
tail -f logs/bot.log
```

## Дальше

→ Начнём с **Этапа 1: Парсеры** в чате, с самыми основными примерами! 🚀

---

**Создано для обучения Artem**
Python + Backend Development через реальный проект
