"""Конструкторы погодных рядов и профилей для тестов скоринга."""

from .weather import (  # noqa: F401
    BAD,
    IDEAL,
    HourSpec,
    build_series,
    cataglyphis_profile,
    dew_point_from_rh,
    flat_series,
    lasius_profile,
    open_meteo_payload,
)
