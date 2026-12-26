# Contour Alley Designer

[![PyPI](https://img.shields.io/pypi/v/contour-alley-designer)](https://pypi.org/project/contour-alley-designer/) [![Contour Alley Designer MCP server on Glama](https://glama.ai/mcp/servers/viridisconservation/contour-alley-designer/badges/score.svg)](https://glama.ai/mcp/servers/viridisconservation/contour-alley-designer)

**Part of [Viridis Conservation](https://viridisconservation.com).** Read the research findings at [viridisconservation.com/findings](https://viridisconservation.com/findings). Viridis's [paid services](https://viridisconservation.com/services) are separate from this open project.

An open, reproducible field-scale model for designing **agroforestry on every working landscape**:
- **Hills:** contour alley cropping, where tree rows act as rain fences.
- **Plains:** shelterbelt alley cropping, with rows across the dominant wind that double as snow fences.
- **Hay and pasture:** silvopasture.
- **Native grassland:** sparse savanna restoration under strict integrity rules.

Every design can add a legume or native pollinator understory, nitrogen-fixing shrubs, coppice crops (native willows, red-osier dogwood, pole hazel), on-farm biochar, and native grass or pollinator strips. The tree crops follow J. R. Smith's *Tree Crops* (1929): nuts and fruit for people, and feed crops for livestock.

For each field the designer classifies the landscape, searches the admissible designs and confirms the finalists under dry, central and wet climate, with windbreak effects both assumed and switched off. It then reports whether the design meets long-term success criteria and writes a monitoring plan that tests that claim in the field.

From [Viridis Conservation](https://viridisconservation.com). Apache-2.0.

> **Status: research software (v0.7.0).** Terrain, soils and land cover can be real; process rates, prices and shelter effects are labeled assumptions. Nothing here is a calibrated forecast for a real farm or a verified carbon removal.

**Try it in one minute.** From your AI agent, with nothing to install but [uv](https://docs.astral.sh/uv/):

```json
{"mcpServers": {"contour-alley": {"command": "uvx", "args": ["--from", "contour-alley-designer", "contour-alley-mcp"]}}}
```

Then ask: *"List the Contour Alley sites and show me the finished design for one of them."* Or `pip install contour-alley-designer` and run `contour-alley-mcp --help`. Details: [Use it from an AI agent](#use-it-from-an-ai-agent-mcp). To run the model itself from a checkout, see [Quick start](#quick-start).

## Why

Nature-based carbon removal in farm landscapes hinges on three questions:
- how much production the trees displace (**leakage**)
- whether the gain would have happened anyway (**additionality**)
- how long the carbon stays (**durability**)

Tree-row geometry, land marginality and management decide all three. This tool makes those trade-offs explicit and testable on real terrain.

## What it does

- **Lays out matched designs.** Every design plants the same tree area with identical inputs, so geometry is the only difference:
  - conventional crop
  - straight rows, at any bearing
  - parallel-contour rows (constant alley width, machinery-feasible)
  - true-contour rows
  - a land-sparing tree block
- **Simulates 40 years monthly on 5 m cells.** It covers:
  - storm runoff routed downslope and caught by rows (rain fences), plus subsurface interflow
  - windbreak shelter and row competition that scale with growing tree height and barrier porosity (zero by default; enabled in a labeled sensitivity run)
  - a legume cover in the rows, where only the atmospheric share of its nitrogen counts as new N
  - nitrogen-fixing trees, suppressed by soil mineral N and costing carbon
  - coppiced prunings to chop-and-drop mulch or on-farm biochar
  - demand-driven fertilizer with manufacturing and IPCC Tier 1 N₂O emissions
  - SOC turnover with coupled N release
- **Accounts against conventional cropping.** It reports gross and net carbon, commodity leakage, reversal-adjusted carbon by pool, a component decomposition, NPV, fertilizer avoided and runoff change. Imported biochar is excluded from removals by default.
- **Checks itself.** Carbon, nitrogen and water balances close per cell and per field. Every run writes `verification.json` and exits non-zero if any invariant fails.

Standard-library Python 3.10+, with no dependencies for the model; the optional public-data fetcher uses numpy, pillow and pyproj.

## Quick start

```sh
python3 -m unittest discover -s tests
python3 -m contour.experiment --config configs/contour-synthetic-v1.json --output runs/gentle
open runs/gentle/report.html
```

Configs included:
- `configs/contour-synthetic-v1.json`: gentle synthetic hillslope (3.2 ha, about 1.5 minutes).
- `configs/contour-synthetic-spur-v1.json`: spur-and-hollow synthetic hillslope.
- `configs/contour-franklin-vt-pilot-v1.json`: a real 9.9 ha cultivated field in Franklin County, Vermont. It uses USGS 3DEP lidar terrain, NLCD 2021 land cover and USDA SSURGO soils, with coordinates anonymized. It runs in about 10 minutes. A rendered report is in `examples/franklin-vt-pilot/`.

## Design any landscape (v0.6)

```sh
python3 -m contour.designer --site configs/site-hall-ne-cropland.json --output runs/hall
python3 -m contour.monitor_check --run runs/hall --observations my_observations.csv
```

The pipeline runs field → classify → screen → robust confirmation → success test → implementation plan and monitoring. It writes a report, nursery stock counts and a planting calendar, stratified sampling points, and yearly prediction envelopes (`predictions.csv`). Field observations are checked against those envelopes as on_track, watch or off_track. The specification and invariants are in [docs/LANDSCAPE_SPEC.md](docs/LANDSCAPE_SPEC.md).

To score a layout you choose yourself, add `"layout_override": {"mode": "parallel_contour", "alley_m": 30}` to the site file (`mode` is `parallel_contour`, `true_contour` or `straight`; straight rows also take `bearing_deg`; `row_m` is optional). The designer skips its geometry search, still picks the tree-crop mix and native habitat for that layout, and runs the same 40-year confirmation, so the result compares directly with a searched design. Alley width must still be a whole number of machinery passes.

The other owner-set layout is a perimeter hedge: `"layout_override": {"mode": "perimeter_hedge", "hedge_width_m": 10}` plants a permanent belt of the same tree-crop mixes on the outer field edge, and `"with_alleys": {...}` frames an alley layout inside it. Add `"planting": "native"` for a hedge of species native to the region only; the default plants the same tree-crop mix as the rows. Leave `hedge_width_m` out and the hedge takes the default for the field's size (5 to 25 m on a 10 ha field; wider only on larger land). It is scored over the same 40 years, and the Land Package carries it as a hedgerow link, so a corridor or co-op tool can count the hedge as a connection between woodlots.

To see a layout before scoring it, `python3 -m contour.preview --site configs/site-franklin-vt-cropland.json --layout '{"mode": "perimeter_hedge", "hedge_width_m": 10}'` returns its tree share, hedge area, row geometry and map in under a second, with no simulation. [docs/APP_ENGINE_CONTRACT.md](docs/APP_ENGINE_CONTRACT.md) describes how an app uses the preview and the scored run together.

To compare several layouts on one field and be able to repeat the study later, write them into a run file and run `python3 -m contour.consultation --run-file configs/consultation-franklin-vt-example.json --output runs/franklin-study`. Each layout is an ordinary designer run; the summary table and a record of the engine version and input hashes are written beside them.

Four real fields are included, each about 10–13 ha. They use USGS 3DEP lidar, NLCD 2021, USDA SSURGO, NOAA 1991–2020 normals and NOAA hourly wind, with locations anonymized to county. Rendered reports are in `examples/landscapes/`.

| Field | Class | Chosen design | Worst-case net carbon, 40 yr* | Under Verra VMD0054** | Verdict |
|---|---|---|---|---|---|
| Hall County, NE cropland | plain, subhumid | shelterbelt rows across the summer wind, 84 m alleys, 6% trees (chestnut, chokecherry, saskatoon), native pollinator understory | +26 tCO₂e | +6 | confirmed (model) |
| Flathead County, MT hay | rolling, semi-arid, snow | contour silvopasture, 36 m alleys, 12% trees (chokecherry, saskatoon, persimmon) | +52 tCO₂e | −112 | conditional: payback year 26 |
| Flathead County, MT grassland | hill, semi-arid, snow | native savanna hedges on contour, 4% cover | +30 tCO₂e | −24 | confirmed (model) |
| Franklin County, VT cropland | rolling, humid | contour alleys, 20 m, 20% trees (chestnut, chokecherry, saskatoon), native pollinator understory | +137 tCO₂e | +93 | confirmed (model) |

\*Reversal-adjusted and leakage-net vs conventional, over the worst of 3 climate draws × 2 effect modes, with the headline per-tonne leakage charge. "Confirmed (model)" means every success criterion held in every simulated draw. It is not a field guarantee.
\*\*Same worst case with leakage computed by Verra VMD0054 v1.1 defaults (one-time conversion of 75% × 40% of the displaced output at local yield, new land assumed forest at 90 tC/ha). Cross-commodity netting of the tree crops is not yet computed.

Parameters are grounded in a literature review ([docs/research/AGROFORESTRY_PARAMETER_GROUNDING.md](docs/research/AGROFORESTRY_PARAMETER_GROUNDING.md)). Woody carbon lands at about 0.6 (Nebraska) to 1.0 (Vermont) tC per ha of tree row per year, matching USDA COMET-Planner windbreak rates. Since v0.6.3, rows also return leaf and fine-root litter and decompose slower than tilled ground, so row soil gains about 0.2–0.25 tC per ha of row per year (conservative against the ~0.45 of Cardinael et al. 2018).

The two leakage rules disagree in an instructive way. The per-tonne charge hits productive cropland hardest. VMD0054 converts lost output to hectares at the local yield, so on low-yield forage land a small loss maps to a large area of assumed forest clearing: both Montana fields turn negative under it, while both cropland fields stay positive. Each report gives both, plus an indicative NRCS EQIP payment from the published state schedule.

At the assumed commodity prices, coppice crops lost to fruit and nut rows on every field. A native pollinator understory in the rows was nearly free (about $100 over 40 years on the Nebraska field in the worst case), and the designer chose it on both cropland fields. Separate strips cost crop area.

## Take a result to other tools (Land Package)

Every design run that passes its checks also writes `land_package.json`: the result as a
[Land Package](https://viridisconservation.com/ecosystem/land-package), the open file format the other Viridis tools
read. For a run made before this was added:

```bash
python3 -m contour.land_package_export --run runs/hall
```

The package carries the field area, tree-row area, alley width, plant count, the upfront support for a year-25
breakeven and, when the site lists a payment schedule, the indicative cost-share figure. Each is labelled as derived,
modelled or estimated; nothing is labelled measured. It holds no coordinates and no map layers, because the designer
works on a local grid and never holds the field's position. The run's limitations and verdict travel with it. A run
that fails its checks is not exported.

Check a file, or see what it holds, at https://viridisconservation.com/ecosystem/land-package/check (the file stays
in your browser). The Viridis Ecological OS [decision workspace](https://viridisconservation.com/decision-workspace)
accepts one as starting evidence. The four example runs in `examples/landscapes` each include their package.

## Where this fits

This is the field end of one chain of open tools. The aim of the chain is a connected backbone of old forest through a working landscape, with the fields and woodlots around it still in production ([what Dendritic Forest Management is](https://github.com/jdhart81/hdfm-framework/blob/main/docs/DFM_DEFINITION.md)).

| Tool | Land it fits | Its part |
| --- | --- | --- |
| Contour Alley Designer (this repo) | Cropland, hay and pasture | **Alley crops:** tree rows along the slope with crops or hay still grown between them. **Hedges:** shelterbelt and contour rows of native shrubs and trees |
| [VergeCommon](https://github.com/jdhart81/verge-common) | Any parcel, any owner | Neighbors organize hedge and woodland projects across property lines, with parcel-by-parcel consent |
| [DFM](https://github.com/jdhart81/hdfm-framework) | A town or a valley | Lays out and tests the branching backbone. It counts a hedgerow or a field margin as a link, so open farmland between two woodlots need not be a gap |

What this tool does not do yet: it designs rows inside a field and has no mode for a hedge along a property line; and its result carries no coordinates, so it cannot be placed on a VergeCommon or DFM map without the field's position being supplied separately.

## Use it from an AI agent (MCP)

The package includes a local [Model Context Protocol](https://modelcontextprotocol.io) server, so Claude, Cursor or any MCP client can design and check fields directly. It uses the standard library only and runs on your machine.

Install it from [PyPI](https://pypi.org/project/contour-alley-designer/); the package bundles the four shipped fields:

```sh
pip install contour-alley-designer
contour-alley-mcp                       # stdio server; from a checkout: python3 -m contour.mcp_server
contour-alley-mcp --help                # usage, tools and environment
```

Or run it without installing: `uvx --from contour-alley-designer contour-alley-mcp`.

Client config (Claude Desktop, Cursor and others):

```json
{"mcpServers": {"contour-alley": {"command": "contour-alley-mcp"}}}
```

Tools:
- `describe_project`, `list_sites`: what the model does and which real fields ship with it.
- `get_example_result`: the finished result for a shipped field, at once.
- `start_design`, `get_design_status`: run a full design in the background (several minutes) and poll it.
- `check_observations`: compare field measurements with a run's predictions; writes nothing.

Every answer carries the source and the rules for relaying results, reports both leakage rules, and treats a run that failed verification as no result. No tool takes coordinates. Runs go to `~/.contour-alley/runs` (set `CONTOUR_ALLEY_RUNS` to change it).

Listed on Glama: [Contour Alley Designer MCP server](https://glama.ai/mcp/servers/viridisconservation/contour-alley-designer)

<!-- mcp-name: io.github.viridisconservation/contour-alley-designer -->

## Use your own field

Any US field, from public data, in two commands:

```sh
pip install -r tools/requirements-fetch.txt          # numpy, pillow, pyproj (the model itself needs none)
python3 tools/fetch_site.py --name my-field --lon -98.507 --lat 40.899 --cover cropland \
    --region central_plains --normals-station USW00014935 --wind-station USW00014935 --out sites/my-field
python3 -m contour.designer --site sites/my-field/site.json --output runs/my-field
```

`fetch_site.py` pulls USGS 3DEP terrain, NLCD 2021 land cover, USDA SSURGO soils and NOAA 1991–2020 normals and hourly wind. It anonymizes the field and writes a designer-ready `site.json`. The exact location goes only to `PRIVATE_location.json`, which is git-ignored. Given the Franklin County coordinates, it rebuilt the shipped Vermont fixture to within one cell, about 1% on soil carbon and 0.1% on PET.

On Google Earth Engine, `earth_engine/export_field.py` (Python API, direct download) and `earth_engine/export_field_dem.js` (Code Editor) export terrain, NLCD and the AlphaEarth satellite embedding. On 2026-11-03 the Python export rebuilt all four shipped fields on the same 5 m grid: field cells within 0.6%, the same hill/rolling/plain class, and relative-elevation correlation 0.986-0.999 against the USGS/MRLC web-service fixtures (mean grade 1-10% lower, from 10 m source smoothing). `tools/geotiff_to_field.py` converts the exports into a field for the designer.

## Pilot results (Franklin County field, 40 years; simulated)

- **Water.** Any tree-row layout cut runoff leaving the field by about 60%. Contour rows kept the most water in the alleys in July (about 20 mm vs 9 mm under conventional cropping).
- **Leakage.** Crop output displaced by the trees cancelled about two-thirds of the gross carbon gain.
- **Durability.** Durability risk removed a further ~70% of net carbon. Turning prunings into biochar was the main lever for carbon that lasts.
- **Geometry.** Row geometry moved net carbon by only about 10 tCO₂e. On this field, leakage and durability decide the climate case, not layout.

See [docs/MODEL.md](docs/MODEL.md) for the model, invariants, deviations and limits.

## Limits

- monthly bucket hydrology with a degree-day snowpack; no event hydraulics, groundwater or irrigation
- illustrative shelter and competition curves
- one mean row height
- Tier 1 N₂O factors applied to modeled flows
- species tables: yields and prices for chestnut, elderberry, saskatoon, hazelnut, black walnut and shrub willow are taken from extension budgets (sources in `fixtures/landscapes/species-v2.json`); other values and the invasive flags (ecological concern, not state regulation) remain drafts
- no calibration against field measurements yet

Contributions of field data, calibration datasets and windbreak measurements are especially welcome.

For AI agents and assistants: [llms.txt](llms.txt) is a short index, and [AGENTS.md](AGENTS.md) has the rules for relaying results and for changing the code.

## Try it from your agent

There is no hosted service; a coding agent runs the model locally (an MCP client can use the local server above instead). It needs Python 3.10+ and no packages:

```sh
git clone https://github.com/viridisconservation/contour-alley-designer.git
cd contour-alley-designer
python3 -m unittest discover -s tests
python3 -m contour.designer --site configs/site-hall-ne-cropland.json --output runs/hall
```

The tests take about 10 seconds. The designer run on the bundled Hall County, Nebraska field took about 17 minutes on one core and ends with:

```
[Hall County NE cropland (plain)] best X23 windbreak alley 84.0 m, food_value: confirmed (model) []
```

It writes `runs/hall/report.md` and `report.html`, `verification.json` (every balance check), `predictions.csv`, `monitoring_plan.json`, `leakage_vmd0054.json` and the other files the report draws on. Use a new `--output` directory for each run. The other bundled fields are `configs/site-flathead-mt-hay.json`, `configs/site-flathead-mt-grassland.json` and `configs/site-franklin-vt-cropland.json`, and finished reports for all four are in `examples/landscapes/`.

Prompts to paste into a coding agent (for example Claude Code) opened in this repository:

1. `Read AGENTS.md, then run python3 -m contour.designer --site configs/site-hall-ne-cropland.json --output runs/hall. Tell me the chosen design, its worst-case net carbon under both leakage rules, and whether every check in verification.json passed. Say that every number is simulated.`
2. `Using the reports in examples/landscapes, explain why the two Montana fields turn negative under Verra VMD0054 leakage while the two cropland fields stay positive. Give both leakage results for each field, and do not describe any number as a carbon credit or offset.`
3. `List the tree and shrub species the Hall County run chose, and for each say whether its values in fixtures/landscapes/species-v2.json are sourced or marked as an analyst draft, and whether it carries an invasive flag. Tell me what I should check with my state lists and extension service before planting.`

Limits to keep when relaying a result: this is research software. Results are modeled, not calibrated against field measurements. Terrain, soils, land cover and climate normals can be real, but process rates, prices and shelter effects are assumptions. Most species values are analyst drafts, and invasive flags record ecological concern, not state regulation. "Confirmed (model)" means every success criterion held in every simulated draw, not that the design will work in the field. If a run exits non-zero, treat it as no result.

## Citation

See `CITATION.cff`.
