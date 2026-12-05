# Landscape-general designer (v0.6): specification and invariants

Status: research software. Terrain, soils, land cover and climate normals are public data; every process rate, price, species value and shelter effect is a labeled assumption.

## Purpose

One designer for every working landscape in the partnership:

- **Hill cropland:** contour alley cropping. Rows are rain fences.
- **Plains cropland:** shelterbelt alley cropping. Rows run across the dominant wind and double as snow fences.
- **Hay and pasture:** silvopasture rows, on contour or across the wind.
- **Native grassland:** sparse savanna-style restoration under strict integrity rules.
- **Prairie strips:** where they help, on cropland.

The tree crops follow J. R. Smith's *Tree Crops* (1929): nuts and fruit for people, and feed crops (acorns, honey-locust pods, mulberries) that livestock harvest. For each field the designer searches the admissible design space and tests every finalist under dry, central and wet climate and with the windbreak effects switched off. It then reports whether the design meets the long-term success criteria, and how the field will show early whether it is on track.

## Invariants

| ID | Invariant | Where checked |
|---|---|---|
| LG1 | With every v0.6 feature off, kernel outputs equal the frozen v0.5 snapshot exactly. | `test_v050_golden` |
| LG2 | Water closes with snow: rain = Δ(soil water + snowpack) + ET + drainage + surface outflow + subsurface outflow + snow loss. Shelter can only reduce snow loss, never create water. | kernel record; `test_snow_balance_and_trap` |
| LG3 | When monthly normals are given, they replace the synthetic climate. Dry and wet draws scale precipitation, PET and temperature, and use the same random seed so designs are compared on the same weather (common random numbers). | `test_monthly_normals_drive_weather` |
| LG4 | Matrix types are annual crop, hay, pasture and rangeland. Rangeland is never fertilized. Sward-legume N is bounded by demand and suppressed by mineral N. Grazing returns of C and N stay inside the field ledger. | `validate`; `Matrix` tests |
| LG5 | Prairie strips are disjoint from tree rows and sit mid-alley, following the row geometry. They are never fertilized or harvested, and infiltrate like rows. | `Strips` tests |
| LG6 | Establishment mortality in years 1–3 rises with tree water stress. Dead stems become residue, so C and N are conserved. Survival is recorded each year, and replanting is costed. Default mortality is zero. | `Establishment` test |
| LG7 | The tree-crop portfolio uses per-species bearing ramps, drought response, prices and harvest costs. Tree-crop shares plus the fixer share never exceed the row. Species totals sum to the tree product. Every mix has at least two species, and a permanent nut/feed mix (trees ≥ 8 m) is offered wherever one is eligible, so early-bearing shrubs cannot crowd out Smith's permanent layer by default. The food/feed substitution credit is reported separately and never as the headline. | `Portfolio` tests |
| LG8 | Hills get contour rows. Plains get rows perpendicular to the dominant summer or winter wind, plus a parallel-to-wind control. Rolling ground searches both. No contour layout is attempted on a plain. | `test_plain_uses_windbreaks` |
| LG9 | Classification is deterministic and uses documented thresholds: smoothed grade at least 5% is hill, 2–5% is rolling, below 2% is plain; P/PET classes; snow months; hardiness proxy. | `test_classifier_thresholds` |
| LG10 | Every candidate passes the integrity rules before it is simulated. Finalists are ranked by their worst case across 3 climate draws × 2 effect modes. Candidates share all inputs with conventional practice A except their own design choices. | `optimize.py`; designer verification |
| LG11 | The success verdict is "confirmed (model)" only if S1–S6 all hold. Monitoring predictions are envelopes across every draw and effect mode, and the observation check is deterministic. | `success`; `test_observation_status` |
| LG12 | Tree crops must pass a hardiness proxy, an aridity floor and the regional invasive gate. Listed species need a written override; a species listed in any region and unassessed in this one is excluded as a precaution. Non-fixers never fill the fixer role. Native grassland admits native species only. | `test_invasive_and_role_gate`, `test_native_grassland_integrity` |
| LG13 | Coppice crops (native willows, red-osier dogwood, pole hazel) share the row with tree crops and fixers, and all shares sum to at most 1. They are cut only on rotation years in the dormant month. The cut is sold as biomass or fodder (product C leaves the field) or charred on the farm by the same pyrolysis ledger as the fixer prunings. Fodder can count toward the reported (non-headline) substitution credit. | `Coppice` tests |
| LG14 | Native strips come as a grass or a forb-rich pollinator mix, on cropland and on hay/pasture but never on native grassland. A pollinator understory can replace the sown legume cover in the rows. Pollination raises yields of insect-pollinated crops only, in proportion to each species' dependence and decaying with distance to habitat. It is an assumed effect, zero by default and in every control run. Each design reports pollinator habitat area and the share of the field within foraging range (150 m). Co-benefit tie rule: among carbon-positive finalists within 2% of the best worst-case score, the one with the most pollinator habitat is chosen, and the report prices the habitat as the worst-case score given up. | `Pollinators` tests |
| LG15 | In the designer, row height follows tree age (H = h_max(1 − e^(−t/10 yr))), so fruit harvest and coppice cuts do not shrink the windbreak. The v0.5 carbon-stock height stays the kernel default for regression. Assumed shelter effects are calibrated to published field-windbreak yield gains: a plains shelterbelt at about 6.5H spacing gives alley yields about +10%, against 10–15% for corn and 12–17% for soybean (SD DANR *Field Windbreaks*, citing UNL EC-1778). Zero-effect runs remain the control. | designer runs; `calib.py` record |
| LG16 | Grounded parameters (2026-11-01 literature review, `docs/research/AGROFORESTRY_PARAMETER_GROUNDING.md`). The designer sets:<br>• assumed effects by aridity class, with edge competition 0.25–0.30 for root-pruned rows decaying over 0.6–0.75H, and ET suppression 0.05 humid to 0.25 semi-arid;<br>• woody growth of 1.5 / 2.5 / 3.5 tC per ha of row per year (semi-arid / subhumid / humid);<br>• IPCC 2019 disaggregated EF1/EF4 (wet when P/PET > 1);<br>• biochar Fperm 0.70 for undocumented on-farm kilns, with no extra biochar reversal hazard;<br>• snow loss applied to monthly snowfall, not the stored pack;<br>• pollination gain phased in from year 3;<br>• species-specific planting density.<br>Reports show field-scale carbon rates beside Cardinael et al. 2018 and a leakage-factor sensitivity (×0.25 / ×1 / ×3). | `Grounding` tests; designer reports |
| LG17 | Fruit and nut carbon is reproductive NPP on top of the woody increment, so harvest never cuts standing wood. Fruit nitrogen comes from plant N and can limit the crop. Product carbon and nitrogen are per tonne of fresh product: c_frac = dry-matter fraction × 0.45 (fleshy fruit 0.07–0.14, chestnut and acorn ~0.23–0.25, in-shell nuts and dry pods ~0.38–0.43). This fixes a v0.6.0 defect where fresh fruit was charged at 45% C and drained the woody pool. | `test_fruit_does_not_consume_wood` |
| LG18 | Tree rows return annual leaf and fine-root litter as extra NPP, scaled by canopy development and stand density. The designer default is 0.8 / 0.6 to 1.5 / 1.0 tC per ha of row per year (leaf / fine root), rising from semi-arid to humid. Litter N comes from plant N first, then soil N. 30% of root-litter C goes directly to SOC, since root carbon persists about 2.4× longer than shoot litter (Rasse et al. 2005). SOC under untilled rows and strips decomposes at 0.7× the tilled rate. Row-zone SOC gain comes to about 0.2–0.25 tC per ha of row per year, below the Cardinael et al. 2018 hedgerow figure of about 0.45, so the model is conservative here. | `test_litter_and_untilled_rows_build_soil_carbon` |
| LG19 | Reports show leakage under Verra VMD0054 v1.1 next to the per-tonne factor. VMD0054 treats displacement as a one-time land conversion: area = peak mean annual displaced output × IS 75% × NL 40% / regional yield (A's modeled yield); leakage = area × ΔCS × 44/12, with new land assumed to be forest. ΔCS defaults to 90 tC/ha (ASSUMED: US national non-soil forest carbon of ~73 tC/ha, plus soil loss). Land sparing earns no credit. Cross-commodity netting of new tree crops is allowed by v1.1 but not computed. Reports also give an indicative NRCS EQIP payment from each site's published schedule rows (VT FY2023, MT and NE FY2025), set against the upfront support needed. | `test_vmd0054_leakage_and_cost_share`; designer reports |
| HG1 | Perimeter hedge (`mode: perimeter_hedge`, owner-set): a cell is hedge when its centre lies within `hedge_width_m` of the outer field edge. A gap inside the field is a hole, not edge. Hedge area = hedge cells × cell area. A width that selects no cell or the whole field is refused. | `test_HG1_*`; run check `HG1_hedge_area_is_cells_times_cell_area` |
| HG2 | `with_alleys` adds an alley layout on the ground inside the hedge only. Band positions are set on the whole field, so the rows sit where they would without the hedge, and no cell is counted as both hedge and alley row. CA1 applies to the inner alleys. | `test_HG2_alleys_inside_hedge_never_double_count`; run check `HG2_no_cell_counted_twice` |
| HG3 | Hedge cells are tree-row cells. The hedge takes the same tree-crop mixes (fruit, nut, feed and coppice, after Smith) and is scored by the same screen and confirm stages as any layout. | `test_HG3_scored_like_any_layout` |
| HG4 | The hedge is permanent. Its cells are row cells in every year; the largest single cut (fixer coppice plus coppice crops) takes less than all the standing wood, and stools and roots are never removed. | `test_HG4_*`; run check `HG4_hedge_permanent` |
| HG5 | A hedge is always an owner-set layout, so LO6 and LO8 apply: the override and its exceptions are recorded, and native grassland keeps its tree-cover cap. | `test_HG5_*` |
| HG6 | Shape: `hedge_width_m` (positive) and optional `with_alleys` in the LO1 shape. No other keys. | `test_HG6_shapes` |
| HW1 | Default hedge widths scale with the land: on a square of equal area, the least, default and widest widths are the rings that take 5%, 12.5% and 30% of it, in whole 5 m steps. | `test_HW1_*` |
| HW2 | Bounds: never below 5 m or above 200 m, least ≤ default ≤ widest, and wider land never gets a narrower range. A 10 ha field is offered 5 to 25 m; only land of roughly 400 ha or more is offered 25 m as its least width. | `test_HW2_*` |
| HW3 | The range is a default, not a limit. A hedge with no `hedge_width_m` takes the default for the field's area, and the run records that. An owner-set width outside the range is allowed and listed under `owner_set_exceptions`. Every hedge run writes the range to `rules.json`. | `test_HW3_*` |
| RD1 | Report map: rows are drawn as level sets of the layout engine's own row field at the engine's row positions, stroked `row_m` wide in map units (one SVG unit = one metre). A perimeter hedge is a band of `hedge_width_m` inside the outer field outline and does not wrap holes. | `test_RD1_*` |
| RD2 | The drawing follows the design: drawn centrelines lie on or beside the engine's row cells, and drawn length × width matches the tree-row area. | `test_RD1_RD2_*` |
| RD3 | Elevation contours every 2 m, every fifth heavier, from the field's own grid. | `test_RD3_contours_every_two_metres` |
| RD4 | Every map has a scale bar in metres and feet and a north arrow (grid north is up). It carries no coordinates. | `test_RD4_scale_bar_and_north_arrow` |
| RD5 | The map is one self-contained SVG from the standard library alone: no script, link or external asset, and the same design gives the same bytes. | `test_RD5_self_contained_valid_and_deterministic` |
| RD6 | What cannot be drawn as lines (a land-sparing block, prairie strips) is drawn as its cells, so no planted cell is left off the map. | `test_RD6_blocks_and_strips_fall_back_to_cells` |
| SN1 | Every species in the shipped file states `native` true or false for every region, in agreement with `native_regions`. A file that breaks this does not load. | `test_SN1_*` |
| SN2 | The nursery stock in `implementation.json` (`native_to_region`) and the report's species table carry the flag for the site's region, for every species planted, fixers included. | `test_SN2_*` |
| SN3 | The flag describes; it does not choose. Suitability, mixes and every model number are unchanged (the native-grassland rule already used `native_regions`). | `test_SN2_stock_and_table_carry_the_flag_and_SN3_nothing_else_moves` |
| SN4 | A species file without the flag still loads; what it cannot state is reported as "not stated", never as "not native". | `test_SN4_file_without_the_flag_still_loads` |
| CR1 | Consultation run file (`ViridisConsultationRun-1`): the file names the engine version, and a different installed version is refused. | `test_CR1_version_pin` |
| CR2 | The site file and every file it names are hashed into `run_record.json`; hashes given in the run file must match or nothing runs. | `test_CR2_*` |
| CR3 | Every layout in the file is a normal designer run, and each summary figure equals the figure in that run's own files. A layout with no `layout_override` is the designer's own search. | `test_CR3_*` |
| CR4 | A consultation writes to a new directory only. A failed layout is recorded with its error, the others still run, and the command exits non-zero. | `test_CR4_*` |
| CR5 | The same run file, inputs and version give the same summary and run files byte for byte on one machine; the Land Package date comes from the run file. | `test_CR5_same_run_file_same_bytes` |
| CR6 | The run file is strict: unknown keys refused, unique file-safe layout ids, the site named by path. It holds no coordinates and no owner details. | `test_CR6_*` |
| NH1 | A perimeter hedge takes `planting`: `tree_crops` (default: the fruit, nut, feed and coppice row mix) or `native`. The key belongs to the hedge only. | `test_NH1_planting_values_and_scope` |
| NH2 | A native hedge plants only species the species file states as native to the site's region: tree crops, coppice and fixers alike. | `test_NH2_*`; run check `NH2_every_planted_species_native` |
| NH3 | Where no native tree crop suits the site, the run is refused before any output exists. | `test_NH3_no_native_crop_is_refused_before_output` |
| NH4 | With alley rows inside the hedge, the native mix applies to every tree row and the run lists that as an exception: the model plants one mix per field. | `test_NH4_*` |
| NH5 | The default is unchanged: no `planting` key, or `tree_crops`, gives the same run. | `test_NH5_default_is_the_row_mix_and_unchanged` |
| PV1 | Layout preview (`contour.preview`): built by the designer's own setup, so tree cells, tree share and hedge area equal those of a scored run of the same layout. | `test_PV1_same_geometry_as_a_scored_run` |
| PV2 | The preview simulates nothing and writes nothing. Its figures are geometry (claim class derived); it carries no carbon, money or verdict. | `test_PV2_*` |
| PV3 | Preview geometry is in the field grid's own frame, metres east and north of its south-west corner. It holds no coordinates. | `test_PV3_local_frame_only` |
| PV4 | The preview refuses what the designer refuses, with the same message, and reports the same exceptions. | `test_PV4_same_refusals_as_the_designer` |
| PV5 | Deterministic, plain JSON. | `test_PV5_deterministic_plain_json` |
| JR1 | A consultation job's id is made from its run file, input hashes and engine version: the same job, the same id. | `test_JR1_job_id_follows_what_the_job_computes` |
| JR2 | `status.json` exists from the start, names every layout as queued, running, done or failed, and ends done or failed. | `test_JR2_status_names_every_layout_and_ends_done` |
| JR3 | `receipt.json` is the one file to import: each passing layout's summary row and Land Package, with report hashes, and no coordinates. | `test_JR3_receipt_is_the_one_file_to_import` |
| JR4 | A failed layout is in the receipt with its error and no package. | `test_JR2_status_names_every_layout_and_ends_done` |
| JR5 | Status and receipt are deterministic: no clock, no machine name. | `test_JR5_status_and_receipt_are_deterministic` |
| NG1 | On native grassland: tree cover is capped at 5%; there is no fertilizer, no sown cover and no tillage establishment; ecological review (remnant prairie, grassland birds) is required. A violating design is rejected, not penalized. | `check_design`; `test_native_grassland_integrity` |
| LO1 | Owner-set layout: the optional site key `layout_override` holds `mode` (`parallel_contour`, `true_contour` or `straight`), `alley_m`, optional `row_m` (default: the site's `row_m`, else 5) and, for straight rows only, `bearing_deg` (row direction, degrees clockwise from north, 0 ≤ b < 180). Any other shape is refused before an output directory exists. | `test_LO1_*` |
| LO2 | CA1 holds for an owner-set layout: `alley_m` is a whole multiple of `machinery_m`. | `test_LO2_alley_is_machinery_multiple` |
| LO3 | With an override the geometry search is skipped: every screened and confirmed candidate carries the owner's mode, alley width, row width and bearing. The tree-crop mix and native habitat are still searched on that layout. | `test_LO3_every_candidate_carries_the_owner_layout` |
| LO4 | An owner-set layout runs the full confirm stage (every climate draw × both effect modes, full horizon) and writes the same files as a searched run. | `test_LO4_full_confirm_and_same_files` |
| LO5 | One scoring path: a pinned layout scores exactly as the search scores that same layout. | `test_LO5_pinned_layout_scores_as_the_search_scores_it` |
| LO6 | The override, with defaults filled and its exceptions, is recorded in `manifest.json`; `best_design.json` and the Land Package carry `layout_source: owner_set`; the report says the layout was set by the owner. | `test_LO6_override_recorded` |
| LO7 | Without an override a run is unchanged: the small-site golden frozen before the key existed still matches, and `tools/golden_compare.py` checks full runs file by file on one machine. | `test_LO7_run_without_override_is_unchanged` |
| LO8 | The override lifts only two bounds on what the search proposes: the layout list for the landscape class and, off native grassland, the tree-cover cap. Each exception is recorded in `rules.json` and the manifest. Native grassland keeps every NG1 rule, and the species gate (LG12) always applies; a layout that breaks one is refused, never adjusted. | `test_LO8_*` |

## Long-term success criteria (model sense)

- **S1.** Reversal-adjusted, leakage-net removal is above zero at year 40 in every draw and effect mode.
- **S2.** Cumulative discounted cash vs A turns positive by year 25 (central climate, zero effects). When it fails, the report gives the upfront support (cost-share or pre-purchase) that would close the gap.
- **S3.** Establishment survival is at least 0.80 in every establishment year and draw, before replanting.
- **S4.** Surface outflow as a share of the water reaching the field is never more than 0.5 percentage points above A's (snow trapped by rows can add a little melt runoff while adding water overall).
- **S5.** There are no integrity violations, and the species pass the gate.
- **S6.** Water, carbon and nitrogen balances close in every run.

## Design search

Each candidate combines four choices:

- **Layout mode:** chosen by landscape class.
- **Alley width:**
  - contour: vertical interval / grade, for vertical intervals of 1, 2 and 3 m
  - windbreak: 6, 10 and 15 × mature height
  - native grassland: from the 2% and 4% tree-cover targets
  - every width is rounded to whole machinery passes, with at least 2 passes
- **Native habitat:** none, grass strips or pollinator strips (8% of the field), or a pollinator understory in the rows.
- **Tree-crop portfolio:** food_value, food_staged, nut_feed_permanent, feed_silvopasture, mixed_food_feed, coppice_and_fruit or coppice_biochar, built from the eligible species.

Tree fraction follows from geometry: row width / (alley + row).

The search runs in two stages:

1. **Screen** (15 years, central climate, assumed effects), staged:
   - (a) every admissible geometry (layout mode × alley width) with the first portfolio;
   - (b) the best geometry of each layout mode, plus the next best overall, under every portfolio;
   - (c) the two best of (b) with each admissible native habitat option added.
2. **Confirm.** The top three candidates, with at most two per layout mode, plus A run 40 years in 3 climate draws × 2 effect modes. They are ranked by their worst-case score.

Score = NPV vs A + carbon price × reversal-adjusted net removal. The default carbon price is $50/t, a weighting rather than a forecast.

### Owner-set layout

The search proposes; the owner decides. A site file may pin the layout:

```json
"layout_override": {"mode": "straight", "alley_m": 20, "row_m": 5, "bearing_deg": 20}
```

The designer then skips stage 1(a), builds that one geometry, and carries it through stages 1(b), 1(c) and 2 unchanged, so its numbers are comparable with any searched design (LO1 to LO8). Up to `top_k` finalists are confirmed, since the per-mode limit has nothing to diversify. The perimeter hedge is the other owner-set layout: a permanent belt of the same fruit, nut and coppice mixes on the outer field edge, alone or framing alley rows (HG1 to HG6).

```json
"layout_override": {"mode": "perimeter_hedge", "hedge_width_m": 10,
                    "with_alleys": {"mode": "parallel_contour", "alley_m": 30}}
```

A hedge is planted one of two ways. By default it takes the row mix (`planting: tree_crops`). With `"planting": "native"` the species gate admits only species native to the region, so the hedge is a native hedge in fact (NH1 to NH5). The model plants one mix per field, so a native hedge that frames alley rows makes those rows native too, and the run says so.

The hedge is what joins one field to the next hedge, woodlot or corridor, so a passing run exports it in the Land Package as a hedgerow link (width and area, no geometry; LE7).

A layout the search would not have proposed for this landscape (for example straight rows on a hill, or tree cover above the cap) is allowed off native grassland and listed under `owner_set_exceptions`.

## Known deviations and limits

- **Irrigation:** not modeled. Plains cropland results are dryland.
- **Hardiness:** zone = coldest monthly mean − 22 °C as an extreme-minimum proxy. Check against the USDA map before use.
- **Wind rose:** NOAA hourly normals give the modal direction per hour, which makes a coarse rose. Kalispell has no hourly normals, so Missoula serves as the Flathead proxy.
- **Snow:** a monthly degree-day model. Snow-trap gain is an assumed effect (γ = 0.6), and is zero in the control runs.
- **Rows:** one mean row height, set by the tallest species in the mix. There are no species-specific crowns, no root architecture and no light competition beyond the illustrative competition term.
- **Species values:** yields, prices, bearing ages and invasive statuses in `species-v2.json` are REVIEW REQUIRED.
- **Juglone:** walnut allelopathy is flagged but not modeled.
- **NLCD grassland:** NLCD "grassland/herbaceous" does not establish native status. That needs a field survey.
- **Tree Crops manuscript:** the owner-referenced manuscript *Advancing Russell Smith's Vision* was not available. The palette follows Smith (1929) in general terms only.

## Consultation runs

A study that compares several layouts on one field is saved as a run file and repeated with one command:

```sh
python3 -m contour.consultation --run-file configs/consultation-franklin-vt-example.json --output runs/franklin-study --jobs 2
```

The output directory holds one ordinary designer run per layout, `summary.json` and `summary.md` (one row per layout: tree share, hedge, plants, worst-case net carbon, verdict), and `run_record.json` (the run file, engine version and input hashes). A study for someone else's land keeps their site file and field grid outside this repository; the run file names them by path and the record keeps only their hashes (CR1 to CR6).
