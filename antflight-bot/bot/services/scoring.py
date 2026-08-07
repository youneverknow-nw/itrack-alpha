"""Скоринг брачного лёта: чистые функции, никакого I/O.

Модуль ничего не знает ни про БД, ни про Telegram, ни про HTTP. На вход —
почасовые ряды Open-Meteo и профиль вида, на выход — числа и разбивка.
Всё, что требует запроса (days_since по flight_events, сама погода), вызывающий
код достаёт сам и передаёт параметром.

Порядок расчёта — двухпроходный:
  проход 1 (_flyability)  — мгновенная «пролётность» Q по фиксированным порогам;
                            нужна только чтобы понять, куда движется погода;
  проход 2 (score_series) — тренд по Q на уровне окна лёта, плавающие пороги,
                            медленные переменные (почва, давление) и итоговый скор.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Iterable, Sequence

# Пороги вердикта. Меняются здесь и больше нигде.
SCORE_GO = 72
SCORE_STANDBY = 55

# Веса итогового скора. Сумма обязана быть 1.0 (проверяется тестом).
W_TEMP = 0.26
W_SOIL = 0.22
W_VPD = 0.16
W_WIND = 0.13
W_PRES = 0.13
W_RECV = 0.10

# Насколько сильно «придержаться» роняет скор, когда впереди погода лучше.
HOLD_PENALTY = 0.45

# Сколько суток окон лёта смотрим вперёд при оценке тренда.
TREND_LOOKAHEAD_DAYS = 3

# Множитель для месяцев, которые у вида в months, но не в peak_months.
OFF_PEAK_FACTOR = 0.6

# Порывы ветра. Средний ветер и порывы — разные вещи: ровные 5 м/с матка
# терпит, рваные 2–8 м/с со средним 5 сбивают её на взлёте. Порыв не входит
# отдельным слагаемым, а гасит f_wind — иначе пришлось бы перебалансировать
# все веса ради поправки второго порядка.
GUST_PENALTY = 0.5
# Порывы выше жёсткого потолка вида во столько раз — лёта нет вовсе.
GUST_CEILING_FACTOR = 1.8

# Температура почвы. Матке после посадки надо закопаться, а колонии — дозреть:
# верхний слой греется медленнее воздуха, и тёплый вечер над холодной землёй
# в начале сезона обманчив. Гасит f_soil по той же причине, что и порывы.
SOIL_TEMP_PENALTY = 0.5

# Рефрактерный период: во сколько раз режется скор сразу после лёта и за сколько
# суток колония восстанавливается.
REFRACTORY_FLOOR = 0.4
REFRACTORY_RECOVERY_DAYS = 4.0


# --------------------------------------------------------------------------- #
# Математика
# --------------------------------------------------------------------------- #


def clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def clamp01(x: float) -> float:
    return clamp(x, 0.0, 1.0)


def ramp(x: float, a: float, b: float) -> float:
    """Линейный переход 0→1 на отрезке [a, b], за пределами — плато.

    Вырожденный случай a == b превращается в ступеньку: без этой ветки
    получили бы ZeroDivisionError на видах, где комфортный порог совпал
    с жёстким (такое бывает у термофилов после правки через /profile).
    """
    if a == b:
        return 1.0 if x >= b else 0.0
    return clamp01((x - a) / (b - a))


def saturation_vapor_pressure(t_c: float) -> float:
    """Давление насыщенного пара по Магнусу, кПа."""
    return 0.6108 * math.exp(17.27 * t_c / (t_c + 237.3))


def vapor_pressure_deficit(temp_c: float, dew_point_c: float) -> float:
    """VPD, кПа. Физиологически именно он решает, высохнет матка в полёте.

    При одинаковой относительной влажности риск разный в жару и в прохладу,
    поэтому rh в формулу скоринга не входит вообще — только в текст сводки.
    """
    return max(0.0, saturation_vapor_pressure(temp_c) - saturation_vapor_pressure(dew_point_c))


# --------------------------------------------------------------------------- #
# Время
# --------------------------------------------------------------------------- #
# Open-Meteo при timezone=auto отдаёт УЖЕ локальные строки без смещения:
# '2026-08-06T19:00'. Парсить их в datetime нельзя — naive datetime подхватит
# таймзону сервера, и бот в Москве будет считать вьетнамские закаты по MSK.
# Поэтому везде работаем срезами строки.


def date_of(iso: str) -> str:
    return iso[:10]


def month_of(iso: str) -> int:
    return int(iso[5:7])


def hour_of(iso: str) -> int:
    return int(iso[11:13])


def minutes_of(iso: str) -> int:
    """Минуты от локальной полуночи."""
    return int(iso[11:13]) * 60 + int(iso[14:16])


# --------------------------------------------------------------------------- #
# Профиль вида
# --------------------------------------------------------------------------- #

ANCHOR_SUNSET = "sunset"
ANCHOR_CLOCK = "clock"

# Виды с таким способом основания не летают маткой в привычном смысле —
# скор для них не считаем вообще, вызывающий код выводит одну заметку.
NON_FLYING_FOUNDING = frozenset({"budding", "gamergate"})

# Что пользователь может править через /profile. Жёсткие пол/потолок сюда
# намеренно не входят: это физиологический предел вида, а не вкусовая настройка.
OVERRIDABLE_FIELDS = frozenset({
    "temp_min", "vpd_max", "soil_moisture_min", "wind_max", "rain_prev_mm",
    "win_start_min", "win_end_min", "hour_from", "hour_to",
})


@dataclass(frozen=True)
class SpeciesProfile:
    """Пороги одного вида. Ровно то, что нужно скорингу, ни поля больше."""

    id: str
    anchor: str

    temp_min: float
    temp_opt_lo: float
    temp_opt_hi: float
    temp_max: float
    temp_floor: float

    vpd_max: float
    vpd_ceiling: float

    soil_moisture_min: float
    rain_prev_mm: float

    wind_max: float
    wind_ceiling: float

    months: frozenset[int] = frozenset()
    peak_months: frozenset[int] = frozenset()

    # anchor == "sunset": окно задано смещением в минутах от заката
    win_start_min: int = -90
    win_end_min: int = 60
    # anchor == "clock": окно по циферблату
    hour_from: int = 0
    hour_to: int = 23

    founding: str = "claustral"

    def __post_init__(self) -> None:
        if self.anchor not in (ANCHOR_SUNSET, ANCHOR_CLOCK):
            raise ValueError(f"{self.id}: anchor должен быть 'sunset' или 'clock', пришло {self.anchor!r}")
        if not (self.temp_floor <= self.temp_min <= self.temp_opt_lo <= self.temp_opt_hi <= self.temp_max):
            raise ValueError(
                f"{self.id}: температуры должны идти по возрастанию "
                f"temp_floor <= temp_min <= temp_opt <= temp_max"
            )
        if self.vpd_ceiling < self.vpd_max:
            raise ValueError(f"{self.id}: vpd_ceiling не может быть ниже vpd_max")
        if self.wind_ceiling < self.wind_max:
            raise ValueError(f"{self.id}: wind_ceiling не может быть ниже wind_max")
        if self.anchor == ANCHOR_SUNSET and self.win_start_min > self.win_end_min:
            raise ValueError(f"{self.id}: win_start_min должен быть меньше win_end_min")

    @property
    def flies(self) -> bool:
        return self.founding not in NON_FLYING_FOUNDING

    @classmethod
    def from_dict(cls, raw: dict) -> "SpeciesProfile":
        """Собрать профиль из записи species.yaml.

        Живёт здесь, а не в species.py, чтобы правила валидации порогов
        лежали рядом с формулами, которые на эти пороги опираются.
        """
        try:
            opt_lo, opt_hi = raw["temp_opt"]
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{raw.get('id', '?')}: temp_opt должен быть парой [lo, hi]") from exc

        anchor = raw.get("anchor", ANCHOR_SUNSET)
        kwargs: dict = {
            "id": raw["id"],
            "anchor": anchor,
            "temp_min": float(raw["temp_min"]),
            "temp_opt_lo": float(opt_lo),
            "temp_opt_hi": float(opt_hi),
            "temp_max": float(raw["temp_max"]),
            "temp_floor": float(raw["temp_floor"]),
            "vpd_max": float(raw["vpd_max"]),
            "vpd_ceiling": float(raw["vpd_ceiling"]),
            "soil_moisture_min": float(raw["soil_moisture_min"]),
            "rain_prev_mm": float(raw["rain_prev_mm"]),
            "wind_max": float(raw["wind_max"]),
            "wind_ceiling": float(raw["wind_ceiling"]),
            "months": frozenset(raw.get("months", ())),
            "peak_months": frozenset(raw.get("peak_months", ())),
            "founding": raw.get("founding", "claustral"),
        }
        if anchor == ANCHOR_SUNSET:
            kwargs["win_start_min"] = int(raw["win_start_min"])
            kwargs["win_end_min"] = int(raw["win_end_min"])
        else:
            kwargs["hour_from"] = int(raw["hour_from"])
            kwargs["hour_to"] = int(raw["hour_to"])
        return cls(**kwargs)

    def with_overrides(self, overrides: dict[str, float]) -> "SpeciesProfile":
        """Копия профиля с пользовательскими правками из таблицы overrides.

        В БД значения лежат как REAL, поэтому целочисленные поля окна тоже
        приходят float — сравнениям это не мешает, приводить не нужно.
        """
        if not overrides:
            return self
        unknown = set(overrides) - OVERRIDABLE_FIELDS
        if unknown:
            raise ValueError(f"{self.id}: поля {sorted(unknown)} не разрешены к правке")
        return replace(self, **overrides)


# --------------------------------------------------------------------------- #
# Погодные ряды
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class WeatherSeries:
    """Ровно то, что приходит одним запросом Open-Meteo.

    relative_humidity_2m и soil_temperature_6cm в формулу не входят — они нужны
    только блоку «Синоптика» в сводке, поэтому лежат здесь же, но скорингом
    не читаются.
    """

    time: Sequence[str]
    temperature_2m: Sequence[float]
    dew_point_2m: Sequence[float]
    precipitation: Sequence[float]
    surface_pressure: Sequence[float]
    wind_speed_10m: Sequence[float]
    soil_moisture_0_to_1cm: Sequence[float | None]
    sunset_by_date: dict[str, str]
    relative_humidity_2m: Sequence[float | None] = ()
    soil_temperature_6cm: Sequence[float | None] = ()
    wind_gusts_10m: Sequence[float | None] = ()
    sunrise_by_date: dict[str, str] = field(default_factory=dict)
    timezone: str = "UTC"
    # Смещение точки от UTC. Единственный честный способ узнать «который час
    # сейчас там» — без него пришлось бы гадать по таймзоне сервера.
    utc_offset_seconds: int = 0

    def __len__(self) -> int:
        return len(self.time)

    @classmethod
    def from_open_meteo(cls, payload: dict) -> "WeatherSeries":
        hourly = payload["hourly"]
        daily = payload.get("daily", {})
        sunset_by_date = {
            date_of(stamp): stamp
            for stamp in daily.get("sunset", ())
            if stamp
        }
        sunrise_by_date = {
            date_of(stamp): stamp
            for stamp in daily.get("sunrise", ())
            if stamp
        }
        return cls(
            time=hourly["time"],
            temperature_2m=hourly["temperature_2m"],
            dew_point_2m=hourly["dew_point_2m"],
            precipitation=hourly["precipitation"],
            surface_pressure=hourly["surface_pressure"],
            wind_speed_10m=hourly["wind_speed_10m"],
            soil_moisture_0_to_1cm=hourly.get("soil_moisture_0_to_1cm", [None] * len(hourly["time"])),
            relative_humidity_2m=hourly.get("relative_humidity_2m", ()),
            soil_temperature_6cm=hourly.get("soil_temperature_6cm", ()),
            wind_gusts_10m=hourly.get("wind_gusts_10m", ()),
            sunset_by_date=sunset_by_date,
            sunrise_by_date=sunrise_by_date,
            timezone=payload.get("timezone", "UTC"),
            utc_offset_seconds=int(payload.get("utc_offset_seconds", 0)),
        )


# --------------------------------------------------------------------------- #
# Окно лёта
# --------------------------------------------------------------------------- #


def sunset_offset(iso: str, sunset_iso: str) -> int:
    """Минуты от заката: отрицательные — до, положительные — после.

    Нормализация нужна для часов после полуночи: 01:00 при закате 21:30
    даёт сырой offset -1230, а по смыслу это +210 после вчерашнего заката.
    """
    offset = minutes_of(iso) - minutes_of(sunset_iso)
    if offset < -720:
        offset += 1440
    elif offset > 720:
        offset -= 1440
    return offset


def in_window(iso: str, profile: SpeciesProfile, sunset_by_date: dict[str, str]) -> bool:
    if profile.anchor == ANCHOR_SUNSET:
        sunset_iso = sunset_by_date.get(date_of(iso))
        if sunset_iso is None:
            # Нет заката на эту дату (край ряда или полярный день) — окно
            # посчитать нечем, честнее промолчать, чем угадывать.
            return False
        return profile.win_start_min <= sunset_offset(iso, sunset_iso) <= profile.win_end_min

    hour = hour_of(iso)
    if profile.hour_from <= profile.hour_to:
        return profile.hour_from <= hour <= profile.hour_to
    # Окно через полночь: 22 → 2
    return hour >= profile.hour_from or hour <= profile.hour_to


def season_factor(iso: str, profile: SpeciesProfile) -> float:
    """0 — вне сезона, 1 — пик, OFF_PEAK_FACTOR — плечи сезона.

    Считается по месяцу конкретного часа, а не «текущего месяца»: недельный
    прогноз спокойно перешагивает 31 июля, и хвост не должен получать
    августовский множитель за июльские дни.
    """
    month = month_of(iso)
    if profile.months and month not in profile.months:
        return 0.0
    if profile.peak_months and month not in profile.peak_months:
        return OFF_PEAK_FACTOR
    return 1.0


def refractory_factor(days_since: float | None) -> float:
    """Во сколько раз режем скор, если колония недавно уже отлетала.

    Часть локальной популяции синхронна: без этого множителя бот обещает
    «выходи» три дня подряд там, где лететь уже некому.
    """
    if days_since is None:
        return 1.0
    return clamp(
        REFRACTORY_FLOOR + (1.0 - REFRACTORY_FLOOR) * clamp01(days_since / REFRACTORY_RECOVERY_DAYS),
        REFRACTORY_FLOOR,
        1.0,
    )


# --------------------------------------------------------------------------- #
# Проход 1: мгновенная пролётность
# --------------------------------------------------------------------------- #


def _temp_quality(t: float, temp_min: float, profile: SpeciesProfile) -> float:
    """Температурная пригодность. temp_min передаётся отдельно, потому что во
    втором проходе на его место встаёт плавающий temp_min_eff."""
    if t < temp_min:
        return 0.0
    if t <= profile.temp_opt_lo:
        return ramp(t, temp_min, profile.temp_opt_lo)
    if t <= profile.temp_opt_hi:
        return 1.0
    return 1.0 - ramp(t, profile.temp_opt_hi, profile.temp_max)


def flyability(weather: WeatherSeries, profile: SpeciesProfile) -> list[float]:
    """Проход 1: Q — то, что муравей чувствует прямо сейчас.

    Только быстрые переменные (температура, ветер, VPD) и только фиксированные
    пороги профиля. Почва и давление сюда не входят: они медленные, их место
    во втором проходе. Q нужна ровно для одного — определить направление тренда.
    """
    q: list[float] = []
    for i in range(len(weather)):
        t = weather.temperature_2m[i]
        wind = weather.wind_speed_10m[i]
        vpd = vapor_pressure_deficit(t, weather.dew_point_2m[i])

        q_temp = _temp_quality(t, profile.temp_min, profile)
        q_wind = 1.0 - ramp(wind, profile.wind_max * 0.5, profile.wind_max * 1.6)
        q_vpd = 1.0 - ramp(vpd, profile.vpd_max * 0.6, profile.vpd_max * 1.4)

        q.append(0.5 * q_temp + 0.3 * q_wind + 0.2 * q_vpd)
    return q


# --------------------------------------------------------------------------- #
# Проход 2: тренд, плавающие пороги, итог
# --------------------------------------------------------------------------- #

BLOCK_TEMP_FLOOR = "temp_floor"
BLOCK_WIND_CEILING = "wind_ceiling"
BLOCK_GUST_CEILING = "gust_ceiling"
BLOCK_VPD_CEILING = "vpd_ceiling"
BLOCK_OUT_OF_WINDOW = "out_of_window"
BLOCK_OFF_SEASON = "off_season"
BLOCK_BELOW_TEMP_MIN = "below_temp_min"

# Ключи разбивки в том порядке, в каком их показываем при равенстве.
FACTOR_KEYS = ("f_temp", "f_soil", "f_vpd", "f_wind", "f_pres", "f_recv")


@dataclass(frozen=True)
class HourScore:
    index: int
    time: str
    score: int
    raw: int
    in_window: bool
    blocked_by: str | None

    q: float
    trend: float
    urgency: float
    patience: float
    recovery: float

    factors: dict[str, float]
    vpd: float
    pressure_delta_12h: float
    gust: float | None
    soil_temperature: float | None
    soil_moisture: float | None
    soil_from_rain: bool
    season: float
    refractory: float

    @property
    def hour(self) -> int:
        return hour_of(self.time)

    @property
    def date(self) -> str:
        return date_of(self.time)

    def weakest_factor(self) -> str:
        """Ключ самого просевшего множителя — сырьё для фразы «почему тихо».

        Отдаём именно ключ, а не готовый русский текст: формулировки живут
        в brief.py, скоринг не должен знать про язык интерфейса.
        """
        return min(FACTOR_KEYS, key=lambda k: (self.factors[k], FACTOR_KEYS.index(k)))


@dataclass(frozen=True)
class DayScore:
    date: str
    score: int
    best: HourScore | None
    window: tuple[str, str] | None
    hours: list[HourScore] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        if self.score >= SCORE_GO:
            return "go"
        if self.score >= SCORE_STANDBY:
            return "standby"
        return "quiet"


def _soil_quality(
    weather: WeatherSeries, i: int, profile: SpeciesProfile
) -> tuple[float, float | None, bool]:
    """Влажность верхнего слоя почвы — прямой ответ на «копается ли земля».

    Интеграл осадков за предыдущие 30 часов лишь гадает об этом по дождю,
    поэтому он включается только как fallback, когда модель почвы для точки
    не отдала значение (бывает над водой и в непокрытых регионах).
    """
    soil = weather.soil_moisture_0_to_1cm[i] if i < len(weather.soil_moisture_0_to_1cm) else None
    if soil is not None:
        f_soil = ramp(soil, profile.soil_moisture_min - 0.06, profile.soil_moisture_min + 0.04)
        return f_soil, soil, False

    lo = max(0, i - 30)
    hi = i - 3
    rain_prev = sum(weather.precipitation[lo : hi + 1]) if hi >= lo else 0.0
    return ramp(rain_prev, 0.3, profile.rain_prev_mm), None, True


def _pressure_delta(weather: WeatherSeries, i: int) -> float:
    if i < 12:
        return 0.0
    return weather.surface_pressure[i] - weather.surface_pressure[i - 12]


def _pressure_quality(dp: float) -> float:
    """Падающее давление — фронт на подходе, лёт вероятен. Растущее — погода
    устанавливается, колонии сидят."""
    if dp <= -3.0:
        return 1.0
    if dp >= 2.5:
        return 0.15
    return 1.0 - ramp(dp, -3.0, 2.5) * 0.85


def _at(series: Sequence[float | None], i: int) -> float | None:
    """Значение ряда или None, если поля нет в ответе или в нём дырка."""
    return series[i] if i < len(series) else None


def gust_damping(gust: float | None, wind_max_eff: float) -> float:
    """Насколько порывы гасят пригодность ветра.

    Порыв в пределах комфортного потолка не штрафуется вовсе: слабая
    порывистость нормальна. Дальше штраф растёт линейно до GUST_PENALTY.
    Нет данных — нет штрафа: молчание в ответе API не повод занижать скор.
    """
    if gust is None or wind_max_eff <= 0:
        return 1.0
    excess = clamp01((gust - wind_max_eff) / wind_max_eff)
    return 1.0 - GUST_PENALTY * excess


def soil_temp_damping(soil_t: float | None, profile: SpeciesProfile) -> float:
    """Насколько холодная земля гасит пригодность почвы.

    Порог берётся от temp_floor вида, а не отдельным полем в YAML: почва
    у поверхности идёт за воздухом с отставанием, и физиологический пол
    по воздуху — разумный ориентир и для неё.
    """
    if soil_t is None:
        return 1.0
    warm = ramp(soil_t, profile.temp_floor - 3.0, profile.temp_floor + 3.0)
    return 1.0 - SOIL_TEMP_PENALTY * (1.0 - warm)


def _wet_factor(rain_now: float) -> float:
    if rain_now > 0.6:
        return 0.30
    if rain_now > 0.15:
        return 0.75
    return 1.00


def _flight_windows(window_flags: Sequence[bool]) -> list[list[int]]:
    """Индексы часов, сгруппированные в непрерывные окна лёта.

    Окно через полночь остаётся одним пробегом само собой: индексы в ряду идут
    подряд, и переход суток на них никак не отражается.
    """
    runs: list[list[int]] = []
    current: list[int] = []
    for i, flag in enumerate(window_flags):
        if flag:
            current.append(i)
        elif current:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    return runs


def _window_trends(q: Sequence[float], runs: Sequence[Sequence[int]]) -> list[float]:
    """Тренд для каждого окна: насколько лучшее, что будет в ближайшие окна,
    отличается от лучшего в этом окне.

    Считается по окну целиком, а не по отдельному часу. Решение о лёте принимает
    колония, оценивая направление погоды, — и оценивает она вечер как вечер, а не
    каждый час по отдельности. Практическая разница: прохладный хвост тёплого
    окна наследует срочность всего вечера. При почасовом тренде такой час
    сравнивался бы сам с собой, а его собственная Q заведомо низкая (ниже
    temp_min слагаемое q_temp зануляется, и Q не может превысить 0.5) — из-за
    чего urgency упиралась в потолок 0.3 и плавающие пороги почти не двигались.
    """
    peaks = [max(q[i] for i in run) for run in runs]
    trends: list[float] = []
    for k, run in enumerate(runs):
        horizon = [
            peaks[m]
            for m in range(k + 1, len(runs))
            if runs[m][0] - run[-1] <= TREND_LOOKAHEAD_DAYS * 24
        ]
        trends.append((max(horizon) if horizon else peaks[k]) - peaks[k])
    return trends


def score_series(
    weather: WeatherSeries,
    profile: SpeciesProfile,
    days_since: float | None = None,
    site_factor: float = 1.0,
) -> list[HourScore]:
    """Полный скор по каждому часу ряда.

    days_since берётся вызывающим кодом из flight_events по (loc_key, species_id):
    сколько суток прошло с последнего зафиксированного лёта этого вида в регионе.

    site_factor — поправка на само место: биотоп вида и близость воды.
    Считается снаружи, в species.py: это вопросы присутствия, а не погоды,
    и внутри формулы им делать нечего.
    """
    n = len(weather)
    q = flyability(weather, profile)
    windows = [in_window(weather.time[i], profile, weather.sunset_by_date) for i in range(n)]
    refr = refractory_factor(days_since)

    runs = _flight_windows(windows)
    trends = _window_trends(q, runs)
    window_of: list[int | None] = [None] * n
    for k, run in enumerate(runs):
        for i in run:
            window_of[i] = k

    result: list[HourScore] = []
    for i in range(n):
        t = weather.temperature_2m[i]
        wind = weather.wind_speed_10m[i]
        gust = _at(weather.wind_gusts_10m, i)
        soil_t = _at(weather.soil_temperature_6cm, i)
        vpd = vapor_pressure_deficit(t, weather.dew_point_2m[i])
        rain_now = weather.precipitation[i]

        # --- тренд: куда движется погода -------------------------------------
        # Общий на всё окно лёта; часы вне окон всё равно дают ноль.
        k = window_of[i]
        trend = trends[k] if k is not None else 0.0
        # Записаны через сравнение, а не через clamp01(±trend): при trend == 0.0
        # отрицание даёт -0.0, и минус вылезает в разбивку и в текст сводки.
        urgency = clamp01(-trend) if trend < 0 else 0.0   # окно закрывается → лететь сейчас
        patience = clamp01(trend) if trend > 0 else 0.0   # впереди лучше → придержаться
        # recovery остаётся почасовой: это сравнение «тот же час вчера».
        recovery = q[i] - q[i - 24] if i >= 24 else 0.0

        # --- плавающие пороги -------------------------------------------------
        # При закрывающемся окне колония летит по нижней границе физиологии:
        # у Lasius niger это измеренные 13 °C и ветер до 6,3 м/с.
        temp_min_eff = profile.temp_min - (profile.temp_min - profile.temp_floor) * urgency
        wind_max_eff = profile.wind_max + (profile.wind_ceiling - profile.wind_max) * urgency
        vpd_max_eff = profile.vpd_max + (profile.vpd_ceiling - profile.vpd_max) * urgency

        # --- множители --------------------------------------------------------
        f_temp = _temp_quality(t, temp_min_eff, profile)
        f_wind = (1.0 - ramp(wind, wind_max_eff * 0.5, wind_max_eff * 1.6)) * gust_damping(
            gust, wind_max_eff
        )
        f_vpd = 1.0 - ramp(vpd, vpd_max_eff * 0.6, vpd_max_eff * 1.4)
        f_soil, soil, soil_from_rain = _soil_quality(weather, i, profile)
        f_soil *= soil_temp_damping(soil_t, profile)
        dp = _pressure_delta(weather, i)
        f_pres = _pressure_quality(dp)
        f_recv = clamp01(0.5 + recovery)

        factors = {
            "f_temp": f_temp,
            "f_soil": f_soil,
            "f_vpd": f_vpd,
            "f_wind": f_wind,
            "f_pres": f_pres,
            "f_recv": f_recv,
        }

        # --- жёсткие пол/потолок ---------------------------------------------
        # Физиологический предел: никакая срочность его не двигает.
        blocked_by: str | None = None
        if t < profile.temp_floor:
            blocked_by = BLOCK_TEMP_FLOOR
        elif wind > profile.wind_ceiling:
            blocked_by = BLOCK_WIND_CEILING
        elif gust is not None and gust > profile.wind_ceiling * GUST_CEILING_FACTOR:
            blocked_by = BLOCK_GUST_CEILING
        elif vpd > profile.vpd_ceiling:
            blocked_by = BLOCK_VPD_CEILING
        elif not windows[i]:
            blocked_by = BLOCK_OUT_OF_WINDOW
        elif f_temp <= 0.0:
            # Ниже плавающего минимума (или выше temp_max) лёта не бывает —
            # температура это ворота, а не слагаемое: сухая почва компенсируется
            # дождём, холод не компенсируется ничем.
            blocked_by = BLOCK_BELOW_TEMP_MIN

        season = season_factor(weather.time[i], profile)
        if blocked_by is None and season == 0.0:
            blocked_by = BLOCK_OFF_SEASON

        if blocked_by is not None:
            raw = 0
            score = 0
        else:
            base = (
                W_TEMP * f_temp
                + W_SOIL * f_soil
                + W_VPD * f_vpd
                + W_WIND * f_wind
                + W_PRES * f_pres
                + W_RECV * f_recv
            )
            hold = 1.0 - HOLD_PENALTY * patience
            wet = _wet_factor(rain_now)
            raw = round(base * hold * wet * season * 100)
            # refr и site_factor — оба про «есть ли кому лететь тут и сейчас»,
            # а не про условия. Поэтому они умножают готовый raw, а не входят
            # в base. Потолок нужен из-за site_factor: он бывает больше 1.
            score = min(100, round(raw * refr * site_factor))

        result.append(
            HourScore(
                index=i,
                time=weather.time[i],
                score=score,
                raw=raw,
                in_window=windows[i],
                blocked_by=blocked_by,
                q=q[i],
                trend=trend,
                urgency=urgency,
                patience=patience,
                recovery=recovery,
                factors=factors,
                vpd=vpd,
                pressure_delta_12h=dp,
                gust=gust,
                soil_temperature=soil_t,
                soil_moisture=soil,
                soil_from_rain=soil_from_rain,
                season=season,
                refractory=refr,
            )
        )
    return result


def score_day(
    weather: WeatherSeries,
    profile: SpeciesProfile,
    date: str,
    days_since: float | None = None,
    site_factor: float = 1.0,
    _series: Sequence[HourScore] | None = None,
) -> DayScore:
    """Лучший час внутри окна за конкретную дату плюс вся разбивка.

    _series — уже посчитанный score_series, чтобы score_week не пересчитывал
    один и тот же ряд семь раз.
    """
    series = (
        list(_series)
        if _series is not None
        else score_series(weather, profile, days_since, site_factor)
    )
    hours = [h for h in series if h.date == date]
    windowed = [h for h in hours if h.in_window]

    best = max(windowed, key=lambda h: h.score) if windowed else None
    window = (windowed[0].time, windowed[-1].time) if windowed else None
    return DayScore(
        date=date,
        score=best.score if best else 0,
        best=best,
        window=window,
        hours=hours,
    )


def score_week(
    weather: WeatherSeries,
    profile: SpeciesProfile,
    days_since: float | None = None,
    since_date: str | None = None,
    site_factor: float = 1.0,
) -> list[DayScore]:
    """По одному DayScore на каждую дату ряда, начиная с since_date.

    since_date нужен, потому что в ряду есть past_days=2 — прошлое полезно
    скорингу (recovery, дельта давления), но в сводку ему нельзя.
    """
    series = score_series(weather, profile, days_since, site_factor)
    dates: list[str] = []
    for h in series:
        if since_date is not None and h.date < since_date:
            continue
        if not dates or dates[-1] != h.date:
            dates.append(h.date)
    return [
        score_day(weather, profile, d, days_since, site_factor, _series=series)
        for d in dates
    ]


def best_day(days: Iterable[DayScore]) -> DayScore | None:
    """Лучший день недели. При равенстве скора — тот, что раньше."""
    best: DayScore | None = None
    for day in days:
        if best is None or day.score > best.score:
            best = day
    return best
