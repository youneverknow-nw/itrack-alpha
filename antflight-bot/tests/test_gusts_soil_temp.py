"""Порывы ветра и температура почвы.

Оба поля Open-Meteo отдаёт тем же запросом. Порывы не запрашивались вовсе,
температура почвы приезжала и лежала мёртвым грузом — использовалась только
в тексте «Синоптики», в формулу не входила.
"""

from __future__ import annotations

import pytest

from bot.services.brief import synoptics, why_line
from bot.services.scoring import (
    GUST_CEILING_FACTOR,
    GUST_PENALTY,
    SOIL_TEMP_PENALTY,
    BLOCK_GUST_CEILING,
    WeatherSeries,
    gust_damping,
    score_day,
    score_series,
    soil_temp_damping,
)
from tests.fixtures import HourSpec, build_series, lasius_profile, open_meteo_payload

DAY0, DAY1, DAY2 = "2026-07-15", "2026-07-16", "2026-07-17"
CALM = HourSpec(temp=26, dew=23, wind=2.0, soil=0.28, pressure=1010)


def three_days(day0, day1, day2):
    return build_series(
        [day0] * 24 + [day1] * 24 + [day2] * 24,
        start=f"{DAY0}T00:00",
        sunset="21:00",
    )


def hour_at(series, date, hour):
    return next(h for h in series if h.date == date and h.hour == hour)


# --------------------------------------------------------------------------- #
# Порывы
# --------------------------------------------------------------------------- #


def test_gusty_wind_scores_lower_than_steady_wind():
    """Ровные 2 м/с матка терпит, рваные 2 со шквалами до 9 — нет.
    Раньше оба часа получали одинаковый f_wind."""
    profile = lasius_profile()
    steady = three_days(CALM, CALM, CALM)
    gusty = three_days(CALM, CALM.at(gust=9.0), CALM)

    calm_day = score_day(steady, profile, DAY1)
    rough_day = score_day(gusty, profile, DAY1)

    assert rough_day.score < calm_day.score
    assert rough_day.best.factors["f_wind"] < calm_day.best.factors["f_wind"]


def test_gust_within_comfortable_ceiling_is_free():
    """Слабая порывистость нормальна и штрафоваться не должна."""
    profile = lasius_profile()   # wind_max = 5
    assert gust_damping(4.0, profile.wind_max) == 1.0
    assert gust_damping(5.0, profile.wind_max) == 1.0


def test_gust_penalty_grows_and_is_bounded():
    profile = lasius_profile()
    weak = gust_damping(6.5, profile.wind_max)
    strong = gust_damping(10.0, profile.wind_max)

    assert 1.0 > weak > strong
    assert strong == pytest.approx(1.0 - GUST_PENALTY)   # глубже не проседает


def test_missing_gusts_are_not_a_penalty():
    """Нет поля в ответе API — не повод занижать скор."""
    assert gust_damping(None, 5.0) == 1.0

    profile = lasius_profile()
    without = score_day(three_days(CALM, CALM, CALM), profile, DAY1)
    with_calm_gust = score_day(three_days(CALM, CALM.at(gust=2.5), CALM), profile, DAY1)

    assert without.score == with_calm_gust.score


def test_violent_gusts_block_the_flight_outright():
    """Шквал вдвое выше жёсткого потолка — лёта нет, как бы ни было тепло."""
    profile = lasius_profile()   # wind_ceiling = 6.3
    violent = CALM.at(gust=profile.wind_ceiling * GUST_CEILING_FACTOR + 1)
    day = score_day(three_days(violent, violent, violent), profile, DAY1)

    assert day.score == 0
    assert day.best.blocked_by == BLOCK_GUST_CEILING


def test_gust_just_under_the_ceiling_still_flies():
    profile = lasius_profile()
    edge = CALM.at(gust=profile.wind_ceiling * GUST_CEILING_FACTOR - 0.5)
    day = score_day(three_days(edge, edge, edge), profile, DAY1)

    assert day.score > 0
    assert day.best.blocked_by is None


# --------------------------------------------------------------------------- #
# Температура почвы
# --------------------------------------------------------------------------- #


def test_cold_soil_lowers_the_score_even_when_wet():
    """Тёплый вечер над холодной землёй в начале сезона обманчив:
    матке негде закопаться, а колонии нечего выпускать."""
    profile = lasius_profile()
    warm = three_days(CALM, CALM.at(soil_t=18.0), CALM)
    cold = three_days(CALM, CALM.at(soil_t=8.0), CALM)

    warm_day = score_day(warm, profile, DAY1)
    cold_day = score_day(cold, profile, DAY1)

    assert cold_day.score < warm_day.score
    assert cold_day.best.factors["f_soil"] < warm_day.best.factors["f_soil"]
    # Влага при этом одинаковая — просело именно из-за холода.
    assert cold_day.best.soil_moisture == warm_day.best.soil_moisture


def test_soil_temp_threshold_comes_from_the_species_floor():
    """Отдельного поля в YAML нет намеренно: почва идёт за воздухом
    с отставанием, и физиологический пол вида — разумный ориентир."""
    lasius = lasius_profile()          # temp_floor = 13
    assert soil_temp_damping(17.0, lasius) == 1.0        # выше floor+3
    assert soil_temp_damping(10.0, lasius) == pytest.approx(1.0 - SOIL_TEMP_PENALTY)

    thermophile = lasius_profile(temp_floor=20.0, temp_min=24.0, temp_opt_lo=27.0)
    # Та же почва в 17 °C для термофила уже холодная.
    assert soil_temp_damping(17.0, thermophile) < 1.0


def test_missing_soil_temperature_is_not_a_penalty():
    profile = lasius_profile()
    assert soil_temp_damping(None, profile) == 1.0

    without = score_day(three_days(CALM, CALM, CALM), profile, DAY1)
    assert without.best.factors["f_soil"] == 1.0


def test_soil_temp_never_zeroes_the_soil_factor():
    """Приглушка, а не приговор: мёрзлая земля роняет вдвое, но не в ноль."""
    profile = lasius_profile()
    frozen = score_day(three_days(CALM, CALM.at(soil_t=-5.0), CALM), profile, DAY1)

    assert frozen.best.factors["f_soil"] == pytest.approx(1.0 - SOIL_TEMP_PENALTY)
    assert frozen.score > 0


# --------------------------------------------------------------------------- #
# Оба поля доезжают из ответа API
# --------------------------------------------------------------------------- #


def test_both_fields_are_parsed_from_the_api_response():
    payload = open_meteo_payload([CALM.at(gust=7.0, soil_t=15.0)] * 72)
    series = WeatherSeries.from_open_meteo(payload)

    assert series.wind_gusts_10m[0] == 7.0
    assert series.soil_temperature_6cm[0] == 15.0


def test_weather_client_requests_gusts():
    from bot.services.weather import HOURLY_FIELDS

    assert "wind_gusts_10m" in HOURLY_FIELDS
    assert "soil_temperature_6cm" in HOURLY_FIELDS


# --------------------------------------------------------------------------- #
# Их видно в сводке
# --------------------------------------------------------------------------- #


def test_synoptics_mentions_gusts_only_when_they_stand_out():
    profile = lasius_profile()
    gusty = three_days(CALM, CALM.at(gust=9.0), CALM)
    quiet = three_days(CALM, CALM.at(gust=2.2), CALM)

    loud = synoptics(gusty, hour_at(score_series(gusty, profile), DAY1, 21))
    calm = synoptics(quiet, hour_at(score_series(quiet, profile), DAY1, 21))

    assert "порывами" in loud
    assert "порывами" not in calm   # 2.2 при среднем 2.0 — не новость


def test_synoptics_reports_soil_temperature():
    profile = lasius_profile()
    series = three_days(CALM, CALM.at(soil_t=15.0), CALM)
    text = synoptics(series, hour_at(score_series(series, profile), DAY1, 21))

    assert "прогрета до 15" in text


def test_cold_wet_soil_is_not_called_dry():
    """«Почва сухая» над мокрой, но холодной землёй формально верно по числу,
    а по смыслу враньё."""
    profile = lasius_profile()
    cold = three_days(CALM, CALM.at(soil_t=2.0, wind=6.0), CALM)
    day = score_day(cold, profile, DAY1)

    reason = why_line(cold, day)

    if day.best.weakest_factor() == "f_soil":
        assert "сухая" not in reason
        assert "холодная" in reason
