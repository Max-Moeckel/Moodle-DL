"""
Detects a date in a section name, so that section folders can be prefixed with a sortable date
(option `section_date_prefix`), e.g. '11.11.2026 (4) Style' -> '26-11-11 (4) Style'.

Which notations are recognized is controlled by the option `section_date_order`:
    auto: all notations below; ambiguous slash dates (01/02/2026) are read day first
    dmy:  day first   11.11.2026 | 11.11.26 | 01.12. | Di. 1.12. | 11/11/2026 | 11. November 2026 | 11th of November
    mdy:  month first 11/30/2026 | Nov 30, 2026 | November 30th
    ymd:  year first  2026-11-30 | 2026/11/30 | 2026.11.30
"""

import html
import re
from datetime import date, datetime, timedelta
from typing import List, NamedTuple, Optional, Tuple

DEFAULT_DATE_PREFIX_FORMAT = '%y-%m-%d'
DATE_ORDERS = ('auto', 'dmy', 'mdy', 'ymd')
DEFAULT_DATE_ORDER = 'auto'

MONTHS = {
    'januar': 1, 'jänner': 1, 'january': 1, 'jan': 1,
    'februar': 2, 'february': 2, 'feb': 2,
    'märz': 3, 'maerz': 3, 'march': 3, 'mär': 3, 'mar': 3,
    'april': 4, 'apr': 4,
    'mai': 5, 'may': 5,
    'juni': 6, 'june': 6, 'jun': 6,
    'juli': 7, 'july': 7, 'jul': 7,
    'august': 8, 'aug': 8,
    'september': 9, 'sept': 9, 'sep': 9,
    'oktober': 10, 'october': 10, 'okt': 10, 'oct': 10,
    'november': 11, 'nov': 11,
    'dezember': 12, 'december': 12, 'dez': 12, 'dec': 12,
}  # fmt: skip
WEEKDAYS = (
    'montag', 'dienstag', 'mittwoch', 'donnerstag', 'freitag', 'samstag', 'sonntag',
    'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday',
    'mo', 'di', 'mi', 'do', 'fr', 'sa', 'so',
    'mon', 'tue', 'tues', 'wed', 'thu', 'thur', 'thurs', 'fri', 'sat', 'sun',
)  # fmt: skip

_MONTH = '(' + '|'.join(sorted(MONTHS, key=len, reverse=True)) + ')'
_WEEKDAY = '(?:' + '|'.join(sorted(WEEKDAYS, key=len, reverse=True)) + ')'
_ORDINAL = '(?:st|nd|rd|th)'

# 11.11.2026 | 11.11.26 | 01.12.
DMY_DOT_RE = re.compile(r'(?<![\d.])(\d{1,2})\.\s?(\d{1,2})\.(?:\s?(\d{4}|\d{2})(?![\d.]))?')
# Di. 1.12. | Di 14.10 | Dienstag, 1.12.2026 -- a weekday makes short and single digit dates unambiguous
DMY_WEEKDAY_RE = re.compile(
    r'\b' + _WEEKDAY + r'\.?,?\s+(\d{1,2})\.\s?(\d{1,2})(?:\.(?:\s?(\d{4}|\d{2})(?![\d.]))?)?(?![\d.])',
    re.IGNORECASE,
)
# 12. Oktober 2026 | 12 October | 12th of October, 2026
DMY_NAME_RE = re.compile(
    r'(?<![\d.])(\d{1,2})(?:\.|' + _ORDINAL + r')?\s+(?:of\s+)?' + _MONTH + r'\.?(?:,?\s+(\d{4}))?(?!\w)',
    re.IGNORECASE,
)
# Nov 30, 2026 | November 30th -- without a year only with an ordinal suffix, as 'may 2' could be a sentence
MDY_NAME_RE = re.compile(
    r'\b' + _MONTH + r'\.?\s+(\d{1,2})(' + _ORDINAL + r')?(?:,?\s+(\d{4}))?(?![\d.]|\w)',
    re.IGNORECASE,
)
# 11/30/2026 | 30/11/2026 | 30/11/26
SLASH_RE = re.compile(r'(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?![\d/])')
# 2026-11-30 | 2026/11/30 | 2026.11.30
YMD_RE = re.compile(r'(?<![\d./-])(\d{4})([-./])(\d{1,2})\2(\d{1,2})(?![\d./-])')

# A date prefix that was already added, e.g. 26-11-11
OWN_PREFIX_RE = re.compile(r'^\d{2}-\d{2}-\d{2}(?![\d-])')

PATTERNS_OF_ORDER = {
    'auto': ('dmy_dot', 'dmy_weekday', 'dmy_name', 'mdy_name', 'slash', 'ymd'),
    'dmy': ('dmy_dot', 'dmy_weekday', 'dmy_name', 'slash'),
    'mdy': ('mdy_name', 'slash'),
    'ymd': ('ymd',),
}


class FoundDate(NamedTuple):
    date: date
    start: int
    end: int
    has_year: bool


class _Candidate(NamedTuple):
    start: int
    end: int
    day: int
    month: int
    year: Optional[str]
    alternative: Optional[Tuple[int, int]] = None  # (day, month), tried if (day, month) is invalid


def get_date_prefix_format(option) -> Optional[str]:
    """
    @param option: Value of the config option `section_date_prefix`: false/missing (off),
                   true (default format YY-MM-DD) or a strftime format string.
    """
    if option is True:
        return DEFAULT_DATE_PREFIX_FORMAT
    if isinstance(option, str) and option.strip() != '':
        return option
    return None


def get_date_order(option) -> str:
    """@param option: Value of the config option `section_date_order`, see module docstring"""
    if isinstance(option, str) and option.strip().lower() in DATE_ORDERS:
        return option.strip().lower()
    return DEFAULT_DATE_ORDER


def _infer_year(day: int, month: int, course_start: Optional[date]) -> Optional[int]:
    """Choose the year so that the date lies within a year from (shortly before) the course start."""
    if course_start is None:
        return None
    window_start = course_start - timedelta(days=60)
    for year in (window_start.year, window_start.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue
        if window_start <= candidate < window_start + timedelta(days=365):
            return year
    return None


def _candidates(name: str, order: str) -> List[_Candidate]:
    kinds = PATTERNS_OF_ORDER[order]
    result = []
    if 'dmy_dot' in kinds:
        for m in DMY_DOT_RE.finditer(name):
            short = m.group(3) is None or len(m.group(3)) == 2
            two_digits = len(m.group(1)) == 2 and len(m.group(2)) == 2
            # Short forms need DD.MM, which avoids false positives like version numbers (2.3.13)
            if short and not two_digits:
                continue
            result.append(_Candidate(m.start(), m.end(), int(m.group(1)), int(m.group(2)), m.group(3)))
    if 'dmy_weekday' in kinds:
        for m in DMY_WEEKDAY_RE.finditer(name):
            result.append(_Candidate(m.start(), m.end(), int(m.group(1)), int(m.group(2)), m.group(3)))
    if 'dmy_name' in kinds:
        for m in DMY_NAME_RE.finditer(name):
            result.append(_Candidate(m.start(), m.end(), int(m.group(1)), MONTHS[m.group(2).lower()], m.group(3)))
    if 'mdy_name' in kinds:
        for m in MDY_NAME_RE.finditer(name):
            if m.group(3) is None and m.group(4) is None:
                continue
            result.append(_Candidate(m.start(), m.end(), int(m.group(2)), MONTHS[m.group(1).lower()], m.group(4)))
    if 'slash' in kinds:
        for m in SLASH_RE.finditer(name):
            first, second, year = int(m.group(1)), int(m.group(2)), m.group(3)
            if len(year) == 2 and not (len(m.group(1)) == 2 and len(m.group(2)) == 2):
                continue
            if order == 'mdy':
                result.append(_Candidate(m.start(), m.end(), second, first, year))
            elif order == 'dmy':
                result.append(_Candidate(m.start(), m.end(), first, second, year))
            else:
                result.append(_Candidate(m.start(), m.end(), first, second, year, (second, first)))
    if 'ymd' in kinds:
        for m in YMD_RE.finditer(name):
            result.append(_Candidate(m.start(), m.end(), int(m.group(4)), int(m.group(3)), m.group(1)))
    result.sort(key=lambda c: (c.start, -c.end))
    return result


def find_date(
    name: str, course_startdate: Optional[int] = None, order: str = DEFAULT_DATE_ORDER
) -> Optional[FoundDate]:
    """
    @param name: The (raw) name of a section
    @param course_startdate: Start of the course as unix timestamp, used if a date has no year
    @param order: Which notations are recognized, see module docstring
    @return: The first date found in the name, its start / end position and whether it contains a year; or None
    """
    course_start = datetime.fromtimestamp(course_startdate).date() if course_startdate else None
    for candidate in _candidates(name, get_date_order(order)):
        for day, month in [(candidate.day, candidate.month)] + (
            [candidate.alternative] if candidate.alternative else []
        ):
            if candidate.year is None:
                year = _infer_year(day, month, course_start)
            else:
                year = int(candidate.year)
                if year < 100:
                    year += 2000
            if year is None:
                continue
            try:
                return FoundDate(date(year, month, day), candidate.start, candidate.end, candidate.year is not None)
            except ValueError:
                continue
    return None


def add_date_prefix(
    name: str, date_format: str, course_startdate: Optional[int] = None, order: str = DEFAULT_DATE_ORDER
) -> str:
    """
    Prefixes a section name with the first date found in it. A date at the very beginning of the
    name is replaced by the prefix, otherwise the name is kept as it is.
    @param name: The (raw) name of a section, may contain HTML
    @param date_format: strftime format of the prefix
    @param course_startdate: Start of the course as unix timestamp, used if a date has no year
    @param order: Which notations are recognized, see module docstring
    """
    text = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', html.unescape(name))).strip()
    if text == '' or OWN_PREFIX_RE.match(text):
        return name
    found = find_date(text, course_startdate, order)
    if found is None:
        return name
    if found.start == 0 and found.has_year:
        # The complete date is replaced by the prefix ('11.11.2026 (4) Style' -> '26-11-11 (4) Style')
        text = text[found.end :].lstrip(' -–:,')
    return f'{found.date.strftime(date_format)} {text}'.strip()
