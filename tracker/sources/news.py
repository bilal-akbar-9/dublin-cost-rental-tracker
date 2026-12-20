"""Early warning from the news: 'applications open next week', new schemes announced,
construction milestones. Uses Google News' public RSS search feed."""
from __future__ import annotations

import hashlib
import re
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus
from xml.etree import ElementTree as ET

from ..http import Blocked
from ..models import SourceResult
from ..util import DUBLIN, clean

FEED = "https://news.google.com/rss/search?q={q}&hl=en-IE&gl=IE&ceid=IE:en"

# A news item is worth an alert when it talks about applications or a new scheme.
ACTIONABLE = re.compile(
    r"applications?\s+(?:to\s+)?(?:open|opening|close|closing)|open(?:s|ing)? for applications|"
    r"(?:to\s+)?(?:re)?open(?:s|ing)?\s+applications|"
    r"(?:new|first)\s+cost[- ]rental|cost[- ]rental\s+(?:homes|apartments|scheme|units)|"
    r"below[- ]market rent|now taking applications|register (?:your )?interest",
    re.I,
)


def parse_feed(xml_text: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    out = []
    for item in root.iter("item"):
        title = clean(item.findtext("title"))
        link = clean(item.findtext("link"))
        source_el = item.find("source")
        source = clean(source_el.text) if source_el is not None and source_el.text else ""
        if source and title.endswith(" - " + source):
            title = title[: -len(" - " + source)]
        try:
            pub = parsedate_to_datetime(item.findtext("pubDate") or "").astimezone(DUBLIN)
        except (TypeError, ValueError):
            pub = None
        key = hashlib.sha1(re.sub(r"\W+", "", title.lower()).encode()).hexdigest()[:12]
        out.append({
            "id": key,
            "title": title,
            "url": link,
            "source": source,
            "published": pub.isoformat(timespec="minutes") if pub else None,
            "actionable": bool(ACTIONABLE.search(title)),
        })
    return out


def fetch(fetcher, query: str) -> tuple[SourceResult, list[dict]]:
    res = SourceResult("news")
    items: list[dict] = []
    try:
        items = parse_feed(fetcher.get(FEED.format(q=quote_plus(query))))
    except Blocked as exc:
        res.ok, res.blocked, res.error = False, True, str(exc)
    except Exception as exc:
        res.ok, res.error = False, f"{type(exc).__name__}: {exc}"
    return res, items
