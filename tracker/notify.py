"""Alerts as GitHub issues. GitHub emails the repo owner about new issues and comments,
so no email account or password is needed. Each scheme gets one issue: opened when the
scheme goes live, a comment shortly before it closes, and closed when applications end."""
from __future__ import annotations

import os
from datetime import datetime

import requests

from .util import from_iso

API = "https://api.github.com"

LABELS = {
    "open": ("0e8a16", "Applications are open"),
    "coming-soon": ("fbca04", "Announced, not open yet"),
    "within-commute": ("1d76db", "Within your commute limit to NCI"),
    "avoid-area": ("b60205", "In an area on your avoid list"),
    "early": ("5319e7", "On a provider site before the government portal"),
    "news": ("c5def5", "News and announcements"),
    "source-health": ("d93f0b", "A source stopped working"),
}


def fmt_dt(s: str | None) -> str:
    dt = from_iso(s)
    if not dt:
        return "not stated"
    if dt.hour == 12 and dt.minute == 0 and "T12:00" in (s or ""):
        return dt.strftime("%a %d %b %Y")
    return dt.strftime("%a %d %b %Y, %H:%M")


def money(x) -> str:
    return f"€{x:,.0f}" if isinstance(x, (int, float)) else "n/a"


class Notifier:
    """Talks to GitHub, or just prints when there is no token (local runs and tests)."""

    def __init__(self, repo: str | None = None, token: str | None = None, dry_run: bool | None = None):
        self.repo = repo or os.environ.get("GITHUB_REPOSITORY", "")
        self.token = token or os.environ.get("GITHUB_TOKEN", "")
        self.dry_run = dry_run if dry_run is not None else not (self.repo and self.token)
        self.log: list[tuple[str, str]] = []
        self._next_fake = 1000
        self.s = requests.Session()
        self.s.headers.update({
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })

    def _call(self, method: str, path: str, **kw):
        r = self.s.request(method, f"{API}/repos/{self.repo}{path}", timeout=30, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"GitHub {method} {path}: {r.status_code} {r.text[:300]}")
        return r.json() if r.text else {}

    def ensure_labels(self) -> None:
        if self.dry_run:
            return
        existing = {l["name"] for l in self._call("GET", "/labels?per_page=100")}
        for name, (color, desc) in LABELS.items():
            if name not in existing:
                self._call("POST", "/labels", json={"name": name, "color": color, "description": desc})

    def open_issue(self, title: str, body: str, labels: list[str]) -> int:
        self.log.append(("open", title))
        if self.dry_run:
            self._next_fake += 1
            print(f"[dry-run] ISSUE #{self._next_fake}: {title} {labels}")
            return self._next_fake
        return self._call("POST", "/issues", json={"title": title, "body": body, "labels": labels})["number"]

    def comment(self, number: int, body: str) -> None:
        self.log.append(("comment", f"#{number}: {body[:80]}"))
        if self.dry_run:
            print(f"[dry-run] COMMENT #{number}: {body.splitlines()[0]}")
            return
        self._call("POST", f"/issues/{number}/comments", json={"body": body})

    def close(self, number: int, body: str | None = None) -> None:
        if body:
            self.comment(number, body)
        self.log.append(("close", f"#{number}"))
        if self.dry_run:
            print(f"[dry-run] CLOSE #{number}")
            return
        self._call("PATCH", f"/issues/{number}", json={"state": "closed", "state_reason": "completed"})

    def find_open_issue(self, title_prefix: str) -> int | None:
        if self.dry_run:
            return None
        for i in self._call("GET", "/issues?state=open&per_page=100"):
            if i["title"].startswith(title_prefix) and "pull_request" not in i:
                return i["number"]
        return None


def scheme_title(s: dict, kind: str) -> str:
    rent = f"from {money(s.get('rent_from'))}/mo" if s.get("rent_from") else "rent not stated"
    where = s.get("location") or s.get("county") or ""
    name = s["name"] if where.lower() in s["name"].lower() else f"{s['name']}, {where}"
    if kind == "coming_soon":
        when = f"opens {fmt_dt(s.get('opens'))}" if s.get("opens") else "opening date not stated"
        return f"Coming soon: {name} · {rent} · {when}"
    when = f"closes {fmt_dt(s.get('closes'))}" if s.get("closes") else "closing date not stated"
    return f"Open now: {name} · {rent} · {when}"


def scheme_body(s: dict, mention: str, site_url: str) -> str:
    c = s.get("commute") or {}
    if c.get("minutes") is not None:
        commute = (f"about **{c['minutes']} min** to NCI via {c['station']} ({c['line']})"
                   + (", walking distance estimated from the address" if c.get("approx_location") else
                      f", {c['walk_km']} km walk to the stop" if c.get("walk_km") is not None else ""))
    elif c:
        commute = f"no rail or Luas stop within 3 km (nearest: {c.get('station')}, {c.get('walk_km')} km)"
    else:
        commute = "unknown (no location given)"
    rows = "\n".join(
        f"| {r.get('type','')} | {r.get('homes') if r.get('homes') is not None else ''} | {money(r.get('rent'))} |"
        for r in s.get("rents") or []
    )
    rent_table = f"\n| Home type | Homes | Monthly rent |\n|---|---|---|\n{rows}\n" if rows else ""
    flags = ""
    if s.get("avoid_hits"):
        flags = f"\n> ⚠️ In an area on your avoid list: {', '.join(s['avoid_hits'])}\n"
    links = [f"- Scheme page: {s['url']}"]
    if s.get("apply_url"):
        links.insert(0, f"- **Apply:** {s['apply_url']}")
    for o in s.get("also_on") or []:
        links.append(f"- Also on {o['source']}: {o['url']}")
    notes = "".join(f"\n- {n}" for n in s.get("notes") or [])
    return f"""{('@' + mention + ' ') if mention else ''}a cost rental scheme you may want.
{flags}
| | |
|---|---|
| Provider | {s.get('provider') or s.get('source')} |
| Location | {s.get('location') or ''} ({s.get('county') or 'county unknown'}) |
| Status | {s['status'].replace('_', ' ')} |
| Opens | {fmt_dt(s.get('opens'))} |
| Closes | {fmt_dt(s.get('closes'))} |
| Homes | {s.get('units') or ''} {s.get('bedrooms') or ''} |
| Commute | {commute} |
{rent_table}
{chr(10).join(links)}
{('**Notes**' + notes) if notes else ''}

Before applying: cost rental needs a net household income under €66,000 (Dublin) and enough
income that the rent is about 35% or less of it; you apply on the provider's site, usually with
documents ready. Places are given by lottery.

[Open the tracker]({site_url}) · this issue closes itself when applications end.
"""
