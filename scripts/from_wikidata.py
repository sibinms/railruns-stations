"""Fetch a few facts about each station from Wikidata (CC0) and write generated/wikidata.json.

    python scripts/from_wikidata.py

It asks Wikidata about every station that generated/osm.json links to a Wikidata item (OpenStreetMap's
`wikidata` tag), a few hundred at a time and slowly, for:
- the district (or the town, when Wikidata gives no district) it is in        P131
- its railway division                                                         P137
- the lines it is on, at most four                                             P81
- the next stations along those lines, as station codes                        P197
- the year it opened, when Wikidata knows at least the year                    P1619

Cautious on purpose: an item whose own station code (P5696) is not the code OpenStreetMap gives it is
skipped, since the two sources then disagree about which station it is. This file is machine-made and
rebuilt from scratch every time; scripts/build.py adds it to dist/stations.json.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OSM = os.path.join(ROOT, "generated", "osm.json")
OUT = os.path.join(ROOT, "generated", "wikidata.json")
URL = "https://query.wikidata.org/sparql"
AGENT = "RailRuns-station-data/0.1 (station facts, batched and paced)"
BATCH = 200
PAUSE_SECONDS = 3

DISTRICT_OF_INDIA = "Q1149652"
MAX_LINES = 4
MAX_NEXT = 6
MAX_TEXT = 80
ENTITY = "http://www.wikidata.org/entity/"
QID_RE = re.compile(r"^Q[1-9][0-9]{0,9}$")
CODE_RE = re.compile(r"^[A-Z0-9]{1,6}$")

QUERY = """SELECT ?s ?code ?adm ?admLabel ?isDistrict ?op ?opLabel ?line ?lineLabel ?adj ?adjCode ?opened ?precision WHERE {{
  VALUES ?s {{ {items} }}
  OPTIONAL {{ ?s wdt:P5696 ?code }}
  OPTIONAL {{ ?s wdt:P131 ?adm . BIND(EXISTS {{ ?adm wdt:P31 wd:{district} }} AS ?isDistrict) }}
  OPTIONAL {{ ?s wdt:P137 ?op }}
  OPTIONAL {{ ?s wdt:P81 ?line }}
  OPTIONAL {{ ?s wdt:P197 ?adj . OPTIONAL {{ ?adj wdt:P5696 ?adjCode }} }}
  OPTIONAL {{ ?s p:P1619/psv:P1619 [ wikibase:timeValue ?opened; wikibase:timePrecision ?precision ] }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
}}"""


def ask(items: list[str]) -> list[dict]:
    query = QUERY.format(items=" ".join("wd:" + q for q in items), district=DISTRICT_OF_INDIA)
    body = urllib.parse.urlencode({"query": query, "format": "json"}).encode()
    request = urllib.request.Request(URL, data=body, headers={"User-Agent": AGENT,
                                                              "Accept": "application/sparql-results+json"})
    wait = 10
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return json.load(response)["results"]["bindings"]
        except Exception as error:  # a busy query service: wait and try again
            if attempt == 4:
                raise
            print(f"  retrying in {wait}s ({error})", file=sys.stderr)
            time.sleep(wait)
            wait *= 2
    return []


def value(row: dict, key: str) -> str:
    text = (row.get(key) or {}).get("value", "")
    return text[len(ENTITY):] if text.startswith(ENTITY) else text


def text_ok(text: str) -> bool:
    return 0 < len(text) <= MAX_TEXT and text.isprintable() and not QID_RE.match(text)


def main() -> int:
    with open(OSM, encoding="utf-8") as f:
        stations = json.load(f)["stations"]
    code_of: dict[str, str] = {}
    for code, entry in stations.items():
        qid = (entry.get("about") or {}).get("wikidata")
        if qid and qid not in code_of:
            code_of[qid] = code
    items = sorted(code_of)
    print(f"Asking Wikidata about {len(items)} stations, {BATCH} at a time")

    rows: dict[str, list[dict]] = defaultdict(list)
    for start in range(0, len(items), BATCH):
        for row in ask(items[start:start + BATCH]):
            rows[value(row, "s")].append(row)
        print(f"  {min(start + BATCH, len(items))} of {len(items)}")
        time.sleep(PAUSE_SECONDS)

    out: dict[str, dict] = {}
    disagree = 0
    for qid, found in rows.items():
        code = code_of.get(qid)
        if not code:
            continue
        own_codes = {value(r, "code").upper() for r in found if value(r, "code")}
        if own_codes and code not in own_codes:
            disagree += 1
            continue
        state_names = {"india"}
        districts = sorted({value(r, "admLabel") for r in found
                            if value(r, "isDistrict") == "true" and text_ok(value(r, "admLabel"))})
        places = sorted({value(r, "admLabel") for r in found
                         if value(r, "adm") and text_ok(value(r, "admLabel"))
                         and value(r, "admLabel").lower() not in state_names})
        divisions = sorted({value(r, "opLabel")[:-len(" railway division")] for r in found
                            if value(r, "opLabel").endswith(" railway division")
                            and text_ok(value(r, "opLabel")[:-len(" railway division")])})
        lines = sorted({value(r, "lineLabel") for r in found if value(r, "line") and text_ok(value(r, "lineLabel"))})
        nexts: set[str] = set()
        for r in found:
            adj = value(r, "adj")
            if not adj:
                continue
            other = value(r, "adjCode").upper() or code_of.get(adj, "")
            if CODE_RE.match(other) and other != code and other in stations:
                nexts.add(other)
        years = sorted({int(value(r, "opened")[:4]) for r in found
                        if value(r, "opened")[:4].isdigit() and int(value(r, "precision") or 0) >= 9})
        entry: dict = {}
        if districts or places:
            entry["district" if districts else "place"] = (districts or places)[0]
        if len(divisions) == 1:
            entry["division"] = divisions[0]
        if lines:
            entry["lines"] = lines[:MAX_LINES]
        if nexts:
            entry["next"] = sorted(nexts)[:MAX_NEXT]
        if len(years) == 1 and 1850 <= years[0] <= date.today().year:
            entry["opened"] = years[0]
        if entry:
            entry["wikidata"] = qid
            out[code] = entry

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"checkedOn": date.today().isoformat(), "stations": dict(sorted(out.items()))},
                  f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"{len(out)} stations with Wikidata facts; {disagree} skipped because Wikidata gives another code")
    return 0


if __name__ == "__main__":
    sys.exit(main())
