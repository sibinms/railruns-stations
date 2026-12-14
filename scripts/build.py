"""Check every file and build dist/stations.json, the one file the RailRuns server reads.

    python scripts/build.py           check, then build dist/stations.json and dist/index.html (a readable summary)
    python scripts/build.py --check   check only (what runs on every pull request)

Inputs
- helplines.json         numbers that work at every station, each with a source
- generated/osm.json     machine-made from OpenStreetMap and the datameet list (scripts/from_osm.py)
- generated/railtel_wifi.json  stations with RailTel's RailWire Wi-Fi (scripts/from_railtel.py)
- generated/atlas.json   names and positions from the Indian Railway Atlas for stations OpenStreetMap
                         doesn't have (scripts/from_atlas.py)
- generated/wikidata.json  district, division, lines, next stations and opening year from Wikidata
                         (scripts/from_wikidata.py)
- facts/<CODE>.json      facts people add by hand, each with a source and the date it was checked

A hand-added fact wins over a generated one of the same kind, and `remove` takes out a generated
fact that is wrong. The built file leaves out sources and notes: the server needs only the facts.
Exits with 1 and lists every problem if anything is wrong, so a bad pull request can't be merged.
"""

from __future__ import annotations

import glob
import html
import json
import os
import re
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from from_osm import LOCAL_LANGUAGE, STATES, ZONES  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORMAT = 1

# Keep in step with backend/railruns_api/station_facts.py in the RailRuns repository.
FACILITY_KINDS = {
    "wifi", "wheelchair", "accessibleToilet", "lift", "escalator", "batteryCar",
    "waitingRoom", "acWaitingRoom", "lounge", "retiringRoom", "cloakRoom",
    "toilets", "drinkingWater", "food", "atm", "pharmacy",
    "ticketCounter", "enquiry", "parking", "taxi",
}
NEARBY_KINDS = {"food", "atm", "pharmacy", "hospital", "police", "toilets", "drinkingWater",
                "parking", "taxi", "bus", "hotel"}
CONTACT_KINDS = {"station", "stationMaster", "rpf", "grp"}
HELPLINE_KINDS = {"railwayHelpline", "emergency"}

CODE_RE = re.compile(r"^[A-Z0-9]{1,6}$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9 \-]{1,20}[0-9]$")
SOURCE_RE = re.compile(r"^(https://\S{4,300}|seen at the station)$")
MAX_TEXT = 80


class Problems(list):
    def add(self, where: str, message: str) -> None:
        self.append(f"{where}: {message}")


def read(path: str, problems: Problems):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as error:
        problems.add(os.path.relpath(path, ROOT), f"can't be read ({error})")
        return None


def checked_date(value, where: str, problems: Problems) -> date | None:
    try:
        day = date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        day = None
    if day is None:
        problems.add(where, "checkedOn must be a date like 2026-12-07")
    elif day > date.today():
        problems.add(where, "checkedOn is in the future")
    return day


def sourced(item: dict, where: str, problems: Problems) -> date | None:
    """Every hand-added fact says where it comes from and when it was checked."""
    if not isinstance(item.get("source"), str) or not SOURCE_RE.match(item["source"]):
        problems.add(where, 'source must be an https:// link or "seen at the station"')
    return checked_date(item.get("checkedOn"), where, problems)


def phone_ok(number) -> bool:
    return isinstance(number, str) and bool(PHONE_RE.match(number)) and 3 <= sum(c.isdigit() for c in number) <= 15


def text_ok(value) -> bool:
    return isinstance(value, str) and 0 < len(value.strip()) <= MAX_TEXT and value.isprintable()


def check_helplines(problems: Problems) -> list[dict]:
    doc = read(os.path.join(ROOT, "helplines.json"), problems)
    out = []
    for i, item in enumerate((doc or {}).get("helplines") or []):
        where = f"helplines.json #{i + 1}"
        if item.get("kind") not in HELPLINE_KINDS:
            problems.add(where, f"kind must be one of {sorted(HELPLINE_KINDS)}")
        if not phone_ok(item.get("number")):
            problems.add(where, "number must be digits, spaces or hyphens")
        sourced(item, where, problems)
        out.append({"kind": item.get("kind"), "number": item.get("number")})
    if not out:
        problems.add("helplines.json", "needs at least one helpline")
    return out


def check_fact_file(path: str, problems: Problems) -> dict | None:
    name = os.path.relpath(path, ROOT)
    doc = read(path, problems)
    if not isinstance(doc, dict):
        return None
    code = os.path.splitext(os.path.basename(path))[0]
    if not CODE_RE.match(code) or doc.get("code") != code:
        problems.add(name, 'the file name and "code" must be the same station code in capitals')
    unknown = set(doc) - {"code", "name", "facilities", "contacts", "remove", "notes"}
    if unknown:
        problems.add(name, f"unknown fields {sorted(unknown)}")
    if "name" in doc and not text_ok(doc["name"]):
        problems.add(name, "name must be short plain text")
    for i, item in enumerate(doc.get("facilities") or []):
        where = f"{name} facilities #{i + 1}"
        if not isinstance(item, dict) or item.get("kind") not in FACILITY_KINDS:
            problems.add(where, f"kind must be one of {sorted(FACILITY_KINDS)}")
            continue
        if "where" in item and not text_ok(item["where"]):
            problems.add(where, "where must be short plain text, like \"Platform 1\"")
        sourced(item, where, problems)
    for i, item in enumerate(doc.get("contacts") or []):
        where = f"{name} contacts #{i + 1}"
        if not isinstance(item, dict) or item.get("kind") not in CONTACT_KINDS:
            problems.add(where, f"kind must be one of {sorted(CONTACT_KINDS)}")
            continue
        if not phone_ok(item.get("number")):
            problems.add(where, "number must be an official number: digits, spaces or hyphens")
        sourced(item, where, problems)
    for kind in doc.get("remove") or []:
        if kind not in FACILITY_KINDS | NEARBY_KINDS:
            problems.add(name, f"remove: unknown kind {kind!r}")
    return doc


def with_atlas(generated: dict, atlas: dict) -> dict:
    """Add the atlas's stations, and its positions where this list has none or only datameet's."""
    out = dict(generated)
    for code, item in (atlas.get("stations") or {}).items():
        base = dict(out.get(code) or {"name": item["name"]})
        if "openStreetMap" in (base.get("credits") or []) and base.get("location"):
            continue  # OpenStreetMap's position stands; a disagreement is listed under toCheck
        base["location"] = item["location"]
        base["credits"] = sorted(set(base.get("credits") or []) | {"indianRailwayAtlas"})
        out[code] = base
    return out


def check_atlas(atlas: dict, problems: Problems) -> None:
    where = "generated/atlas.json"
    checked_date(atlas.get("checkedOn"), where, problems)
    for code, item in (atlas.get("stations") or {}).items():
        location = item.get("location") or {}
        if not CODE_RE.match(code):
            problems.add(where, f"bad station code {code!r}")
        if not (isinstance(item.get("name"), str) and 0 < len(item["name"]) <= MAX_TEXT):
            problems.add(where, f"{code}: bad name")
        if not (6 <= location.get("latitude", 0) <= 37.5 and 68 <= location.get("longitude", 0) <= 97.5):
            problems.add(where, f"{code}: position outside India")


QID_RE = re.compile(r"^Q[1-9][0-9]{0,9}$")


def check_about(where: str, info: dict, known: set[str], problems: Problems) -> None:
    """The "about" facts of one station: where it is, its zone and division, its lines and neighbours."""
    for key in info:
        if key not in {"state", "zone", "localName", "wikidata", "district", "place", "division", "lines", "next",
                       "opened"}:
            problems.add(where, f"unknown about field {key!r}")
    if "state" in info and info["state"] not in STATES:
        problems.add(where, f"unknown state {info['state']!r}")
    if "zone" in info and info["zone"] not in ZONES:
        problems.add(where, f"unknown zone {info['zone']!r}")
    local = info.get("localName")
    # Indian scripts use zero-width joiners inside words, which isprintable() rejects.
    if local is not None and not (isinstance(local, dict) and local.get("language") in set(LOCAL_LANGUAGE.values())
                                  and text_ok(str(local.get("name") or "").replace("\u200c", "").replace("\u200d", ""))):
        problems.add(where, "localName needs a known language and a short name")
    if "wikidata" in info and not (isinstance(info["wikidata"], str) and QID_RE.match(info["wikidata"])):
        problems.add(where, "wikidata must be an item id like Q2723139")
    for key in ("district", "place", "division"):
        if key in info and not text_ok(info[key]):
            problems.add(where, f"{key} must be short plain text")
    if "lines" in info and not (isinstance(info["lines"], list) and all(text_ok(x) for x in info["lines"])):
        problems.add(where, "lines must be a list of short names")
    if "next" in info and not (isinstance(info["next"], list) and all(c in known for c in info["next"])):
        problems.add(where, "next must list known station codes")
    if "opened" in info and not (isinstance(info["opened"], int) and 1850 <= info["opened"] <= date.today().year):
        problems.add(where, "opened must be a year")


def about(base: dict, wiki: dict) -> dict:
    """OpenStreetMap says where it is, its zone and own-script name; Wikidata adds the rest."""
    out = {k: v for k, v in (base.get("about") or {}).items()}
    for key in ("district", "place", "division", "lines", "next", "opened"):
        if key in wiki:
            out[key] = wiki[key]
    if "district" in out:
        out.pop("place", None)
    if wiki.get("wikidata"):
        out.setdefault("wikidata", wiki["wikidata"])
    return out


def merge(generated: dict, facts: dict[str, dict], extracted: str, wifi: dict | None = None,
          wikidata: dict | None = None) -> dict:
    wifi = wifi or {}
    wiki_stations = (wikidata or {}).get("stations") or {}
    wifi_codes, wifi_day = set(wifi.get("stations") or []), wifi.get("checkedOn")
    stations: dict[str, dict] = {}
    for code in sorted(set(generated) | set(facts)):
        base = generated.get(code) or {}
        fact = facts.get(code) or {}
        remove = set(fact.get("remove") or [])
        facilities = {f["kind"]: {k: v for k, v in f.items() if k in ("kind", "where")}
                      for f in base.get("facilities", []) if f["kind"] not in remove}
        # OSM facts carry the day their state was downloaded; a station known only from datameet has no OSM facts.
        dates = [base["extractedOn"]] if base.get("extractedOn") else []
        if code in wifi_codes and "wifi" not in remove:
            facilities.setdefault("wifi", {"kind": "wifi"})
            dates.append(wifi_day)
        for item in fact.get("facilities") or []:
            facilities[item["kind"]] = {k: v for k, v in item.items() if k in ("kind", "where")}
            dates.append(item["checkedOn"])
        contacts = list(base.get("contacts", []))
        for item in fact.get("contacts") or []:
            contacts = [c for c in contacts if not (c["kind"] == item["kind"] and c["number"] == item["number"])]
            contacts.append({"kind": item["kind"], "number": item["number"]})
            dates.append(item["checkedOn"])
        nearby = [n for n in base.get("nearby", []) if n["kind"] not in remove]
        entry: dict = {"name": fact.get("name") or base.get("name") or code}
        if base.get("location"):
            entry["location"] = base["location"]
        entry["facilities"] = sorted(facilities.values(), key=lambda f: f["kind"])
        entry["nearby"] = nearby
        entry["contacts"] = contacts
        if entry["facilities"] or entry["nearby"] or entry["contacts"]:
            entry["checkedOn"] = max(dates) if dates else extracted
        if base.get("credits"):
            entry["credits"] = base["credits"]
        if info := about(base, wiki_stations.get(code) or {}):
            entry["about"] = info
        stations[code] = entry
    return stations


LABELS = {
    "wifi": "Wi-Fi", "wheelchair": "Wheelchair", "accessibleToilet": "Accessible toilet", "lift": "Lift",
    "escalator": "Escalator", "batteryCar": "Battery car", "waitingRoom": "Waiting room",
    "acWaitingRoom": "AC waiting room", "lounge": "Lounge", "retiringRoom": "Retiring room",
    "cloakRoom": "Cloak room", "toilets": "Toilets", "drinkingWater": "Drinking water", "food": "Food",
    "atm": "ATM", "pharmacy": "Pharmacy", "ticketCounter": "Ticket counter", "enquiry": "Enquiry",
    "parking": "Parking", "taxi": "Taxi", "hospital": "Hospital", "police": "Police", "bus": "Bus",
    "hotel": "Hotel", "station": "Station", "stationMaster": "Station master", "rpf": "RPF post",
    "grp": "Railway police (GRP)",
}
REPO = "https://github.com/sibinms/railruns-stations"


def page(built: dict, wifi: dict) -> str:
    """dist/index.html: what the file holds, where it comes from and how to help, readable by anyone."""
    stations = built["stations"]

    def count(field: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for s in stations.values():
            for kind in {item["kind"] for item in s.get(field) or []}:
                out[kind] = out.get(kind, 0) + 1
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    def rows(counts: dict[str, int]) -> str:
        if not counts:
            return '<tr><td colspan="2">None yet</td></tr>'
        return "".join(f"<tr><td>{html.escape(LABELS.get(k, k))}</td><td>{n:,}</td></tr>" for k, n in counts.items())

    total = len(stations)
    with_any = sum(1 for s in stations.values() if s.get("facilities") or s.get("nearby") or s.get("contacts"))
    unmatched = sum(len(v) for v in (wifi.get("unmatched") or {}).values())
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RailRuns station facts: open data on Indian railway stations</title>
<meta name="description" content="Open facts about {len(stations):,} Indian railway stations: facilities, what's a short walk away and phone numbers. Free to reuse under the ODbL, from the makers of the RailRuns train app.">
<link rel="canonical" href="https://railruns.org/">
<meta property="og:title" content="RailRuns station facts">
<meta property="og:url" content="https://railruns.org/">
<meta property="og:site_name" content="RailRuns">
<style>
:root {{ color-scheme: light dark; --ink: #1a1d1a; --soft: #5b625b; --line: #dfe3df; --bg: #fff; --accent: #0b6b3a; }}
@media (prefers-color-scheme: dark) {{ :root {{ --ink: #e8ebe8; --soft: #a3aba3; --line: #2e332e; --bg: #111411; --accent: #6fd49b; }} }}
body {{ margin: 0; background: var(--bg); color: var(--ink); font: 16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }}
main {{ max-width: 46rem; margin: 0 auto; padding: 2rem 1.25rem 4rem; }}
h1 {{ font-size: 1.8rem; margin: 0 0 .25rem; }} h2 {{ font-size: 1.2rem; margin: 2.2rem 0 .6rem; }}
p, li {{ color: var(--soft); }} a {{ color: var(--accent); }}
.big {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr)); gap: .75rem; margin: 1.5rem 0; }}
.big div {{ border: 1px solid var(--line); border-radius: 12px; padding: .9rem 1rem; }}
.big b {{ display: block; font-size: 1.6rem; color: var(--ink); }} .big span {{ color: var(--soft); font-size: .9rem; }}
table {{ width: 100%; border-collapse: collapse; }} td {{ padding: .4rem 0; border-bottom: 1px solid var(--line); }}
td + td {{ text-align: right; font-variant-numeric: tabular-nums; }}
.cols {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(13rem, 1fr)); gap: 0 2rem; }}
form {{ display: flex; gap: .5rem; }} input {{ flex: 1; font: inherit; padding: .55rem .7rem; border: 1px solid var(--line);
  border-radius: 10px; background: transparent; color: var(--ink); text-transform: uppercase; }}
button {{ font: inherit; padding: .55rem 1rem; border: 0; border-radius: 10px; background: var(--accent); color: var(--bg); }}
#found {{ margin-top: 1rem; }} #found ul {{ padding-left: 1.2rem; }}
</style>
</head>
<body>
<main>
<h1>RailRuns station facts</h1>
<p>Open facts about every Indian railway station: what's at the station, what's a short walk away and the numbers to call.
Free to use under the <a href="{REPO}/blob/main/LICENSE">ODbL</a>. Updated {html.escape(built["builtOn"])}.
Not an official Indian Railways source.</p>
<p>Made by <a href="https://railruns.com/">RailRuns</a>, the free train app for live running status, platforms and
coach position. Station pages: <a href="https://railruns.com/stations/">railruns.com/stations</a>.</p>

<div class="big">
<div><b>{total:,}</b><span>stations</span></div>
<div><b>{with_any:,}</b><span>with at least one fact</span></div>
<div><b>{total - with_any:,}</b><span>with a name and position only</span></div>
</div>

<h2>Look up a station</h2>
<form id="look"><label for="code" hidden>Station code</label>
<input id="code" placeholder="Station code, like NDLS" autocomplete="off" maxlength="6"><button>Show</button></form>
<div id="found"></div>

<h2>How many stations have each fact</h2>
<div class="cols">
<div><p>At the station</p><table>{rows(count("facilities"))}</table></div>
<div><p>Within 300 m</p><table>{rows(count("nearby"))}</table><p>Station phone numbers</p><table>{rows(count("contacts"))}</table></div>
</div>
<p>A missing fact means nobody has added it yet, not that the station doesn't have it.</p>

<h2>Where the facts come from</h2>
<ul>
<li><a href="https://www.openstreetmap.org/">OpenStreetMap</a> (© OpenStreetMap contributors): stations and the places mapped around them.</li>
<li><a href="https://github.com/datameet/railways">datameet's station list</a>: names and positions OpenStreetMap doesn't have yet.</li>
<li><a href="https://indianrailways.gov.in/map/map/index.html">Indian Railway Atlas</a>, Ministry of Railways:
names and positions of stations OpenStreetMap doesn't have yet.</li>
<li><a href="https://www.wikidata.org/">Wikidata</a> (CC0): the district, railway division, lines,
next stations and opening year of stations OpenStreetMap links to it.</li>
<li><a href="https://www.railtel.in/key-projects/station-wi-fi-project.html">RailTel's list of stations with Wi-Fi</a>.
{unmatched:,} names on it still need matching to a station code.</li>
<li>People who saw it at the station or found it on an official railway page.</li>
</ul>

<h2>Help fill it in</h2>
<p><a href="{REPO}/issues/new?template=suggest.yml">Suggest a fact for a station</a> (needs a free GitHub account), or
<a href="{REPO}/blob/main/CONTRIBUTING.md">add it yourself</a>. The whole file: <a href="stations.json">stations.json</a>.</p>
</main>
<script>
const labels = {json.dumps(LABELS)};
let data;
document.getElementById("look").addEventListener("submit", async (e) => {{
  e.preventDefault();
  const out = document.getElementById("found");
  const code = document.getElementById("code").value.trim().toUpperCase();
  if (!code) return;
  out.textContent = "Looking…";
  try {{ data = data || await (await fetch("stations.json")).json(); }}
  catch {{ out.textContent = "Couldn't load the list. Try again."; return; }}
  const s = data.stations[code];
  out.replaceChildren();
  const h = document.createElement("p");
  if (!s) {{ h.textContent = "No station with the code " + code + "."; out.append(h); return; }}
  h.innerHTML = "<b></b>"; h.firstChild.textContent = s.name + " (" + code + ")"; out.append(h);
  const parts = [["At the station", (s.facilities || []).map(f => labels[f.kind] + (f.where ? ", " + f.where : ""))],
                 ["Within 300 m", (s.nearby || []).map(f => labels[f.kind] + (f.distanceMeters ? ", " + f.distanceMeters + " m" : ""))],
                 ["Phone", (s.contacts || []).map(f => labels[f.kind] + ": " + f.number)]];
  let any = false;
  for (const [title, items] of parts) {{
    if (!items.length) continue;
    any = true;
    const t = document.createElement("p"); t.textContent = title;
    const ul = document.createElement("ul");
    for (const i of items) {{ const li = document.createElement("li"); li.textContent = i; ul.append(li); }}
    out.append(t, ul);
  }}
  if (!any) {{ const p = document.createElement("p"); p.textContent = "Nothing added for this station yet."; out.append(p); }}
}});
</script>
</body>
</html>
"""


def main() -> int:
    check_only = "--check" in sys.argv
    problems = Problems()
    helplines = check_helplines(problems)
    facts: dict[str, dict] = {}
    for path in sorted(glob.glob(os.path.join(ROOT, "facts", "*.json"))):
        doc = check_fact_file(path, problems)
        if doc is not None:
            facts[os.path.splitext(os.path.basename(path))[0]] = doc
    generated_doc = read(os.path.join(ROOT, "generated", "osm.json"), problems) or {}
    generated = generated_doc.get("stations") or {}
    for code in generated:
        if not CODE_RE.match(code):
            problems.add("generated/osm.json", f"bad station code {code!r}")

    atlas_path = os.path.join(ROOT, "generated", "atlas.json")
    atlas = read(atlas_path, problems) if os.path.exists(atlas_path) else {}
    if atlas:
        check_atlas(atlas, problems)
    generated = with_atlas(generated, atlas or {})

    wifi_path = os.path.join(ROOT, "generated", "railtel_wifi.json")
    wifi = read(wifi_path, problems) if os.path.exists(wifi_path) else {}
    if wifi:
        checked_date(wifi.get("checkedOn"), "generated/railtel_wifi.json", problems)
        for code in wifi.get("stations") or []:
            if code not in generated:
                problems.add("generated/railtel_wifi.json", f"unknown station code {code!r}")

    wikidata_path = os.path.join(ROOT, "generated", "wikidata.json")
    wikidata = read(wikidata_path, problems) if os.path.exists(wikidata_path) else {}
    if wikidata:
        checked_date(wikidata.get("checkedOn"), "generated/wikidata.json", problems)
    for code, base in generated.items():
        info = about(base, ((wikidata or {}).get("stations") or {}).get(code) or {})
        if info:
            check_about(f"{code} about", info, set(generated), problems)

    if problems:
        print(f"{len(problems)} problem(s):", file=sys.stderr)
        for line in problems:
            print("  " + line, file=sys.stderr)
        return 1
    if check_only:
        print(f"OK: {len(facts)} fact file(s), {len(generated)} generated stations, {len(helplines)} helplines")
        return 0

    extracted = generated_doc.get("extractedOn") or date.today().isoformat()
    built = {"format": FORMAT, "builtOn": date.today().isoformat(), "helplines": helplines,
             "stations": merge(generated, facts, extracted, wifi, wikidata)}
    os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
    out = os.path.join(ROOT, "dist", "stations.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(built, f, ensure_ascii=False, separators=(",", ":"))
    size = os.path.getsize(out)
    print(f"Built dist/stations.json: {len(built['stations'])} stations, {size / 1e6:.1f} MB")
    with open(os.path.join(ROOT, "dist", "index.html"), "w", encoding="utf-8") as f:
        f.write(page(built, wifi or {}))
    print("Built dist/index.html")
    return 0


if __name__ == "__main__":
    sys.exit(main())
