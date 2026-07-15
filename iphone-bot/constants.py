"""
Constants for iPhone Arbitrage Bot.
Regex patterns, price limits, valid models, etc.
"""

import re

# ============================================================================
# iPhone Models
# ============================================================================

VALID_IPHONE_MODELS = {
    "iPhone 15 Pro Max",
    "iPhone 15 Pro",
    "iPhone 15 Plus",
    "iPhone 15",
    "iPhone 14 Pro Max",
    "iPhone 14 Pro",
    "iPhone 14 Plus",
    "iPhone 14",
    "iPhone 13 Pro Max",
    "iPhone 13 Pro",
    "iPhone 13 mini",
    "iPhone 13",
    "iPhone 12 Pro Max",
    "iPhone 12 Pro",
    "iPhone 12 mini",
    "iPhone 12",
}

# ============================================================================
# Storage Capacity
# ============================================================================

VALID_CAPACITIES = {
    "64GB", "128GB", "256GB", "512GB", "1TB"
}

# ============================================================================
# Condition States
# ============================================================================

CONDITION_STATES = {
    "ideal": "Идеальное",
    "excellent": "Отличное",
    "good": "Хорошее",
    "fair": "Удовлетворительное",
    "broken": "Неработающее",
}

# ============================================================================
# Price Limits (in rubles)
# ============================================================================

MIN_PRICE = 5000  # Минимум 5000₽
MAX_PRICE = 500000  # Максимум 500000₽

# ============================================================================
# Regex Patterns
# ============================================================================

# Price patterns: "10 500", "10500", "10,500", "10.500"
PRICE_PATTERN = re.compile(r"[\d\s,\.]+")

# Capacity patterns: "256GB", "256 GB", "256gb", "1TB", "1 ТБ"
CAPACITY_PATTERN = re.compile(r"(\d+)\s*(gb|гб|tb|тб)", re.IGNORECASE)

# Color patterns for common iPhone colors
COLOR_PATTERNS = {
    "black": ["черный", "black", "space gray", "space grey"],
    "white": ["белый", "white", "silver"],
    "gold": ["золотой", "gold", "rose gold", "rose"],
    "blue": ["синий", "blue"],
    "red": ["красный", "red", "product red"],
    "purple": ["фиолетовый", "purple"],
    "green": ["зелёный", "green"],
}

# ============================================================================
# Scraper Settings
# ============================================================================

MAX_RETRIES = 3
RETRY_DELAY = 5  # seconds
REQUEST_TIMEOUT = 30  # seconds

# ============================================================================
# Telegram Bot
# ============================================================================

TELEGRAM_CHAT_COMMANDS = [
    "start",
    "search",
    "settings",
    "help",
    "history",
]

# ============================================================================
# Analytics
# ============================================================================

DEFAULT_MIN_MARGIN_THRESHOLD = 15  # %
DEFAULT_MAX_MARGIN_THRESHOLD = 100  # %
