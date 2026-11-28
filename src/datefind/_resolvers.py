"""Turn the named groups of one date-pattern match into a calendar date.

Each resolver handles one kind of match and receives the reference day instead of reading the clock, so callers control what "today" means. Resolvers work on dates, not datetimes, so no result can carry a time of day.
"""

from collections.abc import Mapping
from datetime import date, timedelta
from typing import Literal, Protocol, TypeAlias, TypeVar, get_args

import regex as re

from datefind._fragments import ORDINAL_DAY_NUMBERS, PERIOD_MODIFIER_OFFSETS, SEP_CLASS

MatchGroups: TypeAlias = Mapping[str, str | None]
TimeUnit: TypeAlias = Literal["day", "week", "month", "year"]
# How much of the date the matched text pins down. A counted offset such as "3 months ago"
# lands on one day; a named period such as "last month" names only the month.
DatePrecision: TypeAlias = Literal[TimeUnit, "quarter", "half"]
# "century" marks a two-digit year whose century was chosen, as distinct from a year taken from the reference day
DatePart: TypeAlias = Literal["year", "century", "month", "day"]
Direction: TypeAlias = Literal[-1, 1]
TIME_UNITS: tuple[TimeUnit, ...] = get_args(TimeUnit)
_TableValue = TypeVar("_TableValue")


class Resolver(Protocol):
    """Turn the named groups of one pattern's match into a date, or None when the text is not a real date."""

    def __call__(self, *, groups: MatchGroups, today: date) -> date | None: ...


# Keyed by the first three letters, which identify every weekday name and abbreviation
_WEEKDAY_NUMBERS: dict[str, int] = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
}

# Keyed by the first three letters, which identify every month name and abbreviation
_MONTH_NUMBERS: dict[str, int] = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

_DAY_WORD_OFFSETS: dict[str, int] = {
    "daybeforeyesterday": -2,
    "yesterday": -1,
    "today": 0,
    "tomorrow": 1,
    "dayaftertomorrow": 2,
}
_SEPARATORS_AND_APOSTROPHES = re.compile(rf"{SEP_CLASS}|'")


def _lookup_word(
    table: Mapping[str, _TableValue], text: str, prefix_length: int | None = None
) -> _TableValue:
    """Look up matched word text in a table keyed by lowercase ASCII words.

    Normalize the text the same way for every table: lowercase it and remove separators and apostrophes. Every word lookup goes through here so that text the regex accepts always has a key. The text comes from the search text, where look-alike letters are already ASCII.

    Args:
        table: The lookup table.
        text: The matched text, such as "Last-week's" or "Twenty first".
        prefix_length: Look up only this many leading characters of the normalized text. Defaults to the whole text.

    Returns:
        _TableValue: The table value for the word.

    Raises:
        RuntimeError: If the normalized text has no key, which means a pattern and its table disagree.
    """
    without_separators = _SEPARATORS_AND_APOSTROPHES.sub(repl="", string=text)
    key = without_separators.lower()[:prefix_length]
    if key not in table:
        msg = f"Expected a known word for {text!r}, got key {key!r}"
        raise RuntimeError(msg)
    return table[key]


def _offset_months(today: date, months: int) -> date:
    """Offset a date by whole months, carrying across year boundaries.

    Args:
        today: The date to offset.
        months: The number of months to offset by. Positive shifts forward, negative backward.

    Returns:
        date: The offset date.

    Raises:
        ValueError: If the target day does not exist in the target month, such as January 31 plus one month.
    """
    year_offset, month_zero = divmod(today.month - 1 + months, 12)
    return today.replace(year=today.year + year_offset, month=month_zero + 1)


def _shift(today: date, unit: TimeUnit, amount: int) -> date | None:
    """Offset a date by a count of one time unit, or give None when the target is not a real date.

    Args:
        today: The date to offset.
        unit: The time unit of the offset.
        amount: The number of units to offset by. Positive shifts forward, negative backward.

    Returns:
        date | None: The offset date, or None if the target date does not exist or is out of range.
    """
    try:
        match unit:
            case "day":
                return today + timedelta(days=amount)
            case "week":
                return today + timedelta(weeks=amount)
            case "month":
                return _offset_months(today=today, months=amount)
            case "year":
                return today.replace(year=today.year + amount)
    except (ValueError, OverflowError):
        return None


def _required_group(groups: MatchGroups, name: str) -> str:
    """Read a group that the matched pattern always captures.

    Args:
        groups: The named groups of the match.
        name: The group name.

    Returns:
        str: The captured text.

    Raises:
        RuntimeError: If the group is empty, which means a pattern and its resolver disagree.
    """
    if not (value := groups.get(name)):
        msg = f"Expected group {name!r} in the match, got {value!r}"
        raise RuntimeError(msg)
    return value


# A two-digit year lands within this many years of the reference year
_TWO_DIGIT_YEAR_WINDOW = 50


def expand_two_digit_year(two_digit_year: int, reference_year: int) -> int:
    """Pick the century that puts a two-digit year within 50 years of the reference year, the rule dateutil uses.

    Args:
        two_digit_year: The year as written, from 0 to 99.
        reference_year: The year of the reference day.

    Returns:
        int: The four-digit year.
    """
    year = reference_year - reference_year % 100 + two_digit_year
    if year >= reference_year + _TWO_DIGIT_YEAR_WINDOW:
        return year - 100
    if year < reference_year - _TWO_DIGIT_YEAR_WINDOW:
        return year + 100
    return year


def is_two_digit_year(year: str) -> bool:
    """Check whether matched year text leaves out the century, which is then chosen from the reference day."""
    return len(year) == 2  # noqa: PLR2004


def _expand_year(year: str, today: date) -> int:
    """Read matched year text, giving a two-digit year the century closest to `today`."""
    if is_two_digit_year(year):
        return expand_two_digit_year(two_digit_year=int(year), reference_year=today.year)
    return int(year)


def _year_number(groups: MatchGroups, today: date) -> int | None:
    """Read the year if the match has one, giving a two-digit year the century closest to `today`."""
    if year := groups.get("year"):
        return _expand_year(year=year, today=today)
    return None


def _required_year(groups: MatchGroups, today: date) -> int:
    """Read the year of a pattern that always matches one, giving a two-digit year the century closest to `today`."""
    return _expand_year(year=_required_group(groups=groups, name="year"), today=today)


def _month_number(groups: MatchGroups) -> int | None:
    """Read the month from a month name or a month number."""
    if month_name := groups.get("month_name"):
        return _lookup_word(table=_MONTH_NUMBERS, text=month_name, prefix_length=3)
    if month := groups.get("month"):
        return int(month)
    return None


def _day_number(groups: MatchGroups) -> int | None:
    """Read the day from an ordinal word or a day number."""
    if ordinal_day := groups.get("ordinal_day"):
        return _lookup_word(table=ORDINAL_DAY_NUMBERS, text=ordinal_day)
    if day := groups.get("day"):
        return int(day)
    return None


def resolve_calendar_date(groups: MatchGroups, today: date) -> date | None:
    """Build an explicit calendar date, filling a missing part from the reference day.

    A missing day becomes the first of the month. A missing month or year comes from `today`, or from the month before or after it for "of last month" or "of next month". A range of days resolves to None, so no part of it is reported as a date.

    Args:
        groups: The named groups of the match.
        today: The reference day.

    Returns:
        date | None: The date, or None if the parts do not form a real date, such as February 30.
    """
    if groups.get("range_end_day"):
        return None
    try:
        reference = today
        if modifier := groups.get("month_modifier"):
            months = _lookup_word(table=PERIOD_MODIFIER_OFFSETS, text=modifier)
            # The first of the month exists in every month, so the shift cannot fail on the day
            reference = _offset_months(today=today.replace(day=1), months=months)
        return date(
            year=_year_number(groups=groups, today=today) or reference.year,
            month=_month_number(groups) or reference.month,
            day=_day_number(groups) or 1,
        )
    except ValueError:
        return None


def part_of_year_resolver(months_per_part: Literal[3, 6]) -> Resolver:
    """Create a resolver for a numbered part of a year, such as a quarter ("Q3 2024") or a half ("H1 2024").

    Args:
        months_per_part: How many months each part covers: 3 for a quarter, 6 for a half.

    Returns:
        Resolver: A resolver that gives the first day of the matched part.
    """

    def resolve(*, groups: MatchGroups, today: date) -> date:
        if part_ordinal := groups.get("part_ordinal"):
            part = _lookup_word(table=ORDINAL_DAY_NUMBERS, text=part_ordinal)
        else:
            part = int(_required_group(groups=groups, name="part_number"))
        year = _required_year(groups=groups, today=today)
        return date(year=year, month=(part - 1) * months_per_part + 1, day=1)

    return resolve


def resolve_iso_week(groups: MatchGroups, today: date) -> date | None:
    """Resolve an ISO 8601 week number and year, such as "2024-W23", to the Monday of that week.

    Args:
        groups: The named groups of the match.
        today: The reference day, which sets the century of a two-digit year.

    Returns:
        date | None: The Monday of the week, or None if the year has no such week, such as week 53 of 2021.
    """
    year = _required_year(groups=groups, today=today)
    week = int(_required_group(groups=groups, name="iso_week"))
    try:
        return date.fromisocalendar(year=year, week=week, day=1)
    except ValueError:
        return None


def weekday_number(name: str) -> int:
    """Read a weekday name or abbreviation as a number, so callers can compare it with date.weekday().

    Args:
        name: The matched weekday text, such as "Friday" or "tues".

    Returns:
        int: The weekday, where Monday is 0 and Sunday is 6.
    """
    return _lookup_word(table=_WEEKDAY_NUMBERS, text=name, prefix_length=3)


_UNITS_BY_WORD: dict[str, TimeUnit] = {
    word: unit for unit in TIME_UNITS for word in (unit, f"{unit}s")
}
_OFFSET_DIRECTIONS: dict[str, Direction] = {"after": 1, "from": 1, "before": -1}


def offset_date(day: date, count: str, unit: str, direction: str) -> date | None:
    """Shift a stated date by a counted offset written before it, as in "2 weeks after Jan 5, 2024".

    Args:
        day: The stated date.
        count: The matched count, such as "2".
        unit: The matched unit word, such as "weeks".
        direction: The matched direction word: "after", "from", or "before".

    Returns:
        date | None: The shifted date, or None if it does not exist, such as February 29 plus one year.
    """
    sign = _lookup_word(table=_OFFSET_DIRECTIONS, text=direction)
    return _shift(
        today=day, unit=_lookup_word(table=_UNITS_BY_WORD, text=unit), amount=int(count) * sign
    )


def resolve_weekday(groups: MatchGroups, today: date) -> date:
    """Resolve a weekday, with or without a `last`, `this`, or `next` modifier.

    `last` gives the prior occurrence, never today. `this` gives the next occurrence within 0-6 days, so today counts. `next`, and no modifier, give the next occurrence, never today.

    Args:
        groups: The named groups of the match.
        today: The reference day.

    Returns:
        date: The resolved date.
    """
    weekday = _required_group(groups=groups, name="weekday")
    target = weekday_number(weekday)
    current = today.weekday()
    modifier = groups.get("weekday_modifier")
    direction = _lookup_word(table=PERIOD_MODIFIER_OFFSETS, text=modifier) if modifier else 1

    if direction < 0:
        # `or 7` forces a full-week jump when target == current
        return today - timedelta(days=(current - target) % 7 or 7)
    if direction == 0:
        return today + timedelta(days=(target - current) % 7)
    return today + timedelta(days=(target - current) % 7 or 7)


def relative_word_resolver(unit: TimeUnit) -> Resolver:
    """Create a resolver for relative words of one unit, such as "yesterday" or "next month".

    Args:
        unit: The time unit the words of this pattern refer to.

    Returns:
        Resolver: A resolver that offsets the reference day by the word's amount of `unit`.
    """
    base_offsets = (
        _DAY_WORD_OFFSETS
        if unit == "day"
        else {f"{modifier}{unit}": amount for modifier, amount in PERIOD_MODIFIER_OFFSETS.items()}
    )
    # Possessive and plural forms ("today's", "last weeks") normalize to a trailing "s"
    offsets = base_offsets | {f"{word}s": amount for word, amount in base_offsets.items()}

    def resolve(groups: MatchGroups, today: date) -> date | None:
        word = _required_group(groups=groups, name="relative_word")
        return _shift(today=today, unit=unit, amount=_lookup_word(table=offsets, text=word))

    return resolve


def relative_count_resolver(unit: TimeUnit, direction: Direction) -> Resolver:
    """Create a resolver for counted offsets of one unit, such as "3 days ago" or "in 2 weeks".

    Args:
        unit: The time unit the count refers to.
        direction: -1 for past offsets ("ago"), 1 for future offsets ("in", "from now").

    Returns:
        Resolver: A resolver that offsets the reference day by the matched count of `unit`.
    """

    def resolve(groups: MatchGroups, today: date) -> date | None:
        try:
            count = int(_required_group(groups=groups, name="rel_count"))
        except ValueError:
            # Counts past Python's integer string conversion limit
            return None
        return _shift(today=today, unit=unit, amount=count * direction)

    return resolve
