"""Rough door-to-door time from a scheme to NCI (Mayor Square), by public transport.

    walk to the stop (straight line x 1.3, at 4.8 km/h)
  + half the usual wait for a train or tram
  + scheduled in-train time (from Irish Rail timetables; Luas estimated from distance)
  + getting from Connolly / Heuston / Marlborough to NCI

It is an estimate for sorting and filtering, not a journey planner. Buses are ignored, so
places that rely on a bus will show as further away than they are.
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data" / "stations.json"
WALK_KM_PER_MIN = 0.08
ROUTE_FACTOR = 1.3
MAX_WALK_KM = 3.0


@lru_cache(maxsize=1)
def _stations() -> tuple[list[dict], tuple[float, float]]:
    d = json.loads(DATA.read_text(encoding="utf-8"))
    return d["stations"], tuple(d["nci"])


def km(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def _walk_min(dist_km: float) -> float:
    return dist_km * ROUTE_FACTOR / WALK_KM_PER_MIN


def estimate(lat: float | None, lon: float | None, place_text: str = "") -> dict | None:
    stations, nci = _stations()
    if lat is not None and lon is not None:
        here = (lat, lon)
        best = None
        d_nci = km(here, nci)
        if d_nci <= 2.5:
            best = {"minutes": round(_walk_min(d_nci)), "via": "walk", "station": "NCI",
                    "walk_km": round(d_nci, 1), "line": "on foot", "approx_location": False}
        for st in stations:
            d = km(here, (st["lat"], st["lon"]))
            if d > MAX_WALK_KM:
                continue
            total = _walk_min(d) + st["wait"] + st["in_train"] + st["egress"]
            if best is None or total < best["minutes"]:
                best = {"minutes": round(total), "via": st["kind"], "station": st["name"],
                        "walk_km": round(d, 1), "line": st["line"], "approx_location": False}
        if best:
            return best
        nearest = min(stations, key=lambda s: km(here, (s["lat"], s["lon"])))
        return {"minutes": None, "via": "none", "station": nearest["name"],
                "walk_km": round(km(here, (nearest["lat"], nearest["lon"])), 1), "line": nearest["line"],
                "approx_location": False}
    # No map point: look for a station named in the address and assume a 15-minute walk.
    text = (place_text or "").lower()
    if not text:
        return None
    hits = [s for s in stations if s["kind"] == "rail" and s["name"].lower() in text and len(s["name"]) > 4]
    if not hits:
        return None
    st = min(hits, key=lambda s: s["wait"] + s["in_train"] + s["egress"])
    return {"minutes": round(15 + st["wait"] + st["in_train"] + st["egress"]), "via": st["kind"],
            "station": st["name"], "walk_km": None, "line": st["line"], "approx_location": True}
