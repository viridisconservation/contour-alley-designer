# Changelog

All notable changes to Contour Alley Designer. Versions follow [semantic versioning](https://semver.org/); while the major version is 0, a minor release can add features and a patch release fixes things.

## Unreleased

- **A waiting job says where it stands** (SV10). The status of a job that has not started carries `ahead` (jobs before it, the running one included) and `layouts_ahead` (layouts those jobs still have to work out). Counts only.

- **Yard land type (YD1 to YD5).** `land_cover: "yard"` is accepted by the site builder, the designer's checks, the preview and easy options. A yard is offered one ready layout, a native hedge at the narrowest width, with tree cover allowed up to one half of the lot. A yard is a planting sketch and is never scored: the designer and the service refuse a scored run with a plain reason and write nothing, because the model has no baseline for a lawn and a house lot is too small for its 5 m grid. Easy options gain a `sketch_only` field. Other land types are unchanged.

- **Faster scored jobs.** Simulations that do not depend on one another run at the same time when `CONTOUR_SIM_WORKERS` is above 1 (PX1 to PX4); output is byte for byte the same with any number of workers. The service image now runs PyPy, about three times faster than CPython with the same results to rounding. One hedge layout on a 10.7 ha field: about 11 minutes before, 2 min 33 s on two processors now. CPython stays supported; PyPy 3.10 joins the test matrix.
- **Site builder.** `contour.site_builder` turns a field outline drawn on a map into a position-free site bundle from USGS elevation, NOAA normals and USDA soil survey data, standard library only, and returns the grid's placement separately for the app to keep (SB1 to SB7, `docs/SITE_BUILDER.md`).
- **Jurisdiction.** Every site build names the field's state, county and town (private to the app), and `contour.jurisdiction.notice` reports the reviewed local rules on file for it. The register ships empty and refuses an unsourced or unreviewed rule; with none on file the notice says so (JU1 to JU5).
- **Site service.** `python3 -m contour.site_service` serves the site builder over HTTP as a start-and-poll job, in memory only (SS1 to SS5). The builder now asks its four sources at the same time.
- **Easy options.** `contour.easy.options(site)` returns up to three ready layouts with previews (a native hedge, contour tree rows, both) and a layouts list ready for a scored job (EZ1 to EZ6). The design service serves it at `GET /v1/sites/<site_id>/options`.
- **Design service.** The engine contract over HTTP in one standard-library container (`contour/service.py`, `Dockerfile`, `docs/DESIGN_SERVICE.md`; SV1 to SV9). Sites are sent as a bundle with no position, previews answer in under a second, scored jobs queue under their job id and the receipt is fetched when the job is done.
- **Job id, status and receipt for consultation runs** (JR1 to JR5). A job's id comes from its run file, input hashes and engine version. `status.json` names each layout as queued, running, done or failed while the job runs. `receipt.json` is the one file an app imports: each layout's summary row and Land Package, with report hashes.
- **Layout preview** (`python3 -m contour.preview`, PV1 to PV5). Tree share, hedge area, row and outline geometry and the map for any owner-set layout, in under a second and with no simulation. Built by the designer's own setup, so it matches a scored run of the same layout; geometry is in the field's own frame and holds no coordinates.
- `docs/APP_ENGINE_CONTRACT.md`: what an app can ask of the engine, what comes back and how long it takes.
- `designer.prepare()` holds the setup a run and a preview share. A run that fails its setup now leaves no empty output directory.
- The four example runs under `examples/landscapes/` are rerun on the 0.7.0 code: their reports carry the new map and the native column, and their manifests name 0.7.0. The chosen design, verdict and worst-case carbon are the same as before for all four. This landed on main after `v0.7.0` was tagged, so it ships with the next release. (#26)

## 0.7.0 (2026-12-04)

Owner-set layouts, perimeter hedges and repeatable studies. With none of the new keys in a site file, a design run gives the same numbers as 0.6.4, apart from the hazelnut fix below; the report looks different (new map, new species column).

### Added
- **Owner-set layout** (`layout_override` site key, LO1 to LO8). A site file can pin the layout: mode, alley width, row width and, for straight rows, bearing. The designer skips the geometry search, still chooses the tree-crop mix and native habitat on that layout, and runs the same full 40-year confirmation, so the result compares with any searched design. Bad overrides are refused before any output is written. The override and any exceptions it makes to the landscape rule are recorded in `manifest.json` and `rules.json`. Native-grassland rules and the species gate cannot be overridden. (#17)
- **Perimeter hedge layout** (`layout_override` mode `perimeter_hedge`, HG1 to HG6, LE7). A permanent belt on the outer field edge at an owner-set width, alone or framing alley rows (`with_alleys`). Hedge cells are tree-row cells, so the same mixes and the same screen and confirm stages score it. Every hedge run checks permanence. The Land Package carries a hedgerow link (width and area, no geometry) and two claims. (#18)
- **Native hedge planting** (`"planting": "native"` on a perimeter hedge, NH1 to NH5). The species gate admits only species native to the region, and every native run checks that each planted species is native. The default, `tree_crops`, is the fruit, nut, feed and coppice row mix. The model plants one mix per field, so a native hedge that frames alley rows makes those rows native too, and the run says so. (#23)
- **Default hedge widths scale with the land** (`hedge_width_range`, HW1 to HW3). The least, default and widest hedge are the rings that take 5%, 12.5% and 30% of a square of equal area, in 5 m steps from 5 to 200 m. A 10 ha field is offered 5 to 25 m. A hedge with no width takes the default and the run records it; a width outside the range is allowed and listed as an exception. (#19)
- **Smooth design map in the report** (RD1 to RD6). The map draws what will be planted: tree rows at true width, the hedge as a band inside the field outline, 2 m elevation contours, a scale bar in metres and feet, and a north arrow. One self-contained SVG, standard library only, identical bytes for the same design. (#20)
- **Native flag by region for every species** (SN1 to SN4). `species-v2.json` states native true or false for each region, checked when the file loads. Nursery stock in `implementation.json` carries `native_to_region`, and the report's species table has a "Native to this region" column. The flag describes and does not choose: suitability, mixes and every model number are unchanged. (#21)
- **Consultation run file** (`python3 -m contour.consultation`, CR1 to CR6). One JSON file names the site, the layouts to score and the engine version, and reproduces a study end to end: one ordinary designer run per layout plus `summary.json`, `summary.md` and `run_record.json` with input hashes. A different installed engine version is refused. `configs/consultation-franklin-vt-example.json` scores eight layouts on the shipped Franklin County example field. (#22)
- README section on where the designer fits in the chain of tools, from field alley crops through VergeCommon to DFM. (#16)
- `CHANGELOG.md`, and a test that every declared version agrees with the package version.

### Fixed
- Hybrid hazelnut (American x European) is no longer flagged native in the Northeast and Central Plains. A hybrid with European parentage is not a native taxon. This affects native-grassland runs in those two regions only, where it is no longer admitted.

### Notes
- The shipped example run file is pinned to engine 0.7.0, so it runs only on this release.
- The four reports under `examples/landscapes/` in this release are the recorded 0.6.3 outputs and still show the older map.

## 0.6.4 (2026-11-22)

- `contour-alley-mcp --help` and `--version`.
- SPDX license metadata and PyPI install instructions.
- Release workflow publishes to PyPI and the MCP Registry from a version tag with no stored tokens.

Earlier releases are recorded in the git history and tags.
