[![Tests](https://github.com/natelandau/datefind/actions/workflows/automated-tests.yml/badge.svg)](https://github.com/natelandau/datefind/actions/workflows/automated-tests.yml) [![codecov](https://codecov.io/gh/natelandau/datefind/graph/badge.svg?token=CXstf6zblD)](https://codecov.io/gh/natelandau/datefind)

# datefind

Find the dates in English text. `datefind` returns each date with the text that matched, its position in the text, and how precise the text is (a day, a week, a month, a quarter, a half year, or a year).

```python
from datetime import date

from datefind import find_dates

text = "Invoice sent Friday, January 5, 2024. Payment is due in 2 weeks. Report covers Q2 2024."

for found in find_dates(text, tz="UTC", now=date(2024, 3, 14)):
    print(found.match, found.value, found.precision)
```

```text
Friday, January 5, 2024 2024-01-05 day
in 2 weeks 2024-03-28 day
Q2 2024 2024-Q2 quarter
```

`datefind` reads the year, month, and day only. It does not read times of day.

## Installation

Requires Python 3.11 or higher.

```bash
pip install datefind
```

## Supported formats

The examples use `now=date(2024, 3, 14)`, a Thursday.

| Kind                     | Example text                | Date found | Precision |
| ------------------------ | --------------------------- | ---------- | --------- |
| All numeric              | `2024-01-05`                | 2024-01-05 | day       |
|                          | `01/05/2024`                | 2024-01-05 | day       |
|                          | `20240105`                  | 2024-01-05 | day       |
| Month name               | `January 5th, 2024`         | 2024-01-05 | day       |
|                          | `5 Jan 2024`                | 2024-01-05 | day       |
|                          | `Jan 5 '24`                 | 2024-01-05 | day       |
|                          | `twenty fifth of March`     | 2024-03-25 | day       |
|                          | `March 5`                   | 2024-03-05 | day       |
| Month and year           | `March 2025`                | 2025-03-01 | month     |
|                          | `Jan '24`                   | 2024-01-01 | month     |
|                          | `12/2024`                   | 2024-12-01 | month     |
| Quarter                  | `Q3 2024`, `2024 Q3`        | 2024-07-01 | quarter   |
|                          | `3rd quarter of 2024`       | 2024-07-01 | quarter   |
|                          | `Q3'24`, `3Q24`             | 2024-07-01 | quarter   |
| Half year                | `H2 2024`, `2024 H2`        | 2024-07-01 | half      |
|                          | `second half of 2024`       | 2024-07-01 | half      |
| ISO week                 | `2024-W23`, `week 23 2024`  | 2024-06-03 | week      |
| Relative word            | `today`                     | 2024-03-14 | day       |
|                          | `day after tomorrow`        | 2024-03-16 | day       |
|                          | `next week`                 | 2024-03-21 | week      |
|                          | `last month`                | 2024-02-14 | month     |
|                          | `next year`                 | 2025-03-14 | year      |
| Counted offset           | `3 days ago`                | 2024-03-11 | day       |
|                          | `in 2 weeks`                | 2024-03-28 | day       |
|                          | `2 weeks after Jan 5, 2024` | 2024-01-19 | day       |
| Day of a relative month  | `3rd of next month`         | 2024-04-03 | day       |
| Weekday                  | `Friday`                    | 2024-03-15 | day       |
|                          | `next Tuesday`              | 2024-03-19 | day       |
|                          | `last Monday`               | 2024-03-11 | day       |

## Usage

### find_dates

`find_dates()` takes a string and returns a generator of `FoundDate` objects, in the order they occur in the text.

**Arguments**

- `text` - The text to search for dates.
- `first` - Which part comes first in an all-number date that can be read more than one way, such as `01/02/03`: `month` (the default), `day`, or `year`.
- `tz` - The timezone of the returned datetimes, as a name such as `America/New_York` or a `tzinfo` object such as `ZoneInfo("Europe/Paris")`. Defaults to the local timezone.
- `now` - The date that relative dates such as `tomorrow` or `3 days ago` resolve against, as a `date` or a `datetime`. An aware `datetime` is converted to `tz`. A naive `datetime` is read as a time in `tz`. Defaults to the current time.
- `short_digit_dates` - If `True`, runs of 4 to 7 digits with no separators, such as `9819` or `120524`, match as dates. Runs of 8 digits, such as `20240512`, match with either setting, except in the cases under [Text that is not a date](#text-that-is-not-a-date). Defaults to `False`, because short digit runs in text are usually years, page numbers, or quantities.

Pass `now` to get the same results on every run, for example in tests.

### find_date

`find_date()` takes the same arguments as `find_dates()` and returns the first `FoundDate` in the text, or `None` if the text has no date.

```python
from datefind import find_date

found = find_date("Due Jan 5, 2024 or Feb 1, 2024", tz="UTC")
print(found.value if found else "no date")  # 2024-01-05
```

### FoundDate

Each `FoundDate` has these fields:

- `datetime` - The date as a `datetime` at midnight in `tz`.
- `match` - The text that matched, taken from the original text.
- `span` - The start and end positions of `match` in the original text.
- `precision` - The unit of time that the text names: `day`, `week`, `month`, `quarter`, `half`, or `year`.
- `inferred` - The parts of `date` that the text does not give, as a `frozenset` of `DatePart` values. Use it to decide how far to trust a result. The table after this list shows each value.
- `alternatives` - The other real dates that the text can mean, as a tuple of `date`. A numeric date has an alternative when its month and day can swap. With `first="month"`, "3/5/24" gives March 5, 2024, and `alternatives` holds May 3, 2024. With `first="day"`, "2024-03-04" gives April 3, 2024, and `alternatives` holds March 4, 2024. The tuple is empty when the text has one reading, for example "3/13/24", "3/3/24", or, with `first="month"`, "2024-03-04". A weekday before the date that agrees with the main reading removes the other reading. A weekday that agrees with neither reading, or only with the other one, is left out of the match.

| `inferred` value | The text                                             | Example    |
| ---------------- | ---------------------------------------------------- | ---------- |
| `year`           | Has no year, so the year comes from `now`            | March 1    |
| `century`        | Has a two-digit year, so the closest century is used | 3/5/24     |
| `month`, `day`   | Names a quarter, half, or year                       | Q1 2025    |
| `day`            | Names a week or a month                              | March 2025 |

A relative date such as `tomorrow` lists nothing for its year, because it comes from `now` by a rule and is not a guess.

It also has these computed properties:

- `date` - The calendar day of `datetime`, as a `date`.
- `value` - The day and its precision as one standard string. Strings of the same precision sort in date order.

| `precision` | `value` format | Example    |
| ----------- | -------------- | ---------- |
| `day`       | `YYYY-MM-DD`   | 2024-03-05 |
| `week`      | `YYYY-Www`     | 2024-W10   |
| `month`     | `YYYY-MM`      | 2024-03    |
| `quarter`   | `YYYY-Qn`      | 2024-Q1    |
| `half`      | `YYYY-Hn`      | 2024-H1    |
| `year`      | `YYYY`         | 2024       |

A week uses the ISO week-numbering year, so the week that starts on December 30, 2024 is `2025-W01`.

`as_dict()` returns the found date as plain values that you can store or write as JSON, typed as `FoundDateDict`. `date` holds the ISO date with no time or timezone, and `span` is a list:

```python
from datefind import find_date

found = find_date("Paid in March 2024.", tz="UTC")
print(found.as_dict())
```

```python
{
    "value": "2024-03",
    "date": "2024-03-01",
    "precision": "month",
    "match": "March 2024",
    "span": [8, 18],
    "inferred": ["day"],
    "alternatives": [],
}
```

A `FoundDate` is immutable. Use `dataclasses.replace()` to make a changed copy.

## How dates are read

### Dates that can be read more than one way

An all-number date such as `01/02/03` can put the month, the day, or the year first. The `first` argument decides:

| `first`           | `01/02/03` | `01/02/2024` |
| ----------------- | ---------- | ------------ |
| `month` (default) | 2003-01-02 | 2024-01-02   |
| `day`             | 2003-02-01 | 2024-02-01   |
| `year`            | 2001-02-03 | no date      |

A date that cannot be real in the chosen order, such as `13/01/2024` with `first="month"`, gives no date.

### Years

- Dates with a month name accept years from 1000 to 2999, such as `March 1105` or `dec 31 1899`.
- All-number dates with a day, a month, and a year accept years from 1000 to 2999 when `/`, `-`, or `.` divides the parts, such as `12/25/1850`.
- Every other all-number date must have a year from 1900 to 2099. This applies to dates divided by spaces, a month and year without a day such as `12/2024`, and runs of digits. This rule keeps counts, prices, and ranges such as `10 2500 sold`, `1500.05`, or `pages 10-1500` from matching as dates.
- A two-digit year takes the century that puts it within 50 years of `now`. With `now` in 2026, `75` becomes 2075 and `76` becomes 1976. An apostrophe can mark a two-digit year, as in `Jan 5 '24`, `Jan '24`, or `Q3 '24`.

### Missing parts

- A date without a year takes the year of `now`. `March 5` with `now` in 2024 gives March 5, 2024.
- A month, quarter, half year, or year without a day gives the first day of that period. `March 2025` gives March 1, 2025, and `Q3 2024` gives July 1, 2024.
- An ISO week gives the Monday of that week. `2024-W23` gives June 3, 2024. A week that does not exist in its year, such as `2021-W53`, gives no date.

### Relative dates

- `last`, `this`, and `next` with `week`, `month`, or `year` give the day one period from `now`. `next month` on March 14 gives April 14. The precision is the period, so read the result as "some day in that month".
- A counted offset such as `3 days ago` or `in 2 weeks` gives one day, so its precision is `day`.
- A counted offset before a date shifts that date: `2 weeks after Jan 5, 2024` gives January 19, 2024. If the shift lands on a day that does not exist, as in `1 month after Jan 31, 2024`, there is no date.
- A weekday alone, or with `next`, gives the next one after `now`, never `now` itself. `last` gives the previous one. `this` gives the next one within 0 to 6 days, so it can be `now`.

### What the match includes

A match holds only the words that change the date:

- `next`, `last`, and `this`, as in `next Friday`.
- A counted offset and its direction word, as in `2 weeks after Jan 5, 2024`.
- A weekday directly before a date, as in `Friday, January 5, 2024`. The two give one date, not a date and a separate weekday. If the date states its year and the weekday does not agree with it, as in `Tuesday, January 5, 2024`, the weekday is not part of the match.

Words that only introduce a date, such as `on`, `at`, `by`, `due`, or `the`, are never part of the match. In `due on the 3rd of next month`, the match is `3rd of next month`.

### Text that is not a date

These rules keep common text from matching:

- Because `may` is also a verb, a plain number before it is not a date (`option 2 may work`). Write `2nd May` or `2 of May` instead.
- The weekday abbreviations `sat`, `sun`, and `wed` are also English words. Alone, they match only after `last`, `this`, or `next`. Before a date, they need a comma or a period, as in `Wed, 03 Jan 2024`.
- Month abbreviations such as `mar` or `may` match only as separate words, so `Market` and `Mayfield` are not months. Full month names can touch other letters.
- A version number after `v` or `version`, such as `v2.1.1500`, is not a date.
- A day range in one month, such as `Jan 5-10, 2024` or `Jan 5 to 10`, gives no date. Neither end of the range is reported, so the `10` is not read as the year 2010.
- A separate number beside a numeric date can make the date ambiguous, so `2_03-04-2025` gives no date. A date with the four-digit year first has one reading, so `tax_2_2024-02-01` and `20240201_2` give the date without the number.
- Longer numbers, version numbers, and lists of numbers, such as `2024-05-12 1430`, `2024.1.2.3`, and `2024 10 12 15`, are not dates.
- Eight digits inside an ISBN or an international phone number, such as `978-3-19981231-5` or `+45 20240201`, are not a date.
- A date that does not exist, such as `February 30, 2024`, gives no date.

### Times and special characters

- A time after a date, as in `2024-01-05 14:30`, `Jan 5 10pm`, or the file name `IMG_20240512_143012.jpg`, is ignored, and the date before it is found.
- Text copied from web pages and word processors works without cleanup. Non-breaking spaces, en dashes, curly apostrophes, and full-width digits match the same as their plain forms. `match` and `span` refer to the original text.

## Comparison with other libraries

- [dateparser](https://github.com/scrapinghub/dateparser) reads more than 200 languages and times of day. Its `search_dates()` returns pairs of text and datetime without positions in the text, and returns `None` when it finds nothing. Use it for languages other than English or for times.
- [datefinder](https://github.com/akoumjian/datefinder) finds dates and times in English text and returns datetimes. Its `source=True` and `index=True` options change each result into a tuple that holds the matched text and positions.
- `datefind` reads English dates only. Every result holds the matched text, its position, and its precision. It does not fill a missing day with today's day, and it gives no date for a date that does not exist, instead of a nearby one.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for more information.
