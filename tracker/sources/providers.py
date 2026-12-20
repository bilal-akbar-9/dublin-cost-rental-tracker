"""Housing bodies' own sites. They sometimes open re-lets before the portal lists them,
and they are the better signal when an application window has closed."""
from __future__ import annotations

import re
from html import unescape

from bs4 import BeautifulSoup

from ..http import Blocked
from ..models import CLOSED, COMING_SOON, OPEN, UNKNOWN, Scheme, SourceResult
from ..util import clean, county_of, iso, now, parse_datetime_text, parse_money

MONTH_WORDS = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"


def _status_from_label(label: str) -> str:
    l = label.lower()
    if "coming soon" in l or "opening soon" in l or "register interest" in l:
        return COMING_SOON
    if "closed" in l:
        return CLOSED
    if "open" in l or "apply now" in l or "now accepting" in l:
        return OPEN
    if "close" in l:  # Clúid shows "Applications close" with no date: decide from the page
        return UNKNOWN
    return UNKNOWN


def _rents_from_text(text: str) -> list[dict]:
    """Pull 'One-bedroom ... €1,245' style pairs out of free text."""
    rows = []
    pat = re.compile(
        r"(studio|one[- ]?bed(?:room)?|two[- ]?bed(?:room)?|three[- ]?bed(?:room)?|four[- ]?bed(?:room)?|"
        r"[1-4]\s*-?\s*bed(?:room)?)[^€\n]{0,60}?€\s*([\d,]+(?:\.\d{1,2})?)",
        re.I,
    )
    seen = set()
    for m in pat.finditer(text):
        typ = m.group(1).lower().replace(" ", "-")
        rent = float(m.group(2).replace(",", ""))
        if rent < 300 or rent > 6000 or (typ, rent) in seen:
            continue
        seen.add((typ, rent))
        rows.append({"type": m.group(1), "homes": None, "rent": rent})
    return rows


def _closing_from_text(text: str):
    pats = [
        rf"closing date[^.]{{0,80}}?is\s+([^.]{{0,60}}?\d{{4}})",
        rf"(?:open until|remain open until|applications? close[sd]?(?: at| on)?)\s+([^.]{{0,60}}?{MONTH_WORDS},?\s+\d{{4}})",
        rf"(?:deadline)[^.]{{0,40}}?(\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{MONTH_WORDS},?\s+\d{{4}}[^.]{{0,20}})",
    ]
    for p in pats:
        m = re.search(p, text, re.I)
        if m:
            dt = parse_datetime_text(m.group(0), default_hour=17)
            if dt:
                return dt
    return None


def _opening_from_text(text: str):
    m = re.search(
        rf"applications?\s+(?:will\s+)?(?:re)?open(?:s|ing)?\s+(?:at|on|from)\s+([^.]{{0,60}}?{MONTH_WORDS},?\s+\d{{4}})",
        text, re.I,
    )
    return parse_datetime_text(m.group(0), default_hour=9) if m else None


def _status_from_dates(opens, closes, fallback: str) -> str:
    t = now()
    if closes and closes < t:
        return CLOSED
    if opens and opens > t:
        return COMING_SOON
    if opens and opens <= t and (not closes or closes >= t):
        return OPEN
    if closes and closes >= t and fallback in (UNKNOWN, OPEN):
        return OPEN
    return fallback


# ---------------------------------------------------------------- Clúid
CLUID_URL = "https://www.cluid.ie/cost-rental/"


def parse_cluid_list(html: str) -> list[Scheme]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for block in soup.select(".image_gallery--block"):
        a = block.select_one("h3 a[href]")
        if not a:
            continue
        label_el = block.select_one(".img_lable")
        label = clean(label_el.get_text()) if label_el else ""
        loc_el = block.select_one(".property_loc")
        loc = clean(loc_el.get_text()) if loc_el else ""
        slug = a["href"].rstrip("/").split("/")[-1]
        out.append(Scheme(
            id=f"cluid:{slug}", source="cluid", name=clean(a.get_text()), url=a["href"],
            status=_status_from_label(label), provider="Clúid Housing", provider_key="cluid",
            location=loc, county=county_of(loc), notes=[f"Clúid label: {label}"] if label else [],
        ))
    return out


def parse_cluid_detail(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = clean(soup.get_text(" "))
    d: dict = {}
    closes = _closing_from_text(text)
    if closes:
        d["closes"] = iso(closes)
    opens = _opening_from_text(text)
    if opens:
        d["opens"] = iso(opens)
    if re.search(r"applications for this scheme[^.]{0,20}are closed", text, re.I):
        d["closed_banner"] = True
    table = soup.select_one("#pi_table") or soup.find("table")
    rows = []
    if table:
        trs = table.find_all("tr")
        heads = [clean(c.get_text()).lower() for c in trs[0].find_all(["th", "td"])] if trs else []
        ti = next((i for i, h in enumerate(heads) if "type" in h), 0)
        ni = next((i for i, h in enumerate(heads) if "number" in h or "homes" in h), None)
        ri = next((i for i, h in enumerate(heads) if "rent" in h), None)
        for tr in trs[1:]:
            cells = [clean(c.get_text()) for c in tr.find_all("td")]
            if ri is None or ri >= len(cells):
                continue
            rent = parse_money(cells[ri])
            if rent is None:
                continue
            homes = None
            if ni is not None and ni < len(cells):
                m = re.search(r"\d+", cells[ni])
                homes = int(m.group()) if m else None
            rows.append({"type": cells[ti] if ti < len(cells) else "", "homes": homes, "rent": rent})
    d["rents"] = rows or _rents_from_text(text)
    for a in soup.select("a[href]"):
        if "keyholder" in a["href"] or "register your interest" in a.get_text().lower():
            d["apply_url"] = a["href"]
            break
    return d


def fetch_cluid(fetcher, known: dict | None = None, detail_budget: int = 6) -> SourceResult:
    known = known or {}
    res = SourceResult("cluid")
    try:
        items = parse_cluid_list(fetcher.get(CLUID_URL))
        if not items:
            raise ValueError("no schemes found on the Clúid cost rental page (layout change?)")
        budget = detail_budget
        for s in items:
            prev = known.get(s.id)
            if prev and prev.get("status") == CLOSED and s.status == CLOSED:
                continue  # nothing new to learn
            if s.status == CLOSED and not prev:
                continue  # old closed scheme, no detail needed
            if budget <= 0:
                break
            budget -= 1
            d = parse_cluid_detail(fetcher.get(s.url))
            s.closes = d.get("closes") or s.closes
            s.opens = d.get("opens") or s.opens
            s.apply_url = d.get("apply_url", "")
            if d.get("rents"):
                s.rents = d["rents"]
                s.rent_from = min(r["rent"] for r in d["rents"])
            from ..util import from_iso
            fallback = CLOSED if d.get("closed_banner") else s.status
            s.status = _status_from_dates(from_iso(s.opens), from_iso(s.closes), fallback)
            if d.get("closed_banner"):
                s.status = CLOSED
        res.schemes = items
    except Blocked as exc:
        res.ok, res.blocked, res.error = False, True, str(exc)
    except Exception as exc:
        res.ok, res.error = False, f"{type(exc).__name__}: {exc}"
    return res


# ---------------------------------------------------------------- Respond
RESPOND_API = "https://www.respond.ie/wp-json/wp/v2"
RESPOND_CATS = {"current-listings": OPEN, "coming-soon": COMING_SOON, "closed-cost-rental": CLOSED}


def parse_respond_posts(posts: list[dict], status: str) -> list[Scheme]:
    out = []
    for p in posts:
        title = clean(unescape(re.sub(r"<[^>]+>", "", p.get("title", {}).get("rendered", ""))))
        excerpt = clean(unescape(re.sub(r"<[^>]+>", " ", (p.get("excerpt") or {}).get("rendered", ""))))
        s = Scheme(
            id=f"respond:{p.get('slug')}", source="respond", name=title, url=p.get("link", ""),
            status=status, provider="Respond", provider_key="respond", location=title,
            county=county_of(title, excerpt), listed=(p.get("date") or "")[:10] or None,
        )
        out.append(s)
    return out


def fetch_respond(fetcher, known: dict | None = None) -> SourceResult:
    known = known or {}
    res = SourceResult("respond")
    try:
        cats = fetcher.get(f"{RESPOND_API}/categories?per_page=100&_fields=id,name,slug,count", json=True)
        by_slug = {c["slug"]: c for c in cats}
        missing = [k for k in ("current-listings", "coming-soon") if k not in by_slug]
        if missing:
            raise ValueError(f"Respond categories changed, missing {missing}")
        for slug, status in RESPOND_CATS.items():
            cat = by_slug.get(slug)
            if not cat or not cat.get("count"):
                continue
            posts = fetcher.get(
                f"{RESPOND_API}/posts?categories={cat['id']}&per_page=20"
                "&_fields=id,date,modified,slug,link,title,excerpt",
                json=True,
            )
            for s in parse_respond_posts(posts, status):
                if status in (OPEN, COMING_SOON):
                    try:
                        page = fetcher.get(s.url)
                        text = clean(BeautifulSoup(page, "html.parser").get_text(" "))
                        s.rents = _rents_from_text(text)
                        if s.rents:
                            s.rent_from = min(r["rent"] for r in s.rents)
                        c = _closing_from_text(text)
                        s.closes = iso(c) if c else None
                        s.county = s.county or county_of(text[:3000])
                    except Blocked:
                        raise
                    except Exception as exc:
                        s.notes.append(f"detail unreadable: {exc}")
                res.schemes.append(s)
    except Blocked as exc:
        res.ok, res.blocked, res.error = False, True, str(exc)
    except Exception as exc:
        res.ok, res.error = False, f"{type(exc).__name__}: {exc}"
    return res


# ---------------------------------------------------------------- Circle
CIRCLE_URL = "https://circlevha.ie/cost-rental/"


def parse_circle(html: str) -> list[Scheme]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    start = None
    for h in soup.find_all(["h1", "h2"]):
        if "cost rental schemes" in h.get_text().lower():
            start = h
            break
    if not start:
        return []
    out = []
    last_label = ""
    for el in start.find_all_next(["h1", "h2", "p", "div", "span", "a"]):
        if el.name == "h1" and el is not start:
            break  # reached the FAQ
        txt = clean(el.get_text())
        if el.name in ("p", "span", "div") and len(txt) < 60 and re.search(
            r"(closed|open|coming soon) for applications|applications (open|closed)|coming soon", txt, re.I
        ):
            last_label = txt
            continue
        if el.name == "h2" and txt:
            name = txt
            link = el.find_next("a", string=re.compile("find out more", re.I))
            url = link["href"] if link and link.get("href") else CIRCLE_URL
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
            out.append(Scheme(
                id=f"circle:{slug}", source="circle", name=name, url=url,
                status=_status_from_label(last_label) if last_label else UNKNOWN,
                provider="Circle VHA", provider_key="circle", location=name, county=county_of(name),
            ))
            last_label = ""
    return out


def fetch_circle(fetcher, known: dict | None = None) -> SourceResult:
    res = SourceResult("circle")
    try:
        res.schemes = parse_circle(fetcher.get(CIRCLE_URL))
        if not res.schemes:
            raise ValueError("no schemes found on the Circle page (layout change?)")
    except Blocked as exc:
        res.ok, res.blocked, res.error = False, True, str(exc)
    except Exception as exc:
        res.ok, res.error = False, f"{type(exc).__name__}: {exc}"
    return res


# ---------------------------------------------------------------- Oaklee
OAKLEE_NEWS = "https://www.oaklee.ie/news"
_OAKLEE_TITLE = re.compile(r"cost rental|applications? (?:now )?(?:re)?open", re.I)


def parse_oaklee_news(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for art in soup.select(".news_article"):
        title_el = art.select_one(".news_articletitle")
        a = art.select_one("a[href]")
        date_el = art.select_one(".news_date")
        if not title_el or not a:
            continue
        title = clean(title_el.get_text())
        out.append({
            "title": title,
            "url": a["href"],
            "date": parse_datetime_text(date_el.get_text()) if date_el else None,
        })
    return out


def parse_oaklee_article(html: str, title: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        tag.decompose()
    main = soup.find("main") or soup
    text = clean(main.get_text(" "))
    # Ignore the "Latest news" teaser block and contact details at the end.
    text = re.split(r"Back to All News|Latest News", text, maxsplit=1, flags=re.I)[0]
    d = {}
    opens = _opening_from_text(text)
    closes = _closing_from_text(text)
    d["opens"], d["closes"] = opens, closes
    d["rents"] = _rents_from_text(text)
    m = re.search(r"from\s+€\s*([\d,]+)", text)
    d["rent_from"] = float(m.group(1).replace(",", "")) if m else None
    m = re.search(r"(?:homes|apartments) at (.+?)(?:,|$)", title, re.I)
    d["name"] = clean(m.group(1)) if m else title
    m = re.search(r"at [^,]+,\s*(.+)$", title)
    d["location"] = clean(m.group(1)) if m else ""
    for a in main.select("a[href]"):
        if "keyholder" in a["href"]:
            d["apply_url"] = a["href"]
            break
    return d


def fetch_oaklee(fetcher, known: dict | None = None, max_age_days: int = 120) -> SourceResult:
    known = known or {}
    res = SourceResult("oaklee")
    try:
        posts = parse_oaklee_news(fetcher.get(OAKLEE_NEWS))
        if not posts:
            raise ValueError("no news items found on Oaklee's news page (layout change?)")
        from datetime import timedelta

        cutoff = now() - timedelta(days=max_age_days)
        for p in posts:
            if not _OAKLEE_TITLE.search(p["title"]) or not re.search(r"\bat\b", p["title"]):
                continue
            if p["date"] and p["date"] < cutoff:
                continue
            slug = p["url"].rstrip("/").split("/")[-1]
            sid = f"oaklee:{slug}"
            prev = known.get(sid)
            if prev and prev.get("status") == CLOSED:
                res.schemes.append(Scheme.from_dict(prev))
                continue
            d = parse_oaklee_article(fetcher.get(p["url"]), p["title"])
            s = Scheme(
                id=sid, source="oaklee", name=d["name"], url=p["url"], provider="Oaklee",
                provider_key="oaklee", location=d["location"] or d["name"],
                county=county_of(d["location"], d["name"], p["title"]) or "Dublin",
                listed=p["date"].date().isoformat() if p["date"] else None,
                opens=iso(d["opens"]) if d["opens"] else (iso(p["date"]) if p["date"] else None),
                closes=iso(d["closes"]), apply_url=d.get("apply_url", ""),
                rents=d["rents"], rent_from=d["rent_from"] or (min(r["rent"] for r in d["rents"]) if d["rents"] else None),
            )
            s.status = _status_from_dates(d["opens"] or p["date"], d["closes"], UNKNOWN)
            res.schemes.append(s)
    except Blocked as exc:
        res.ok, res.blocked, res.error = False, True, str(exc)
    except Exception as exc:
        res.ok, res.error = False, f"{type(exc).__name__}: {exc}"
    return res


# ---------------------------------------------------------------- LDA and Tuath
# Both sites currently put automated visitors behind a bot check. The tracker asks once
# per run, politely; if it gets the check it reports "blocked" and relies on the portal.
LDA_URL = "https://lda.ie/homes/lda-cost-rental"
TUATH_URL = "https://tuathhousing.ie/cost-rental/"


def _generic_cards(html: str, base: str, link_pat: str, source: str, provider: str, pkey: str) -> list[Scheme]:
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for a in soup.select("a[href]"):
        href = a["href"]
        if not re.search(link_pat, href):
            continue
        slug = href.rstrip("/").split("/")[-1]
        if slug in seen:
            continue
        seen.add(slug)
        card = a
        for _ in range(4):  # climb to the card that holds the label
            if card.parent is None:
                break
            card = card.parent
            if len(clean(card.get_text())) > 40:
                break
        text = clean(card.get_text(" "))
        name = clean(a.get_text()) or slug.replace("-", " ").title()
        if len(name) < 3 or name.lower() in ("read more", "find out more", "apply now", "view"):
            heading = card.find(["h2", "h3", "h4", "h5"])
            name = clean(heading.get_text()) if heading else slug.replace("-", " ").title()
        out.append(Scheme(
            id=f"{source}:{slug}", source=source, name=name,
            url=href if href.startswith("http") else base.rstrip("/") + "/" + href.lstrip("/"),
            status=_status_from_label(text), provider=provider, provider_key=pkey,
            location=name, county=county_of(text),
        ))
    return out


def parse_lda_list(html: str) -> list[Scheme]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for card in soup.select("div.cost-rental-card"):
        a = card.select_one("a.card-cover-link[href]") or card.select_one("a[href*='lda-cost-rental/']")
        h = card.find(["h2", "h3"])
        if not a or not h:
            continue
        classes = card.get("class", [])
        text = clean(card.get_text(" "))
        if "closed" in classes or "NOW CLOSED" in text.upper():
            status = CLOSED
        elif "open" in classes or "NOW OPEN" in text.upper():
            status = OPEN
        elif "coming" in " ".join(classes) or "COMING SOON" in text.upper():
            status = COMING_SOON
        else:
            status = _status_from_label(text)
        name = clean(h.get_text())
        slug = a["href"].rstrip("/").split("/")[-1]
        out.append(Scheme(
            id=f"lda:{slug}", source="lda", name=name, url=a["href"], status=status,
            provider="Land Development Agency", provider_key="lda", location=name,
            county=county_of(name, text), rent_from=parse_money(text),
        ))
    return out


def parse_lda_detail(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = clean(soup.get_text(" "))
    d = {"rents": _rents_from_text(text)}
    m = re.search(rf"registrations? (?:will )?close[sd]?\s+(?:at\s+)?([^.]{{0,70}}?{MONTH_WORDS},?\s+\d{{4}})", text, re.I)
    closes = parse_datetime_text(m.group(0), default_hour=12) if m else _closing_from_text(text)
    d["closes"] = iso(closes) if closes else None
    for a in soup.select("a[href]"):
        if "apply" in a.get_text().lower() and a["href"].startswith("http") and "lda.ie" not in a["href"]:
            d["apply_url"] = a["href"]
            break
    return d


def fetch_lda(fetcher, known: dict | None = None) -> SourceResult:
    known = known or {}
    res = SourceResult("lda")
    try:
        items = parse_lda_list(fetcher.get(LDA_URL))
        if not items:
            raise ValueError("no scheme cards on the LDA cost rental page (layout change?)")
        for s in items:
            prev = known.get(s.id)
            if s.status == CLOSED:
                if prev:
                    for k in ("closes", "rents", "apply_url"):
                        if prev.get(k) and not getattr(s, k):
                            setattr(s, k, prev[k])
                continue
            d = parse_lda_detail(fetcher.get(s.url))
            s.closes = d.get("closes") or s.closes
            s.apply_url = d.get("apply_url", "")
            if d.get("rents"):
                s.rents = d["rents"]
                s.rent_from = min(r["rent"] for r in d["rents"])
            from ..util import from_iso
            s.status = _status_from_dates(None, from_iso(s.closes), s.status)
        res.schemes = items
    except Blocked as exc:
        res.ok, res.blocked, res.error = False, True, str(exc)
    except Exception as exc:
        res.ok, res.error = False, f"{type(exc).__name__}: {exc}"
    return res


def fetch_tuath(fetcher, known: dict | None = None) -> SourceResult:
    res = SourceResult("tuath")
    try:
        res.schemes = _generic_cards(fetcher.get(TUATH_URL), "https://tuathhousing.ie",
                                     r"/properties/[^/#?]+", "tuath", "Tuath Housing", "tuath")
    except Blocked as exc:
        res.ok, res.blocked, res.error = False, True, str(exc)
    except Exception as exc:
        res.ok, res.error = False, f"{type(exc).__name__}: {exc}"
    return res
