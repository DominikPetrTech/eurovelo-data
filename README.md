# EuroVelo Nav by NEXIS Rail – data

Route bundles and closures for the EuroVelo Nav app (nexisrail.cz/eurovelo).
GitHub Pages serves this repo; the app loads `data/routes.json`, `data/<route>.json`
and `closures/<route>.json` from here and falls back to the copy it ships with.

## What updates itself

| what | how | when |
|---|---|---|
| Czech closures | `tools/update_closures.py` reads the official JSDI feed (dopravniinfo.cz, all 14 regions) | every Monday, GitHub Actions |
| OSM construction / night closures | same script, Overpass scan along every route (max 105 min per run; resumes next week where it stopped, see `closures/osm-scan.json`) | every Monday |
| hand-checked closures (abroad, mapy.com, riders) | `closures/manual.json`, edited by the weekly Claude task | weekly |
| new routes | `routes.yml` queue → `tools/build_routes.py` builds from OpenStreetMap relations | one per week |

A push that changes `closures/manual.json`, `closures/jsdi-overrides.json`, `routes.yml` or `data/`
re-runs the update straight away (without the slow OSM scan).
`closures/report.md` is the latest run's summary.

## Closure rules
- A line closure counts for a route only when the route runs along it for at least
  min(150 m, 60 % of its length); a road it merely crosses doesn't count.
- JSDI: full closures (`úplná uzavírka`, `uzavřeno`, …) become *closures* (the app detours);
  partial ones, roadworks and anything lasting over 2 years become *cautions*; lorry/weight/height
  rules are skipped. `closures/jsdi-overrides.json` gives better wording and signed-detour waypoints by JSDI id.
- OSM items are always *cautions* (tags can be stale).
- `via` = waypoints of a signed detour, in route order; the app rides them first.

Data: © OpenStreetMap contributors (ODbL); EuroVelo GPX © ECF/EuroVelo (ODbL); JSDI © ŘSD ČR.

## Weekly sanity check
`tools/check.mjs` (runs in the workflow after the closures update) loads every route with the app's own
planner (`app-source/`, a copy of the app as deployed) and the public Valhalla router, and writes
`closures/checks.md` / `checks.json`: route gaps, zigzags, a line that doubles back, expired or reversed dates,
duplicate closures, and for every active closure whether the detour was found, how long it is, and whether it
runs through another closure. It also plans random trips (`CHECK_TRIPS` per route, default 8; half near
active closures, both directions, starts 100–1000 m off the route, every third one on foot) and flags
"there and back" (retracing, U-turns over 150°) and planned detour/approach/exit/link spans that run on a
closure. Findings on `ev` spans are low (route data); on planner spans high. The weekly Claude task reads it and fixes what it can.

`app-source/` is the app's source (what is uploaded to nexisrail.cz/eurovelo) kept here as a backup and for the checks.

## Official EuroVelo GPX updates

`tools/gpx_routes.py --check` (every Action run) downloads the official GPX of each `source: gpx` route from
EuroVelo.com (`/route/get-gpx/<gpx_id>`, ODbL) and compares its tracks with last week's: added, removed or redrawn
tracks are listed in `closures/gpx-check.md` and stay "pending" in `closures/gpx-status.json` until the route is
rebuilt. The same report compares the app line with the official tracks (for information: variants and our own gap
patches show up there). Nothing in the app changes by itself: setting `status: build` on a `source: gpx` entry makes
`tools/build_routes.py` rebuild it from the official GPX (tracks joined across ferries up to 300 km, same start as
the old bundle). A rebuild drops hand-made gap patches (e.g. EV9 Trieste, Mikulovice), so the weekly review asks
Dominik first.

## Places to stay (stays/)

The app no longer asks the public Overpass servers for every night of a trip (they are often busy or broken,
and the search failed). `.github/workflows/stays.yml` runs `tools/build_stays.py` every Wednesday: towns
(5 km) and places to stay (7 km) along every route, fetched in ~80 km pieces along the line, written to
`stays/<route>.json` and refreshed after 30 days or when the route line changes (progress in `stays/state.json`,
so long routes continue over several runs). The app reads these files and falls back to Overpass only off
the routes (approach and exit).
