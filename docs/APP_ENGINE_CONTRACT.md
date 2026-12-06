# Engine contract for an app

What an app (web or mobile) can ask of Contour Alley Designer, what comes back, and how long it takes. The engine is Python with no dependencies. It runs on a server or a job worker; the app is a client and never computes a layout figure itself.

Every call below uses the same code a command-line run uses, so an app and a consultation give the same answer for the same inputs.

## The four calls

| Step in the app | Call | Returns | Time (4,000-cell field, one core) |
|---|---|---|---|
| Owner picks a layout or moves a width | `contour.preview.preview(site, layout)` or `python3 -m contour.preview` | `ContourPreview-1`: tree share, hedge area, row and outline geometry, an SVG map, any exceptions | under 1 second |
| Owner asks for the numbers | `python3 -m contour.consultation --run-file ... --output ...` | one designer run per layout, `status.json` while it runs, `receipt.json` at the end | about 17 minutes per layout |
| App shows progress | read `status.json` | job id, state, and each layout as queued, running, done or failed | instant |
| App imports the result | read `receipt.json` | one file: each layout's summary row and Land Package, figures labelled derived, modelled or estimated; a hedgerow link when there is a hedge | instant |
| Owner reads the full plan | each run's `report.html` | self-contained report with map, species, calendar, monitoring plan | instant |

Supporting calls: `landscape.hedge_width_range(area_ha)` for the width slider's range and default; `tools/fetch_site.py` to build a site file from public data; `contour.monitor_check` to compare field measurements with a run's predictions.

## From a drawn field

`contour.site_builder` builds the site bundle from an outline the member drew ([SITE_BUILDER.md](SITE_BUILDER.md)). It runs beside the app's server, which keeps the placement it returns.

## Easy options

`contour.easy.options(site)` (or `python3 -m contour.easy --site ...`) returns up to three ready layouts, each with its preview, so an app can show three cards instead of a settings form: a native hedge, tree rows on the contour, and both. Its `job_layouts` list can be sent as a scored job's layouts as it stands and begins with `designer-choice`, a layout the designer searches for.

| ID | Rule |
|---|---|
| EZ1 | Only what the engine accepts. A layout the engine refuses is not offered; it is listed under `skipped` with the engine's reason. |
| EZ2 | A ready option never plants more of the field than the landscape rule's tree-cover cap. |
| EZ3 | Defaults come from the engine: hedge width from `hedge_width_range`, alleys as whole machinery passes (CA1), row layout from the landscape rule. Land the rule does not give contour rows gets none. |
| EZ4 | Fixed order and ids: `hedge`, `rows`, `hedge-and-rows`. Same site, same answer. |
| EZ5 | Geometry only (PV3). No carbon, money or verdict. |
| EZ6 | `job_layouts` is a valid layouts list for a consultation run. |

Native grassland is usually offered nothing here: its tree-cover cap is an integrity rule and is not lifted (NG1). Show `designer-choice` alone. A very small field can have the hedge skipped for the same reason, because a 5 m hedge takes more than the cap.

## Over HTTP

An app that cannot run Python calls the same four steps through the design service: one container, `python3 -m contour.service`, described in [DESIGN_SERVICE.md](DESIGN_SERVICE.md).

## Layout

One shape everywhere (`layout_override` in a site file, `layouts[].layout_override` in a run file, the `layout` argument of the preview):

```json
{"mode": "parallel_contour", "alley_m": 30, "row_m": 5}
{"mode": "straight", "alley_m": 20, "bearing_deg": 20}
{"mode": "perimeter_hedge", "hedge_width_m": 10, "planting": "native",
 "with_alleys": {"mode": "parallel_contour", "alley_m": 30}}
```

Leave the layout out of a run file entry and the designer searches for one.

## Preview output

- `figures`: `field_area_ha`, `tree_area_ha`, `tree_share`, `hedge_area_ha`, `hedge_share`, `alley_row_area_ha`, `machinery_passes_per_alley`. All geometry, claim class `derived`.
- `geometry`: in metres east and north of the field grid's south-west corner. `field_outline`, `field_holes`, `rows.centrelines` with `rows.row_m` (draw them that wide, clipped to the outline), `hedge.width_m` (a band that wide inside the outline).
- `map_svg`: the same map the report carries.
- `exceptions`: where the layout sits outside what the search would propose. Show them; they are not errors.
- `hedge_width_range`: least, default and widest hedge for this field.

A refused layout raises `ValueError` with the invariant it breaks (for example CA1: alley width must be a whole number of machinery passes). Show the message.

## Rules for the app

1. **No coordinates go to the engine or come from it.** The site file holds a local elevation grid. The app keeps the field's position and places the preview's lines and the Land Package's hedge link itself.
2. **Pin the engine version.** A run file names it and a different installed version is refused. Store `run_record.json` with the result.
3. **A repeat request is the same job.** `consultation.job_id(spec, input_hashes)` gives the id before anything runs; `status.json` and `receipt.json` carry it. Look the id up before queueing.
4. **A failed layout is shown as failed, with its reason.** The others still import.
5. **Import only a Land Package that validates.** Keep each figure's label (derived, modelled, estimated) beside the number.
6. **Preview figures are geometry. Model figures come only from a scored run.** Never show carbon, money or a verdict from a preview.
7. **Say "simulated".** "Confirmed (model)" means every success criterion held in every simulated draw, not that a planting will succeed.

## Sizing a deployment

- Preview is fast enough to call on every change of a control.
- A scored layout is a queued job. Eight layouts on two cores took 70 minutes; plan a job queue with status, not a request that waits.
- Jobs are independent and deterministic, so they can run on any number of workers.

## Related engines

The woodland side of an app uses `@viridisconservation/dfm-core` (corridor checks, old-growth spine, wooded-ground clip, crossings from a structure inventory). The two engines meet in the Land Package: this engine writes a hedge as a hedgerow link, and a corridor tool counts it as a connection.

## Yards (YD1 to YD5)

A house lot is sent with `land_cover: "yard"`.

- The site builder, preview and easy options accept it like any other land.
- Easy options return at most one layout, `hedge`: a native hedge on the edge of the lot at the narrowest width the engine draws (5 m). `sketch_only` is `true` and `job_layouts` is empty.
- A yard may plant up to one half of the lot. A lot too small for a 5 m hedge within that limit gets no option, with the reason under `skipped`.
- A yard is never scored. `POST /v1/jobs` for a yard site answers 422 with the reason, and the designer refuses the same run. The model has no baseline for a lawn, and a house lot is a few dozen 5 m cells. An app should show a yard its sketch and plant list and must not show carbon, money or a verdict for it.
