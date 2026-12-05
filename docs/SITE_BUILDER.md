# Site builder

An app has a field its member drew on a map. The designer needs an elevation grid, climate normals, a wind rose and soil figures. `contour.site_builder` turns the first into the second from public United States data, with the standard library only.

```sh
python3 -m contour.site_builder --outline outline.json --cover cropland --region northeast \
    --name "North field" --out runs/north-field
```

`outline.json` is a list of `[longitude, latitude]` corners. The command writes two files:

- `bundle.json`: a `ContourSiteBundle-1` for the [design service](DESIGN_SERVICE.md). It holds no position.
- `PRIVATE_site.json`: where the grid sits on the map, and which stations and soil units were used. Keep it with the parcel. Never publish it or send it to the design service.

From Python: `site_builder.build(outline, name=..., land_cover=..., region=..., machinery_m=5.0)` returns `{'bundle', 'private', 'summary'}`. `site_builder.to_lonlat(private['placement'], x, y)` puts a point of a preview's local frame back on the map.

## Where it runs

This is the one piece of the engine that sees where a field is. Run it beside the app's server, which already knows. It keeps nothing and logs nothing. The design service never receives a position (SV3), so the two are separate on purpose.

A build makes about eight requests and can take a few minutes when the public services are slow. Run it as a background step and keep the result with the parcel: a field's site only changes when its outline does.

## Over HTTP: the site service

`python3 -m contour.site_service` is the builder behind HTTP for an app server that cannot run Python. It is the same container image as the design service with a different command, run as its own process:

```sh
docker run -p 8081:8081 -e PORT=8081 -e CONTOUR_SERVICE_TOKEN="$TOKEN" contour-design-service \
    python3 -m contour.site_service --host 0.0.0.0
```

| Call | Body | Answer |
|---|---|---|
| `POST /v1/site-builds` | `{"outline", "name", "land_cover", "region", "machinery_m"?}` | `{"build_id", "state"}`; 202 for a new build, 200 for one already held |
| `GET /v1/site-builds/<build_id>` | | `state` is `running`, `done` (with `result`: the bundle, the private placement and a summary) or `failed` (with `error.source`) |

| ID | Rule |
|---|---|
| SS1 | Same builder: the result is `site_builder.build` unchanged. |
| SS2 | Nothing is kept. Results live in memory, are dropped an hour after they finish, and nothing is written to disk. Coordinates are never logged; a build id is a hash. |
| SS3 | The same request is the same build while it is held. A failed build can be started again. |
| SS4 | No start off loopback without a token; every `/v1` call needs it. |
| SS5 | Bounded input; every error is JSON; a refused outline is 422 with the builder's reason, before anything is queued. |

The app's server fetches the result, keeps `private` with the parcel, and sends `bundle` to the design service. The four sources are asked at the same time, so a build takes as long as the slowest one.

## Sources

| Part | Source | Method |
|---|---|---|
| Elevation | USGS 3DEP | Sampled in one request on a lattice of at most 1,000 points, interpolated to 5 m cells, made relative to the field's lowest point |
| Climate | NOAA NCEI U.S. Climate Normals 1991-2020, monthly | Nearest station with twelve months of rain and temperature; PET by Hargreaves |
| Wind | NOAA NCEI hourly normals 1991-2020 | Nearest station with wind; a coarse eight-sector rose |
| Jurisdiction | U.S. Census Bureau geocoder, current geographies | State, county and county subdivision at the centre of the field |
| Soil | USDA NRCS SSURGO through Soil Data Access | Twelve points of the field; dominant major component of each map unit; carbon to 30 cm and water capacity to 100 cm |

The field is the cells inside the outline. Land cover is what the owner says it is.

## Invariants

| ID | Rule |
|---|---|
| SB1 | Input is checked before any request: 3 to 200 corners inside the contiguous United States, a field of 0.2 to 100 ha, a land cover and region the engine knows. |
| SB2 | The bundle is position-free: a local-frame grid, relative elevation, and no station id, name, coordinate or county. It passes the design service's own check. |
| SB3 | Position goes only into `private`. Nothing is written or logged by the library, and an error message never carries a coordinate. |
| SB4 | Nothing is invented. A source that fails or returns too little raises `SiteBuildError` naming the source. Soil is never defaulted. |
| SB5 | Every part of the bundle names its source and method. |
| SB6 | The engine loads the result. |
| SB7 | Requests go only to the four public services listed in `SOURCES`, through one injectable `fetch`. |

Tests: `tests/test_site_builder.py` (offline).

## Jurisdiction

A plan for land has to be read against the law where the land is. Every build names the field's state, county and town from the U.S. Census Bureau and returns it in `private['jurisdiction']`. `contour.jurisdiction.notice(private['jurisdiction'])` then reports what a reviewed register (`fixtures/jurisdictions/register.json`) holds for that place.

**The register ships empty.** No rule goes in without a citation, the date it was checked and the name of the person who reviewed it. Until entries are reviewed, every notice says that no local rules are on file and that nothing about the plan has been checked against town, county or state rules.

| ID | Rule |
|---|---|
| JU1 | Every site build names its jurisdiction (state, county and, where there is one, the town) or fails. |
| JU2 | A jurisdiction is a coarse position. It is returned only in `private` and never enters a bundle, a preview or a Land Package. |
| JU3 | A register entry carries its scope, topic, statement, citation (title and URL), the date checked and the reviewer. An entry missing any of these is refused. |
| JU4 | With no entry for a jurisdiction the notice says so in words. It is never silent. |
| JU5 | A notice never says a plan is legal, compliant, permitted or approved, and always says it is not legal advice. |

Tests: `tests/test_jurisdiction.py`.

## Limits

- United States only (contiguous states). Each source above is a United States service.
- Soil figures are soil-survey map-unit values, not field measurements.
- Climate and wind come from the nearest stations with a full record, which can be tens of kilometres away.
- Fields under 0.2 ha or over 100 ha are refused.
