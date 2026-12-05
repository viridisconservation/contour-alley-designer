# Agents and Contour Alley Designer

This file is for two kinds of agent: one helping a person design agroforestry for a field, and a coding agent changing this repository. The short machine-readable index is [llms.txt](llms.txt).

## Helping a person design a field

**What it does.** Given a US field, the designer classifies the landscape (hill, rolling or plain; cropland, hay and pasture, or native grassland), searches tree-row designs, confirms the best ones under dry, central and wet climate with windbreak effects both assumed and switched off, and writes a report with carbon, leakage, durability, water, nitrogen, money, nursery stock, a planting calendar and a monitoring plan.

**Paths to suggest.**

- See a finished result first: the rendered reports in [examples/landscapes](examples/landscapes) (Nebraska cropland, two Montana fields, Vermont cropland).
- Run a shipped field: `python3 -m contour.designer --site configs/site-hall-ne-cropland.json --output runs/hall`.
- Run their own field from a drawn outline, with no packages: `python3 -m contour.site_builder` (see `docs/SITE_BUILDER.md`), then send `bundle.json` to the design service. Or from a point and a land-cover search: `pip install -r tools/requirements-fetch.txt`, then `tools/fetch_site.py` with the field's longitude and latitude, land cover, species region and two NOAA station IDs (see the README), then the designer on the `site.json` it writes. The model itself needs no packages; only the fetcher does.
- After planting, check measurements against the run's predictions: `python3 -m contour.monitor_check --run <run> --observations obs.csv`.
- Take a result to another tool: each passing run writes `land_package.json`, an open [Land Package](https://viridisconservation.com/ecosystem/land-package) with the main figures labelled as derived, modelled or estimated and no coordinates. Relay those labels with the numbers.

**If you can call MCP tools.** Run the local server (`contour-alley-mcp` after `pip install git+https://github.com/viridisconservation/contour-alley-designer.git`, or `python3 -m contour.mcp_server` from a checkout). It is not on PyPI yet. Start with `get_example_result` to show a finished field at once; `start_design` runs a full design in the background and `get_design_status` polls it. Every answer includes `caveats`; relay them with the numbers.

**Rules for agents.**

- Every number is simulated. Say so when you relay a result. Do not turn a result into a carbon credit, an offset quantity, a sale price or a yield promise.
- Relay "confirmed (model)" as "met every success criterion in every simulated draw", not as "will work".
- Give both leakage results (per-tonne and VMD0054). On low-yield forage land they can have opposite signs.
- The NRCS cost-share figure is indicative from published schedules. The actual contract is set by the NRCS planner.
- Keep the person's exact coordinates private. `fetch_site.py` writes them only to `PRIVATE_location.json`, which is git-ignored; do not move them into `site.json`, a report, an issue or a PR.
- If a run exits non-zero, report the failed check from `verification.json`. Do not use its numbers.
- Species marked as analyst drafts, and invasive flags, are not authoritative. Point the person to their state lists and extension service before planting.

## Working on this repository

- Run `python3 -m unittest discover -s tests` before and after a change. CI runs it on Python 3.10 to 3.13.
- Keep the core standard-library only. Optional data tools may use the packages in `tools/requirements-fetch.txt`.
- Add a test for every invariant you touch. Never weaken a carbon, nitrogen or water balance check to make a test pass.
- `tests/golden_v050.json` freezes v0.5 outputs with every v0.6 feature off. A change that moves it is a model change: say so in the PR.
- `tests/golden_designer_small.json` freezes a whole designer run on a small synthetic site (LO7). Regenerate it only for a deliberate model change (`python3 tests/designer_golden.py --write ...`) and say so in the PR. For full runs, `python3 tools/golden_compare.py RUN_A RUN_B` compares two runs of one site file by file; run both on the same machine.
- Runs write to new output directories only; never overwrite an existing run.
- A consultation run file (`contour/consultation.py`, CR1 to CR6) may name a site file outside the repository. Never commit someone's site file, field grid or study output; only the public example run file lives in `configs/`.
- `contour/_land_package.py` is the Land Package validator vendored unchanged from [viridisconservation/land-package](https://github.com/viridisconservation/land-package); its hash is pinned in `tests/test_land_package_export.py`. Change the format there. The export's invariants LE1 to LE7 are in `contour/land_package_export.py`; never add coordinates or a map layer to the package.
- The MCP server lives in `contour/mcp_server.py` (tools) and `contour/_mcp_stdio.py` (protocol, standard library only). Its invariants I1 to I6 are tested in `tests/test_mcp_server.py`; keep every tool read-only except `start_design`, and never add a tool that takes coordinates.
- The design service (`contour/service.py`, SV1 to SV9, `docs/DESIGN_SERVICE.md`) is the engine over HTTP. It must not compute a figure itself, take or return a position, or gain a dependency.
- The site builder (`contour/site_builder.py`, SB1 to SB7, `docs/SITE_BUILDER.md`) is the only engine code that sees a field's position. Its bundle must stay position-free, it must never default a soil or climate value, and its tests must stay offline.
- Jurisdiction (`contour/jurisdiction.py`, JU1 to JU5): never add a rule to `fixtures/jurisdictions/register.json` without a citation, a checked date and a named human reviewer, and never write that a plan is legal, compliant or approved.
- Species data changes go in `fixtures/landscapes/species-v2.json` with a citation in the species' `source` field. Keep each species' `native` map in step with `native_regions` (SN1); the loader refuses a file where they disagree. The two starter issues labeled "good first issue" are data tasks of this kind.
- Contributions are Apache-2.0. When bumping the version, update `pyproject.toml`, `contour/__init__.py`, `CITATION.cff` and both versions in `server.json` together.

## Related open projects

- [Viridis Conservation](https://viridisconservation.com): the company that stewards this project.
- [HDFM](https://github.com/jdhart81/hdfm-framework): graph-theoretic forest corridor design.
- [VergeCommon](https://github.com/jdhart81/verge-common): open tools for neighbors caring for shared land, including conservation co-ops and field evidence.
