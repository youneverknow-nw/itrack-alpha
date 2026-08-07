"""Поиск точки по названию через геокодер Open-Meteo. Без ключей и лимитов."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Awaitable, Callable

import httpx

from bot.services.http import DEFAULT_RETRIES, DEFAULT_TIMEOUT, request_json

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
MAX_RESULTS = 5


@dataclass(frozen=True)
class Place:
    name: str
    lat: float
    lon: float
    country: str = ""
    country_code: str = ""
    admin1: str = ""
    timezone: str = "UTC"

    @property
    def label(self) -> str:
        """Строка для кнопки: тёзок в выдаче обычно несколько, и без региона
        со страной выбрать из них нельзя."""
        parts = [self.name]
        if self.admin1 and self.admin1 != self.name:
            parts.append(self.admin1)
        if self.country:
            parts.append(self.country)
        return ", ".join(parts)

    @classmethod
    def from_dict(cls, raw: dict) -> "Place":
        return cls(
            name=raw["name"],
            lat=float(raw["latitude"]),
            lon=float(raw["longitude"]),
            country=raw.get("country", "") or "",
            country_code=(raw.get("country_code") or "").upper(),
            admin1=raw.get("admin1", "") or "",
            timezone=raw.get("timezone", "UTC") or "UTC",
        )


class GeocodeClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        retries: int = DEFAULT_RETRIES,
        timeout: float = DEFAULT_TIMEOUT,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._retries = retries
        self._timeout = timeout
        self._sleep = sleep

    async def search(self, query: str, count: int = MAX_RESULTS) -> list[Place]:
        """До `count` вариантов. Пустой список — ничего не нашлось; это не
        ошибка, а нормальный ответ на опечатку в названии."""
        query = query.strip()
        if not query:
            return []

        payload = await request_json(
            self._client,
            GEOCODE_URL,
            {"name": query, "count": count, "language": "ru", "format": "json"},
            service="geocode",
            retries=self._retries,
            timeout=self._timeout,
            sleep=self._sleep,
        )
        return [Place.from_dict(item) for item in payload.get("results") or ()]


# --------------------------------------------------------------------------- #
# Адреса
# --------------------------------------------------------------------------- #

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

# Nominatim просит не чаще запроса в секунду и обязательно с User-Agent.
# Для интерактивной команды этого хватает с запасом.
NOMINATIM_TIMEOUT = 15.0


def _short_label(raw: dict) -> str:
    """Короткая подпись вместо display_name.

    Nominatim отдаёт «Тверская улица, 5, Тверской район, Москва, Центральный
    федеральный округ, 125009, Россия» — в кнопку это не влезает и читается
    плохо. Собираем из частей адреса то, по чему человек узнаёт место.
    """
    address = raw.get("address") or {}
    street = address.get("road") or address.get("neighbourhood") or address.get("suburb")
    house = address.get("house_number")
    settlement = (
        address.get("city")
        or address.get("town")
        or address.get("village")
        or address.get("municipality")
        or address.get("state")
    )

    head = " ".join(p for p in (street, house) if p)
    parts = [p for p in (head, settlement, address.get("country")) if p]
    if parts:
        return ", ".join(parts)
    return (raw.get("display_name") or "").split(",")[0] or "точка"


class NominatimClient:
    """Поиск по адресу: улица, дом, посёлок.

    Геокодер Open-Meteo знает только населённые пункты, а вопрос «что вокруг»
    имеет смысл только на точном адресе: в пределах одной Москвы это разница
    между Тверской и Лосиным Островом.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        retries: int = 2,
        timeout: float = NOMINATIM_TIMEOUT,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._retries = retries
        self._timeout = timeout
        self._sleep = sleep

    async def search(self, query: str, count: int = MAX_RESULTS) -> list[Place]:
        query = query.strip()
        if not query:
            return []

        payload = await request_json(
            self._client,
            NOMINATIM_URL,
            {
                "q": query,
                "format": "jsonv2",
                "limit": count,
                "addressdetails": 1,
                "accept-language": "ru",
            },
            service="geocode",
            retries=self._retries,
            timeout=self._timeout,
            sleep=self._sleep,
        )
        # jsonv2 отдаёт список, а не объект: request_json ждёт dict,
        # поэтому список приходит как есть и разбирается здесь.
        items = payload if isinstance(payload, list) else payload.get("results") or ()

        places: list[Place] = []
        for raw in items:
            address = raw.get("address") or {}
            places.append(
                Place(
                    name=_short_label(raw),
                    lat=float(raw["lat"]),
                    lon=float(raw["lon"]),
                    # country и admin1 пустые намеренно: _short_label уже
                    # собрал их в name, а Place.label склеивает всё подряд
                    # и получалось «…, Москва, Россия, Москва, Россия».
                    country="",
                    country_code=(address.get("country_code") or "").upper(),
                    admin1="",
                    # Таймзону Nominatim не отдаёт. Она приедет из Open-Meteo
                    # вместе с первым прогнозом и там же сохранится.
                    timezone="",
                )
            )
        return places
