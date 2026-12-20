"""Small parsing helpers shared by every source."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta

try:
    from zoneinfo import ZoneInfo

    DUBLIN = ZoneInfo("Europe/Dublin")
except Exception:  # pragma: no cover - tzdata missing
    from datetime import timezone

    DUBLIN = timezone.utc

MONTHS = {
    m: i
    for i, m in enumerate(
        [
            "january", "february", "march", "april", "may", "june",
            "july", "august", "september", "october", "november", "december",
        ],
        start=1,
    )
}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9

_DATE_RE = re.compile(
    r"(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?"
    r"(january|february|march|april|may|june|july|august|september|october|november|december|"
    r"jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\.?,?\s+(\d{4})",
    re.I,
)
_TIME_RE = re.compile(
    r"(?:(\d{1,2})(?:[.:](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)|(\d{1,2})[.:](\d{2})(?!\d)|(\d{1,2})?\s*noon|(midday))",
    re.I,
)


def now() -> datetime:
    return datetime.now(DUBLIN)


def clean(text: str | None) -> str:
    if not text:
        return ""
    text = text.replace("\xa0", " ").replace("\u200b", "")
    return re.sub(r"\s+", " ", text).strip()


def parse_money(text: str | None) -> float | None:
    """'€1,612.31' -> 1612.31; returns None when there is no euro amount."""
    if not text:
        return None
    m = re.search(r"€\s*([\d,]+(?:\.\d{1,2})?)", text.replace("&euro;", "€"))
    if not m:
        m = re.search(r"\b(\d{1,2},\d{3}(?:\.\d{1,2})?)\b", text)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _parse_time(fragment: str) -> tuple[int, int] | None:
    m = _TIME_RE.search(fragment)
    if not m:
        return None
    h12, mm12, ampm, h24, mm24, noon_h, midday = m.groups()
    if ampm:
        h = int(h12) % 12
        if ampm.lower().startswith("p"):
            h += 12
        return h, int(mm12 or 0)
    if h24 is not None:
        h, mm = int(h24), int(mm24)
        if 0 <= h < 24 and 0 <= mm < 60:
            return h, mm
        return None
    if noon_h is not None or midday or "noon" in m.group(0).lower():
        return 12, 0
    return None


def parse_datetime_text(text: str | None, default_hour: int = 12) -> datetime | None:
    """Find the first written date in free text and the time that goes with it.

    Handles the forms the providers use, e.g.
      '23 December 2026 at 14:00', '5pm Wednesday 9th of December 2026',
      '12 noon on Monday, 2 November 2026', '9am on Wednesday 21 October 2026',
      '16/12/2026'.
    """
    if not text:
        return None
    text = clean(text)
    m = _DATE_RE.search(text)
    if m:
        day, mon, year = int(m.group(1)), MONTHS[m.group(2).lower().rstrip(".")], int(m.group(3))
        # time is usually just before ('5pm Wednesday 9th') or after ('... 2026 at 14:00')
        before = text[max(0, m.start() - 40) : m.start()]
        after = text[m.end() : m.end() + 25]
        t = _parse_time(after) if re.match(r"\s*(?:,|at|@|from)?\s*\d", after) else None
        t = t or _parse_time(before) or _parse_time(after) or (default_hour, 0)
    else:
        m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text)
        if not m:
            return None
        day, mon, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        t = (default_hour, 0)
    try:
        return datetime(year, mon, day, t[0], t[1], tzinfo=DUBLIN)
    except ValueError:
        return None


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="minutes") if dt else None


def from_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=DUBLIN)
    return dt


COUNTIES = [
    "Carlow", "Cavan", "Clare", "Cork", "Donegal", "Dublin", "Galway", "Kerry", "Kildare",
    "Kilkenny", "Laois", "Leitrim", "Limerick", "Longford", "Louth", "Mayo", "Meath",
    "Monaghan", "Offaly", "Roscommon", "Sligo", "Tipperary", "Waterford", "Westmeath",
    "Wexford", "Wicklow",
]
# Places that do not mention their county in listings.
PLACE_COUNTY = {
    "donabate": "Dublin", "swords": "Dublin", "balbriggan": "Dublin", "skerries": "Dublin",
    "malahide": "Dublin", "portmarnock": "Dublin", "rush": "Dublin", "lusk": "Dublin",
    "citywest": "Dublin", "saggart": "Dublin", "clondalkin": "Dublin", "tallaght": "Dublin",
    "lucan": "Dublin", "adamstown": "Dublin", "hansfield": "Dublin", "ongar": "Dublin",
    "blanchardstown": "Dublin", "clonsilla": "Dublin", "castleknock": "Dublin",
    "hollystown": "Dublin", "newcastle": "Dublin", "shankill": "Dublin", "kilternan": "Dublin",
    "stepaside": "Dublin", "sandyford": "Dublin", "cherrywood": "Dublin", "dun laoghaire": "Dublin",
    "dún laoghaire": "Dublin", "seven mills": "Dublin", "clonburris": "Dublin", "belmayne": "Dublin",
    "clongriffin": "Dublin", "walkinstown": "Dublin", "santry": "Dublin", "coolock": "Dublin",
    "mulhuddart": "Dublin", "rathfarnham": "Dublin", "kilcarbery": "Dublin", "bray": "Wicklow",
    "greystones": "Wicklow", "delgany": "Wicklow", "leixlip": "Kildare", "maynooth": "Kildare",
    "celbridge": "Kildare", "naas": "Kildare", "newbridge": "Kildare", "athy": "Kildare",
    "dunboyne": "Meath", "ratoath": "Meath", "navan": "Meath", "ashbourne": "Meath",
    "drogheda": "Louth", "dundalk": "Louth", "mullingar": "Westmeath", "athlone": "Westmeath",
    "portlaoise": "Laois", "castletroy": "Limerick",
}


def county_of(*texts: str | None) -> str | None:
    """Best guess at the county from one or more location strings."""
    joined = " ".join(t for t in texts if t)
    if not joined:
        return None
    m = re.search(r"\bCo(?:unty|\.)?\s+([A-Z][a-z]+)", joined)
    if m and m.group(1) in COUNTIES:
        return m.group(1)
    if re.search(r"\bDublin\b|\bD\d{1,2}\b", joined):
        return "Dublin"
    for c in COUNTIES:
        if re.search(rf"\b{c}\b", joined):
            return c
    low = joined.lower()
    for place, c in PLACE_COUNTY.items():
        if place in low:
            return c
    return None


_STOP = {
    "the", "phase", "one", "two", "three", "four", "five", "co", "county", "dublin", "apartments",
    "homes", "home", "additional", "units", "unit", "cost", "rental", "rent", "new", "at", "of",
    "and", "in", "relet", "re", "let", "block", "jan", "feb", "mar", "apr", "may", "jun", "jul",
    "aug", "sep", "sept", "oct", "nov", "dec",
}


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def base_name(name: str | None) -> str:
    """Normalised development name used to match the same scheme across sources.

    'Oscar Traynor Woods – Phase Two' and 'Oscar Traynor Woods, Coolock Lane, Dublin 17'
    both become 'oscartraynorwoods'.
    """
    if not name:
        return ""
    first = re.split(r"[,(–—|]| - ", name)[0]
    s = strip_accents(first.lower()).replace("’", "").replace("'", "")
    tokens = [t for t in re.findall(r"[a-z]+", s) if t not in _STOP]
    return "".join(tokens)


def names_match(a: str | None, b: str | None) -> bool:
    x, y = base_name(a), base_name(b)
    if not x or not y:
        return False
    if x == y:
        return True
    short, long_ = sorted((x, y), key=len)
    return len(short) >= 6 and short in long_


def days_between(a: datetime | None, b: datetime | None) -> float | None:
    if not a or not b:
        return None
    return abs((a - b) / timedelta(days=1))
