"""Тесты клиента Open-Meteo: разбор ответа, кэш, ретраи."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from bot.services.http import ServiceUnavailable
from bot.services.weather import (
    CACHE_TTL_S,
    FORECAST_URL,
    WeatherClient,
    local_hour_index,
    local_today,
)
from tests.fixtures import HourSpec, open_meteo_payload


class FakeClock:
    """Управляемое монотонное время: TTL нельзя проверять реальным sleep."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Recorder:
    """Транспорт-заглушка: считает запросы и отдаёт заданные ответы."""

    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses[min(len(self.requests) - 1, len(self.responses) - 1)]
        if isinstance(item, Exception):
            raise item
        return item

    @property
    def calls(self) -> int:
        return len(self.requests)


def ok(payload: dict | None = None) -> httpx.Response:
    return httpx.Response(200, json=payload if payload is not None else open_meteo_payload())


def make_client(handler, **kwargs) -> tuple[WeatherClient, list[float]]:
    """Клиент с подменённым транспортом и записываемыми паузами бэкоффа."""
    delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return WeatherClient(http, sleep=fake_sleep, **kwargs), delays


# --------------------------------------------------------------------------- #
# Разбор ответа
# --------------------------------------------------------------------------- #


async def test_fetch_parses_payload_into_series():
    recorder = Recorder(ok())
    client, _ = make_client(recorder)

    series = await client.fetch(55.75, 37.62)

    assert len(series) == 72
    assert series.timezone == "Europe/Moscow"
    assert series.utc_offset_seconds == 3 * 3600
    assert series.sunset_by_date["2026-07-15"] == "2026-07-15T21:00"
    assert series.sunrise_by_date["2026-07-15"] == "2026-07-15T04:45"
    # rh и температура почвы в скоринг не идут, но должны доехать до сводки.
    assert len(series.relative_humidity_2m) == 72
    assert len(series.soil_temperature_6cm) == 72


async def test_request_carries_every_field_the_scoring_needs():
    recorder = Recorder(ok())
    client, _ = make_client(recorder)

    await client.fetch(55.75, 37.62)
    params = dict(httpx.URL(str(recorder.requests[0].url)).params)

    assert params["timezone"] == "auto"
    assert params["wind_speed_unit"] == "ms"
    assert params["past_days"] == "2"
    assert params["forecast_days"] == "7"
    assert params["daily"] == "sunset,sunrise"
    for field in ("temperature_2m", "dew_point_2m", "soil_moisture_0_to_1cm", "surface_pressure"):
        assert field in params["hourly"]
    assert str(recorder.requests[0].url).startswith(FORECAST_URL)


async def test_null_soil_moisture_is_passed_through_untouched():
    """Подменять null на этом уровне нельзя: scoring сам решит, когда падать
    на fallback по осадкам."""
    payload = open_meteo_payload([HourSpec(soil=None)] * 72)
    client, _ = make_client(Recorder(ok(payload)))

    series = await client.fetch(55.75, 37.62)

    assert series.soil_moisture_0_to_1cm[0] is None


# --------------------------------------------------------------------------- #
# Кэш
# --------------------------------------------------------------------------- #


async def test_second_call_within_ttl_does_not_hit_network():
    recorder = Recorder(ok())
    clock = FakeClock()
    client, _ = make_client(recorder, clock=clock)

    await client.fetch(55.75, 37.62)
    clock.advance(CACHE_TTL_S - 1)
    await client.fetch(55.75, 37.62)

    assert recorder.calls == 1


async def test_cache_expires_after_ttl():
    recorder = Recorder(ok())
    clock = FakeClock()
    client, _ = make_client(recorder, clock=clock)

    await client.fetch(55.75, 37.62)
    clock.advance(CACHE_TTL_S + 1)
    await client.fetch(55.75, 37.62)

    assert recorder.calls == 2


async def test_nearby_coordinates_share_one_forecast():
    """Ключ округляется до 0.01° — соседние точки одного двора берут один прогноз."""
    recorder = Recorder(ok())
    client, _ = make_client(recorder)

    await client.fetch(55.7512, 37.6199)
    await client.fetch(55.7514, 37.6201)

    assert recorder.calls == 1


async def test_distant_coordinates_do_not_share_cache():
    recorder = Recorder(ok())
    client, _ = make_client(recorder)

    await client.fetch(55.75, 37.62)
    await client.fetch(21.03, 105.85)

    assert recorder.calls == 2


async def test_concurrent_requests_for_one_point_collapse_into_single_call():
    """Часовая проверка стартует по всем подписчикам разом. Без замка полсотни
    жителей одного города сделали бы полсотни одинаковых запросов."""
    recorder = Recorder(ok())
    client, _ = make_client(recorder)

    await asyncio.gather(*(client.fetch(55.75, 37.62) for _ in range(20)))

    assert recorder.calls == 1


# --------------------------------------------------------------------------- #
# Отказы
# --------------------------------------------------------------------------- #


async def test_transient_failure_is_retried():
    recorder = Recorder(httpx.ConnectError("boom"), ok())
    client, delays = make_client(recorder)

    series = await client.fetch(55.75, 37.62)

    assert len(series) == 72
    assert recorder.calls == 2
    assert delays == [1.0]


async def test_all_attempts_failing_raises_with_user_facing_message():
    recorder = Recorder(httpx.ConnectError("boom"))
    client, delays = make_client(recorder)

    with pytest.raises(ServiceUnavailable) as excinfo:
        await client.fetch(55.75, 37.62)

    assert recorder.calls == 3
    assert delays == [1.0, 2.0]  # спать после последней попытки незачем
    assert excinfo.value.user_message == "Погода недоступна, попробуй через минуту."


async def test_http_error_status_is_retried_too():
    recorder = Recorder(httpx.Response(503), httpx.Response(503), ok())
    client, _ = make_client(recorder)

    series = await client.fetch(55.75, 37.62)

    assert len(series) == 72
    assert recorder.calls == 3


async def test_failed_request_is_not_cached():
    recorder = Recorder(httpx.ConnectError("boom"))
    client, _ = make_client(recorder)

    with pytest.raises(ServiceUnavailable):
        await client.fetch(55.75, 37.62)

    assert client.cache_size == 0


# --------------------------------------------------------------------------- #
# Локальное время точки
# --------------------------------------------------------------------------- #


async def test_local_today_uses_point_offset_not_server_timezone(monkeypatch):
    """Бот в Москве обязан правильно понимать, какое сейчас число во Вьетнаме."""
    import bot.services.weather as weather_module

    class FrozenDatetime(weather_module.datetime):
        @classmethod
        def now(cls, tz=None):
            # 18:00 UTC: в Москве (+3) ещё 21:00 пятнадцатого,
            # в Ханое (+7) уже 01:00 шестнадцатого.
            return weather_module.datetime(2026, 7, 15, 18, 0, tzinfo=weather_module.timezone.utc)

    monkeypatch.setattr(weather_module, "datetime", FrozenDatetime)

    hanoi = Recorder(ok(open_meteo_payload(timezone="Asia/Ho_Chi_Minh", utc_offset_seconds=7 * 3600)))
    moscow = Recorder(ok(open_meteo_payload(timezone="Europe/Moscow", utc_offset_seconds=3 * 3600)))

    hanoi_client, _ = make_client(hanoi)
    moscow_client, _ = make_client(moscow)

    hanoi_series = await hanoi_client.fetch(21.03, 105.85)
    moscow_series = await moscow_client.fetch(55.75, 37.62)

    assert local_today(hanoi_series) == "2026-07-16"
    assert local_today(moscow_series) == "2026-07-15"


async def test_local_hour_index_returns_minus_one_outside_series():
    recorder = Recorder(ok(open_meteo_payload(start="1999-01-01T00:00")))
    client, _ = make_client(recorder)

    series = await client.fetch(55.75, 37.62)

    assert local_hour_index(series) == -1
