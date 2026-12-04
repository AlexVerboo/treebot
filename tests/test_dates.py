"""dates.parse_night: the flexible night dates of upload! / subir!."""

import datetime as dt

import pytest

import dates
import db

# Friday Dec 4, 2026, 11:30 pm Mexico City -> tonight is Fri Dec 4
NOW = dt.datetime(2026, 12, 4, 23, 30, tzinfo=db.CDMX)
# Saturday Dec 5, 2026, 1:00 am -> still the night of Fri Dec 4
LATE = dt.datetime(2026, 12, 5, 1, 0, tzinfo=db.CDMX)
D = dt.date


@pytest.mark.parametrize("text, want", [
    ("tonight", D(2026, 12, 4)), ("Hoy", D(2026, 12, 4)), ("esta noche", D(2026, 12, 4)),
    ("yesterday", D(2026, 12, 3)), ("last night", D(2026, 12, 3)), ("anoche", D(2026, 12, 3)),
    ("AYER", D(2026, 12, 3)), ("antier", D(2026, 12, 2)), ("anteayer", D(2026, 12, 2)),
    ("2 days ago", D(2026, 12, 2)), ("hace 3 días", D(2026, 12, 1)),
    ("friday", D(2026, 12, 4)), ("fri", D(2026, 12, 4)), ("viernes", D(2026, 12, 4)),
    ("thursday", D(2026, 12, 3)), ("jueves", D(2026, 12, 3)),
    ("monday", D(2026, 11, 30)),
    ("lunes", D(2026, 11, 30)), ("Mié", D(2026, 12, 2)), ("miércoles", D(2026, 12, 2)),
    ("sábado", D(2026, 11, 28)), ("domingo", D(2026, 11, 29)), ("mar", D(2026, 12, 1)),
    ("last friday", D(2026, 11, 27)), ("el viernes pasado", D(2026, 11, 27)),
    ("last monday", D(2026, 11, 30)), ("lunes pasado", D(2026, 11, 30)),
    ("dec 1", D(2026, 12, 1)), ("December 1st", D(2026, 12, 1)), ("1 dec", D(2026, 12, 1)),
    ("1 de diciembre", D(2026, 12, 1)), ("diciembre 1", D(2026, 12, 1)), ("1/dic", D(2026, 12, 1)),
    ("nov 27", D(2026, 11, 27)), ("27 noviembre", D(2026, 11, 27)),
    ("dec 25", D(2025, 12, 25)),                       # no year: the latest one not in the future
    ("dec 11 2025", D(2025, 12, 11)), ("11 dic 2025", D(2025, 12, 11)),
    ("march 3", D(2026, 3, 3)), ("mar 3", D(2026, 3, 3)),
    ("2026-11-27", D(2026, 11, 27)),
    ("12/03", D(2026, 12, 3)), ("12-3-2026", D(2026, 12, 3)), ("11/27", D(2026, 11, 27)),
    ("27/11", D(2026, 11, 27)),                        # 27 can only be the day
])
def test_english_order(text, want):
    assert dates.parse_night(text, NOW, "mdy") == (want, None)


@pytest.mark.parametrize("text, want", [
    ("12/03", D(2026, 3, 12)), ("03/12", D(2026, 12, 3)), ("1/12/26", D(2026, 12, 1)),
    ("27/11", D(2026, 11, 27)), ("11/27", D(2026, 11, 27)),
])
def test_spanish_order(text, want):
    assert dates.parse_night(text, NOW, "dmy") == (want, None)


def test_after_midnight_is_still_tonight():
    assert dates.parse_night("tonight", LATE) == (D(2026, 12, 4), None)
    assert dates.parse_night("friday", LATE) == (D(2026, 12, 4), None)
    assert dates.parse_night("yesterday", LATE) == (D(2026, 12, 3), None)


@pytest.mark.parametrize("text", ["2026-12-25", "12/24/2026", "dec 5 2026"])
def test_future_dates_are_refused(text):
    assert dates.parse_night(text, NOW) == (None, "future")


@pytest.mark.parametrize("text", ["", "ops", "may", "13/13", "feb 30 2026", "dec", "32 dec",
                                  "dec 1 2 3"])
def test_unknown(text):
    assert dates.parse_night(text, NOW) == (None, "unknown")


def test_looks_like_date():
    assert dates.looks_like_date("Monday") and dates.looks_like_date("12/03")
    assert dates.looks_like_date("ayer") and dates.looks_like_date("diciembre")
    assert not dates.looks_like_date("ops") and not dates.looks_like_date("Killtacular")


def test_label():
    assert dates.label(D(2026, 12, 1), "en", year=False) == "Tue Dec 1"
    assert dates.label(D(2026, 12, 1), "es", year=False) == "mar 1 dic"
    assert dates.label(D(2025, 12, 11), "es", year=True) == "jue 11 dic 2025"
