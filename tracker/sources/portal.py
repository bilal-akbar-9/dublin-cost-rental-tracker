"""The Housing Agency's Starter Home Supports portal (newstarterhomes.ie).

Every council, housing body and the LDA is meant to advertise cost rental here, so it
is the backbone of the tracker. Four kinds of page are read:

  /rent/?page=N      list of every scheme, newest first, with status and listed date
  /coming-soon/      upcoming schemes, with the opening date in a banner
  /rent/calendar/    the day each scheme opened and closed, plus upcoming deadlines
  /rent/<slug>/      details: closing date, rents per home type, provider, map point
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..http import Blocked
from ..models import CLOSED, COMING_SOON, OPEN, UNKNOWN, Scheme, SourceResult, provider_key
from ..util import clean, county_of, iso, parse_datetime_text, parse_money

BASE = "https://newstarterhomes.ie"
LIST_URL = BASE + "/rent/"
SOON_URL = BASE + "/coming-soon/"
CAL_URL = BASE + "/rent/calendar/"
MAX_PAGES = 25


def _status(classes: list[str], label: str) -> str:
    """The card's CSS class is the structured signal; the label text is the fallback."""
    cls = set(classes)
    if "closed" in cls:
        return CLOSED
    if "open" in cls:
        return OPEN
    if {"upcoming", "soon"} & cls:
        return COMING_SOON
    label = label.lower()
    if "closed" in label:
        return CLOSED
    if "applications open" in label:
        return OPEN
    if "coming soon" in label:
        return COMING_SOON
    return UNKNOWN


def _slug(href: str) -> str:
    return href.strip("/").split("/")[-1]


def parse_list(html: str, base_url: str = LIST_URL) -> list[Scheme]:
    soup = BeautifulSoup(html, "html.parser")
    out: list[Scheme] = []
    for art in soup.select("article.property"):
        a = art.select_one("a.button[href]")
        h3 = art.find("h3")
        if not a or not h3:
            continue
        url = urljoin(base_url, a["href"])
        if "/buy/" in url:
            continue  # affordable purchase, not rental
        cat = art.select_one("p.category")
        if cat and "buy" in cat.get_text().lower():
            continue
        status_el = art.select_one("p.status")
        label = clean(status_el.get_text()) if status_el else ""
        classes = art.get("class", [])
        loc_el = art.select_one("p.location span") or art.select_one("p.location")
        location = clean(loc_el.get_text()) if loc_el else ""
        ber_img = art.select_one("p.ber img")
        date_el = art.select_one("p.date")
        listed = parse_datetime_text(date_el.get_text()) if date_el else None
        price_el = art.select_one("p.price")
        s = Scheme(
            id=f"portal:{_slug(url)}",
            source="portal",
            name=clean(h3.get_text()),
            url=url,
            status=_status(classes, label),
            location=location,
            county=county_of(location, h3.get_text()),
            rent_from=parse_money(price_el.get_text()) if price_el else None,
            ber=ber_img.get("alt", "") if ber_img else "",
            listed=listed.date().isoformat() if listed else None,
        )
        banner = art.get("data-banner")
        if banner:
            opens = parse_datetime_text(banner, default_hour=12)
            s.opens = iso(opens)
        out.append(s)
    return out


def total_count(html: str) -> int | None:
    m = re.search(r"Showing\s+\d+\s+to\s+\d+\s+of\s+(\d+)", html)
    return int(m.group(1)) if m else None


def has_next(html: str) -> bool:
    soup = BeautifulSoup(html, "html.parser")
    return any(clean(a.get_text()).lower() == "next" for a in soup.select("a[href]"))


def parse_calendar(html: str) -> dict[str, dict[str, str]]:
    """slug -> {opened, closed, deadline, opens} as ISO dates."""
    soup = BeautifulSoup(html, "html.parser")
    events: dict[str, dict[str, str]] = {}
    for art in soup.select("article.calendar"):
        h4 = art.find("h4")
        when = parse_datetime_text(h4.get("aria-label", "") if h4 else "")
        if not when:
            continue
        upcoming = art.find_parent("section") is None  # the "Upcoming" block sits before the year sections
        for block in art.find_all("div", recursive=False):
            kind = " ".join(block.get("class", []))
            heading = clean(block.find("h5").get_text()).lower() if block.find("h5") else ""
            for a in block.select("a[href]"):
                if "/rent/" not in a["href"]:
                    continue
                ev = events.setdefault(_slug(a["href"]), {})
                d = when.date().isoformat()
                if "close" in kind:
                    if upcoming or "deadline" in heading:
                        ev["deadline"] = d
                    else:
                        ev["closed"] = d
                elif "open" in kind:
                    if upcoming and "opened" not in heading:
                        ev["opens"] = d
                    else:
                        ev["opened"] = d
    return events


def _table_rents(soup: BeautifulSoup) -> list[dict]:
    table = soup.find("table")
    if not table:
        return []
    heads = [clean(th.get_text()).lower() for th in table.select("thead th")]
    if not heads:
        first = table.find("tr")
        heads = [clean(c.get_text()).lower() for c in first.find_all(["th", "td"])] if first else []
    col = {}
    for i, h in enumerate(heads):
        if "type" in h and "type" not in col:
            col["type"] = i
        elif ("number" in h or "homes" in h or "units" in h) and "homes" not in col:
            col["homes"] = i
        elif "rent" in h and "rent" not in col:
            col["rent"] = i
    rows = []
    body_rows = table.select("tbody tr") or table.find_all("tr")[1:]
    for tr in body_rows:
        cells = [clean(c.get_text()) for c in tr.find_all(["th", "td"])]
        if not cells or "rent" not in col or col["rent"] >= len(cells):
            continue
        rent = parse_money(cells[col["rent"]])
        if rent is None:
            continue
        homes = None
        if "homes" in col and col["homes"] < len(cells):
            m = re.search(r"\d+", cells[col["homes"]])
            homes = int(m.group()) if m else None
        rows.append({
            "type": cells[col.get("type", 0)],
            "homes": homes,
            "rent": rent,
        })
    return rows


def parse_detail(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    main = soup.find("main") or soup
    d: dict = {}
    h2 = main.find("h2")
    if h2:
        d["name"] = clean(h2.get_text())
    close_el = main.select_one("p.close")
    if close_el:
        d["closes"] = iso(parse_datetime_text(close_el.get_text(" "), default_hour=12))
    open_el = main.select_one("p.open, p.opens, p.opening")
    if open_el:
        d["opens"] = iso(parse_datetime_text(open_el.get_text(" "), default_hour=12))
    for a in main.select("a[href]"):
        if "apply" in a.get_text().lower() and a["href"].startswith("http"):
            d["apply_url"] = a["href"]
            break
    info = {}
    for li in main.select("#info li"):
        h3 = li.find("h3")
        p = li.find("p")
        if h3 and p:
            info[clean(h3.get_text()).lower()] = clean(p.get_text())
    if info.get("location"):
        d["location"] = info["location"]
    if info.get("bedrooms"):
        d["bedrooms"] = info["bedrooms"]
    if info.get("availability"):
        m = re.search(r"\d+", info["availability"])
        d["units"] = int(m.group()) if m else None
    if info.get("starting from"):
        d["rent_from"] = parse_money(info["starting from"])
    d["rents"] = _table_rents(main)
    details = main.select_one("#details")
    if details:
        h3 = details.find("h3")
        name_p = details.select_one("p.fwm")
        if name_p:
            d["provider"] = clean(name_p.get_text())
        elif h3:
            d["provider"] = clean(h3.get_text())
    m = main.select_one("[data-center]")
    if m:
        try:
            lat, lon = (float(x) for x in m["data-center"].split(","))
            if 51 < lat < 56 and -11 < lon < -5:
                d["lat"], d["lon"] = lat, lon
        except ValueError:
            pass
    text = clean(main.get_text(" "))
    if "applications closed" in text.lower() and "closes" not in d:
        d["status_hint"] = CLOSED
    return d


def apply_detail(s: Scheme, d: dict) -> None:
    for key in ("closes", "opens", "apply_url", "bedrooms", "units", "lat", "lon"):
        if d.get(key) is not None:
            setattr(s, key, d[key])
    if d.get("rents"):
        s.rents = d["rents"]
        s.rent_from = min(r["rent"] for r in d["rents"])
    elif d.get("rent_from") and not s.rent_from:
        s.rent_from = d["rent_from"]
    if d.get("provider"):
        s.provider = d["provider"]
        s.provider_key = provider_key(d["provider"])
    if d.get("location") and len(d["location"]) > len(s.location or ""):
        s.location = d["location"]
    s.county = s.county or county_of(s.location, s.name)


def fetch(fetcher, known: dict[str, dict] | None = None, full: bool = False,
          detail_budget: int = 30) -> SourceResult:
    """Read the portal. `known` is last run's schemes by id, so unchanged pages are skipped."""
    known = known or {}
    res = SourceResult("portal")
    try:
        schemes: dict[str, Scheme] = {}
        page = 1
        while page <= MAX_PAGES:
            url = LIST_URL if page == 1 else f"{LIST_URL}?page={page}"
            html = fetcher.get(url)
            items = parse_list(html, LIST_URL)
            for s in items:
                schemes.setdefault(s.id, s)
            unseen = [s for s in items if s.id not in known]
            if not has_next(html) or not items:
                break
            # Newest first: once a whole page is already known, older pages are too.
            if not full and known and not unseen and page >= 2:
                break
            page += 1

        try:
            for s in parse_list(fetcher.get(SOON_URL), SOON_URL):
                schemes.setdefault(s.id, s)
                if s.id in schemes and s.opens and not schemes[s.id].opens:
                    schemes[s.id].opens = s.opens
        except Blocked:
            raise
        except Exception as exc:  # the coming-soon page is a bonus, not essential
            res.error = f"coming-soon page: {exc}"

        try:
            cal = parse_calendar(fetcher.get(CAL_URL))
        except Exception as exc:
            cal = {}
            res.error = (res.error + "; " if res.error else "") + f"calendar: {exc}"
        for s in schemes.values():
            ev = cal.get(s.id.split(":", 1)[1])
            if not ev:
                continue
            if ev.get("deadline") and not s.closes:
                s.closes = _noon(ev["deadline"])
            if ev.get("closed") and not s.closes:
                s.closes = _noon(ev["closed"])
            if ev.get("opens") and not s.opens:
                s.opens = _noon(ev["opens"])
            if ev.get("opened") and not s.opens:
                s.opens = _noon(ev["opened"])

        # Details: always for live schemes; for new closed ones only if recent.
        def wants_detail(s: Scheme) -> bool:
            if s.status in (OPEN, COMING_SOON, UNKNOWN):
                return True
            prev = known.get(s.id)
            if prev is None:
                return bool(s.listed and s.listed >= _days_ago(60))
            return False

        budget = detail_budget
        for s in sorted(schemes.values(), key=lambda x: x.listed or "", reverse=True):
            prev = known.get(s.id)
            if prev:  # carry over details read on an earlier run
                for key in ("provider", "provider_key", "rents", "bedrooms", "units", "lat",
                            "lon", "apply_url"):
                    if prev.get(key) and not getattr(s, key):
                        setattr(s, key, prev[key])
                if prev.get("closes") and not s.closes:
                    s.closes = prev["closes"]
            if budget <= 0 or not wants_detail(s):
                continue
            budget -= 1
            try:
                d = parse_detail(fetcher.get(s.url))
            except Blocked:
                raise
            except Exception as exc:
                s.notes.append(f"detail page unreadable: {exc}")
                continue
            apply_detail(s, d)
            if d.get("status_hint") == CLOSED and s.status == UNKNOWN:
                s.status = CLOSED
        res.schemes = list(schemes.values())
    except Blocked as exc:
        res.ok, res.blocked, res.error = False, True, str(exc)
    except Exception as exc:
        res.ok, res.error = False, f"{type(exc).__name__}: {exc}"
    res.requests = getattr(fetcher, "count", 0)
    return res


def _noon(day: str) -> str | None:
    """A date with no time given: record it as midday, Irish time."""
    from datetime import datetime

    from ..util import DUBLIN

    try:
        return iso(datetime.fromisoformat(day).replace(hour=12, tzinfo=DUBLIN))
    except ValueError:
        return None


def _days_ago(n: int) -> str:
    from datetime import timedelta

    from ..util import now

    return (now() - timedelta(days=n)).date().isoformat()
