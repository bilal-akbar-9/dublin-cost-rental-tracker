"""Build data/stations.json: every DART, commuter rail and Luas stop near Dublin with the
scheduled in-train time to the city, taken from real Irish Rail timetables.

Run it again if timetables change much:
    python scripts/build_stations.py --live         # fetch fresh data
    python scripts/build_stations.py --from tests/fixtures
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
NS = {"ir": "http://api.irishrail.ie/realtime/"}

# Sample trains (one per line) and how each line reaches NCI.
# hub: the station the in-train time is measured to; egress: minutes from that hub to NCI;
# wait: half the usual gap between trains.
LINES = [
    {"train": "E806", "line": "DART", "hub": "Dublin Connolly", "egress": 10, "wait": 5},
    {"train": "E108", "line": "DART", "hub": "Dublin Connolly", "egress": 10, "wait": 5},
    {"train": "D804", "line": "Northern Commuter", "hub": "Dublin Connolly", "egress": 10, "wait": 10},
    {"train": "D906", "line": "Maynooth line (to Connolly/Docklands)", "hub": "Dublin Connolly", "egress": 8, "wait": 8},
    {"train": "P372", "line": "M3 Parkway line (to Docklands)", "hub": "Clonsilla", "egress": 8, "wait": 12,
     "then": "D906"},
    {"train": "D201", "line": "Kildare line (to Heuston, then Luas)", "hub": "Dublin Heuston", "egress": 23, "wait": 8},
]
SKIP = re.compile(r"junction|yard|advance|starter|^[A-Z]{2}\d+$|^HK\d|^CY\d", re.I)
NCI = (53.34925, -6.24339)  # Mayor Square - NCI Luas stop


def km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def t2m(t: str) -> float | None:
    if not t or t == "00:00:00":
        return None
    h, m, s = (int(x) for x in t.split(":"))
    return h * 60 + m + s / 60


def movements(xml_text: str) -> list[tuple[str, float]]:
    root = ET.fromstring(xml_text)
    out = []
    for mv in root.findall("ir:objTrainMovements", NS):
        name = (mv.findtext("ir:LocationFullName", default="", namespaces=NS) or "").strip()
        ltype = mv.findtext("ir:LocationType", default="", namespaces=NS)
        if not name or ltype not in ("O", "S", "D") or SKIP.search(name):
            continue
        arr = t2m(mv.findtext("ir:ScheduledArrival", default="", namespaces=NS))
        dep = t2m(mv.findtext("ir:ScheduledDeparture", default="", namespaces=NS))
        t = arr if arr is not None else dep
        if ltype == "O":
            t = dep if dep is not None else arr
        if t is not None:
            out.append((name, t))
    return out


def load(src: Path | None, live_name: str, url: str) -> str:
    if src:
        return (src / live_name).read_text(encoding="utf-8")
    import requests

    from tracker.http import USER_AGENT  # noqa: E402

    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
    r.raise_for_status()
    return r.text


def build(src: Path | None) -> list[dict]:
    st_xml = load(src, "ir_stations.xml", "https://api.irishrail.ie/realtime/realtime.asmx/getAllStationsXML")
    coords = {}
    for st in ET.fromstring(st_xml).findall("ir:objStation", NS):
        name = st.findtext("ir:StationDesc", namespaces=NS).strip()
        coords[name] = (float(st.findtext("ir:StationLatitude", namespaces=NS)),
                        float(st.findtext("ir:StationLongitude", namespaces=NS)),
                        st.findtext("ir:StationCode", namespaces=NS).strip())

    mv = {}
    for spec in LINES:
        mv[spec["train"]] = movements(load(src, f"mv_{spec['train']}.xml", ""))

    stations: dict[str, dict] = {}

    def add(name, line, mins, egress, wait):
        if name not in coords or mins is None:
            return
        lat, lon, code = coords[name]
        total = mins + egress + wait
        cur = stations.get(name)
        if cur and cur["in_train"] + cur["egress"] + cur["wait"] <= total:
            return
        stations[name] = {"name": name, "code": code, "kind": "rail", "line": line, "lat": lat, "lon": lon,
                          "in_train": round(mins), "egress": egress, "wait": wait}

    for spec in LINES:
        rows = mv[spec["train"]]
        times = dict(rows)
        hub_t = times.get(spec["hub"])
        if hub_t is None:
            print(f"warning: {spec['train']} does not call at {spec['hub']}", file=sys.stderr)
            continue
        extra = 0.0
        if spec.get("then"):
            nxt = dict(mv[spec["then"]])
            extra = abs(nxt[spec["hub"]] - nxt["Dublin Connolly"])
        for name, t in rows:
            if name in ("Dublin Connolly", "Dublin Heuston", "Tara Street", "Dublin Pearse"):
                continue
            add(name, spec["line"], abs(hub_t - t) + extra, spec["egress"], spec["wait"])

    if "Docklands" in coords:
        lat, lon, code = coords["Docklands"]
        stations["Docklands"] = {"name": "Docklands", "code": code, "kind": "rail",
                                 "line": "Maynooth/M3 line terminus", "lat": lat, "lon": lon,
                                 "in_train": 0, "egress": 5, "wait": 0}

    luas_xml = load(src, "luas_stops.xml", "https://luasforecasts.rpa.ie/xml/get.ashx?action=stops&encrypt=false")
    root = ET.fromstring(luas_xml)
    marlborough = None
    for line in root.findall("line"):
        for stop in line.findall("stop"):
            if stop.text and stop.text.strip() == "Marlborough":
                marlborough = (float(stop.get("lat")), float(stop.get("long")))
    for line in root.findall("line"):
        lname = line.get("name")
        red = "Red" in lname
        for stop in line.findall("stop"):
            p = (float(stop.get("lat")), float(stop.get("long")))
            name = stop.text.strip()
            if red:
                in_train, egress = km(p, NCI) * 1.25 / 0.33, 2
            else:  # Green line: ride to Marlborough, then change to the Red line or walk
                in_train, egress = km(p, marlborough or NCI) * 1.25 / 0.33, 11
            key = f"Luas {name}"
            stations[key] = {"name": name, "code": stop.get("abrev"), "kind": "luas", "line": lname,
                             "lat": p[0], "lon": p[1], "in_train": round(in_train), "egress": egress, "wait": 3}
    return sorted(stations.values(), key=lambda s: (s["kind"], s["name"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="src", type=Path, default=ROOT / "tests" / "fixtures")
    ap.add_argument("--live", action="store_true")
    args = ap.parse_args()
    sys.path.insert(0, str(ROOT))
    data = build(None if args.live else args.src)
    out = ROOT / "data" / "stations.json"
    out.write_text(json.dumps({"destination": "National College of Ireland, Mayor Square",
                               "nci": NCI, "stations": data}, indent=1, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    print(f"wrote {len(data)} stations to {out}")


if __name__ == "__main__":
    main()
