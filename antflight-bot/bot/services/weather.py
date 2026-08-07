"""Клиент Open-Meteo с кэшем в памяти.

Ключ кэша округляется до 0.01° (~1 км) — соседние координаты одного двора
делят один прогноз. У Open-Meteo бесплатный лимит порядка 10k запросов в сутки:
при 50 подписчиках и часовых проверках без кэша упрёмся за день.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

import httpx

from bot.services.http import DEFAULT_RETRIES, DEFAULT_TIMEOUT, request_json
from bot.services.scoring import WeatherSeries

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# relative_humidity_2m в скоринг не входит — она нужна блоку «Синоптика»
# в сводке. Не выбрасывать. Остальное считается.
HOURLY_FIELDS = (
    "temperature_2m,relative_humidity_2m,dew_point_2m,precipitation,"
    "surface_pressure,wind_speed_10m,wind_gusts_10m,soil_moisture_0_to_1cm,soil_temperature_6cm"
)
DAILY_FIELDS = "sunset,sunrise"

PAST_DAYS = 2
FORECAST_DAYS = 7
CACHE_TTL_S = 60 * 60
CACHE_PRECISION = 2


@dataclass(frozen=True)
class _CacheEntry:
    series: WeatherSeries
    stored_at: float


class WeatherClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        ttl_s: float = CACHE_TTL_S,
        retries: int = DEFAULT_RETRIES,
        timeout: float = DEFAULT_TIMEOUT,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._ttl = ttl_s
        self._retries = retries
        self._timeout = timeout
        self._clock = clock
        self._sleep = sleep
        self._cache: dict[tuple[float, float], _CacheEntry] = {}
        self._locks: dict[tuple[float, float], asyncio.Lock] = {}

    async def fetch(self, lat: float, lon: float) -> WeatherSeries:
        key = (round(lat, CACHE_PRECISION), round(lon, CACHE_PRECISION))

        cached = self._get_fresh(key)
        if cached is not None:
            return cached

        # Замок на точку: в часовой проверке пятьдесят пользователей одного
        # города стартуют одновременно, и без него они сделают пятьдесят
        # одинаковых запросов вместо одного.
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            cached = self._get_fresh(key)
            if cached is not None:
                return cached

            payload = await request_json(
                self._client,
                FORECAST_URL,
                {
                    "latitude": lat,
                    "longitude": lon,
                    "hourly": HOURLY_FIELDS,
                    "daily": DAILY_FIELDS,
                    "wind_speed_unit": "ms",
                    "timezone": "auto",
                    "past_days": PAST_DAYS,
                    "forecast_days": FORECAST_DAYS,
                },
                service="weather",
                retries=self._retries,
                timeout=self._timeout,
                sleep=self._sleep,
            )
            # soil_moisture_0_to_1cm иногда приходит null (над водой, вне
            # покрытия модели почвы). Ничего не подменяем: scoring сам
            # переключится на fallback по осадкам.
            series = WeatherSeries.from_open_meteo(payload)
            self._store(key, series)
            return series

    def _get_fresh(self, key: tuple[float, float]) -> WeatherSeries | None:
        entry = self._cache.get(key)
        if entry is None:
            return None
        if self._clock() - entry.stored_at >= self._ttl:
            del self._cache[key]
            return None
        return entry.series

    def _store(self, key: tuple[float, float], series: WeatherSeries) -> None:
        now = self._clock()
        self._cache = {
            k: v for k, v in self._cache.items() if now - v.stored_at < self._ttl
        }
        self._cache[key] = _CacheEntry(series=series, stored_at=now)

    @property
    def cache_size(self) -> int:
        return len(self._cache)


def local_now(series: WeatherSeries) -> datetime:
    """Который сейчас час в точке.

    Считается через utc_offset_seconds из ответа Open-Meteo, а не через
    таймзону сервера: бот в Москве обязан правильно понимать вьетнамский вечер.
    Возвращается naive datetime — он представляет локальное время точки и
    сравнивается со строками ряда, где смещения тоже нет.
    """
    return (datetime.now(timezone.utc) + timedelta(seconds=series.utc_offset_seconds)).replace(
        tzinfo=None
    )


def local_today(series: WeatherSeries) -> str:
    return local_now(series).strftime("%Y-%m-%d")


def local_hour_index(series: WeatherSeries) -> int:
    """Индекс текущего часа в ряду. -1, если сейчас вне ряда."""
    stamp = local_now(series).strftime("%Y-%m-%dT%H:00")
    try:
        return list(series.time).index(stamp)
    except ValueError:
        return -1
