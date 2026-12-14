"""Turn the OpenStreetMap extract (.cache/osm/state-*.json) and the CC0 datameet station list
(.cache/datameet/stations.json) into generated/osm.json: one entry per station code with its name,
map position, what OpenStreetMap records at the station, and the nearest of each kind of place
within a short walk.

This file is machine-made and is rebuilt from scratch on every extract. Facts people add by hand
live in facts/ and are never touched by this script.

Rules (kept deliberately cautious; a wrong "yes" is worse than a missing one):
- A station is known by the code in its OSM `ref` (or `railway:ref`) tag. A station without one
  takes the datameet code of a station with the same name within 2 km, or is left out.
- At the station: Wi-Fi, wheelchair access, accessible toilets and toilets come from the station's
  own tags. Waiting rooms, ticket counters, cloak rooms and lifts mapped within 200 m (lifts 150 m)
  count as at the station.
- Nearby: the nearest food, ATM, pharmacy, hospital, police, toilets, drinking water, parking,
  taxi stand, bus station and hotel within 300 m, rounded to 10 m.
- Stations OSM doesn't have come from datameet with a name and position only.
- About the station: the state (the one its OSM extract was fetched for), the railway zone (from the
  `operator` tag, only when it names a known zone), its name in the state's main language (from the
  `name:<language>` tag) and its Wikidata item (for scripts/from_wikidata.py).

Usage: python scripts/from_osm.py
"""

from __future__ import annotations

import glob
import json
import math
import os
import re
import sys
from collections import defaultdict
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OSM_DIR = os.path.join(ROOT, ".cache", "osm")
DATAMEET = os.path.join(ROOT, ".cache", "datameet", "stations.json")
OUT = os.path.join(ROOT, "generated", "osm.json")

CODE_RE = re.compile(r"^[A-Z0-9]{1,6}$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9 \-]{1,20}[0-9]$")
NEAR_M = 300
AT_STATION_M = 200
LIFT_M = 150
SAME_NAME_M = 2000

NEARBY = {
    "restaurant": "food", "fast_food": "food", "cafe": "food", "food_court": "food",
    "atm": "atm", "pharmacy": "pharmacy", "hospital": "hospital", "clinic": "hospital",
    "police": "police", "toilets": "toilets", "drinking_water": "drinkingWater",
    "parking": "parking", "taxi": "taxi", "bus_station": "bus",
}
AT_STATION = {"waiting_room": "waitingRoom", "left_luggage": "cloakRoom", "luggage_locker": "cloakRoom"}

# scripts/build.py checks the built file against STATES, LOCAL_LANGUAGE and ZONES.
STATES = {
    "AN": "Andaman and Nicobar Islands", "AP": "Andhra Pradesh", "AR": "Arunachal Pradesh", "AS": "Assam",
    "BR": "Bihar", "CG": "Chhattisgarh", "CH": "Chandigarh", "DH": "Dadra and Nagar Haveli and Daman and Diu",
    "DL": "Delhi", "GA": "Goa", "GJ": "Gujarat", "HP": "Himachal Pradesh", "HR": "Haryana", "JH": "Jharkhand",
    "JK": "Jammu and Kashmir", "KA": "Karnataka", "KL": "Kerala", "LA": "Ladakh", "LD": "Lakshadweep",
    "MH": "Maharashtra", "ML": "Meghalaya", "MN": "Manipur", "MP": "Madhya Pradesh", "MZ": "Mizoram",
    "NL": "Nagaland", "OD": "Odisha", "PB": "Punjab", "PY": "Puducherry", "RJ": "Rajasthan", "SK": "Sikkim",
    "TN": "Tamil Nadu", "TR": "Tripura", "TS": "Telangana", "UK": "Uttarakhand", "UP": "Uttar Pradesh",
    "WB": "West Bengal",
}
# The language a station's own-script name is shown in, by state. States not listed show none.
LOCAL_LANGUAGE = {
    "KL": "ml", "TN": "ta", "PY": "ta", "KA": "kn", "AP": "te", "TS": "te", "MH": "mr", "GJ": "gu",
    "WB": "bn", "TR": "bn", "OD": "or", "PB": "pa", "AS": "as",
    "UP": "hi", "BR": "hi", "MP": "hi", "RJ": "hi", "HR": "hi", "DL": "hi", "CH": "hi", "UK": "hi",
    "HP": "hi", "JH": "hi", "CG": "hi",
}
ZONES = {
    "CR": "Central Railway", "ER": "Eastern Railway", "ECR": "East Central Railway", "ECoR": "East Coast Railway",
    "NR": "Northern Railway", "NCR": "North Central Railway", "NER": "North Eastern Railway",
    "NFR": "Northeast Frontier Railway", "NWR": "North Western Railway", "SR": "Southern Railway",
    "SCR": "South Central Railway", "SER": "South Eastern Railway", "SECR": "South East Central Railway",
    "SWR": "South Western Railway", "WR": "Western Railway", "WCR": "West Central Railway",
    "KR": "Konkan Railway", "SCoR": "South Coast Railway",
}
ZONE_BY_NAME = {name.lower(): code for code, name in ZONES.items()}
ZONE_BY_NAME.update({name.lower() + "s": code for code, name in ZONES.items()})  # "Central Railways"
WIKIDATA_RE = re.compile(r"^Q[1-9][0-9]{0,9}$")


def meters(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371000 * 2 * math.asin(math.sqrt(h))


def point(element: dict) -> tuple[float, float] | None:
    if "lat" in element:
        return element["lat"], element["lon"]
    center = element.get("center")
    return (center["lat"], center["lon"]) if center else None


def norm(name: str) -> str:
    """For matching names across sources: "Kottayam Jn." and "KOTTAYAM JUNCTION" are the same."""
    text = re.sub(r"[^a-z ]", " ", name.lower())
    text = re.sub(r"\b(jn|junction|rly|railway|station|halt|road|rd|cantt|cantonment)\b", " ", text)
    return " ".join(text.split())


def title(name: str) -> str:
    """Datameet names are in capitals ("KOTTAYAM JN."): make them readable."""
    words = []
    for word in name.strip().split():
        low = word.lower()
        words.append({"jn": "Junction", "jn.": "Junction", "rd": "Road", "rd.": "Road"}.get(low, word.capitalize()))
    return " ".join(words)


def english_name(tags: dict) -> str | None:
    for key in ("name:en", "name"):
        value = (tags.get(key) or "").strip()
        if value and all(ord(ch) < 0x250 for ch in value) and len(value) <= 80:
            return value
    return None


def zone(tags: dict) -> str | None:
    value = (tags.get("operator") or "").strip()
    if value in ZONES:
        return value
    return ZONE_BY_NAME.get(value.lower())


def about(tags: dict, state: str) -> dict:
    out: dict = {}
    if state in STATES:
        out["state"] = state
    if code := zone(tags):
        out["zone"] = code
    language = LOCAL_LANGUAGE.get(state)
    local = (tags.get(f"name:{language}") or "").strip() if language else ""
    if local and len(local) <= 80 and any(ord(ch) >= 0x900 for ch in local):
        out["localName"] = {"language": language, "name": local}
    if WIKIDATA_RE.match(tags.get("wikidata") or ""):
        out["wikidata"] = tags["wikidata"]
    return out


def phone(tags: dict) -> str | None:
    raw = (tags.get("phone") or tags.get("contact:phone") or "").split(";")[0].strip()
    return raw if raw and PHONE_RE.match(raw) and 6 <= sum(ch.isdigit() for ch in raw) <= 15 else None


class Grid:
    """Points bucketed by ~0.01 degree (about 1.1 km) so a 300 m search looks at nine cells."""

    def __init__(self) -> None:
        self.cells: dict[tuple[int, int], list] = defaultdict(list)

    @staticmethod
    def key(p: tuple[float, float]) -> tuple[int, int]:
        return int(math.floor(p[0] * 100)), int(math.floor(p[1] * 100))

    def add(self, p: tuple[float, float], item) -> None:
        self.cells[self.key(p)].append((p, item))

    def near(self, p: tuple[float, float]):
        ky, kx = self.key(p)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                yield from self.cells.get((ky + dy, kx + dx), ())


GENERIC_WORDS = {"jn", "junction", "station", "railway", "rly", "halt", "road", "rd", "cantt", "cantonment",
                 "city", "town", "central", "terminus", "the", "of"}


def is_metro(tags: dict) -> bool:
    """A metro, light-rail or monorail stop: not an Indian Railways station, whatever code it carries."""
    if tags.get("station") in ("subway", "light_rail", "monorail", "funicular", "tram"):
        return True
    if tags.get("subway") == "yes" or tags.get("light_rail") == "yes" or tags.get("monorail") == "yes":
        return True
    network = (tags.get("network") or "").lower()
    return "metro" in network


def name_words(name: str) -> set[str]:
    """The distinctive words of a station name: "Ernakulam Jn" -> {"ernakulam"}."""
    words = {w for w in norm(name).split() if len(w) > 1}
    return (words - GENERIC_WORDS) or words


def main() -> int:
    files = sorted(glob.glob(os.path.join(OSM_DIR, "state-*.json")))
    if not files:
        print("No OSM extract in .cache/osm. Run scripts/fetch_osm.py first.", file=sys.stderr)
        return 1

    stations: list[dict] = []
    places = Grid()
    extracted = None
    seen: set[tuple[str, int]] = set()
    for path in files:
        state = os.path.basename(path)[len("state-"):-len(".json")]
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        stamp = (doc.get("osm3s") or {}).get("timestamp_osm_base", "")[:10]
        extracted = max(extracted or stamp, stamp)
        for element in doc.get("elements", []):
            ident = (element.get("type"), element.get("id"))
            if ident in seen:  # stations near a state border come back in both states
                continue
            seen.add(ident)
            tags, p = element.get("tags") or {}, point(element)
            if p is None:
                continue
            if tags.get("railway") in ("station", "halt"):
                if is_metro(tags):
                    continue
                stations.append({"p": p, "tags": tags, "node": element.get("type") == "node", "day": stamp,
                                 "state": state})
                continue
            kind = None
            amenity = tags.get("amenity")
            if amenity in NEARBY:
                kind = ("near", NEARBY[amenity])
            elif amenity == "bank" and tags.get("atm") == "yes":
                kind = ("near", "atm")
            elif amenity in AT_STATION:
                kind = ("at", AT_STATION[amenity])
            elif tags.get("railway") == "waiting_room":
                kind = ("at", "waitingRoom")
            elif tags.get("railway") == "ticket_office":
                kind = ("at", "ticketCounter")
            elif tags.get("highway") == "elevator":
                kind = ("lift", "lift")
            elif tags.get("tourism") == "hotel":
                kind = ("near", "hotel")
            if kind:
                places.add(p, kind)

    # The open station list, for codes OSM lacks and for stations OSM doesn't have.
    datameet: dict[str, dict] = {}
    by_name: dict[str, list[str]] = defaultdict(list)
    if os.path.exists(DATAMEET):
        with open(DATAMEET, encoding="utf-8") as f:
            for feature in json.load(f).get("features", []):
                props, geometry = feature.get("properties") or {}, feature.get("geometry") or {}
                code = (props.get("code") or "").strip().upper()
                if not CODE_RE.match(code):
                    continue
                coords = geometry.get("coordinates") if geometry.get("type") == "Point" else None
                entry = {"name": title(props.get("name") or code)}
                if coords and len(coords) == 2:
                    entry["p"] = (coords[1], coords[0])
                datameet[code] = entry
                by_name[norm(entry["name"])].append(code)

    # One OSM station per code. OSM sometimes puts the same code on two stations (a metro stop tagged with the
    # main line's code), so when the open station list knows the code, the one whose name shares a word with it
    # and lies nearest to it wins; then a node with the most tags wins over a way or a sparse duplicate.
    def rank(code: str, station: dict) -> tuple:
        known = datameet.get(code)
        if not known:
            return (0, 0.0, station["node"], len(station["tags"]))
        shared = 1 if name_words(english_name(station["tags"]) or "") & name_words(known["name"]) else 0
        far = meters(known["p"], station["p"]) if known.get("p") else 0.0
        return (shared, -far, station["node"], len(station["tags"]))

    def trusted(code: str, station: dict) -> bool:
        """False for a code the open list puts somewhere else under another name: a mistagged station."""
        known = datameet.get(code)
        if not known or not known.get("p"):
            return True
        if name_words(english_name(station["tags"]) or "") & name_words(known["name"]):
            return True
        return meters(known["p"], station["p"]) <= 5 * SAME_NAME_M

    chosen: dict[str, dict] = {}
    unmatched = 0
    for station in stations:
        tags = station["tags"]
        code = (tags.get("ref") or tags.get("railway:ref") or "").strip().upper()
        if not CODE_RE.match(code):
            code = ""
            name = english_name(tags)
            for candidate in by_name.get(norm(name or ""), []):
                where = datameet[candidate].get("p")
                if where and meters(where, station["p"]) <= SAME_NAME_M:
                    code = candidate
                    break
        if not code or not trusted(code, station):
            unmatched += 1
            continue
        best = chosen.get(code)
        if best is None or rank(code, station) > rank(code, best):
            chosen[code] = station

    out: dict[str, dict] = {}
    for code, station in chosen.items():
        tags, p = station["tags"], station["p"]
        facilities: dict[str, dict] = {}
        if tags.get("internet_access") in ("wlan", "yes", "wifi"):
            facilities["wifi"] = {"kind": "wifi"}
        if tags.get("wheelchair") == "yes":
            facilities["wheelchair"] = {"kind": "wheelchair"}
        elif tags.get("wheelchair") == "limited":
            facilities["wheelchair"] = {"kind": "wheelchair", "where": "Some areas"}
        if tags.get("toilets:wheelchair") == "yes":
            facilities["accessibleToilet"] = {"kind": "accessibleToilet"}
        if tags.get("toilets") == "yes":
            facilities["toilets"] = {"kind": "toilets"}
        nearest: dict[str, float] = {}
        for where, (scope, kind) in places.near(p):
            d = meters(p, where)
            if scope == "near" and d <= NEAR_M:
                nearest[kind] = min(d, nearest.get(kind, d))
            elif scope == "at" and d <= AT_STATION_M:
                facilities.setdefault(kind, {"kind": kind})
            elif scope == "lift" and d <= LIFT_M:
                facilities.setdefault("lift", {"kind": "lift"})
        entry: dict = {
            "name": english_name(tags) or datameet.get(code, {}).get("name") or code,
            "location": {"latitude": round(p[0], 6), "longitude": round(p[1], 6)},
            "facilities": sorted(facilities.values(), key=lambda f: f["kind"]),
            "nearby": [{"kind": k, "distanceMeters": int(round(d / 10.0) * 10)}
                       for k, d in sorted(nearest.items(), key=lambda kv: kv[1])],
            "contacts": [{"kind": "station", "number": number}] if (number := phone(tags)) else [],
            "credits": ["openStreetMap"],
            # The day its state was downloaded: states are fetched one at a time, and one may be fetched again later.
            "extractedOn": station["day"] or extracted,
        }
        if info := about(tags, station["state"]):
            entry["about"] = info
        out[code] = entry

    added_from_datameet = 0
    for code, entry in datameet.items():
        if code in out:
            continue
        item: dict = {"name": entry["name"], "facilities": [], "nearby": [], "contacts": [], "credits": []}
        if entry.get("p") and 6 <= entry["p"][0] <= 38 and 67 <= entry["p"][1] <= 98:
            item["location"] = {"latitude": round(entry["p"][0], 6), "longitude": round(entry["p"][1], 6)}
        out[code] = item
        added_from_datameet += 1

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"extractedOn": extracted or date.today().isoformat(),
                   "stations": dict(sorted(out.items()))}, f, ensure_ascii=False, indent=1, sort_keys=False)
        f.write("\n")

    with_facts = sum(1 for e in out.values() if e["facilities"] or e["nearby"] or e["contacts"])
    print(f"{len(out)} stations ({len(chosen)} from OpenStreetMap, {added_from_datameet} from datameet only); "
          f"{with_facts} with at least one fact; {unmatched} OSM stations without a code were left out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
