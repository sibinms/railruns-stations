"""Check every file and build dist/stations.json, the one file the RailRuns server reads.

    python scripts/build.py           check, then build dist/stations.json
    python scripts/build.py --check   check only (what runs on every pull request)

Inputs
- helplines.json         numbers that work at every station, each with a source
- generated/osm.json     machine-made from OpenStreetMap and the datameet list (scripts/from_osm.py)
- generated/railtel_wifi.json  stations with RailTel's RailWire Wi-Fi (scripts/from_railtel.py)
- facts/<CODE>.json      facts people add by hand, each with a source and the date it was checked

A hand-added fact wins over a generated one of the same kind, and `remove` takes out a generated
fact that is wrong. The built file leaves out sources and notes: the server needs only the facts.
Exits with 1 and lists every problem if anything is wrong, so a bad pull request can't be merged.
"""

from __future__ import annotations

import glob
import json
import os
import re
import sys
from datetime import date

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


def merge(generated: dict, facts: dict[str, dict], extracted: str, wifi: dict | None = None) -> dict:
    wifi = wifi or {}
    wifi_codes, wifi_day = set(wifi.get("stations") or []), wifi.get("checkedOn")
    stations: dict[str, dict] = {}
    for code in sorted(set(generated) | set(facts)):
        base = generated.get(code) or {}
        fact = facts.get(code) or {}
        remove = set(fact.get("remove") or [])
        facilities = {f["kind"]: {k: v for k, v in f.items() if k in ("kind", "where")}
                      for f in base.get("facilities", []) if f["kind"] not in remove}
        dates = [extracted] if base else []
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
        stations[code] = entry
    return stations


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

    wifi_path = os.path.join(ROOT, "generated", "railtel_wifi.json")
    wifi = read(wifi_path, problems) if os.path.exists(wifi_path) else {}
    if wifi:
        checked_date(wifi.get("checkedOn"), "generated/railtel_wifi.json", problems)
        for code in wifi.get("stations") or []:
            if code not in generated:
                problems.add("generated/railtel_wifi.json", f"unknown station code {code!r}")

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
             "stations": merge(generated, facts, extracted, wifi)}
    os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
    out = os.path.join(ROOT, "dist", "stations.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(built, f, ensure_ascii=False, separators=(",", ":"))
    size = os.path.getsize(out)
    print(f"Built dist/stations.json: {len(built['stations'])} stations, {size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
