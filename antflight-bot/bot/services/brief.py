"""Сборка текста сводки. Telegram HTML, до 4096 символов.

Тон: коротко, по делу, как кипер киперу. Без восклицаний. Из эмодзи — только
маркер места и цветной флаг после процента. Сами проценты — это скор из scoring,
отдельной «вероятности» здесь не изобретается.

Здесь и только здесь скоринг превращается в русский текст: сам scoring.py
отдаёт ключи вроде "f_soil", а во что они переводятся — вопрос интерфейса.
"""

from __future__ import annotations

import datetime as dt
import html

from bot.services.scoring import (
    SCORE_GO,
    SCORE_STANDBY,
    DayScore,
    HourScore,
    WeatherSeries,
    date_of,
)
from bot.services.species import ScoredSpecies, Selection, Species

MAX_LENGTH = 4096

VERDICT_WORDS = {"go": "ВЫХОДИ", "standby": "ДЕРЖИ НАГОТОВЕ", "quiet": "ТИХО"}

# Цветной флаг после процента. Пороги заданы Артёмом и намеренно не совпадают
# с порогами вердикта (72 / 55): вердикт — это решение бота по лучшему виду,
# флаг — быстрая читаемость строки глазами.
FLAG_GREEN_FROM = 90
FLAG_YELLOW_FROM = 70


def score_flag(score: int) -> str:
    if score >= FLAG_GREEN_FROM:
        return "🟢"
    if score >= FLAG_YELLOW_FROM:
        return "🟡"
    return "🔴"


# Ключ самого просевшего множителя → человеческая причина.
FACTOR_REASONS = {
    "f_temp": "не хватает тепла в часы лёта",
    "f_soil": "почва сухая, дождя перед лётом нет",
    # f_soil и f_wind гасятся ещё и температурой почвы и порывами.
    # Когда виновата приглушка, а не сам множитель, причина уточняется
    # в why_line — см. _damped_reason.
    "f_vpd": "воздух слишком сухой",
    "f_wind": "слишком ветрено",
    "f_pres": "давление растёт, погода устанавливается",
    "f_recv": "сегодня хуже вчерашнего",
}

# Порог, с которого тренд стоит проговаривать вслух.
TREND_VOICE = 0.35

# Подписи биотопов. Ключи живут в species.py, русский текст — здесь:
# скоринг и база видов не должны знать язык интерфейса.
HABITAT_LABELS = {
    "city": "Город, плотная застройка",
    "park": "Парк, сквер, дачи",
    "meadow": "Луг, поле, обочины",
    "forest": "Лес",
    "forest_edge": "Опушка, вырубка, просека",
    "wetland": "Сырое место, болото, берег",
    "steppe": "Степь, песок, сухие пустоши",
}

MONTHS_GEN = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)
WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")


# --------------------------------------------------------------------------- #
# Формат дат и чисел
# --------------------------------------------------------------------------- #


def human_date(iso_date: str) -> str:
    """«16 июля, чт». Собирается руками, без locale: локали в slim-образе нет,
    и setlocale там молча отдаёт английский."""
    day = dt.date.fromisoformat(iso_date)
    return f"{day.day} {MONTHS_GEN[day.month - 1]}, {WEEKDAYS[day.weekday()]}"


def hhmm(iso: str) -> str:
    return iso[11:16]


def window_label(day: DayScore) -> str:
    if day.window is None:
        return "окна нет"
    start, end = day.window
    return f"{hhmm(start)}–{hhmm(end)}"


def _soil_phrase(soil: float | None, from_rain: bool) -> str:
    if soil is None:
        return "данных по почве нет, считаю по дождю за прошедшие сутки" if from_rain else "почва неизвестна"
    if soil >= 0.30:
        return "земля мокрая"
    if soil >= 0.20:
        return "земля влажная"
    if soil >= 0.12:
        return "земля подсыхает"
    return "земля сухая"


def _pressure_phrase(dp: float) -> str:
    if dp <= -3.0:
        return "давление падает"
    if dp >= 2.5:
        return "давление растёт"
    return "давление ровное"


# --------------------------------------------------------------------------- #
# Блоки
# --------------------------------------------------------------------------- #


def synoptics(weather: WeatherSeries, hour: HourScore) -> str:
    """Погода в тот самый час, который бот и предсказывает.

    Не «сейчас»: утренняя сводка в 08:00, описывающая восьмичасовое утро,
    киперу бесполезна — ему нужен вечер.
    """
    rh = None
    if hour.index < len(weather.relative_humidity_2m):
        rh = weather.relative_humidity_2m[hour.index]

    temp = weather.temperature_2m[hour.index]
    wind = weather.wind_speed_10m[hour.index]

    first = f"К {hhmm(hour.time)} {temp:.0f} °C"
    if rh is not None:
        first += f", влажность {rh:.0f}%"
    first += f", ветер {wind:.1f} м/с"
    # Порывы называем только когда они заметно выше среднего: иначе это
    # лишнее число, которое ничего не добавляет.
    if hour.gust is not None and hour.gust > wind * 1.5:
        first += f" с порывами до {hour.gust:.0f}"
    first += "."

    second = _sentence(_soil_phrase(hour.soil_moisture, hour.soil_from_rain))
    if hour.soil_temperature is not None:
        second += f" и прогрета до {hour.soil_temperature:.0f} °C"
    second += (
        f", {_pressure_phrase(hour.pressure_delta_12h)} "
        f"({hour.pressure_delta_12h:+.1f} гПа за 12 ч)."
    )
    return f"{first} {second}"


def verdict_line(weather: WeatherSeries, day: DayScore) -> str:
    word = VERDICT_WORDS[day.verdict]
    if day.best is None:
        return f"<b>Вердикт:</b> {word}"

    line = (
        f"<b>Вердикт:</b> {word} — {human_date(day.date)}, "
        f"{hhmm(day.best.time)} ({day.score}% {score_flag(day.score)})"
    )
    reason = why_go(weather, day)
    return f"{line}\n{_sentence(reason)}." if reason else line


def _rain_before(weather: WeatherSeries, index: int, hours: int = 24) -> float:
    """Сколько миллиметров выпало за сутки до часа лёта."""
    return sum(weather.precipitation[max(0, index - hours) : index])


def _sentence(text: str) -> str:
    """Первая буква заглавная, остальное как было.

    str.capitalize() не годится: он приводит хвост к нижнему регистру
    и испортил бы латынь или аббревиатуру внутри фразы.
    """
    return text[:1].upper() + text[1:] if text else text


def why_go(weather: WeatherSeries, day: DayScore, limit: int = 3) -> str:
    """Что именно сложилось в этот час. «ВЫХОДИ 16 июля» без причины —
    это команда, а не аргумент, и проверить её кипер не может.

    Порядок не случайный: сначала то, что кипер видит своими глазами и во что
    верит (дождь, почва), потом приборное (давление), потом фон (тепло, ветер).
    """
    hour = day.best
    if hour is None:
        return ""

    reasons: list[str] = []
    rain = _rain_before(weather, hour.index)
    if rain >= 1.0:
        reasons.append(f"прошёл дождь, {rain:.0f} мм за сутки")
    elif hour.factors["f_soil"] >= 0.9:
        reasons.append("земля влажная")

    if hour.factors["f_pres"] >= 0.9:
        reasons.append("давление падает")
    if hour.factors["f_temp"] >= 0.99:
        reasons.append("тепло в часы лёта")
    if hour.factors["f_wind"] >= 0.9:
        reasons.append("тихо" if hour.gust is None else "тихо, без порывов")
    if hour.factors["f_vpd"] >= 0.9:
        reasons.append("воздух влажный")
    if hour.factors["f_recv"] >= 0.8:
        reasons.append("теплее вчерашнего")

    return ", ".join(reasons[:limit])


def _damped_reason(hour: HourScore, profile_floor: float | None = None) -> str | None:
    """Что именно просело, если просел не сам множитель, а его приглушка.

    Без этого «почва сухая» выводилось бы над мокрой, но холодной землёй —
    формально верно по числу, но по смыслу вводит в заблуждение.
    """
    if hour.soil_temperature is not None and hour.factors["f_soil"] < 0.6:
        if hour.soil_moisture is not None and hour.soil_moisture >= 0.20:
            return f"земля влажная, но холодная — {hour.soil_temperature:.0f} °C"
    if hour.gust is not None and hour.factors["f_wind"] < 0.6:
        return f"порывистый ветер, до {hour.gust:.0f} м/с"
    return None


def why_line(weather: WeatherSeries, day: DayScore) -> str:
    """Одна строка «почему» для дня: на хорошем — что сложилось,
    на плохом — чего не хватает."""
    hour = day.best
    if hour is None:
        return "окна нет"
    if hour.blocked_by == "off_season":
        return "не сезон"
    if hour.urgency > TREND_VOICE:
        return "окно закрывается, полетят по нижней границе — не жди идеальных условий"
    if hour.patience > TREND_VOICE:
        return "впереди лучше, колонии придержатся"

    if day.score >= SCORE_STANDBY:
        return why_go(weather, day) or "условия сходятся"

    weakest = hour.weakest_factor()
    if weakest in ("f_soil", "f_wind"):
        damped = _damped_reason(hour)
        if damped:
            return damped
    return FACTOR_REASONS.get(weakest, "условия не сходятся")


def windows_block(weather: WeatherSeries, scored: ScoredSpecies, limit: int = 2) -> str:
    """Окна лидера выдачи, с явным указанием чьи они.

    Отступление от каркаса ТЗ, и намеренное: у дневных видов (Cataglyphis,
    Messor, Formica) окно по циферблату, у сумеречных — от заката. Безымянный
    блок «Окна» с диапазоном 11:00–17:00 читался бы как общее время лёта,
    хотя к Lasius он не имеет никакого отношения.
    """
    ranked = sorted(scored.days, key=lambda d: -d.score)[:limit]
    # Только латынь: русское название того же вида идёт ниже в полном виде,
    # дублировать его в заголовке незачем.
    label = scored.species.name_sci or scored.species.name_ru
    lines = [f"<b>Окна</b> · <i>{html.escape(label)}</i>"]
    for day in ranked:
        lines.append(f"• {human_date(day.date)}, {window_label(day)} — {why_line(weather, day)}")
    return "\n".join(lines)


def species_title(species: Species) -> str:
    """Русское название плюс латынь.

    Латынь здесь не украшение: русские названия у многих видов плавают между
    источниками и регионами, а Lasius niger — один во всём мире. По ней вид
    и ищется в GBIF, в определителях и в чужих отчётах о лёте.
    """
    name = f"<b>{html.escape(species.name_ru)}</b>"
    if species.name_sci:
        return f"{name} · <i>{html.escape(species.name_sci)}</i>"
    return name


def species_lines(scored: ScoredSpecies) -> list[str]:
    species = scored.species
    lines = [f"{species_title(species)} — {scored.score}% {score_flag(scored.score)}"]

    tail = species.tactics or species.note
    if tail:
        lines.append(html.escape(" ".join(tail.split())))

    if scored.habitat_mismatch:
        lines.append("<i>Нетипичный биотоп для этого вида — скор занижен.</i>")

    if species.protected:
        lines.append(f"<i>Охрана. {html.escape(species.protected)}</i>")

    hour = scored.best.best
    if hour is not None and hour.refractory < 1.0:
        lines.append(
            f"<i>Часть местной популяции уже отлетала — вероятно, полетят не все.</i>"
        )
    if scored.unconfirmed_nearby:
        lines.append("<i>Нет подтверждённых находок рядом по GBIF.</i>")
    return lines


def species_block(title: str, group: tuple[ScoredSpecies, ...]) -> str:
    if not group:
        return ""
    blocks = ["\n".join(species_lines(scored)) for scored in group]
    # Заголовок липнет к первому виду, между видами — пустая строка.
    return f"<b>{title}</b>\n" + "\n\n".join(blocks)


def notes_block(selection: Selection) -> str:
    """Только то, что влияет на «ехать или нет».

    Требований по хозяину для паразитов здесь намеренно нет: это уже содержание
    муравейника, а бот отвечает на «где и с какой вероятностью».
    """
    notes: list[str] = []

    if selection.water_nearby:
        notes.append(
            "В 500 м есть вода. Матки садятся на неё и взлететь уже не могут — "
            "их прибивает к берегу валами. Проверь урез и подветренную сторону, "
            "там их видно даже в средний лёт."
        )

    for species in selection.no_flight:
        notes.append(
            f"{html.escape(species.name_ru)} ({html.escape(species.name_sci)}): лёта маток нет, "
            f"размножается {'почкованием' if species.founding == 'budding' else 'гамергейтом'} — ловить нечего."
        )

    if selection.region_is_thin:
        notes.append(
            f"В базе для этой точки только {selection.region_species_count} "
            f"видов, регион не заполнен. Дополнить — /contribute."
        )

    if not notes:
        return ""
    return "\n".join(f"<i>{n}</i>" for n in notes)


# --------------------------------------------------------------------------- #
# Сборка
# --------------------------------------------------------------------------- #


def _reference_hour(selection: Selection) -> HourScore | None:
    """Час, по которому описывается погода: лучший час лидера выдачи.

    Если считать некого — синоптику писать не по чему, и сводка честно
    скажет «тихо» без погодного абзаца.
    """
    pool = selection.scored or selection.all_scored
    if not pool:
        return None
    return max(pool, key=lambda s: s.score).best.best


def quiet_block(weather: WeatherSeries, selection: Selection) -> str:
    """Когда всё тихо — не пустая сводка, а лучший день недели и что именно
    проседает. Иначе бот превращается в градусник."""
    if not selection.all_scored:
        return "На эту неделю ни один вид из базы для точки не в сезон."

    leader = max(selection.all_scored, key=lambda s: s.score)
    day = leader.best
    return (
        f"Всю неделю тихо. Лучшее, что есть: {species_title(leader.species)}, "
        f"{human_date(day.date)} — {day.score}% {score_flag(day.score)}, {why_line(weather, day)}."
    )


def build_brief(
    place: str,
    weather: WeatherSeries,
    selection: Selection,
    now_iso: str,
) -> str:
    """now_iso — локальное время точки в формате YYYY-MM-DDTHH:MM."""
    head = (
        f"📍 <b>{html.escape(place)}</b> · "
        f"{human_date(date_of(now_iso))} {hhmm(now_iso)}"
    )
    parts = [head]

    reference = _reference_hour(selection)
    if reference is not None:
        parts.append(f"<b>Синоптика.</b> {synoptics(weather, reference)}")

    leader = selection.scored[0] if selection.scored else None
    is_quiet = leader is None or leader.score < SCORE_STANDBY

    if not is_quiet:
        parts.append(verdict_line(weather, leader.best))
        parts.append(windows_block(weather, leader))
        for title, group in (
            ("Доминантные", selection.dominant),
            ("Интересные", selection.interesting),
        ):
            block = species_block(title, group)
            if block:
                parts.append(block)
    else:
        # Список из четырёх нулей ничего киперу не говорит. Вместо него —
        # лучший день недели и что именно проседает.
        parts.append(f"<b>Вердикт:</b> {VERDICT_WORDS['quiet']}")
        parts.append(quiet_block(weather, selection))

    notes = notes_block(selection)
    if notes:
        parts.append(notes)

    text = "\n\n".join(parts)
    if len(text) > MAX_LENGTH:
        # Режем по абзацам, а не по символам: обрубленный HTML-тег ломает
        # разбор сообщения на стороне Telegram.
        while len(text) > MAX_LENGTH and len(parts) > 3:
            parts.pop()
            text = "\n\n".join(parts)
        text = text[:MAX_LENGTH]
    return text


def alert_text(weather: WeatherSeries, place: str, scored: ScoredSpecies) -> str:
    """Короткий внеплановый пуш при пересечении порога."""
    day = scored.best
    hour = day.best
    lines = [
        f"📍 <b>{html.escape(place)}</b>",
        f"{species_title(scored.species)} — {day.score}% {score_flag(day.score)}, "
        f"{human_date(day.date)} {hhmm(hour.time) if hour else ''}".rstrip(),
    ]
    reason = why_go(weather, day)
    if reason:
        lines.append(f"{_sentence(reason)}.")
    if hour is not None and hour.urgency > TREND_VOICE:
        lines.append("Окно закрывается — не жди идеальных условий.")
    if scored.species.tactics:
        lines.append(html.escape(" ".join(scored.species.tactics.split())))
    return "\n".join(lines)
