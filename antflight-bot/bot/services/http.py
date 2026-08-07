"""Общая обёртка над httpx: ретраи, бэкофф, единый тип ошибки.

Погода, геокодер и GBIF ходят наружу одинаково, поэтому логика попыток живёт
здесь одна, а не в трёх копиях. Бот не должен падать от таймаута внешнего API —
любой отказ превращается в ServiceUnavailable с текстом для пользователя.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

import httpx

log = logging.getLogger(__name__)

DEFAULT_RETRIES = 3
DEFAULT_TIMEOUT = 10.0
DEFAULT_BACKOFF = 1.0

# Что показать пользователю вместо стектрейса.
USER_MESSAGES = {
    "weather": "Погода недоступна, попробуй через минуту.",
    "geocode": "Геокодер недоступен, попробуй через минуту.",
    "gbif": "GBIF недоступен — считаю без проверки находок.",
}
FALLBACK_MESSAGE = "Внешний сервис недоступен, попробуй через минуту."


class ServiceUnavailable(RuntimeError):
    """Внешний сервис не ответил за все попытки."""

    def __init__(self, service: str, cause: BaseException | None = None) -> None:
        self.service = service
        self.__cause__ = cause
        super().__init__(f"{service}: {cause!r}" if cause else service)

    @property
    def user_message(self) -> str:
        return USER_MESSAGES.get(self.service, FALLBACK_MESSAGE)


async def request_json(
    client: httpx.AsyncClient,
    url: str,
    params: dict[str, Any],
    *,
    service: str,
    retries: int = DEFAULT_RETRIES,
    timeout: float = DEFAULT_TIMEOUT,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> dict | list:
    """GET с ретраями и экспоненциальным бэкоффом 1 / 2 / 4 с.

    Возвращает то, что отдал сервер: словарь у Open-Meteo и Overpass, список
    у Nominatim с format=jsonv2. Разбор — на вызывающей стороне.

    Пауз на одну меньше, чем попыток: спать после последней неудачной незачем,
    всё равно сразу отдаём ошибку.
    """
    delay = DEFAULT_BACKOFF
    last_error: BaseException | None = None

    for attempt in range(1, retries + 1):
        try:
            response = await client.get(url, params=params, timeout=timeout)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            last_error = exc
            log.warning(
                "%s: попытка %d/%d не удалась (%s)", service, attempt, retries, exc.__class__.__name__
            )
            if attempt < retries:
                await sleep(delay)
                delay *= 2

    raise ServiceUnavailable(service, last_error)
