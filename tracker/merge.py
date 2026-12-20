"""Combine what every source found into one list, without showing a scheme twice.

The portal is the canonical record. A provider's listing is folded into the matching
portal entry (same development, listed close in time). Provider listings that are open
or coming soon but not yet on the portal stay as their own entry, flagged as "early".
"""
from __future__ import annotations

from datetime import date

from .models import CLOSED, COMING_SOON, OPEN, UNKNOWN, Scheme
from .util import from_iso, names_match, now

LIVE = (OPEN, COMING_SOON)


def _listed(s: Scheme) -> date | None:
    try:
        return date.fromisoformat(s.listed) if s.listed else None
    except ValueError:
        return None


def finalise_status(s: Scheme) -> None:
    """Dates beat labels: a scheme whose closing time has passed is closed."""
    t = now()
    closes, opens = from_iso(s.closes), from_iso(s.opens)
    if closes and closes < t and s.status in (OPEN, COMING_SOON, UNKNOWN):
        s.status = CLOSED
    elif s.status == COMING_SOON and opens and opens <= t and (not closes or closes >= t):
        s.status = OPEN
    elif s.status == UNKNOWN and closes and closes >= t and (not opens or opens <= t):
        s.status = OPEN


def merge(portal: list[Scheme], providers: list[Scheme], previous: dict[str, dict]) -> list[Scheme]:
    by_id: dict[str, Scheme] = {s.id: s for s in portal}
    # newest portal listing per development name
    portal_sorted = sorted(portal, key=lambda s: s.listed or "", reverse=True)

    for p in providers:
        match = None
        for c in portal_sorted:
            if c.provider_key and p.provider_key and c.provider_key != p.provider_key:
                continue
            if not names_match(c.name, p.name):
                continue
            match = c
            break
        if match is not None:
            same_release = True
            pl, ml = _listed(p), _listed(match)
            if p.status in LIVE and match.status == CLOSED:
                # Provider shows a live window the portal has not caught up with yet,
                # unless the portal entry is itself recent (then the provider page is stale).
                same_release = bool(pl and ml and abs((pl - ml).days) <= 10)
            if same_release:
                if all(o["url"] != p.url for o in match.also_on):
                    match.also_on.append({"source": p.source, "url": p.url})
                if p.id not in match.aliases:
                    match.aliases.append(p.id)
                if not match.apply_url and p.apply_url:
                    match.apply_url = p.apply_url
                if not match.rents and p.rents:
                    match.rents, match.rent_from = p.rents, p.rent_from
                if not match.closes and p.closes:
                    match.closes = p.closes
                if not match.provider:
                    match.provider, match.provider_key = p.provider, p.provider_key
                # A provider saying "closed" overrules a stale "open" on the portal
                # only once the portal's own closing date (if any) has passed or is unknown.
                if p.status == CLOSED and match.status == OPEN and not match.closes:
                    match.status = CLOSED
                    match.notes.append(f"Closed per {p.provider or p.source} site")
                continue
        # No portal record for this release.
        prev = previous.get(p.id)
        if p.status in LIVE or (prev and prev.get("status") in LIVE):
            p.notes.append("Found on the provider's own site; not (yet) on the government portal")
            by_id[p.id] = p
        # closed provider-only history is not interesting; drop it

    out = list(by_id.values())
    for s in out:
        finalise_status(s)
    return out
