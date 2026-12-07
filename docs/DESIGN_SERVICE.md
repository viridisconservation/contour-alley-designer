# Design service

An app on a phone or in a browser cannot run the designer, which is Python. The design service is the designer behind HTTP: one container, standard library only, answering the calls in [APP_ENGINE_CONTRACT.md](APP_ENGINE_CONTRACT.md). It computes nothing of its own. A preview is `contour.preview.preview`; a scored job is `python3 -m contour.consultation` in a separate process.

## Run it

```sh
python3 -m contour.service --data ./service-data                 # loopback, no token: for development
docker build -t contour-design-service .
docker run -p 8080:8080 -v contour-data:/data -e CONTOUR_SERVICE_TOKEN="$(openssl rand -hex 24)" contour-design-service
```

`CONTOUR_SERVICE_JOBS` sets how many layouts of one job run at the same time (default 1; set it to the number of cores).

## Calls

Every `/v1` call carries `Authorization: Bearer <token>`. Every answer is JSON; an error is `{"error": "...", "invariant": "..."}`.

| Call | Body | Answer |
|---|---|---|
| `GET /healthz` | | engine name and version |
| `POST /v1/sites` | a site bundle | `ContourSite-1`: `site_id`, field area, landscape class, the layout modes the search would use, hedge width range |
| `GET /v1/sites/<site_id>/options` | | `ContourEasyOptions-1`: up to three ready layouts with previews (EZ1 to EZ6). A few seconds the first time, then kept with the site |
| `POST /v1/preview` | `{"site_id", "layout"}` | `ContourPreview-1`, in under a second |
| `POST /v1/jobs` | `{"site_id", "name", "layouts", "date"?, "engine_version"?}` | `ContourJobStatus-1`; 202 for a new job, 200 for one that exists |
| `GET /v1/jobs/<job_id>` | | `ContourJobStatus-1` |
| `GET /v1/jobs/<job_id>/receipt` | | `ContourReceipt-1`; 409 with the status until the job has finished |
| `GET /v1/jobs/<job_id>/layouts/<id>/report` | | the layout's `report.html` |

`layouts` is the run file's list: `[{"id", "label"?, "layout_override"?}]`. Leave `layout_override` out and the designer searches for a layout.

### Site bundle

A site file with its input files inline, so nothing names a path:

```json
{"schema": "ContourSiteBundle-1",
 "site": {"name": "...", "land_cover": "cropland", "region": "northeast",
          "soil": {"soc_tC_ha": 84.1, "capacity_mm": 163.8}, "machinery_m": 5.0},
 "field": {"schema": "ViridisFieldDEM-1", "rows": 64, "cols": 80, "cell_m": 5.0, "z": [], "origin_m": [0, 0], "crs": "LOCAL", "...": "..."},
 "climate_normals": {"precip_mm_month": [], "pet_hargreaves_mm_month": [], "tmean_c": []},
 "wind": {"summer": {}, "winter": {}}}
```

`species` is optional; without it the service uses the species table it ships with.

## Invariants

| ID | Rule |
|---|---|
| SV1 | Same engine. Every figure comes from the preview or the consultation run unchanged. |
| SV2 | A site is stored under an id made from its content. The same bundle gives the same id and is written once. A bundle the engine cannot load is refused and nothing is kept. |
| SV3 | No position. A bundle that carries map coordinates anywhere is refused, and the field grid must be in a local frame (`origin_m` `[0, 0]`, `crs` `"LOCAL"`). Nothing sent back has any. The app keeps the field's place and puts the preview's lines on its own map. |
| SV4 | A repeat request is the same job (JR1). It returns the job that exists and never runs twice. |
| SV5 | A job runs in its own process and the queue is bounded. A full queue answers 429. A preview is answered while a job runs. |
| SV6 | Off the loopback address the service will not start without a token of at least 24 characters, and every `/v1` request must carry it. The token is compared in constant time and never logged. |
| SV7 | Input is bounded: body size (8 MB), field cells (40,000) and layouts per job (8). Every error is JSON with a message; a layout the engine refuses comes back as 422 with the invariant it breaks. |
| SV8 | A job found unfinished when the service starts is queued again under the same id. |
| SV9 | A receipt is served only for a finished job. |
| SV10 | A job that has not started reports `ahead` (jobs before it, the running one included) and `layouts_ahead` (layouts those jobs still have to work out). Counts only; a job that has started carries neither. |

Tests: `tests/test_service.py`.

## Speed

A scored job is many 40-year simulations of the same field: a baseline in three climate draws, then
every finalist in three draws and two effect modes. None of them depends on another, so the search
runs them at the same time (`contour/optimize.py`):

| | Rule |
|---|---|
| PX1 | The result is the same with any number of workers: every output file is byte for byte what the serial search writes, on the same machine and interpreter. |
| PX2 | One worker unless `CONTOUR_SIM_WORKERS` says otherwise, capped at 32. The service sets it to the processor count divided by `--jobs`, unless the operator has set it. |
| PX3 | With one worker no process pool is created, so the serial path is the code that ran before. |
| PX4 | An error inside a simulation reaches the caller with any number of workers. |

The image runs PyPy, which runs the simulation loop about three times faster than CPython.
Results agree with CPython to rounding (the same verdict; figures within one part in a million on
the field measured below), which is the difference already seen between Python builds. Byte
identity holds within one interpreter, so pin the image for a deployment. CPython 3.10 to 3.13
stays supported and tested.

Measured on a two-processor machine, one owner-set hedge layout on a 10.7 ha field of 4,084 cells:

| Interpreter | Workers | Time |
|---|---|---|
| CPython 3.13 | 1 | about 11 minutes |
| CPython 3.13 | 2 | 5 min 37 s |
| PyPy 3.10 | 1 | 3 min 50 s |
| PyPy 3.10 | 2 | 2 min 33 s |

More processors shorten it further, up to the number of simulations in a stage (24 in the
confirmation of four finalists).

## Hosting

- **One caller.** The service has one token and no accounts. Put it behind the app's own server, which holds the token, knows who the member is and decides what they may run. Do not call it from a phone or a browser directly.
- **Size.** A preview needs a fraction of a core. A scored layout takes about 17 minutes of one core on a 4,000-cell field, so a three-layout job on four cores is about 17 minutes. Layouts of one job run side by side; jobs run one after another.
- **Keep the result.** Fetch the receipt when the status says done and store it with the app's own records. The service's disk is a cache: because a job id is made from its inputs and a run is deterministic, a job lost with the disk is the same job when it is sent again.
- **Scale to zero.** A host that stops idle containers must keep this one running while a job is queued or running. Polling the status does that on most hosts.
- **Engine version.** The image is one engine version. Send `engine_version` with a job to refuse a mismatch (CR1), and store `engine.version` from the receipt.
