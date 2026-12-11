"""Fetch railway stations and halts, plus facilities within 300 m of them, from OpenStreetMap
(Overpass API), one Indian state at a time, slowly and politely. Writes .cache/osm/state-<ISO>.json (not kept in git;
`python scripts/from_osm.py` turns them into generated/osm.json).

Usage: python scripts/fetch_osm.py [KL TN ...]   (no arguments: every state; files already there are kept,
so delete .cache/osm first for a fresh extract)

Data from OpenStreetMap, (c) OpenStreetMap contributors, ODbL.
"""

import json
import os
import sys
import time
import urllib.parse
import urllib.request

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".cache", "osm")
# fetch_datameet() writes next to it: .cache/datameet/stations.json
URL = "https://overpass-api.de/api/interpreter"
AGENT = "RailRuns-station-data/0.1 (one-off extract, per state, paced)"

STATES = """AN AP AR AS BR CG CH DH DL GA GJ HP HR JH JK KA KL LA LD MH ML MN MP MZ NL OD PB PY RJ SK TN TR TS UK UP WB""".split()
# Places with no railway station mapped yet: an empty answer for these is expected, for any other it's a failed request.
NO_RAILWAY = {"AN", "DH", "LA", "LD", "SK"}

AMENITY = "toilets|drinking_water|atm|bank|parking|taxi|waiting_room|pharmacy|luggage_locker|left_luggage|restaurant|fast_food|cafe|food_court|police|hospital|clinic|bus_station|fuel"

QUERY = """[out:json][timeout:170];
area["ISO3166-2"="IN-{iso}"]->.a;
(node["railway"~"^(station|halt)$"](area.a);way["railway"~"^(station|halt)$"](area.a););
out tags center;
node["railway"~"^(station|halt)$"](area.a)->.s;
(
  nwr(around.s:300)["amenity"~"^({amenity})$"];
  nwr(around.s:300)["highway"="elevator"];
  nwr(around.s:300)["railway"~"^(ticket_office|waiting_room)$"];
  nwr(around.s:300)["shop"="ticket"];
  nwr(around.s:300)["tourism"="hotel"];
);
out tags center;"""


def fetch(iso: str) -> bytes:
    body = urllib.parse.urlencode({"data": QUERY.format(iso=iso, amenity=AMENITY)}).encode()
    request = urllib.request.Request(URL, data=body, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(request, timeout=200) as response:
        return response.read()


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    states = sys.argv[1:] or STATES
    for iso in states:
        path = os.path.join(OUT, f"state-{iso}.json")
        if os.path.exists(path):
            continue
        wait = 15
        for attempt in range(7):
            try:
                data = fetch(iso)
                answer = json.loads(data)  # only keep a real answer
                stations = sum(1 for e in answer.get("elements", []) if e.get("tags", {}).get("railway") in ("station", "halt"))
                if stations == 0 and iso not in NO_RAILWAY:
                    # A busy server can answer with a well-formed but empty list (West Bengal, Dec 2026).
                    raise ValueError("no stations in the answer")
                with open(path, "wb") as f:
                    f.write(data)
                print(iso, "ok", len(data), flush=True)
                break
            except Exception as error:  # busy server, timeout, an error page
                print(iso, "attempt", attempt + 1, "failed:", str(error)[:80], "waiting", wait, flush=True)
                time.sleep(wait)
                wait = min(wait * 2, 240)
        else:
            print(iso, "GAVE UP", flush=True)
        time.sleep(8)  # be gentle with a shared public server




def fetch_datameet() -> None:
    """The CC0 station list by datameet (github.com/datameet/railways): codes, names and positions."""
    path = os.path.join(os.path.dirname(OUT), "datameet", "stations.json")
    if os.path.exists(path):
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    url = "https://raw.githubusercontent.com/datameet/railways/master/stations.json"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": AGENT}), timeout=120) as r:
        data = r.read()
    json.loads(data)
    with open(path, "wb") as f:
        f.write(data)


if __name__ == "__main__":
    fetch_datameet()
    main()
