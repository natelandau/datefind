"""Scan text with the combined date regex and resolve each match."""

import datetime as dt
from collections.abc import Generator
from dataclasses import dataclass
from typing import TypedDict, assert_never

import regex as re

from datefind._fragments import (
    ASCII_EQUIVALENTS,
    SEP_CLASS,
    UNAMBIGUOUS_WEEKDAYS,
    WEEKDAY_ABBREVIATIONS_THAT_ARE_WORDS,
    FirstNumber,
)
from datefind._patterns import (
    BARE_WEEKDAY_PATTERN_NAME,
    PARTS_OF_YEAR,
    DatePattern,
    compile_date_regex,
    pattern_table,
)
from datefind._resolvers import (
    TIME_UNITS,
    DatePart,
    DatePrecision,
    MatchGroups,
    is_two_digit_year,
    offset_date,
    weekday_number,
)

# A standalone "v" or "version" marks a version number ("v2.1.1500"), not a date. Checked
# per match rather than inside the date regex, where the lookbehind slows every scan.
_VERSION_PREFIX = re.compile(
    pattern=rf"(?<!\p{{L}})(?:v|version){SEP_CLASS}{{0,2}}\Z", flags=re.IGNORECASE
)
# Long enough to hold "version" and two separators
_VERSION_PREFIX_WINDOW = 9
# Phone numbers and ISBNs can hold an 8-digit run. A phone number such as "+45 20240201" starts
# with "+" and a country code, which never starts with 0, unlike a UTC offset.
_PHONE_PREFIX = re.compile(pattern=r"(?<!\w)\+[1-9]\d{0,2}[-\x20](?:\d{1,4}[-\x20])*\Z")
# An ISBN without its label needs the 978 or 979 that starts every ISBN-13, because
# "3-19981231-5" can also be a date between two numbers.
_ISBN_PREFIX = re.compile(
    pattern=r"""
        (?:
            (?<!\p{L})isbn(?:-?1[03])?:?\s*(?:97[89][-\x20])?
            |(?<!\d)97[89][-\x20]
        )
        \d[-\x20]\Z
    """,
    flags=re.IGNORECASE | re.VERBOSE,
)
_ISBN_CHECK_DIGIT = re.compile(pattern=r"[-\x20][\dx](?!\w)", flags=re.IGNORECASE)
# Long enough to hold "isbn-13: 978-3-" or "+", a country code, and three groups of digits
_CODE_PREFIX_WINDOW = 20
_DIGIT_RUN_DATE_LENGTH = 8
# A weekday right before a date, as in "Friday, January 5" or "Wed, the 3rd of January". Checked
# per match rather than as an optional prefix in the date regex, which slows every scan. "wed",
# "sat", and "sun" are also English words ("we sat 2 days"), so they need a "," or "." after them.
_WEEKDAY_PREFIX = re.compile(
    pattern=rf"""
        (?<![\w'])
        (?:
            (?P<weekday>{UNAMBIGUOUS_WEEKDAYS})(?!\p{{L}}){SEP_CLASS}+
            |(?P<weekday>{WEEKDAY_ABBREVIATIONS_THAT_ARE_WORDS})[.,]{SEP_CLASS}*
        )
        (?:the{SEP_CLASS}+)?
        \Z
    """,
    flags=re.IGNORECASE | re.VERBOSE,
)
# Long enough to hold "wednesday", "the", and a few separators
_WEEKDAY_PREFIX_WINDOW = 20
# A counted offset right before a date, as in "2 weeks after Jan 5, 2024"
_OFFSET_PREFIX = re.compile(
    pattern=rf"""
        (?<![\w.])
        (?P<count>\d{{1,4}}){SEP_CLASS}+
        (?P<unit>{"|".join(f"{unit}s?" for unit in TIME_UNITS)}){SEP_CLASS}+
        (?P<direction>after|before|from){SEP_CLASS}+
        (?:the{SEP_CLASS}+)?
        \Z
    """,
    flags=re.IGNORECASE | re.VERBOSE,
)
# Long enough to hold a four-digit count, "months", "before", "the", and separators
_OFFSET_PREFIX_WINDOW = 28
# "from" before a date that starts a range ("3 years from 2020-01-01 to 2023-01-01") names
# the range's first day, not an offset. A hyphen before a lone short number ("2024-02-01-2") or
# a UTC offset ("2024-02-01-05:00") does not start a second date.
_RANGE_CONTINUES = re.compile(
    pattern=r"""
        [\s,]*
        (?:
            -(?!\d{1,3}(?!\d|[-/.]\d|\s*\p{L}))
            |(?:to|until|till|through|thru)(?!\p{L})
        )
    """,
    flags=re.IGNORECASE | re.VERBOSE,
)


class FoundDateDict(TypedDict):
    """Hold a found date as plain values that serialize to JSON."""

    value: str
    date: str
    precision: DatePrecision
    match: str
    span: list[int]
    inferred: list[DatePart]
    alternatives: list[str]


@dataclass(frozen=True, slots=True)
class FoundDate:
    """Store information about a date found in text.

    Attributes:
        datetime (datetime): The parsed datetime object
        match (str): The specific text that matched the date pattern
        span (tuple[int, int]): The start and end positions of the match in the text
        precision (DatePrecision): The unit of time the text names: "day", "week", "month", "quarter", "half", or "year". An explicit period returns its first day ("March 2025" gives March 1). A period relative to the reference day returns the day one period away ("next month" on November 23 gives December 23)
        inferred (frozenset[DatePart]): The parts of `date` that the text does not give: "year" when the year comes from the reference day ("March 1"), "century" when a two-digit year gets the closest century ("3/5/24"), and "month" or "day" when the text names only a longer period ("March 2025" gives {"day"})
        alternatives (tuple[date, ...]): The other real dates the text can mean, when the month and day of a numeric date can swap ("3/5/24" with first="month" gives May 3, 2024). Empty when the text has one reading
        date (date): The calendar day of `datetime`
        value (str): The day and precision as one standard string: "2024-03-05", "2024-W10", "2024-03", "2024-Q1", "2024-H1", or "2024"
    """

    datetime: dt.datetime
    match: str
    span: tuple[int, int]
    precision: DatePrecision = "day"
    inferred: frozenset[DatePart] = frozenset()
    alternatives: tuple[dt.date, ...] = ()

    @property
    def date(self) -> dt.date:
        """Return the calendar day of the match, for callers that ignore the midnight time."""
        return self.datetime.date()

    @property
    def value(self) -> str:
        """Return the day and precision as one standard string, so callers can compare or store a found date as one value."""
        day = self.date
        match self.precision:
            case "day":
                return day.isoformat()
            case "week":
                # The ISO week-numbering year, so a week starting in late December can belong to the next year
                iso = day.isocalendar()
                return f"{iso.year:04d}-W{iso.week:02d}"
            case "month":
                return f"{day.year:04d}-{day.month:02d}"
            case "quarter" | "half":
                part = PARTS_OF_YEAR[self.precision]
                return f"{day.year:04d}-{part.letter.upper()}{(day.month - 1) // part.months_per_part + 1}"
            case "year":
                return f"{day.year:04d}"
            case _:
                assert_never(self.precision)

    def as_dict(self) -> FoundDateDict:
        """Convert the found date to plain values, for callers that store results or write JSON.

        Returns:
            FoundDateDict: The standard string, the ISO date with no time or timezone, the precision, the matched text, the span as a list, the inferred parts as a sorted list, and the other readings as ISO dates.
        """
        return FoundDateDict(
            value=self.value,
            date=self.date.isoformat(),
            precision=self.precision,
            match=self.match,
            span=list(self.span),
            inferred=sorted(self.inferred),
            alternatives=[day.isoformat() for day in self.alternatives],
        )


# Text that names only a period gives none of the parts finer than that period
_PARTS_FINER_THAN_PRECISION: dict[DatePrecision, frozenset[DatePart]] = {
    "day": frozenset(),
    # The day within a week also sets its month, so only the day is filled in
    "week": frozenset({"day"}),
    "month": frozenset({"day"}),
    "quarter": frozenset({"month", "day"}),
    "half": frozenset({"month", "day"}),
    "year": frozenset({"month", "day"}),
}

_YEAR_ONLY: frozenset[DatePart] = frozenset({"year"})
_CENTURY_ONLY: frozenset[DatePart] = frozenset({"century"})


def _inferred_parts(pattern: DatePattern, groups: MatchGroups) -> frozenset[DatePart]:
    """Find the parts of a match's date that the text does not give, so callers can judge how far to trust it.

    Args:
        pattern: The pattern that matched.
        groups: The named groups of the match.

    Returns:
        frozenset[DatePart]: The filled-in parts.
    """
    parts = _PARTS_FINER_THAN_PRECISION[pattern.precision]
    year = groups.get("year")
    # A month with no year takes the reference day's year. "of next month" names no month, so
    # its year is worked out from the reference day, not guessed.
    if year is None and (groups.get("month") or groups.get("month_name")):
        return parts | _YEAR_ONLY
    if year is not None and is_two_digit_year(year):
        return parts | _CENTURY_ONLY
    return parts


def reference_day(now: dt.date | None, tz: dt.tzinfo) -> dt.date:
    """Find the calendar day in `tz` that relative dates resolve against.

    Args:
        now: The reference date. An aware datetime is converted to `tz`, and a naive one is read as a wall-clock time in `tz`. Defaults to the current time.
        tz: The timezone that decides which calendar day an aware or default `now` falls on.

    Returns:
        date: The reference day in `tz`.
    """
    if now is None:
        return dt.datetime.now(tz).date()
    if isinstance(now, dt.datetime):
        return now.astimezone(tz).date() if now.utcoffset() is not None else now.date()
    return now


def _midnight(day: dt.date, tz: dt.tzinfo) -> dt.datetime:
    """Build the first moment of `day` in `tz`, with the offset that applies on that day.

    Args:
        day: The calendar day.
        tz: The timezone of the result.

    Returns:
        datetime: Midnight of `day` in `tz`.
    """
    naive = dt.datetime.combine(day, dt.time())
    # pytz zones attach their earliest historical offset (often LMT) unless they localize the time
    localize = getattr(tz, "localize", None)
    if callable(localize):
        return localize(naive)
    return naive.replace(tzinfo=tz)


def _follows_version_prefix(text: str, start: int) -> bool:
    """Check whether a match starting at `start` is a version number such as "v2.1.1500".

    Args:
        text: The text being searched.
        start: Where the match begins.

    Returns:
        bool: True when the match starts with a digit right after "v" or "version".
    """
    if text[start] not in "0123456789":
        return False
    return (
        _match_ending_at(
            pattern=_VERSION_PREFIX, text=text, end=start, window=_VERSION_PREFIX_WINDOW
        )
        is not None
    )


def _is_inside_code(text: str, start: int, end: int) -> bool:
    """Check whether a match is part of a version number, a phone number, or an ISBN, so it is not reported as a date.

    Args:
        text: The text being searched.
        start: Where the match begins.
        end: Where the match ends.

    Returns:
        bool: True for a version number such as "v2.1.1500", or an 8-digit run inside "+45 20240201" or "978-3-19981231-5".
    """
    if _follows_version_prefix(text=text, start=start):
        return True
    if end - start != _DIGIT_RUN_DATE_LENGTH or not text[start:end].isdecimal():
        return False
    return _match_ending_at(
        pattern=_PHONE_PREFIX, text=text, end=start, window=_CODE_PREFIX_WINDOW
    ) is not None or (
        _ISBN_CHECK_DIGIT.match(string=text, pos=end) is not None
        and _match_ending_at(pattern=_ISBN_PREFIX, text=text, end=start, window=_CODE_PREFIX_WINDOW)
        is not None
    )


def _match_ending_at(
    pattern: re.Pattern[str], text: str, end: int, window: int, earliest: int = 0
) -> re.Match[str] | None:
    """Search the text just before `end` for a pattern anchored to the end of the text, such as a prefix of a date.

    Args:
        pattern: The pattern to search for. It must be anchored to the end of the text to match only text that ends at `end`.
        text: The text being searched.
        end: Where the searched text ends.
        window: How many characters before `end` to search.
        earliest: The first position the match can start at.

    Returns:
        re.Match[str] | None: The match, or None when the text before `end` does not end with the pattern.
    """
    # pos, unlike slicing, lets a lookbehind see the character before the window
    return pattern.search(string=text, pos=max(earliest, end - window), endpos=end)


@dataclass(frozen=True)
class _PrefixedDay:
    """A calendar day after reading the weekday and counted offset written before it.

    Attributes:
        start: Where the date's match starts, including any weekday that agrees with it and any offset.
        claimed_start: Where the text the date accounts for starts. Differs from `start` only for a weekday that disagrees with the date, which is dropped rather than reported on its own.
        day: The date after any offset, or None when the offset lands on a day that does not exist.
        alternatives: The other readings after any offset, without any that a weekday rules out or that the offset moves onto a day that does not exist.
    """

    start: int
    claimed_start: int
    day: dt.date | None
    alternatives: tuple[dt.date, ...]


def _read_prefixes(
    text: str,
    start: int,
    end: int,
    readings: tuple[dt.date, ...],
    earliest: int,
    *,
    year_stated: bool,
) -> _PrefixedDay:
    """Read a weekday ("Friday, Jan 5") and a counted offset ("2 weeks after Jan 5") before a calendar day.

    Args:
        text: The text being searched.
        start: Where the date match begins.
        end: Where the date match ends.
        readings: The date the match resolves to, then each other date it can mean.
        earliest: The end of the last date already yielded, so no text belongs to two dates.
        year_stated: Whether the text gives the year. Without one the year is a guess, so a weekday that disagrees with the date still belongs to it.

    Returns:
        _PrefixedDay: The date and its other readings with the extended start and any offset applied.
    """
    claimed_start = start
    if weekday := _match_ending_at(
        pattern=_WEEKDAY_PREFIX,
        text=text,
        end=start,
        window=_WEEKDAY_PREFIX_WINDOW,
        earliest=earliest,
    ):
        claimed_start = weekday.start()
        named_weekday = weekday_number(weekday.group("weekday"))
        agrees = named_weekday == readings[0].weekday()
        if not year_stated or agrees:
            start = weekday.start()
        # A weekday that agrees with the date settles which reading the writer meant
        if agrees:
            readings = tuple(reading for reading in readings if reading.weekday() == named_weekday)
    offset = _match_ending_at(
        pattern=_OFFSET_PREFIX,
        text=text,
        end=claimed_start,
        window=_OFFSET_PREFIX_WINDOW,
        earliest=earliest,
    )
    if offset is None or (
        offset.group("direction").lower() == "from"
        and _RANGE_CONTINUES.match(string=text, pos=end) is not None
    ):
        return _PrefixedDay(
            start=start, claimed_start=claimed_start, day=readings[0], alternatives=readings[1:]
        )
    count, unit, direction = offset.group("count", "unit", "direction")
    shifted = [
        offset_date(day=reading, count=count, unit=unit, direction=direction)
        for reading in readings
    ]
    return _PrefixedDay(
        start=offset.start(),
        claimed_start=offset.start(),
        day=shifted[0],
        alternatives=tuple(reading for reading in shifted[1:] if reading is not None),
    )


def _alternative_readings(
    pattern: DatePattern, groups: MatchGroups, today: dt.date, day: dt.date
) -> tuple[dt.date, ...]:
    """Find the other real dates a numeric match can mean, so callers can see when its part order was a guess.

    Args:
        pattern: The pattern that matched.
        groups: The named groups of the match.
        today: The reference day.
        day: The date the match resolves to with the part order of `first`.

    Returns:
        tuple[dt.date, ...]: The date with the month and day swapped, or nothing when an ordinal suffix marks the day ("5/3rd/2024") or the swap gives the same date or one that does not exist.
    """
    if not pattern.swaps_month_and_day or groups.get("day_suffix"):
        return ()
    swapped = {**groups, "month": groups.get("day"), "day": groups.get("month")}
    other = pattern.resolver(groups=swapped, today=today)
    return () if other is None or other == day else (other,)


def search_dates(
    text: str, tz: dt.tzinfo, first: FirstNumber, now: dt.date | None, *, short_digit_dates: bool
) -> Generator[FoundDate, None, None]:
    """Yield every date in the text as midnight in `tz`, with relative dates resolved against `now`.

    Matches that look like dates but are not real dates, such as February 30, are skipped. A weekday right before a date is part of that date, not a date of its own, and a weekday that disagrees with the date is dropped. A counted offset right before a date ("2 weeks after Jan 5, 2024") shifts it. Unicode spaces, dashes, apostrophes, and full-width digits match as their ASCII forms.

    Args:
        text: The text to search.
        tz: The timezone of the reference day and of every returned datetime.
        first: Which part comes first in ambiguous numeric dates such as 01/02/03.
        now: The date that relative dates such as "tomorrow" resolve against. None means the current time.
        short_digit_dates: Whether runs of 4 to 7 digits with no separators can match. 8-digit runs always can.

    Yields:
        FoundDate: Each date found, in text order.
    """
    regex = compile_date_regex(first=first, short_digit_dates=short_digit_dates)
    patterns = pattern_table(first=first, short_digit_dates=short_digit_dates)
    today = reference_day(now=now, tz=tz)
    # One character for one, so positions in `searched` are positions in `text`
    searched = text.translate(ASCII_EQUIVALENTS)

    # A bare weekday is held back until the next match shows whether it starts a longer date
    pending_weekday: FoundDate | None = None
    # End of the last yielded date that is not a bare weekday, so no weekday joins two dates
    previous_end = 0
    for match in regex.finditer(searched):
        if _is_inside_code(text=searched, start=match.start(), end=match.end()):
            continue
        groups = match.groupdict()
        # match.lastgroup is unreliable here: the patterns share inner group names
        pattern = next((p for p in patterns if groups[p.group_name] is not None), None)
        if pattern is None:
            msg = f"Expected one pattern group to match {match.group()!r}, got none"
            raise RuntimeError(msg)
        resolved = pattern.resolver(groups=groups, today=today)
        if resolved is None:
            continue
        alternatives = _alternative_readings(
            pattern=pattern, groups=groups, today=today, day=resolved
        )
        start, end = match.span()
        claimed_start = start
        if pattern.names_calendar_day:
            prefixed = _read_prefixes(
                text=searched,
                start=start,
                end=end,
                readings=(resolved, *alternatives),
                earliest=previous_end,
                year_stated=groups.get("year") is not None,
            )
            start, claimed_start = prefixed.start, prefixed.claimed_start
            resolved, alternatives = prefixed.day, prefixed.alternatives
        # A held-back weekday inside the text this date accounts for is part of the date
        if pending_weekday is not None and pending_weekday.span[0] < claimed_start:
            yield pending_weekday
        pending_weekday = None
        if resolved is None:
            previous_end = end
            continue
        found = FoundDate(
            datetime=_midnight(day=resolved, tz=tz),
            match=text[start:end],
            span=(start, end),
            precision=pattern.precision,
            inferred=_inferred_parts(pattern=pattern, groups=groups),
            alternatives=alternatives,
        )
        if pattern.name == BARE_WEEKDAY_PATTERN_NAME:
            pending_weekday = found
        else:
            previous_end = end
            yield found
    if pending_weekday is not None:
        yield pending_weekday
