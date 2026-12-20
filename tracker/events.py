"""Work out what changed since the last run, and which changes deserve an alert."""
from __future__ import annotations

from dataclasses import dataclass, field

from .models import CLOSED, COMING_SOON, OPEN
from .util import from_iso, now

LIVE = (OPEN, COMING_SOON)


@dataclass
class Event:
    kind: str            # opened | coming_soon | closing_soon | closed | now_on_portal
    scheme: dict
    previous: dict | None = None
    extra: dict = field(default_factory=dict)


def detect(current: list[dict], previous: dict[str, dict], *, first_run: bool,
           reminder_hours: int = 48, failed_sources: set[str] | None = None) -> list[Event]:
    failed_sources = failed_sources or set()
    events: list[Event] = []
    t = now()
    alias_of = {}
    for s in current:
        for a in s.get("aliases", []):
            alias_of[a] = s["id"]

    for s in current:
        prev = previous.get(s["id"])
        if prev is None:
            # A portal entry that absorbed an "early" provider entry is not new news.
            carried = next((previous[a] for a in s.get("aliases", []) if a in previous), None)
            if carried is not None:
                s["issue"] = carried.get("issue")
                s["reminded"] = carried.get("reminded", False)
                events.append(Event("now_on_portal", s, carried))
                prev = carried
            elif s["status"] in LIVE:
                events.append(Event("opened" if s["status"] == OPEN else "coming_soon", s, None))
                continue
            else:
                continue
        else:
            for key in ("issue", "reminded", "first_seen"):
                if key in prev and key not in s:
                    s[key] = prev[key]
        old, new = prev.get("status"), s["status"]
        if new == OPEN and old != OPEN and old is not None:
            events.append(Event("opened", s, prev))
        elif new == COMING_SOON and old not in LIVE:
            events.append(Event("coming_soon", s, prev))
        elif new == CLOSED and old in LIVE:
            events.append(Event("closed", s, prev))
        closes = from_iso(s.get("closes"))
        if (new == OPEN and closes and not s.get("reminded")
                and 0 <= (closes - t).total_seconds() <= reminder_hours * 3600):
            events.append(Event("closing_soon", s, prev))

    # A live scheme that vanished from every source: treat as closed.
    current_ids = {s["id"] for s in current}
    for pid, prev in previous.items():
        if pid in current_ids or pid in alias_of or prev.get("status") not in LIVE:
            continue
        if pid.split(":", 1)[0] in failed_sources:
            continue  # its source failed this run; absence proves nothing
        gone = dict(prev)
        gone["status"] = CLOSED
        gone.setdefault("notes", []).append("No longer listed by any source")
        events.append(Event("closed", gone, prev, {"vanished": True}))

    if first_run:
        # On the very first run, only announce what is live right now.
        events = [e for e in events if e.kind in ("opened", "coming_soon", "closing_soon")]
    return events
