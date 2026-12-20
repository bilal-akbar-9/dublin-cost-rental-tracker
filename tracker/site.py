"""Write the GitHub Pages site: index.html (the dashboard), data.json, calendar.ics, feed.xml."""
from __future__ import annotations

import json
from datetime import timedelta, timezone
from html import escape
from pathlib import Path

from .util import from_iso, now

TEMPLATE = Path(__file__).with_name("site_template.html")


def _ics_dt(dt) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _ics_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    out, b = [], line.encode("utf-8")
    while len(b) > 74:
        cut = 74
        while (b[cut] & 0xC0) == 0x80:  # don't split a UTF-8 character
            cut -= 1
        out.append(b[:cut].decode("utf-8"))
        b = b[cut:]
    out.append(b.decode("utf-8"))
    return "\r\n ".join(out)


def calendar(schemes: list[dict], site_url: str) -> str:
    stamp = _ics_dt(now())
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//dublin-cost-rental-tracker//EN",
             "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "X-WR-CALNAME:Cost rental deadlines",
             "X-WR-TIMEZONE:Europe/Dublin", "REFRESH-INTERVAL;VALUE=DURATION:PT2H"]
    horizon = now() - timedelta(days=60)
    for s in schemes:
        for kind, key in (("closes", "Applications close"), ("opens", "Applications open")):
            dt = from_iso(s.get(kind))
            if not dt or dt < horizon:
                continue
            uid = f"{s['id'].replace(':', '-')}-{kind}@dublin-cost-rental-tracker"
            rent = f" from €{s['rent_from']:,.0f}" if s.get("rent_from") else ""
            desc = f"{s.get('provider') or ''} · {s.get('location') or ''}{rent}\n{s.get('apply_url') or s['url']}\n{site_url}"
            for line in (
                "BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}", f"DTSTART:{_ics_dt(dt)}",
                f"DTEND:{_ics_dt(dt + timedelta(minutes=30))}",
                f"SUMMARY:{_ics_escape(key + ': ' + s['name'])}",
                f"DESCRIPTION:{_ics_escape(desc)}", f"URL:{s.get('apply_url') or s['url']}",
            ):
                lines.append(_fold(line))
            if kind == "closes":
                lines += ["BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:-P1D",
                          _fold(f"DESCRIPTION:{_ics_escape('Closes tomorrow: ' + s['name'])}"), "END:VALARM"]
            lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def feed(schemes: list[dict], site_url: str) -> str:
    items = []
    live = [s for s in schemes if s["status"] in ("open", "coming_soon")]
    live.sort(key=lambda s: s.get("last_changed") or "", reverse=True)
    for s in live[:50]:
        title = ("Open: " if s["status"] == "open" else "Coming soon: ") + s["name"]
        desc = f"{s.get('provider') or ''}, {s.get('location') or ''}. Closes {s.get('closes') or 'n/a'}."
        pub = from_iso(s.get("last_changed")) or now()
        items.append(
            f"<item><title>{escape(title)}</title><link>{escape(s.get('apply_url') or s['url'])}</link>"
            f"<guid isPermaLink=\"false\">{escape(s['id'])}-{escape(s['status'])}</guid>"
            f"<pubDate>{pub.strftime('%a, %d %b %Y %H:%M:%S %z')}</pubDate>"
            f"<description>{escape(desc)}</description></item>"
        )
    return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?><rss version=\"2.0\"><channel>"
            f"<title>Dublin cost rental tracker</title><link>{escape(site_url)}</link>"
            "<description>Open and upcoming cost rental schemes</description>"
            + "".join(items) + "</channel></rss>\n")


def build(out_dir: Path, payload: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    safe = data.replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", safe)
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    (out_dir / "data.json").write_text(data, encoding="utf-8")
    site_url = payload["config"]["site_url"]
    (out_dir / "calendar.ics").write_text(calendar(payload["schemes"], site_url), encoding="utf-8", newline="")
    (out_dir / "feed.xml").write_text(feed(payload["schemes"], site_url), encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
