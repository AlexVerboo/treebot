"""Flexible night dates for upload! / subir! (and later the media manager).

    parse_night("monday", now, order="mdy")  -> (date, None) | (None, "unknown" | "future")

The night is the Mexico City evening a thing belongs to (nights.night_of: before 4 pm counts for
the night before). Understood in English and Spanish, upper or lower case, with or without accents:

  - weekdays:     monday / mon / lunes / lun          -> the latest night on that weekday (tonight
                                                          included). "last monday" / "el lunes
                                                          pasado" -> the one before tonight.
  - relative:     tonight, today, hoy, esta noche     -> tonight
                  yesterday, last night, ayer, anoche -> the night before
                  anteayer, antier, 2 days ago, hace 2 días
  - month words:  dec 11, december 11th, 11 dec, 11 de diciembre, diciembre 11, dec 11 2025
  - numbers:      12/03, 12-03-2026, 3/12/26 -> month/day for upload! (order "mdy"),
                  day/month for subir! ("dmy"); a number over 12 settles the order by itself
  - ISO:          2026-11-27

Without a year: the latest date that is not after tonight. A date after tonight is "future".
"""

import datetime as dt
import re
import unicodedata

import nights

MONTHS = {
    1: ("jan", "january", "ene", "enero"),
    2: ("feb", "february", "febrero"),
    3: ("mar", "march", "marzo"),
    4: ("apr", "april", "abr", "abril"),
    5: ("may", "mayo"),
    6: ("jun", "june", "junio"),
    7: ("jul", "july", "julio"),
    8: ("aug", "august", "ago", "agosto"),
    9: ("sep", "sept", "september", "septiembre", "setiembre"),
    10: ("oct", "october", "octubre"),
    11: ("nov", "november", "noviembre"),
    12: ("dec", "december", "dic", "diciembre"),
}
MONTH_WORDS = {w: m for m, words in MONTHS.items() for w in words}

WEEKDAYS = {
    0: ("mon", "monday", "lun", "lunes"),
    1: ("tue", "tues", "tuesday", "mar", "martes"),
    2: ("wed", "wednesday", "mie", "miercoles"),
    3: ("thu", "thur", "thurs", "thursday", "jue", "jueves"),
    4: ("fri", "friday", "vie", "viernes"),
    5: ("sat", "saturday", "sab", "sabado"),
    6: ("sun", "sunday", "dom", "domingo"),
}
WEEKDAY_WORDS = {w: d for d, words in WEEKDAYS.items() for w in words}

RELATIVE = {
    "tonight": 0, "today": 0, "hoy": 0, "esta noche": 0, "now": 0, "ahorita": 0,
    "yesterday": 1, "last night": 1, "ayer": 1, "anoche": 1, "ayer en la noche": 1,
    "anteayer": 2, "antier": 2, "antes de ayer": 2, "antes de anoche": 2,
}
AGO = re.compile(r"^(?:(\d{1,2}) days? ago|hace (\d{1,2}) dias?)$")
LAST = re.compile(r"^(?:last|past) (\w+)$|^(?:el )?(\w+) pasado$")
NUMBERS = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})(?:[/.\-](\d{2}|\d{4}))?$")
ISO = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
ORDINAL = re.compile(r"(\d)(?:st|nd|rd|th|ro|do|vo|to|°|º)\b")

# Words that can start a date: used by uploads.py to tell "night monday" (a date) from
# "night ops" (just a title).
STARTERS = set(MONTH_WORDS) | set(WEEKDAY_WORDS) | {w.split()[0] for w in RELATIVE} | {
    "last", "past", "el", "hace"}


def fold(text):
    """Lower case, no accents, single spaces."""
    norm = unicodedata.normalize("NFKD", (text or "").lower())
    norm = "".join(c for c in norm if not unicodedata.combining(c))
    return " ".join(norm.split())


def looks_like_date(word):
    """True if a word could be the start of a date (so a failed parse is an error, not a title)."""
    w = fold(word).strip(".,;:!?")
    return bool(w) and (w in STARTERS or any(c.isdigit() for c in w))


def _date(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _no_year(m, d, tonight):
    """The latest m/d that is not after tonight (Feb 29 looks back to the last leap year)."""
    for y in range(tonight.year, tonight.year - 8, -1):
        got = _date(y, m, d)
        if got and got <= tonight:
            return got
    return None


def _year(text):
    y = int(text)
    return y + 2000 if y < 100 else y


def _weekday(wd, tonight, strictly_before=False):
    back = (tonight.weekday() - wd) % 7
    if strictly_before and back == 0:
        back = 7
    return tonight - dt.timedelta(days=back)


def _month_words(tokens, tonight):
    """dec 11 / 11 dec / 11 de diciembre / diciembre 11 / dec 11 2025 -> date or None."""
    tokens = [t for t in tokens if t not in ("de", "del", "of", "the")]
    month = [i for i, t in enumerate(tokens) if t in MONTH_WORDS]
    nums = [t for t in tokens if t.isdigit()]
    if len(month) != 1 or not nums or len(nums) > 2 or len(tokens) != 1 + len(nums):
        return None
    m = MONTH_WORDS[tokens[month[0]]]
    day = year = None
    for t in nums:
        if len(t) == 4 and year is None:
            year = int(t)
        elif len(t) <= 2 and day is None:
            day = int(t)
        else:
            return None
    if day is None:
        return None
    return _date(year, m, day) if year else _no_year(m, day, tonight)


def _numbers(a, b, y, order, tonight):
    a, b = int(a), int(b)
    if a > 12 and b <= 12:
        m, d = b, a
    elif b > 12 and a <= 12:
        m, d = a, b
    elif order == "dmy":
        m, d = b, a
    else:
        m, d = a, b
    if y:
        return _date(_year(y), m, d)
    return _no_year(m, d, tonight)


def parse_night(text, now, order="mdy"):
    """(night date, None) or (None, "unknown" | "future"). `now` is an aware datetime; `order`
    is how plain numbers read: "mdy" (upload!) or "dmy" (subir!)."""
    tonight = nights.night_of(now)
    t = fold(text).strip(" .,;:!?")
    t = ORDINAL.sub(r"\1", t).replace(",", " ")
    t = " ".join(t.split())
    if not t:
        return None, "unknown"
    got = None
    if t in RELATIVE:
        got = tonight - dt.timedelta(days=RELATIVE[t])
    elif AGO.match(t):
        m = AGO.match(t)
        got = tonight - dt.timedelta(days=int(m.group(1) or m.group(2)))
    elif t in WEEKDAY_WORDS:
        got = _weekday(WEEKDAY_WORDS[t], tonight)
    elif LAST.match(t) and (LAST.match(t).group(1) or LAST.match(t).group(2)) in WEEKDAY_WORDS:
        m = LAST.match(t)
        got = _weekday(WEEKDAY_WORDS[m.group(1) or m.group(2)], tonight, strictly_before=True)
    elif ISO.match(t):
        y, m, d = ISO.match(t).groups()
        got = _date(int(y), int(m), int(d))
    elif NUMBERS.match(t):
        a, b, y = NUMBERS.match(t).groups()
        got = _numbers(a, b, y, order, tonight)
    else:
        tokens = re.split(r"[\s/.\-]+", t)
        got = _month_words([x for x in tokens if x], tonight)
    if got is None:
        return None, "unknown"
    if got > tonight:
        return None, "future"
    return got, None


def label(day, lang="en", year=None):
    """'Mon Dec 1' / 'lun 1 dic' (+ year when it is not this year's, or year=True)."""
    if lang == "es":
        wd = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")[day.weekday()]
        mo = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov",
              "dic")[day.month - 1]
        out = f"{wd} {day.day} {mo}"
    else:
        out = f"{day:%a %b} {day.day}"
    show_year = year if year is not None else day.year != dt.date.today().year
    return f"{out} {day.year}" if show_year else out
