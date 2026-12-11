"""Turn the Indian Railway Atlas into generated/atlas.json: positions for stations this list lacks.

    python scripts/from_atlas.py --fetch   download the atlas's station file and a country map into .cache/atlas/
    python scripts/from_atlas.py           work out positions and write generated/atlas.json

The Ministry of Railways publishes the Indian Railway Atlas at https://indianrailways.gov.in/map/map/index.html,
a map of the whole network. Its data file has a marker for each station: name, code and where it sits on the map
picture (not latitude and longitude). Reproduced under the Ministry's copyright policy
(https://indianrailways.gov.in/footer/copyright-policy): accurately, and with the source acknowledged.

How a map-picture spot becomes a position:
- Stations shown once on the atlas and mapped in OpenStreetMap are the reference points. A smooth formula from
  picture to latitude/longitude is fitted to them, points far off are dropped, and it is fitted again
  (typical error: under 200 m).
- The atlas draws some city areas again, enlarged, in boxes elsewhere on the map. A marker in such a box would land
  in the wrong place, so map areas where the reference stations land far from their real position are left out.

What it gives (kept cautious; a wrong position is worse than none):
- `stations`: a name and position for codes this list doesn't have, for codes with no position, and for codes
  whose only position is from the old datameet list and is 2 km or more from the atlas. Only:
  - passenger stations and halts in India: sidings, cabins, block huts, yards, plants, company sidings and
    border points are left out, and so are stations in neighbouring countries, found with Natural Earth's
    country map as India draws it (public domain, https://www.naturalearthdata.com);
  - a new code made of letters (the atlas uses numbers for some stations without a code), and not named "New ...":
    those are almost all freight corridor stations, and passenger ones such as New Jalpaiguri are already listed;
  - for a code this list has, a name that agrees ("Barmi" and "Burmi Halt" do; "Bhojasar" and "Burimari" don't).
- `toCheck`: OpenStreetMap stations 2 to 50 km from their atlas position. Not changed here: one of the two is
  wrong, and the fix belongs in OpenStreetMap or facts/.

Needs generated/osm.json (scripts/from_osm.py).
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import urllib.request
from collections import defaultdict
from datetime import date
from difflib import SequenceMatcher

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = "https://indianrailways.gov.in/map/map/index.html"
DATA_URL = "https://indianrailways.gov.in/map/map/index_data/data.js"
DATA = os.path.join(ROOT, ".cache", "atlas", "data.js")
COUNTRIES_URL = ("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/"
                 "ne_10m_admin_0_countries_ind.geojson")
COUNTRIES = os.path.join(ROOT, ".cache", "atlas", "countries.geojson")
NEIGHBOURS = {"BGD", "NPL", "PAK", "BTN", "MMR", "LKA", "CHN"}
GENERATED = os.path.join(ROOT, "generated", "osm.json")
OUT = os.path.join(ROOT, "generated", "atlas.json")
AGENT = "RailRuns-station-data/0.1 (one file, occasional)"

CODE_RE = re.compile(r"^[A-Z0-9]{1,6}$")
NEW_CODE_RE = re.compile(r"^[A-Z]{1,6}$")
# Names that are not places where passengers get on: sidings, cabins, block huts, yards, plants, company sidings.
NOT_FOR_PASSENGERS = re.compile(
    r"(?i)\b(cabin|cbn|sdg|siding|block|bh|ibh|ibs|ib|yard|goods|gds|depot|loco|shed|plant|tps|stps|ntpc|colliery|"
    r"washery|mines?|refinery|wharf|wharfwall|ltd|limited|pvt|corpn|corporation|industries|works|cements?|fci|cwc|"
    r"iocl?|bpcl|hpcl|concor|icd|terminal|port|mills?|steel|fertili[sz]ers?|thermal|power|military|ammunition|"
    r"exchange|crossing|xing|outer|link|bypass|iron ore|godown|agro|sugar|distillery|oil|gas|lpg|pol|workshop|"
    r"complex|warehousing|dock|zinc|copper|hindalco|alloys?|ferro|services|logistics|infra|infrastructure|"
    r"minerals?|chemicals?|factory|sail|quarry|silo|loading|line \d|iol|zero point|border point|international|"
    r"toubro|nmdc|mudran|leg|adani|ores?|jetty|coal|mining|rayon|silk|tpp|co|energy|collieries|tisco|refractories|"
    r"silos|multimodal|harbour|metaliks|powertps)\b|\d$|[&()]")
# New codes named "New ..." are almost all freight corridor stations; passenger "New ..." stations are already listed.
FREIGHT_CORRIDOR = re.compile(r"^New ")
SAME_PLACE_KM = 2.0
TO_CHECK_MAX_KM = 50.0
CELL = 150  # map-picture pixels per cell when looking for the enlarged boxes


def km(a: tuple, b: tuple) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def terms(x: float, y: float, half: float) -> list[float]:
    x, y = (x - half) / half, (y - half) / half
    return [x ** i * y ** j for i in range(4) for j in range(4 - i)]


def solve(rows: list[list[float]], values: list[float]) -> list[float]:
    """Least squares through the normal equations: a few thousand rows, ten unknowns."""
    n = len(rows[0])
    m = [[sum(r[i] * r[j] for r in rows) for j in range(n)] + [sum(r[i] * v for r, v in zip(rows, values))]
         for i in range(n)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                m[r] = [a - f * b for a, b in zip(m[r], m[c])]
    return [m[i][n] / m[i][i] for i in range(n)]


def fetch() -> None:
    os.makedirs(os.path.dirname(DATA), exist_ok=True)
    for url, path in ((DATA_URL, DATA), (COUNTRIES_URL, COUNTRIES)):
        request = urllib.request.Request(url, headers={"User-Agent": AGENT})
        with urllib.request.urlopen(request, timeout=120) as response:
            data = response.read()
        json.loads(data)
        with open(path, "wb") as f:
            f.write(data)
        print(f"Saved {len(data) / 1e6:.1f} MB to {os.path.relpath(path, ROOT)}")


def neighbour_rings() -> list[tuple[tuple, list]]:
    """Outer rings of the neighbouring countries, each with its bounding box."""
    with open(COUNTRIES, encoding="utf-8") as f:
        countries = json.load(f)["features"]
    rings = []
    for country in countries:
        if country["properties"].get("ADM0_A3") not in NEIGHBOURS:
            continue
        geometry = country["geometry"]
        polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
        for polygon in polygons:
            ring = polygon[0]
            xs, ys = [p[0] for p in ring], [p[1] for p in ring]
            rings.append(((min(xs), min(ys), max(xs), max(ys)), ring))
    return rings


def inside(lon: float, lat: float, ring: list) -> bool:
    hit = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


SUFFIXES = re.compile(r"(?i)\b(halt|ph|h|f|jn|junction|railway station|station|rs)\b\.?")


def plain(name: str) -> str:
    return re.sub(r"[^a-z]", "", SUFFIXES.sub("", name.lower()))


def same_name(a: str, b: str) -> bool:
    a, b = plain(a), plain(b)
    return bool(a and b) and (a.startswith(b) or b.startswith(a) or SequenceMatcher(None, a, b).ratio() >= 0.8)


def tidy(name: str) -> str:
    """Atlas names end in 'PH' (passenger halt) or 'F' on some stations: say Halt, drop the F."""
    name = re.sub(r"\s+F$", "", name)
    return re.sub(r"\s+PH$", " Halt", name)


def main() -> int:
    if "--fetch" in sys.argv:
        fetch()
        return 0
    if not (os.path.exists(DATA) and os.path.exists(COUNTRIES)):
        print("No atlas file. Run: python scripts/from_atlas.py --fetch", file=sys.stderr)
        return 1
    with open(DATA, encoding="utf-8") as f:
        layer = json.load(f)["layers"][0]
    half = layer["bounds"]["width"] / 2
    with open(GENERATED, encoding="utf-8") as f:
        ours = json.load(f)["stations"]

    markers: dict[str, list[tuple[float, float, str]]] = defaultdict(list)
    for feature in layer["features"]:
        attributes = feature.get("attributes") or {}
        code = (attributes.get("StationCod") or "").strip().upper()
        name = re.sub(r"\s+", " ", (attributes.get("Station") or "").strip())
        if CODE_RE.match(code) and name:
            markers[code].append((feature["ctrX"], feature["ctrY"], name))

    def mapped(code: str) -> tuple | None:
        s = ours.get(code)
        if s and s.get("location") and "openStreetMap" in (s.get("credits") or []):
            return s["location"]["latitude"], s["location"]["longitude"]
        return None

    # Fit picture -> latitude/longitude on stations shown once and mapped in OpenStreetMap.
    points = [(markers[c][0][0], markers[c][0][1], *mapped(c)) for c in markers if len(markers[c]) == 1 and mapped(c)]
    keep = [True] * len(points)
    for _ in range(6):
        rows = [terms(p[0], p[1], half) for p, k in zip(points, keep) if k]
        lat_c = solve(rows, [p[2] for p, k in zip(points, keep) if k])
        lon_c = solve(rows, [p[3] for p, k in zip(points, keep) if k])

        def place(x: float, y: float) -> tuple[float, float]:
            t = terms(x, y, half)
            return sum(a * b for a, b in zip(t, lat_c)), sum(a * b for a, b in zip(t, lon_c))

        errors = [km(place(p[0], p[1]), (p[2], p[3])) for p in points]
        kept = sorted(e for e, k in zip(errors, keep) if k)
        cut = max(3.0, kept[int(len(kept) * 0.9)] * 2)
        keep = [e < cut for e in errors]
    kept = sorted(e for e, k in zip(errors, keep) if k)
    print(f"Fitted on {len(kept)} stations: half within {kept[len(kept) // 2]:.2f} km, "
          f"95% within {kept[int(len(kept) * 0.95)]:.2f} km")

    # Enlarged boxes: cells of the picture where the reference stations land far from where they really are.
    good, bad = defaultdict(int), defaultdict(int)
    for c in markers:
        real = mapped(c)
        if not real:
            continue
        for x, y, _ in markers[c]:
            cell = (int(x // CELL), int(y // CELL))
            (good if km(place(x, y), real) < SAME_PLACE_KM else bad)[cell] += 1
    boxes = {cell for cell in bad if bad[cell] > good[cell]}
    boxes |= {(cx + dx, cy + dy) for cx, cy in boxes for dx in (-1, 0, 1) for dy in (-1, 0, 1) if good[(cx + dx, cy + dy)] == 0}

    rings = neighbour_rings()

    def usable(x: float, y: float) -> tuple[float, float] | None:
        if (int(x // CELL), int(y // CELL)) in boxes:
            return None
        lat, lon = place(x, y)
        if not (6 <= lat <= 37.5 and 68 <= lon <= 97.5):
            return None
        return (lat, lon)

    def abroad(lat: float, lon: float) -> bool:
        return any(b[0] <= lon <= b[2] and b[1] <= lat <= b[3] and inside(lon, lat, ring) for b, ring in rings)

    stations: dict[str, dict] = {}
    to_check: list[dict] = []
    left_out: dict[str, int] = defaultdict(int)
    for code, found in sorted(markers.items()):
        name = found[0][2]
        spots = [p for p in (usable(x, y) for x, y, _ in found) if p]
        if not spots:
            left_out["only in an enlarged box or off the map"] += 1
            continue
        if any(km(spots[0], s) > SAME_PLACE_KM for s in spots[1:]):
            left_out["shown in two different places"] += 1
            continue
        spot = spots[0]
        mine = ours.get(code)
        if mine and mine.get("location"):
            here = (mine["location"]["latitude"], mine["location"]["longitude"])
            apart = km(spot, here)
            if apart < SAME_PLACE_KM:
                continue
            if "openStreetMap" in (mine.get("credits") or []):
                if apart <= TO_CHECK_MAX_KM:
                    to_check.append({"code": code, "name": mine.get("name"), "atlasName": name, "km": round(apart, 1)})
                continue
        if NOT_FOR_PASSENGERS.search(name):
            left_out["not for passengers (siding, cabin, plant ...)"] += 1
            continue
        if mine and not same_name(mine.get("name") or "", name):
            left_out["name differs from this list's"] += 1
            continue
        if not mine and not NEW_CODE_RE.match(code):
            left_out["code isn't letters"] += 1
            continue
        if not mine and FREIGHT_CORRIDOR.match(name):
            left_out["freight corridor (New ...)"] += 1
            continue
        if abroad(*spot):
            left_out["outside India"] += 1
            continue
        stations[code] = {"name": tidy(name),
                          "location": {"latitude": round(spot[0], 6), "longitude": round(spot[1], 6)}}

    checked = date.fromtimestamp(os.path.getmtime(DATA)).isoformat()
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"source": SOURCE, "checkedOn": checked, "stations": stations,
                   "toCheck": sorted(to_check, key=lambda r: -r["km"])}, f, ensure_ascii=False, indent=1)
        f.write("\n")
    new = sum(1 for c in stations if c not in ours)
    print(f"{len(markers)} codes on the atlas: {new} new stations, {len(stations) - new} positions added or corrected, "
          f"{len(to_check)} OpenStreetMap positions to check; left out: {dict(left_out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
