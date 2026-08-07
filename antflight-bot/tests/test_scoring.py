"""Тесты скоринга. Покрывают каждый пункт блока «Тесты» из ТЗ."""

from __future__ import annotations

import time

import pytest

from bot.services import scoring as sc
from bot.services.scoring import (
    SpeciesProfile,
    in_window,
    refractory_factor,
    score_day,
    score_series,
    sunset_offset,
    vapor_pressure_deficit,
)
from tests.fixtures import (
    HourSpec,
    build_series,
    cataglyphis_profile,
    dew_point_from_rh,
    flat_series,
    lasius_profile,
)

DAY0, DAY1, DAY2 = "2026-07-15", "2026-07-16", "2026-07-17"
# Закат 21:00, окно Lasius [-90, +60] → в окне часы 20:00, 21:00, 22:00.
SUNSET = "21:00"


def three_days(day0: HourSpec, day1: HourSpec, day2: HourSpec, **kwargs):
    """Три полных суток, чтобы у среднего дня были и i-12 для давления,
    и i-24 для recovery, и 36 часов будущего для тренда."""
    return build_series(
        [day0] * 24 + [day1] * 24 + [day2] * 24,
        start=f"{DAY0}T00:00",
        sunset=SUNSET,
        **kwargs,
    )


def hour_at(series, date: str, hour: int):
    return next(h for h in series if h.date == date and h.hour == hour)


# --------------------------------------------------------------------------- #
# Базовые сценарии
# --------------------------------------------------------------------------- #


def test_ideal_evening_after_rain_scores_above_go_threshold():
    """Тёплый тихий вечер по влажной почве после серых суток — «выходи»."""
    series = three_days(
        HourSpec(temp=19, dew=13, wind=4.0, soil=0.20, pressure=1018),
        HourSpec(temp=26, dew=23, wind=1.5, soil=0.28, pressure=1008),
        HourSpec(temp=16, dew=10, wind=5.5, soil=0.15, pressure=1008),
    )
    day = score_day(series, lasius_profile(), DAY1)

    assert day.score > sc.SCORE_GO
    assert day.verdict == "go"
    assert day.best is not None and day.best.hour in (20, 21, 22)
    assert day.window == (f"{DAY1}T20:00", f"{DAY1}T22:00")


def test_heat_with_dry_soil_is_held_back_by_soil_factor():
    """Жара без дождя: тепла хватает, но земля не копается."""
    series = flat_series(
        72,
        HourSpec(temp=33, dew=30, wind=2.0, soil=0.05, pressure=1013),
        start=f"{DAY0}T00:00",
        sunset=SUNSET,
    )
    day = score_day(series, lasius_profile(), DAY1)

    assert day.score < sc.SCORE_STANDBY
    assert day.best.weakest_factor() == "f_soil"
    assert day.best.factors["f_soil"] == 0.0
    # Именно почва, а не температура: тепла в целом достаточно.
    assert day.best.factors["f_temp"] > 0.3


def test_active_rain_during_flight_hour_collapses_score():
    """Ливень в час лёта — не «влажно, хорошо», а «сидят под землёй»."""
    dry = three_days(
        HourSpec(temp=19, dew=13, wind=4.0, soil=0.20, pressure=1018),
        HourSpec(temp=26, dew=23, wind=1.5, soil=0.28, pressure=1008),
        HourSpec(temp=16, dew=10, wind=5.5, soil=0.15, pressure=1008),
    )
    wet = three_days(
        HourSpec(temp=19, dew=13, wind=4.0, soil=0.20, pressure=1018),
        HourSpec(temp=26, dew=23, wind=1.5, soil=0.28, pressure=1008, precip=1.0),
        HourSpec(temp=16, dew=10, wind=5.5, soil=0.15, pressure=1008),
    )
    profile = lasius_profile()
    dry_score = score_day(dry, profile, DAY1).score
    wet_score = score_day(wet, profile, DAY1).score

    # Q не зависит от осадков, значит тренд и пороги те же — разница ровно в множителе wet.
    assert wet_score == pytest.approx(dry_score * 0.30, abs=1)


def test_hour_outside_window_is_exactly_zero():
    series = three_days(
        HourSpec(temp=26, dew=23, wind=1.5, soil=0.28, pressure=1008),
        HourSpec(temp=26, dew=23, wind=1.5, soil=0.28, pressure=1008),
        HourSpec(temp=26, dew=23, wind=1.5, soil=0.28, pressure=1008),
    )
    noon = hour_at(score_series(series, lasius_profile()), DAY1, 12)

    assert noon.score == 0
    assert noon.blocked_by == sc.BLOCK_OUT_OF_WINDOW
    # Погода при этом отличная — обнулило именно окно, а не условия.
    assert noon.factors["f_temp"] == 1.0


# --------------------------------------------------------------------------- #
# Тренд — ключевое
# --------------------------------------------------------------------------- #

_MARGINAL = HourSpec(temp=21, dew=18, wind=3.0, soil=0.25, pressure=1013)
_BETTER_AHEAD = HourSpec(temp=27, dew=23, wind=1.0, soil=0.25, pressure=1013)
_WORSE_AHEAD = HourSpec(temp=14, dew=8, wind=6.5, soil=0.25, pressure=1013)


def test_improving_forecast_scores_lower_than_worsening_one():
    """Одна и та же погода сейчас, разное будущее.

    Впереди лучше — колонии придержатся. Впереди хуже — полетят по нижней
    границе физиологии. Скор обязан это различать, и в обе стороны.
    """
    profile = lasius_profile()
    improving = score_day(three_days(_MARGINAL, _MARGINAL, _BETTER_AHEAD), profile, DAY1)
    worsening = score_day(three_days(_MARGINAL, _MARGINAL, _WORSE_AHEAD), profile, DAY1)

    assert improving.score < worsening.score

    # Знак «впереди лучше»: терпение есть, срочности нет.
    assert improving.best.patience > 0.15
    assert improving.best.urgency == 0.0
    assert improving.best.trend > 0

    # Знак «окно закрывается»: наоборот.
    assert worsening.best.urgency > 0.15
    assert worsening.best.patience == 0.0
    assert worsening.best.trend < 0


# --------------------------------------------------------------------------- #
# Плавающие пороги и жёсткие пол/потолок
# --------------------------------------------------------------------------- #

# t=18 лежит между temp_floor (13) и temp_min (20) — сам по себе такой час
# нелётный, но при закрывающемся окне порог опускается ниже него.
_COOL = HourSpec(temp=18, dew=17, wind=0.5, soil=0.25, pressure=1013)
_STORM = HourSpec(temp=8, dew=-10, wind=12.0, soil=0.25, pressure=1013)


_WARM = HourSpec(temp=26, dew=23, wind=1.5, soil=0.25, pressure=1013)


def _warm_evening_with_cool_tail(last_day: HourSpec):
    """Тёплый вечер, у которого последний час окна проседает до 18 °C.

    Ради этой формы всё и затевалось: сам по себе такой час нелётный, но он
    хвост тёплого вечера, и решение принимает вечер целиком.
    """
    day = [_WARM] * 24
    day[22] = _COOL  # 22:00 — последний час окна [-90, +60] при закате 21:00
    return build_series(
        [_WARM] * 24 + day + [last_day] * 24,
        start=f"{DAY0}T00:00",
        sunset=SUNSET,
    )


def test_floating_threshold_opens_hour_that_urgency_zero_rejects():
    profile = lasius_profile()

    closing = hour_at(score_series(_warm_evening_with_cool_tail(_STORM), profile), DAY1, 22)
    steady = hour_at(score_series(_warm_evening_with_cool_tail(_WARM), profile), DAY1, 22)

    # Впереди шторм: срочность у всего вечера, порог опустился ниже 18 °C.
    assert closing.urgency > 0.7
    assert closing.factors["f_temp"] > 0.3
    assert closing.score > 0

    # Ровная погода: срочности нет, порог остался на 20 °C — ровно ноль.
    assert steady.urgency == 0.0
    assert steady.score == 0
    assert steady.blocked_by == sc.BLOCK_BELOW_TEMP_MIN


def test_trend_is_shared_across_the_whole_flight_window():
    """Прохладный хвост наследует срочность вечера, а не считает её по себе.

    Своя Q у такого часа не превышает 0.5 (ниже temp_min слагаемое q_temp
    зануляется), поэтому почасовой тренд упёрся бы в urgency ≈ 0.3.
    """
    series = _warm_evening_with_cool_tail(_STORM)
    hours = score_series(series, lasius_profile())
    windowed = [h for h in hours if h.date == DAY1 and h.in_window]

    assert {h.hour for h in windowed} == {20, 21, 22}
    assert len({round(h.urgency, 9) for h in windowed}) == 1  # одна срочность на всех

    tail = hour_at(hours, DAY1, 22)
    assert tail.q <= 0.5  # своей срочности хватило бы максимум на 0.3
    assert tail.urgency > 0.7


def test_uniformly_cool_window_gets_only_modest_urgency():
    """Граница подхода: если весь вечер прохладный, сравнивать не с чем.

    Вечер при 18 °C перед штормом даёт срочность ≈ 0.37 — порог опускается
    примерно на 2,5 °C, а не до temp_floor. Это осознанно: колонии не с чем
    сравнивать, если хорошего окна не было и сегодня.
    """
    cool = hour_at(score_series(three_days(_COOL, _COOL, _STORM), lasius_profile()), DAY1, 21)

    assert 0.3 < cool.urgency < 0.5
    assert cool.score > 0

    steady = hour_at(score_series(three_days(_COOL, _COOL, _COOL), lasius_profile()), DAY1, 21)
    assert steady.score == 0
    assert steady.blocked_by == sc.BLOCK_BELOW_TEMP_MIN


def test_hard_temperature_floor_is_never_broken():
    """temp_floor — физиологический предел, срочность его не двигает."""
    below = _COOL.at(temp=lasius_profile().temp_floor - 0.1)
    day = score_day(three_days(below, below, _STORM), lasius_profile(), DAY1)
    windowed = [h for h in day.hours if h.in_window]

    assert day.score == 0
    assert all(h.score == 0 for h in windowed)
    assert all(h.blocked_by == sc.BLOCK_TEMP_FLOOR for h in windowed)
    # И это при том, что срочность в окне есть — просто она ничего не решает.
    assert max(h.urgency for h in windowed) > 0.3


def test_hard_wind_ceiling_is_never_broken():
    profile = lasius_profile()
    gale = HourSpec(temp=26, dew=23, wind=profile.wind_ceiling + 0.1, soil=0.28, pressure=1013)
    day = score_day(three_days(gale, gale, _STORM), profile, DAY1)

    assert day.score == 0
    assert day.best.blocked_by == sc.BLOCK_WIND_CEILING


def test_hard_vpd_ceiling_is_never_broken():
    """Сухой раскалённый воздух: матка не долетит до места основания."""
    profile = lasius_profile()
    arid = HourSpec(temp=33, dew=5, wind=1.0, soil=0.28, pressure=1013)
    day = score_day(three_days(arid, arid, _STORM), profile, DAY1)

    assert vapor_pressure_deficit(33, 5) > profile.vpd_ceiling
    assert day.score == 0
    assert day.best.blocked_by == sc.BLOCK_VPD_CEILING


def test_perfect_hour_has_zero_patience_and_no_hold_penalty():
    """Q = 1.0 даёт patience = 0 само по себе, без отдельной проверки в коде."""
    perfect = HourSpec(temp=26, dew=25, wind=0.0, soil=0.28, pressure=1013)
    day = score_day(three_days(perfect, perfect, perfect), lasius_profile(), DAY1)

    assert day.best.q == pytest.approx(1.0)
    assert day.best.patience == 0.0
    assert day.best.trend <= 0


# --------------------------------------------------------------------------- #
# Окна
# --------------------------------------------------------------------------- #


def test_clock_window_wraps_over_midnight():
    profile = cataglyphis_profile(hour_from=22, hour_to=2)
    sunsets = {DAY1: f"{DAY1}T21:00"}

    inside = [22, 23, 0, 1, 2]
    for hour in range(24):
        stamp = f"{DAY1}T{hour:02d}:00"
        assert in_window(stamp, profile, sunsets) is (hour in inside), stamp


def test_clock_window_normal_order():
    profile = cataglyphis_profile()  # 11..16
    sunsets = {DAY1: f"{DAY1}T21:00"}

    assert in_window(f"{DAY1}T13:00", profile, sunsets)
    assert not in_window(f"{DAY1}T10:00", profile, sunsets)
    assert not in_window(f"{DAY1}T17:00", profile, sunsets)


def test_sunset_window_is_the_same_offset_in_summer_and_winter():
    """Один и тот же «за полчаса до заката» — разный час на циферблате."""
    profile = lasius_profile()  # окно [-90, +60]

    summer_sunset = "2026-07-15T21:00"
    winter_sunset = "2026-01-15T16:30"

    summer_in, winter_in = "2026-07-15T20:30", "2026-01-15T16:00"
    summer_out, winter_out = "2026-07-15T19:00", "2026-01-15T14:30"

    assert sunset_offset(summer_in, summer_sunset) == -30
    assert sunset_offset(winter_in, winter_sunset) == -30

    for stamp, sunset in ((summer_in, summer_sunset), (winter_in, winter_sunset)):
        assert in_window(stamp, profile, {stamp[:10]: sunset})
    for stamp, sunset in ((summer_out, summer_sunset), (winter_out, winter_sunset)):
        assert not in_window(stamp, profile, {stamp[:10]: sunset})

    # Смещение одинаковое, абсолютный час — нет. Ради этого всё и затевалось.
    assert sc.hour_of(summer_in) != sc.hour_of(winter_in)


def test_sunset_window_survives_after_midnight_hours():
    """01:00 при закате 21:30 — это +210 от вчерашнего заката, а не -1230."""
    assert sunset_offset("2026-07-16T01:00", "2026-07-16T21:30") == 210


def test_missing_sunset_closes_the_window_instead_of_crashing():
    assert not in_window(f"{DAY1}T20:30", lasius_profile(), {})


# --------------------------------------------------------------------------- #
# VPD
# --------------------------------------------------------------------------- #


def test_same_humidity_different_temperature_gives_different_vpd():
    """Главная причина, почему в формуле VPD, а не rh."""
    rh = 60.0
    hot, cold = 32.0, 18.0
    vpd_hot = vapor_pressure_deficit(hot, dew_point_from_rh(hot, rh))
    vpd_cold = vapor_pressure_deficit(cold, dew_point_from_rh(cold, rh))

    assert vpd_hot > vpd_cold * 2

    profile = lasius_profile()
    hot_series = flat_series(
        72,
        HourSpec(temp=hot, dew=dew_point_from_rh(hot, rh), wind=1.0, soil=0.25),
        start=f"{DAY0}T00:00",
        sunset=SUNSET,
    )
    cold_series = flat_series(
        72,
        HourSpec(temp=cold, dew=dew_point_from_rh(cold, rh), wind=1.0, soil=0.25),
        start=f"{DAY0}T00:00",
        sunset=SUNSET,
    )
    hot_hour = hour_at(score_series(hot_series, profile), DAY1, 21)
    cold_hour = hour_at(score_series(cold_series, profile), DAY1, 21)

    assert hot_hour.factors["f_vpd"] < cold_hour.factors["f_vpd"]


# --------------------------------------------------------------------------- #
# Влажность почвы и её fallback
# --------------------------------------------------------------------------- #


def test_missing_soil_moisture_falls_back_to_rain_integral():
    """soil_moisture приходит null над водой и в непокрытых регионах —
    в этом случае считаем по дождю, а не падаем."""
    profile = lasius_profile()

    def series_with_rain(rainy: bool):
        hours = []
        for i in range(72):
            # Дождь в окне [i-30, i-3] относительно целевого часа 21:00 второго дня (i=45).
            precip = 0.5 if rainy and 15 <= i <= 24 else 0.0
            hours.append(HourSpec(temp=26, dew=23, wind=1.5, soil=None, pressure=1013, precip=precip))
        return build_series(hours, start=f"{DAY0}T00:00", sunset=SUNSET)

    wet = hour_at(score_series(series_with_rain(True), profile), DAY1, 21)
    dry = hour_at(score_series(series_with_rain(False), profile), DAY1, 21)

    assert wet.soil_from_rain and dry.soil_from_rain
    assert wet.soil_moisture is None
    assert wet.factors["f_soil"] == 1.0
    assert dry.factors["f_soil"] == 0.0
    assert wet.score > dry.score


# --------------------------------------------------------------------------- #
# Рефрактерный период
# --------------------------------------------------------------------------- #


def test_refractory_factor_shape():
    assert refractory_factor(0) == pytest.approx(0.4)
    assert refractory_factor(4) == pytest.approx(1.0)
    assert refractory_factor(None) == 1.0
    assert refractory_factor(10) == 1.0


def test_refractory_factor_is_monotonic():
    steps = [refractory_factor(d / 10) for d in range(0, 41)]
    assert all(b >= a for a, b in zip(steps, steps[1:]))


def test_recent_flight_cuts_the_score():
    series = three_days(
        HourSpec(temp=19, dew=13, wind=4.0, soil=0.20, pressure=1018),
        HourSpec(temp=26, dew=23, wind=1.5, soil=0.28, pressure=1008),
        HourSpec(temp=16, dew=10, wind=5.5, soil=0.15, pressure=1008),
    )
    profile = lasius_profile()
    fresh = score_day(series, profile, DAY1, days_since=None).score
    spent = score_day(series, profile, DAY1, days_since=0).score

    assert spent == pytest.approx(fresh * 0.4, abs=1)
    assert score_day(series, profile, DAY1, days_since=4).score == fresh


# --------------------------------------------------------------------------- #
# Края рядов
# --------------------------------------------------------------------------- #


def test_short_series_does_not_raise_on_missing_history():
    """Первые часы ряда: нет i-12 для давления и i-24 для recovery."""
    series = flat_series(
        6,
        HourSpec(temp=26, dew=23, wind=1.5, soil=0.28, pressure=1013),
        start=f"{DAY0}T00:00",
        sunset=SUNSET,
    )
    hours = score_series(series, lasius_profile())

    assert len(hours) == 6
    assert hours[0].pressure_delta_12h == 0.0
    assert hours[0].recovery == 0.0
    assert hours[0].factors["f_recv"] == 0.5


def test_soil_fallback_on_short_series_does_not_raise():
    series = flat_series(
        2,
        HourSpec(temp=26, dew=23, wind=1.5, soil=None, pressure=1013),
        start=f"{DAY0}T00:00",
        sunset=SUNSET,
    )
    hours = score_series(series, lasius_profile())

    assert hours[0].soil_from_rain
    assert hours[0].factors["f_soil"] == 0.0


# --------------------------------------------------------------------------- #
# Сезонность
# --------------------------------------------------------------------------- #


def test_month_outside_season_zeroes_the_score():
    profile = lasius_profile()
    series = build_series(
        [HourSpec(temp=26, dew=23, wind=1.5, soil=0.28, pressure=1013)] * 72,
        start="2026-10-14T00:00",
        sunset="18:00",
    )
    day = score_day(series, profile, "2026-10-15")

    assert day.score == 0
    assert day.best.blocked_by == sc.BLOCK_OFF_SEASON


def test_off_peak_month_is_damped():
    profile = lasius_profile()  # months 6-8, peak 7-8
    hours = [HourSpec(temp=26, dew=23, wind=1.5, soil=0.28, pressure=1013)] * 72

    peak = score_day(build_series(hours, start="2026-07-14T00:00", sunset=SUNSET), profile, "2026-07-15")
    shoulder = score_day(build_series(hours, start="2026-06-14T00:00", sunset=SUNSET), profile, "2026-06-15")

    assert shoulder.score == pytest.approx(peak.score * sc.OFF_PEAK_FACTOR, abs=1)


# --------------------------------------------------------------------------- #
# Разбор времени не зависит от окружения
# --------------------------------------------------------------------------- #


@pytest.fixture
def process_timezone(monkeypatch):
    """Подменяет TZ процесса и возвращает его обратно вместе с libc-состоянием.

    Одного monkeypatch мало: tzset() кэширует зону внутри libc, и без парного
    вызова после отката соседние тесты поедут вслед за последней зоной.
    """

    def _set(tz: str) -> None:
        monkeypatch.setenv("TZ", tz)
        time.tzset()

    yield _set
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("tz", ["UTC", "Asia/Ho_Chi_Minh", "Europe/Moscow"])
def test_time_parsing_is_independent_of_process_timezone(process_timezone, tz):
    """Open-Meteo при timezone=auto отдаёт уже локальные строки. Если где-то
    пролезет naive datetime, этот тест поймает разъезд между таймзонами."""
    process_timezone(tz)

    series = three_days(
        HourSpec(temp=19, dew=13, wind=4.0, soil=0.20, pressure=1018),
        HourSpec(temp=26, dew=23, wind=1.5, soil=0.28, pressure=1008),
        HourSpec(temp=16, dew=10, wind=5.5, soil=0.15, pressure=1008),
    )
    day = score_day(series, lasius_profile(), DAY1)

    assert sc.hour_of(f"{DAY1}T19:00") == 19
    assert sc.minutes_of(f"{DAY1}T19:45") == 19 * 60 + 45
    assert day.best.time == f"{DAY1}T20:00"
    assert day.score == 94


# --------------------------------------------------------------------------- #
# Профиль вида
# --------------------------------------------------------------------------- #


def test_profile_weights_sum_to_one():
    total = sc.W_TEMP + sc.W_SOIL + sc.W_VPD + sc.W_WIND + sc.W_PRES + sc.W_RECV
    assert total == pytest.approx(1.0)


def test_profile_from_yaml_shape():
    raw = {
        "id": "lasius_niger",
        "anchor": "sunset",
        "win_start_min": -90,
        "win_end_min": 60,
        "months": [6, 7, 8],
        "peak_months": [7, 8],
        "temp_min": 20,
        "temp_opt": [24, 29],
        "temp_max": 35,
        "temp_floor": 13,
        "vpd_max": 0.9,
        "vpd_ceiling": 1.6,
        "soil_moisture_min": 0.18,
        "rain_prev_mm": 2.5,
        "wind_max": 5,
        "wind_ceiling": 6.3,
        "founding": "claustral",
    }
    profile = SpeciesProfile.from_dict(raw)

    assert profile.temp_opt_lo == 24 and profile.temp_opt_hi == 29
    assert profile.months == frozenset({6, 7, 8})
    assert profile.flies


def test_budding_species_is_marked_as_not_flying():
    assert not lasius_profile(founding="budding").flies
    assert not lasius_profile(founding="gamergate").flies


def test_profile_rejects_inverted_thresholds():
    with pytest.raises(ValueError):
        lasius_profile(temp_floor=25)  # выше temp_min
    with pytest.raises(ValueError):
        lasius_profile(wind_ceiling=1.0)  # ниже wind_max
    with pytest.raises(ValueError):
        lasius_profile(anchor="moonrise")


def test_overrides_replace_only_allowed_fields():
    profile = lasius_profile().with_overrides({"temp_min": 18.0, "wind_max": 6.0})
    assert profile.temp_min == 18.0 and profile.wind_max == 6.0

    with pytest.raises(ValueError):
        lasius_profile().with_overrides({"temp_floor": 5.0})


def test_ramp_handles_degenerate_interval():
    assert sc.ramp(5, 3, 3) == 1.0
    assert sc.ramp(1, 3, 3) == 0.0
