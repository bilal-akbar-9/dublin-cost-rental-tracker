"""One run of the tracker: check every source, merge, alert on changes, write the site.

    python -m tracker.run                 # normal run (alerts only if GITHUB_TOKEN is set)
    python -m tracker.run --dry-run       # never touch GitHub, print what would happen
    python -m tracker.run --full          # re-read the whole portal archive
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

import yaml

from . import commute, events as ev, merge, notify, site
from .http import Fetcher
from .models import CLOSED, COMING_SOON, OPEN, Scheme
from .sources import news as news_src
from .sources import portal, providers
from .util import iso, now

ROOT = Path(__file__).resolve().parents[1]
REPO_NAME = "dublin-cost-rental-tracker"

SOURCE_LABELS = {
    "portal": "Government portal (newstarterhomes.ie)",
    "cluid": "Clúid", "respond": "Respond", "circle": "Circle VHA", "oaklee": "Oaklee",
    "tuath": "Tuath", "lda": "LDA", "news": "Google News",
}
PROVIDER_FETCHERS = {
    "cluid": providers.fetch_cluid, "respond": providers.fetch_respond,
    "circle": providers.fetch_circle, "oaklee": providers.fetch_oaklee,
    "tuath": providers.fetch_tuath, "lda": providers.fetch_lda,
}
EXPECTED_BLOCKED = {"tuath", "lda"}
TRACKED_FIELDS = ("status", "closes", "opens", "rent_from")


def load_yaml(path: Path, default):
    if not path.exists():
        return default
    return yaml.safe_load(path.read_text(encoding="utf-8")) or default


def load_state(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"schemes": {}, "news_seen": [], "health": {}, "initialised": False}


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


def avoid_hits(s: dict, words: list[str]) -> list[str]:
    hay = f"{s.get('name', '')} {s.get('location', '')}"
    return [w for w in words if re.search(rf"\b{re.escape(w)}\b", hay, re.I)]


def news_in_area(title: str, cfg: dict) -> bool:
    """Only headlines that name a place in your alert counties (e.g. Swords, Shankill, Dublin)."""
    from .util import PLACE_COUNTY

    counties = set(cfg.get("alert_counties") or [])
    low = title.lower()
    if any(re.search(rf"\b{c.lower()}\b", low) for c in counties):
        return True
    if re.search(r"\bd\d{1,2}\b|dublin \d{1,2}", low):
        return "Dublin" in counties
    return any(place in low and c in counties for place, c in PLACE_COUNTY.items())


def alertable(s: dict, cfg: dict) -> bool:
    if s.get("county") in (cfg.get("alert_counties") or []):
        return True
    m = (s.get("commute") or {}).get("minutes")
    return m is not None and m <= (cfg.get("commute") or {}).get("max_minutes", 45) + 15


def labels_for(s: dict, cfg: dict) -> list[str]:
    labels = ["open" if s["status"] == OPEN else "coming-soon"]
    m = (s.get("commute") or {}).get("minutes")
    if m is not None and m <= (cfg.get("commute") or {}).get("max_minutes", 45):
        labels.append("within-commute")
    if s.get("avoid_hits"):
        labels.append("avoid-area")
    if s.get("source") != "portal":
        labels.append("early")
    return labels


def run(args, fetcher=None, notifier=None, root: Path = ROOT) -> int:
    cfg = load_yaml(root / "config.yaml", {})
    state_path = root / "data" / "state.json"
    state = load_state(state_path)
    prev: dict[str, dict] = state.get("schemes", {})
    first_run = not state.get("initialised")
    enabled = cfg.get("sources") or {}
    fetcher = fetcher or Fetcher(delay=1.0)
    status: dict[str, dict] = {}

    def record(res, count_before):
        status[res.source] = {
            "label": SOURCE_LABELS.get(res.source, res.source), "ok": res.ok, "blocked": res.blocked,
            "error": res.error, "count": len(res.schemes),
            "requests": fetcher.count - count_before,
        }
        if res.blocked and res.source in EXPECTED_BLOCKED:
            status[res.source]["covered_by"] = "the government portal"

    def known_for(source: str) -> dict[str, dict]:
        return {k: v for k, v in prev.items() if k.startswith(source + ":")}

    # 1. sources
    portal_schemes: list[Scheme] = []
    provider_schemes: list[Scheme] = []
    failed: set[str] = set()
    today = now().date().isoformat()
    full = args.full or first_run or state.get("last_full") != today  # re-read everything once a day
    if enabled.get("portal", True):
        c = fetcher.count
        res = portal.fetch(fetcher, known=known_for("portal"), full=full)
        record(res, c)
        portal_schemes = res.schemes
        if not res.ok:
            failed.add("portal")
        else:
            if full:
                state["last_full"] = today
            # Quick runs only read the newest pages; keep the older history from last time.
            fetched = {s.id for s in portal_schemes}
            portal_schemes += [Scheme.from_dict(v) for k, v in prev.items()
                               if k.startswith("portal:") and k not in fetched]
    cache = state.setdefault("provider_cache", {})
    for name, fn in PROVIDER_FETCHERS.items():
        if not enabled.get(name, True):
            continue
        c = fetcher.count
        known = known_for(name)
        known.update({d["id"]: d for d in cache.get(name, [])})
        res = fn(fetcher, known=known)
        record(res, c)
        if res.ok:
            cache[name] = [x.to_dict() for x in res.schemes]
            provider_schemes += res.schemes
        else:
            failed.add(name)
            # Use what this source said last time it could be read, so a blocked or broken
            # run doesn't make its links flicker in and out.
            provider_schemes += [Scheme.from_dict(d) for d in cache.get(name, [])]
            if cache.get(name):
                status[name]["note"] = "using results from the last successful check"
    news_items: list[dict] = []
    if enabled.get("news", True):
        c = fetcher.count
        res, news_items = news_src.fetch(fetcher, (cfg.get("news") or {}).get("query", '"cost rental" Dublin'))
        res.schemes = []
        record(res, c)
        status["news"]["count"] = len(news_items)

    if "portal" in failed and not portal_schemes:
        # Keep last run's portal records so the site and alerts don't go blank.
        portal_schemes = [Scheme.from_dict(v) for k, v in prev.items() if k.startswith("portal:")]

    # 2. merge
    merged = merge.merge(portal_schemes, provider_schemes, prev)
    current_ids = {s.id for s in merged}
    for pid, p in prev.items():  # carry schemes from failed sources
        src = pid.split(":", 1)[0]
        if pid not in current_ids and src in failed and src != "portal":
            merged.append(Scheme.from_dict(p))

    # 3. enrich
    t_iso = iso(now())
    words = cfg.get("avoid_areas") or []
    current: list[dict] = []
    for s in merged:
        d = s.to_dict()
        d["commute"] = commute.estimate(s.lat, s.lon, f"{s.name} {s.location}")
        d["avoid_hits"] = avoid_hits(d, words)
        p = prev.get(s.id) or next((prev[a] for a in s.aliases if a in prev), None)
        d["first_seen"] = (p or {}).get("first_seen") or t_iso
        changed = p is None or any(p.get(k) != d.get(k) for k in TRACKED_FIELDS)
        d["last_changed"] = t_iso if changed else p.get("last_changed", t_iso)
        current.append(d)

    # 4. events and alerts
    found = ev.detect(current, prev, first_run=first_run,
                      reminder_hours=int(cfg.get("closing_reminder_hours", 48)), failed_sources=failed)
    notifier = notifier or notify.Notifier(dry_run=True if args.dry_run else None)
    mention = cfg.get("github_user", "")
    site_url = cfg.get("site_url", "")
    by_id = {d["id"]: d for d in current}
    if found and not notifier.dry_run:
        notifier.ensure_labels()
    for e in found:
        s = by_id.get(e.scheme["id"], e.scheme)
        try:
            if e.kind in ("opened", "coming_soon"):
                if not alertable(s, cfg):
                    continue
                if s.get("issue"):
                    notifier.comment(s["issue"], f"Update: now **{s['status'].replace('_', ' ')}**. "
                                     f"Closes {notify.fmt_dt(s.get('closes'))}.")
                else:
                    s["issue"] = notifier.open_issue(notify.scheme_title(s, e.kind),
                                                     notify.scheme_body(s, mention, site_url), labels_for(s, cfg))
            elif e.kind == "closing_soon":
                if s.get("issue"):
                    notifier.comment(s["issue"], f"@{mention} reminder: applications close "
                                     f"**{notify.fmt_dt(s.get('closes'))}**. Apply: {s.get('apply_url') or s['url']}")
                elif alertable(s, cfg):
                    s["issue"] = notifier.open_issue(notify.scheme_title(s, "opened"),
                                                     notify.scheme_body(s, mention, site_url), labels_for(s, cfg))
                s["reminded"] = True
            elif e.kind == "closed":
                if s.get("issue"):
                    why = " (no longer listed by any source)" if e.extra.get("vanished") else ""
                    notifier.close(s["issue"], f"Applications have closed{why}. Closing this alert.")
                if e.extra.get("vanished"):
                    current.append(s)
                    by_id[s["id"]] = s
            elif e.kind == "now_on_portal" and s.get("issue"):
                notifier.comment(s["issue"], f"Now listed on the government portal too: {s['url']}")
        except Exception as exc:  # one failed alert must not stop the run
            print(f"alert failed for {s.get('id')}: {exc}", file=sys.stderr)

    # news
    seen = set(state.get("news_seen", []))
    new_news = [n for n in news_items if n["id"] not in seen]
    if new_news and not first_run and (cfg.get("news") or {}).get("alert", True):
        act = [n for n in new_news if n["actionable"] and news_in_area(n["title"], cfg)]
        if act:
            body = f"@{mention} new cost rental headlines:\n\n" + "\n".join(
                f"- [{n['title']}]({n['url']}) ({n['source']})" for n in act[:10])
            try:
                notifier.open_issue(f"News: {len(act)} new cost rental announcement{'s' if len(act) > 1 else ''}",
                                    body, ["news"])
            except Exception as exc:
                print(f"news alert failed: {exc}", file=sys.stderr)
    state["news_seen"] = sorted(seen | {n["id"] for n in news_items})[-800:]

    # source health: alert after 3 failed runs in a row (not for sites known to block bots)
    health = state.setdefault("health", {})
    for src, st in status.items():
        h = health.setdefault(src, {"fails": 0, "issue": None})
        if st["ok"] or (st["blocked"] and src in EXPECTED_BLOCKED):
            if h.get("issue"):
                try:
                    notifier.close(h["issue"], f"{st['label']} is working again.")
                except Exception as exc:
                    print(f"health close failed: {exc}", file=sys.stderr)
            h.update(fails=0, issue=None)
            continue
        h["fails"] = h.get("fails", 0) + 1
        if h["fails"] >= 3 and not h.get("issue"):
            try:
                h["issue"] = notifier.open_issue(
                    f"Source check failing: {st['label']}",
                    f"@{mention} the tracker could not read **{st['label']}** for {h['fails']} runs in a row.\n\n"
                    f"Error: `{st['error']}`\n\nThe site may have changed its layout. Other sources still run.",
                    ["source-health"])
            except Exception as exc:
                print(f"health alert failed: {exc}", file=sys.stderr)

    # 5. save
    state["schemes"] = {d["id"]: {k: v for k, v in d.items()} for d in sorted(current, key=lambda x: x["id"])}
    state["initialised"] = True
    save_json(state_path, state)
    save_json(root / "data" / "status.json",
              {k: {kk: vv for kk, vv in v.items() if kk != "requests"} for k, v in status.items()})

    # 6. site
    pipeline = load_yaml(root / "data" / "pipeline.yaml", [])
    repo = os.environ.get("GITHUB_REPOSITORY") or f"{cfg.get('github_user', 'owner')}/{REPO_NAME}"
    max_rent = cfg.get("max_rent")
    shown = [d for d in current if not (max_rent and d.get("rent_from") and d["rent_from"] > max_rent)]
    payload = {
        "generated": t_iso, "repo": repo,
        "config": {"site_url": site_url, "commute_max": (cfg.get("commute") or {}).get("max_minutes", 45),
                   "alert_counties": cfg.get("alert_counties") or []},
        "schemes": shown, "pipeline": pipeline,
        "news": sorted(news_items, key=lambda n: n.get("published") or "", reverse=True),
        "status": status,
    }
    site.build(Path(args.site), payload)

    live = [d for d in current if d["status"] in (OPEN, COMING_SOON)]
    print(f"run done: {len(current)} schemes ({len(live)} live), {len(found)} events, "
          f"{fetcher.count} requests, failed={sorted(failed) or 'none'}")
    for k, v in status.items():
        flag = "ok" if v["ok"] else ("BLOCKED" if v["blocked"] else "ERROR")
        print(f"  {k:8} {flag:8} {v['count']:4} items  {v['requests']:3} req  {v['error'][:100]}")
    for d in live:
        c = d.get("commute") or {}
        print(f"  LIVE {d['status']:12} {d['name'][:45]:45} {d.get('county')} €{d.get('rent_from')} "
              f"closes={d.get('closes')} commute={c.get('minutes')} via {c.get('station')}")
    # Fail the job only if the main source broke, so a GitHub email flags it.
    return 1 if "portal" in failed and status.get("portal", {}).get("blocked") is False else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default=str(ROOT / "site"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--full", action="store_true")
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
