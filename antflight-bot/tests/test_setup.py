"""Тесты мастера настройки: город → точное место → итог.

Проверяется не Telegram, а развилки: какой шаг что принимает и куда ведёт.
"""

from __future__ import annotations

import pytest
from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from bot.handlers import daily, habitat, place, ready, setup, start


@pytest.fixture(scope="module")
def dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_routers(
        start.router, setup.router, place.router,
        habitat.router, daily.router, ready.router,
    )
    return dp


def handler_names(router, event="message") -> list[str]:
    observer = router.observers.get(event)
    return [h.callback.__name__ for h in (observer.handlers if observer else [])]


def test_routers_are_registered_in_the_right_order(dispatcher):
    """setup ловит текст внутри состояний мастера, ready — слово «готов»
    без состояния. Поменяй местами, и «Москва» на шаге 1 уедет в /ready."""
    names = [r.name for r in dispatcher.sub_routers]

    assert names.index("setup") < names.index("ready")
    assert names.index("start") < names.index("setup")


def test_setup_covers_all_three_ways_to_give_a_spot():
    """Булавка, улица и «пропустить» — три развилки второго шага."""
    names = handler_names(setup.router)

    assert "spot_by_pin" in names
    assert "spot_by_street" in names
    assert "pin_anytime" in names
    assert "spot_by_city_center" in handler_names(setup.router, "callback_query")


def test_pin_outside_the_wizard_is_handled_too():
    """Булавка — уже точная координата. Спрашивать после неё город
    бессмысленно, и мастер должен её принимать в любой момент."""
    assert "pin_anytime" in handler_names(setup.router)


def test_ready_word_during_setup_does_not_go_to_the_geocoder():
    """Иначе «готов» на первом шаге вернулся бы как «ничего не нашёл»."""
    assert "готов" in setup.READY_WORDS
    assert "готова" in setup.READY_WORDS


def test_both_entry_points_share_one_finish():
    """Мастер и /place ведут в одну функцию — иначе поведение разъедется."""
    import bot.handlers.place as place_module

    assert place_module.finish_point is setup.finish_point


def test_step_texts_explain_why_each_step_exists():
    """Артём спрашивал «зачем я опять выбираю город» — ответ должен быть
    в самом интерфейсе, а не в переписке."""
    assert "Шаг 1 из 3" in setup.STEP1
    assert "Шаг 2 из 3" in setup.STEP2
    assert "город" in setup.STEP1.lower()
    # Первый шаг объясняет, что город нужен для поиска улицы.
    assert "улиц" in setup.STEP1.lower()
    # Второй — что точка решает, какие виды вокруг.
    assert "виды" in setup.STEP2.lower()
