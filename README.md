# RailRuns station facts

Open facts about every Indian railway station: what's at the station, what's a short walk away,
and the numbers to call. Free to use under the [ODbL](LICENSE). Anyone can improve it.

This is not an official Indian Railways source and is not affiliated with Indian Railways or IRCTC.
Facts can be out of date; check important things at the station.

## What's in it

For each station code (`KTYM`):

| Field | What it is | Example |
|---|---|---|
| `name`, `location` | The station's name and map position | Kottayam, 9.5945 / 76.5323 |
| `facilities` | Things at the station, with where when known | `{"kind": "lift", "where": "Platform 1"}` |
| `nearby` | The nearest of each kind of place within 300 m | `{"kind": "atm", "distanceMeters": 80}` |
| `contacts` | The station's own official numbers | `{"kind": "station", "number": "0481 2560000"}` |
| `about` | Where it is and how it fits in the network, when known: `state` (a code such as `KL`), `zone` (such as `SR`), `localName` (its name in the state's main language), `district` (or `place`, when only the town is known), `division`, `lines`, `next` (the next station codes along its lines), `opened` (a year) and `wikidata` (its Wikidata item) | `{"state": "KL", "zone": "SR", "division": "Thiruvananthapuram", "next": ["AMLR", "MGK", "TCR"]}` |

Plus `helplines.json`: numbers that work at every station (139, the railway's helpline for security,
medical help and complaints, and 112, India's emergency number).

Kinds:
- facilities: `wifi`, `wheelchair`, `accessibleToilet`, `lift`, `escalator`, `batteryCar`, `waitingRoom`, `acWaitingRoom`,
  `lounge`, `retiringRoom`, `cloakRoom`, `toilets`, `drinkingWater`, `food`, `atm`, `pharmacy`, `ticketCounter`,
  `enquiry`, `parking`, `taxi`
- nearby: `food`, `atm`, `pharmacy`, `hospital`, `police`, `toilets`, `drinkingWater`, `parking`, `taxi`, `bus`, `hotel`
- contacts: `station`, `stationMaster`, `rpf` (Railway Protection Force post), `grp` (Government Railway Police)

## Where the facts come from

1. **OpenStreetMap** (© OpenStreetMap contributors, ODbL): every station mapped with its code, and the
   places mapped around it. `scripts/fetch_osm.py` extracts it state by state; `scripts/from_osm.py` turns it
   into `generated/osm.json`. Improving OpenStreetMap near a station improves this file at the next extract.
2. **datameet's station list** (CC0): names and positions for stations OpenStreetMap doesn't have yet.
3. **The Indian Railway Atlas** ([indianrailways.gov.in](https://indianrailways.gov.in/map/map/index.html)), Ministry of
   Railways: names and positions for passenger stations and halts OpenStreetMap doesn't have, and positions where the
   only one was datameet's and it was 2 km or more off. `scripts/from_atlas.py` turns the atlas's map-picture spots
   into latitude and longitude by fitting them to stations OpenStreetMap has (typically within 200 m), and leaves out
   sidings, freight-only stations, stations in neighbouring countries and names that don't agree. Where it and
   OpenStreetMap disagree, OpenStreetMap is kept and the station is listed under `toCheck` in `generated/atlas.json`.
   Reproduced under the Ministry's [copyright policy](https://indianrailways.gov.in/footer/copyright-policy); stations
   that use it carry the credit `indianRailwayAtlas`.
4. **Wikidata** (CC0): the district, railway division, lines, next stations and opening year of each station
   OpenStreetMap links to a Wikidata item. `scripts/from_wikidata.py` asks for them a few hundred at a time and
   skips an item whose own station code disagrees with OpenStreetMap's; the state, zone and own-script name come
   from OpenStreetMap itself.
5. **RailTel's list of stations with RailWire Wi-Fi**
   ([railtel.in](https://www.railtel.in/key-projects/station-wi-fi-project.html)), the railway's own telecom company.
   The page gives names by state; `scripts/from_railtel.py` matches each to a code in the same state (allowing for
   spelling differences such as "Narsaraopet" and "Narasaraopet") and keeps only single, clear matches. Names it couldn't match are listed under `unmatched` in `generated/railtel_wifi.json`:
   adding one by hand (a `wifi` fact with that page as its source) is an easy first contribution.
6. **People**: `facts/<CODE>.json`, one file per station, each fact with an official source or
   "seen at the station", and the date it was checked. See [CONTRIBUTING.md](CONTRIBUTING.md).

Coverage depends on what has been mapped or added: many stations have a name and position only.
A missing fact means "nobody has added it yet", never "the station doesn't have it".

## Building

```
python scripts/fetch_osm.py      # slow and polite: one state at a time, from the public Overpass API
python scripts/from_osm.py       # .cache/osm -> generated/osm.json
python scripts/from_atlas.py --fetch && python scripts/from_atlas.py       # -> generated/atlas.json
python scripts/from_railtel.py --fetch && python scripts/from_railtel.py   # -> generated/railtel_wifi.json
python scripts/from_wikidata.py  # generated/osm.json -> generated/wikidata.json (slow and polite, batched)
python scripts/build.py          # check everything, then write dist/stations.json and dist/index.html
python scripts/build.py --check  # check only (runs on every pull request)
```

Every change merged into `main` is built and published on GitHub Pages as `stations.json`, with a readable
summary and station lookup at https://railruns.org/ (the file itself: https://railruns.org/stations.json).
The RailRuns server reads that file (its `STATION_FACTS_URL` setting) every few hours and keeps
its own copy, so it never depends on this repository being reachable.
