# Adding or fixing a station fact

Thank you. Every fact needs a source, so travellers can trust it.

## The rules

- **Only facts you can point to:** an official railway page, notice or document (`https://…`), or
  something you saw yourself at the station (`"seen at the station"`).
- **Only official phone numbers.** Never a person's own mobile number, even a staff member's.
- **No copying from other apps or websites** that aren't official sources.
- **Say when you checked:** `checkedOn` is the date you saw the source or the station.
- Something on the map near a station (a pharmacy, a taxi stand) is best added to
  [OpenStreetMap](https://www.openstreetmap.org); it reaches this file at the next extract.

## Where to look

Each railway zone's own website (`<zone>.indianrailways.gov.in`) has published lists, division by division:
station phone numbers ("way stations telephone numbers", "BSNL & railway phones at stations"), retiring rooms
and their tariffs, and facilities for Divyangjan (wheelchairs, lifts, ramps, battery cars). They are official, so
they can be used, but they are scattered, often years old, and many moved when the zones' websites were rebuilt in
2026. Check the date on the page and use the newest one you can find.

## The easy way

[Suggest a station fact](https://github.com/sibinms/railruns-stations/issues/new?template=suggest.yml): a short form,
no coding. Someone checks it and adds it.

## How (pull request)

Add or edit `facts/<CODE>.json` (the station code in capitals, `KTYM.json`):

```json
{
  "code": "KTYM",
  "facilities": [
    {"kind": "retiringRoom", "where": "Main building", "source": "seen at the station", "checkedOn": "2026-12-07"},
    {"kind": "lift", "where": "Platforms 1 and 2", "source": "https://sr.indianrailways.gov.in/…", "checkedOn": "2026-12-07"}
  ],
  "contacts": [
    {"kind": "station", "number": "0481 2560000", "source": "https://sr.indianrailways.gov.in/…", "checkedOn": "2026-12-07"}
  ],
  "remove": ["wifi"],
  "notes": "Wi-Fi removed: the station's own notice says it was withdrawn in 2026."
}
```

- `facilities` and `contacts` add to what OpenStreetMap gives; a facility of the same kind replaces it.
- `remove` takes out a wrong fact that came from OpenStreetMap (better still, fix it in OpenStreetMap).
- `notes` is for reviewers and is not published.

Kinds are listed in the [README](README.md). Run `python scripts/build.py --check` before opening a pull
request; the same check runs on every pull request.
