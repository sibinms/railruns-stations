"""Turn RailTel's list of stations with RailWire Wi-Fi into generated/railtel_wifi.json.

    python scripts/from_railtel.py --fetch   download the page into .cache/railtel/ (one request)
    python scripts/from_railtel.py           match its names to station codes
    python scripts/from_railtel.py --explain also write .cache/railtel/matches.tsv, every decision

RailTel (the railway's own telecom company) publishes the stations where its Wi-Fi is live, by state,
on https://www.railtel.in/key-projects/station-wi-fi-project.html. The page gives names only, so each
name is matched to a station code in the same state:
- a station's state comes from the OpenStreetMap extract it was found in (.cache/osm/state-XX.json),
  else from datameet's list;
- names are compared exactly first, then with spelling differences evened out ("Thrisur" and
  "Thrissur", "Angamali" and "Angamaly"), and a match counts only when exactly one station fits;
- a name with no single match is left out and listed under "unmatched", for people to add by hand
  in facts/<CODE>.json. A wrong guess would be worse than a missing fact.

Needs generated/osm.json (scripts/from_osm.py) and the caches it was made from.
"""

from __future__ import annotations

import glob
import html
import json
import os
import re
import ssl
import sys
import urllib.request
from collections import defaultdict
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = "https://www.railtel.in/key-projects/station-wi-fi-project.html"
PAGE = os.path.join(ROOT, ".cache", "railtel", "station-wi-fi-project.html")
OSM_DIR = os.path.join(ROOT, ".cache", "osm")
DATAMEET = os.path.join(ROOT, ".cache", "datameet", "stations.json")
GENERATED = os.path.join(ROOT, "generated", "osm.json")
OUT = os.path.join(ROOT, "generated", "railtel_wifi.json")

# RailTel's state names -> the state codes of the OpenStreetMap extract files.
STATES = {
    "andhra pradesh": {"AP", "TS"}, "arunachal pradesh": {"AR"}, "assam": {"AS"}, "bihar": {"BR"},
    "chattisgarh": {"CG"}, "chhattisgarh": {"CG"}, "chandigarh": {"CH", "PB", "HR"}, "delhi": {"DL"},
    "goa": {"GA"}, "gujarat": {"GJ"}, "haryana": {"HR"}, "himachal pradesh": {"HP"},
    "jammu and kashmir": {"JK"}, "jharkhand": {"JH"}, "karnataka": {"KA"}, "kerala": {"KL"},
    "madhya pradesh": {"MP"}, "maharashtra": {"MH"}, "meghalaya": {"ML"}, "mizoram": {"MZ"},
    "nagaland": {"NL"}, "odisha": {"OD"}, "punjab": {"PB"}, "puducherry": {"PY", "TN", "KL", "AP"},
    "rajasthan": {"RJ"}, "tamil nadu": {"TN"}, "telangana": {"TS", "AP"}, "tripura": {"TR"},
    "uttar pradesh": {"UP"}, "uttarakhand / uttranchal": {"UK"}, "uttarakhand": {"UK"},
    "west bengal": {"WB"},
}
# datameet's state names -> the same codes, for stations OpenStreetMap doesn't have.
DATAMEET_STATES = {
    "andhra pradesh": "AP", "telangana": "TS", "arunachal pradesh": "AR", "assam": "AS", "bihar": "BR",
    "chhattisgarh": "CG", "chandigarh": "CH", "delhi nct": "DL", "goa": "GA", "gujarat": "GJ",
    "haryana": "HR", "himachal pradesh": "HP", "jammu and kashmir": "JK", "jharkhand": "JH",
    "karnataka": "KA", "kerala": "KL", "madhya pradesh": "MP", "maharashtra": "MH", "meghalaya": "ML",
    "mizoram": "MZ", "nagaland": "NL", "orissa": "OD", "odisha": "OD", "punjab": "PB", "puducherry": "PY",
    "rajasthan": "RJ", "tamil nadu": "TN", "tripura": "TR", "uttar pradesh": "UP", "uttarakhand": "UK",
    "west bengal": "WB",
}
# Bordering states: a name RailTel lists under the wrong state is still matched if it lies next door.
NEIGHBOURS = {
    "AP": "TS OD CG TN KA", "TS": "AP MH CG KA", "AR": "AS NL", "AS": "AR NL ML MN MZ TR WB",
    "BR": "UP JH WB", "CG": "MP MH TS AP OD JH UP", "CH": "PB HR", "DL": "HR UP", "GA": "MH KA",
    "GJ": "RJ MP MH", "HR": "PB HP RJ UP DL CH UK", "HP": "JK PB HR UK", "JK": "HP PB LA",
    "JH": "BR WB OD CG UP", "KA": "GA MH TS AP TN KL", "KL": "KA TN PY", "MP": "RJ GJ MH CG UP",
    "MH": "GJ MP CG TS KA GA", "ML": "AS", "MZ": "AS TR MN", "NL": "AS AR MN", "OD": "WB JH CG AP",
    "PB": "JK HP HR RJ CH", "PY": "TN KL AP", "RJ": "PB HR UP MP GJ", "TN": "KL KA AP PY",
    "TR": "AS MZ", "UP": "UK HP HR DL RJ MP CG JH BR", "UK": "HP UP HR", "WB": "BR JH OD AS SK",
}
DROP = {"jn", "junction", "jct", "halt", "station", "rly", "railway", "rs", "flag", "c", "ph", "dn", "up"}
ALIASES = {"rd": "road", "cantonment": "cantt", "cant": "cantt", "terminal": "terminus", "term": "terminus",
           "nagar": "nagar", "ngr": "nagar", "jn.": "jn"}


# Matches checked by eye and found wrong: RailTel's name -> the code it must not get.
NOT_THIS = {"Baranagar": "BIJ"}  # Baranagar Road (Kolkata), not Birnagar


def fetch() -> int:
    """One polite request. The site accepts only older TLS settings, which Python can still offer."""
    context = ssl.create_default_context()
    context.set_ciphers("DEFAULT:@SECLEVEL=1")
    request = urllib.request.Request(SOURCE, headers={"User-Agent": "railruns-stations (open data build)"})
    with urllib.request.urlopen(request, timeout=90, context=context) as response:
        body = response.read()
    os.makedirs(os.path.dirname(PAGE), exist_ok=True)
    with open(PAGE, "wb") as f:
        f.write(body)
    print(f"Saved {len(body)} bytes to {os.path.relpath(PAGE, ROOT)}")
    return 0


def page_rows(text: str) -> dict[str, list[str]]:
    """State -> station names, from the page's table (S.No | State/UT | Commissioned Stations)."""
    out: dict[str, list[str]] = {}
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S | re.I):
        cells = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S | re.I)]
        if len(cells) >= 3 and cells[0].rstrip(".").strip().isdigit():
            names = [n.strip(" .* ") for n in cells[2].split(",")]
            out[cells[1].strip()] = [n for n in names if n]
    return out


def words(name: str) -> list[str]:
    text = re.sub(r"[^a-z ]", " ", name.lower().replace(".", " "))
    return [ALIASES.get(w, w) for w in text.split() if ALIASES.get(w, w) not in DROP]


def exact_key(name: str) -> str:
    return " ".join(words(name))


def loose_key(name: str) -> str:
    """Evens out common spelling differences in Indian place names written in English."""
    text = "".join(words(name))
    text = text.replace("ee", "i").replace("oo", "u").replace("y", "i").replace("w", "v").replace("h", "")
    text = re.sub(r"(.)\1+", r"\1", text)
    return text


def sound_key(name: str) -> str:
    """The name's consonants, for spellings that differ in vowels: "Mokama" and "Mokameh", "Narsaraopet" and
    "Narasaraopet", "Rajampet" and "Razampet". Short names give no key: too many of them sound alike."""
    text = "".join(words(name)).replace("ph", "f").replace("z", "j").replace("w", "v").replace("q", "k")
    if not text:
        return ""
    key = re.sub(r"(.)\1+", r"\1", text[0] + re.sub(r"[aeiouyh]", "", text[1:]))
    return key if len(key) >= 5 else ""


def variants(name: str) -> list[str]:
    """ "Kalaburagi (Gulbarga)" -> both names; "Dadar (C)" -> "Dadar". """
    name = re.sub(r"\(\s*T\s*\)", " Terminal", name)  # "Rajendra Nagar (T)" is the terminal, not the town
    base = re.sub(r"\([^)]*\)", " ", name)
    found = [base] + re.findall(r"\(([^)]*)\)", name)
    return [v for v in found if exact_key(v)]


def main() -> int:
    if "--fetch" in sys.argv:
        return fetch()
    for path in (PAGE, GENERATED):
        if not os.path.exists(path):
            print(f"Missing {os.path.relpath(path, ROOT)}. Run with --fetch, and scripts/from_osm.py, first.",
                  file=sys.stderr)
            return 1
    with open(PAGE, encoding="utf-8", errors="replace") as f:
        rows = page_rows(f.read())
    with open(GENERATED, encoding="utf-8") as f:
        generated = json.load(f)["stations"]

    # Every name each station goes by, and the states it lies in.
    names: dict[str, set[str]] = defaultdict(set)
    states: dict[str, set[str]] = defaultdict(set)
    by_point: dict[tuple[float, float], str] = {}
    for code, entry in generated.items():
        names[code].add(entry["name"])
        loc = entry.get("location")
        if loc:
            by_point[(round(loc["latitude"], 6), round(loc["longitude"], 6))] = code
    for path in sorted(glob.glob(os.path.join(OSM_DIR, "state-*.json"))):
        state = os.path.basename(path)[len("state-"):-len(".json")]
        with open(path, encoding="utf-8") as f:
            elements = json.load(f).get("elements", [])
        for element in elements:
            tags = element.get("tags") or {}
            if tags.get("railway") not in ("station", "halt"):
                continue
            p = (element["lat"], element["lon"]) if "lat" in element else (
                (element["center"]["lat"], element["center"]["lon"]) if element.get("center") else None)
            code = by_point.get((round(p[0], 6), round(p[1], 6))) if p else None
            if not code:
                continue
            states[code].add(state)
            for key in ("name", "name:en", "alt_name", "old_name", "official_name", "alt_name:en"):
                for value in (tags.get(key) or "").split(";"):
                    if value.strip():
                        names[code].add(value.strip())
    if os.path.exists(DATAMEET):
        with open(DATAMEET, encoding="utf-8") as f:
            for feature in json.load(f).get("features", []):
                props = feature.get("properties") or {}
                code = (props.get("code") or "").strip().upper()
                if code not in generated:
                    continue
                if props.get("name"):
                    names[code].add(props["name"])
                state = DATAMEET_STATES.get((props.get("state") or "").strip().lower())
                if state and not states[code]:
                    states[code].add(state)

    index: dict[str, dict[str, dict[str, set[str]]]] = {tier: defaultdict(lambda: defaultdict(set))
                                                        for tier in ("exact", "loose", "sounds alike")}
    national: dict[str, set[str]] = defaultdict(set)
    for code, all_names in names.items():
        for name in all_names:
            e, l = exact_key(name), loose_key(name)
            if not e:
                continue
            national[e].add(code)
            for state in states.get(code) or ():
                index["exact"][state][e].add(code)
                index["loose"][state][l].add(code)
                if sound_key(name):
                    index["sounds alike"][state][sound_key(name)].add(code)

    def find(name: str, home: set[str]) -> tuple[str | None, str]:
        for v in variants(name):
            for tier, key in (("exact", exact_key(v)), ("loose", loose_key(v)), ("sounds alike", sound_key(v))):
                if not key:
                    continue
                hits = set().union(*(index[tier][s].get(key, set()) for s in home))
                if len(hits) == 1:
                    return next(iter(hits)), tier
                if len(hits) > 1:
                    return None, "two stations fit"  # leave it to people
        near = set(home).union(*(NEIGHBOURS.get(s, "").split() for s in home))
        for v in variants(name):  # a station RailTel lists under the state next door
            hits = {c for c in national.get(exact_key(v), set()) if not states.get(c) or states[c] & near}
            if len(hits) == 1:
                return next(iter(hits)), "other state"
        return None, "no match"

    matched: set[str] = set()
    explained: list[str] = []
    unmatched: dict[str, list[str]] = {}
    listed = 0
    for state_name, station_names in rows.items():
        home = STATES.get(state_name.strip().lower())
        if not home:
            print(f"Unknown state on the page: {state_name!r}", file=sys.stderr)
            return 1
        seen: set[str] = set()
        for name in station_names:
            if exact_key(name) in seen:
                continue  # the page repeats some names
            seen.add(exact_key(name))
            listed += 1
            code, how = find(name, home)
            if code and NOT_THIS.get(name) == code:
                code, how = None, "checked: wrong match"
            explained.append(f"{state_name}\t{name}\t{code or ''}\t{how}\t{generated[code]['name'] if code else ''}")
            if code:
                matched.add(code)
            else:
                unmatched.setdefault(state_name, []).append(name)

    # The day the page was fetched (--fetch), not the day this script ran.
    checked_on = date.fromtimestamp(os.path.getmtime(PAGE)).isoformat()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"source": SOURCE, "checkedOn": checked_on, "stations": sorted(matched),
                   "unmatched": unmatched}, f, ensure_ascii=False, indent=1)
        f.write("\n")
    if "--explain" in sys.argv:  # every decision, to check the matching by eye
        with open(os.path.join(os.path.dirname(PAGE), "matches.tsv"), "w", encoding="utf-8") as f:
            f.write("\n".join(explained) + "\n")
    left = sum(len(v) for v in unmatched.values())
    print(f"{listed} stations listed by RailTel: {len(matched)} matched to a code, {left} left for people to match")
    return 0


if __name__ == "__main__":
    sys.exit(main())
