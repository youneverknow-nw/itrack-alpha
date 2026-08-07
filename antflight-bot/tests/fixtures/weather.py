"""Сборка синтетических рядов Open-Meteo.

Тест должен читаться как описание погоды, а не как шесть параллельных списков
чисел. Поэтому час описывается одним HourSpec, а build_series раскладывает его
по колонкам ровно так, как это делает настоящий ответ API.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import date as _date, timedelta

from bot.services.scoring import SpeciesProfile, WeatherSeries


def dew_point_from_rh(temp_c: float, rh_pct: float) -> float:
    """Обратная формула Магнуса: из t и rh получить точку росы.

    Open-Meteo отдаёт dew_point_2m готовым, но в тестах на VPD удобнее задавать
    именно относительную влажность — весь смысл проверки в том, что при
    одинаковой rh и разной температуре VPD получается разный.
    """
    alpha = math.log(rh_pct / 100.0) + 17.27 * temp_c / (temp_c + 237.3)
    return 237.3 * alpha / (17.27 - alpha)


@dataclass(frozen=True)
class HourSpec:
    temp: float = 24.0
    dew: float = 18.0
    wind: float = 2.0
    precip: float = 0.0
    pressure: float = 1010.0
    soil: float | None = 0.25
    # None — поля нет в ответе API. Скоринг обязан в этом случае не штрафовать,
    # поэтому «нет данных» и есть значение по умолчанию.
    gust: float | None = None
    soil_t: float | None = None

    def at(self, **changes) -> "HourSpec":
        return replace(self, **changes)


# Час, в который Lasius niger летит охотно: тепло, тихо, влажно, почва мокрая.
IDEAL = HourSpec(temp=26.0, dew=20.0, wind=1.5, precip=0.0, pressure=1008.0, soil=0.28)
# Час, в который не летит никто: холод и ветер.
BAD = HourSpec(temp=11.0, dew=4.0, wind=7.5, precip=0.0, pressure=1016.0, soil=0.08)


def build_series(
    hours: list[HourSpec],
    *,
    start: str = "2026-07-15T00:00",
    sunset: str | dict[str, str] = "21:00",
    timezone: str = "Europe/Moscow",
) -> WeatherSeries:
    """Ряд из готовых почасовых описаний, начиная со `start`, шагом в час.

    sunset — либо 'HH:MM' на все даты ряда, либо словарь {дата: 'HH:MM'}.
    """
    start_date = _date.fromisoformat(start[:10])
    start_hour = int(start[11:13])

    times: list[str] = []
    for offset in range(len(hours)):
        total = start_hour + offset
        stamp_date = start_date + timedelta(days=total // 24)
        times.append(f"{stamp_date.isoformat()}T{total % 24:02d}:00")

    sunset_by_date: dict[str, str] = {}
    for stamp in times:
        day = stamp[:10]
        if day in sunset_by_date:
            continue
        hhmm = sunset[day] if isinstance(sunset, dict) else sunset
        sunset_by_date[day] = f"{day}T{hhmm}"

    return WeatherSeries(
        time=times,
        temperature_2m=[h.temp for h in hours],
        dew_point_2m=[h.dew for h in hours],
        precipitation=[h.precip for h in hours],
        surface_pressure=[h.pressure for h in hours],
        wind_speed_10m=[h.wind for h in hours],
        soil_moisture_0_to_1cm=[h.soil for h in hours],
        wind_gusts_10m=[h.gust for h in hours],
        soil_temperature_6cm=[h.soil_t for h in hours],
        sunset_by_date=sunset_by_date,
        timezone=timezone,
    )


def flat_series(n_hours: int, spec: HourSpec = IDEAL, **kwargs) -> WeatherSeries:
    """Ряд с одинаковой погодой во всех часах — база, поверх которой тест
    точечно портит или улучшает нужные часы."""
    return build_series([spec] * n_hours, **kwargs)


def open_meteo_payload(
    hours: list[HourSpec] | None = None,
    *,
    start: str = "2026-07-15T00:00",
    sunset: str = "21:00",
    sunrise: str = "04:45",
    timezone: str = "Europe/Moscow",
    utc_offset_seconds: int = 3 * 3600,
) -> dict:
    """Ответ Open-Meteo в том виде, в каком он приходит по сети.

    Нужен там, где проверяется разбор ответа: WeatherSeries.from_open_meteo
    и WeatherClient не должны тестироваться на уже разобранных объектах.
    """
    hours = hours if hours is not None else [IDEAL] * 72
    series = build_series(hours, start=start, sunset=sunset, timezone=timezone)
    dates = sorted(series.sunset_by_date)

    return {
        "timezone": timezone,
        "utc_offset_seconds": utc_offset_seconds,
        "hourly": {
            "time": list(series.time),
            "temperature_2m": list(series.temperature_2m),
            "relative_humidity_2m": [70.0] * len(hours),
            "dew_point_2m": list(series.dew_point_2m),
            "precipitation": list(series.precipitation),
            "surface_pressure": list(series.surface_pressure),
            "wind_speed_10m": list(series.wind_speed_10m),
            "soil_moisture_0_to_1cm": list(series.soil_moisture_0_to_1cm),
            # Порывы и температура почвы: если тест их не задал, подставляем
            # правдоподобные значения, как это делает настоящий API.
            "wind_gusts_10m": [
                g if g is not None else w * 1.4
                for g, w in zip(series.wind_gusts_10m, series.wind_speed_10m)
            ],
            "soil_temperature_6cm": [
                st if st is not None else t - 2
                for st, t in zip(series.soil_temperature_6cm, series.temperature_2m)
            ],
        },
        "daily": {
            "time": dates,
            "sunset": [f"{d}T{sunset}" for d in dates],
            "sunrise": [f"{d}T{sunrise}" for d in dates],
        },
    }


def lasius_profile(**overrides) -> SpeciesProfile:
    """Lasius niger. temp_floor=13 и wind_ceiling=6.3 — измеренные пороги
    из Flying Ant Survey, не оценка."""
    base = dict(
        id="lasius_niger",
        anchor="sunset",
        win_start_min=-90,
        win_end_min=60,
        temp_min=20.0,
        temp_opt_lo=24.0,
        temp_opt_hi=29.0,
        temp_max=35.0,
        temp_floor=13.0,
        vpd_max=0.9,
        vpd_ceiling=1.6,
        soil_moisture_min=0.18,
        rain_prev_mm=2.5,
        wind_max=5.0,
        wind_ceiling=6.3,
        months=frozenset({6, 7, 8}),
        peak_months=frozenset({7, 8}),
        founding="claustral",
    )
    base.update(overrides)
    return SpeciesProfile(**base)


def cataglyphis_profile(**overrides) -> SpeciesProfile:
    """Бегунок степной: дневной вид, окно по циферблату, термофил."""
    base = dict(
        id="cataglyphis_aenescens",
        anchor="clock",
        hour_from=11,
        hour_to=16,
        temp_min=27.0,
        temp_opt_lo=31.0,
        temp_opt_hi=38.0,
        temp_max=46.0,
        temp_floor=23.0,
        vpd_max=2.2,
        vpd_ceiling=3.5,
        soil_moisture_min=0.08,
        rain_prev_mm=1.0,
        wind_max=6.0,
        wind_ceiling=8.0,
        months=frozenset({6, 7, 8}),
        peak_months=frozenset({7}),
        founding="claustral",
    )
    base.update(overrides)
    return SpeciesProfile(**base)
