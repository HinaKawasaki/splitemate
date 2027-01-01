# SplitMate

[![tests](https://github.com/HinaKawasaki/splitemate/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/HinaKawasaki/splitemate/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/HinaKawasaki/splitemate)](https://github.com/HinaKawasaki/splitemate/releases)

**English** | [简体中文](README.zh-CN.md)

SplitMate is a cell passage calculation and label printing tool for cell culture laboratories.
It covers cell counting, data reliability assessment, passage formulation, label generation,
and batch records.

> **Scope and security**
>
> This project is intended for use within a trusted laboratory LAN. The current version does not
> provide authentication; do not expose it directly to the public internet. It is not a validated
> GxP/clinical system and makes no data-integrity or regulatory compliance claims.
> See [SECURITY.md](SECURITY.md).

Detailed design and usage documents under `docs/` are currently written in Chinese.

## Core workflow

1. Enter multiple cell counts (×10⁶ cells/mL).
2. Assess count reliability (relative deviation RD / coefficient of variation CV; thresholds are configurable).
3. Calculate, using the target seeding density C2 effective on the current day:
   - **V1**: volume of stock suspension required (C1·V1 = C2·V2)
   - **Medium**: volume of fresh medium to add
4. Generate a 20×10 mm, 300 dpi monochrome BMP label and record the batch.

## Features

- **Count reliability assessment**: graded decision rules by sample size (n=1 warning only;
  n=2 based on RD; n≥3 based on both RD and CV). A manual override can be selected when a count fails.
- **Versioned process parameters**: seeding densities and QC thresholds are stored in the database
  and managed by `effective_from`, so the C2 and thresholds applied on any date can be traced.
- **Configuration layering**: device parameters (printer DPI, label dimensions, fonts) are defined in
  `config.toml`; process parameters are managed through the `/settings` page.
- **Effective configuration preview**: after saving process parameters, the C2, label dimensions and DPI
  that will be used for the next passage are displayed immediately, allowing the configuration to be
  verified before a record is created.
- **Review of failed counts**: counts classified as Warning or Error are not used to generate labels;
  they are staged under `/tmp` by parent batch and count date. After three attempts in the same session,
  cross-experiment statistics are available: a decision is made using the 95% confidence interval of the
  pooled mean together with the RD/CV criteria. Counts that pass are recorded as `STATISTICAL_REVIEW`,
  with the original attempts retained.
- **Multiple bottles per passage**: a single split may produce multiple child batches from the same seed
  batch. Each child batch has its own condition, target density/volume, formulation, and label, while the
  batch lineage records the operation as a single SPLIT action.
- **Growth experiments**: an experiment may contain multiple bottles/conditions, with multiple density
  measurements per day over several weeks. Warning/Error measurements are stored and flagged as usual.
  For the series data and plotting interface, see [docs/growth-experiment.md](docs/growth-experiment.md)
  and [docs/growth-plot-interface.md](docs/growth-plot-interface.md).
- **Transfection DNA/PEI calculation and records**: calculates DNA, PEI and diluent volumes per well or
  for the total amount, using stock concentrations and mass ratios configured in the SOP. Supports loss
  allowance, two-tube splitting, plate presets, pipetting lower limits, pre-dilution recommendations and
  multiple groups per plate. Calculation is separated from persistence: a record is created only when
  explicitly saved (`TRANSFECT` action, formulation snapshot, optional post-transfection batch).
  Efficiency/viability can be recorded (RD/CV assessment across replicate wells), and printable protocol
  cards and DNA/PEI tube labels can be generated. See
  [docs/transfection-calculator.md](docs/transfection-calculator.md).
- **Transfection experiment plans**: batch import from long-form CSV (multiple rows for one condition
  represent co-transfection with multiple plasmids). After pre-transfection counting, dilution/concentration
  is calculated per condition and the actual DNA amount is calculated per 10⁶ cells. A standalone web
  protocol sheet is provided (A4, six condition boxes per page, automatic pagination). Plans can be exported
  to CSV/XLSX and saved as transfection records after execution. See
  [docs/transfection-plan.md](docs/transfection-plan.md).
- **Project and transfection process tracking**: experiments are organized into projects with multiple
  dated groups, editable before execution. Projects support a variable-length list of 1..N plasmids
  (1, 3 or more); total DNA from the design sheet is split by mass ratio. Supports per-tube final complex
  volume, A4 protocol sheets with batch numbers and fixed SOPs, process tracking, and multiple measurements
  on the same day. Density tolerances are stored per project; after counting, dilution/concentration plans
  are provided for each target density, with confirmation logs and recount loops. See
  [docs/cho-project.md](docs/cho-project.md).
- **Basic counts and path-based import**: independent counts can be recorded and their mean, RD, CV and
  verdict saved through the Flet "Counts" view or `/counts`. The resulting count can then be imported into
  a regular passage (automatically populated in Flet), a specific bottle and day of a growth experiment, or
  a specific condition and stage of a transfection project. See
  [docs/basic-count.md](docs/basic-count.md).
- **Automatic label fitting**: the font size is reduced automatically for long batch numbers, preventing
  clipping.
- **Batch lineage**: actions and batches are recorded using an action-and-edge model; SPLIT, MERGE, and
  TRANSFECT share the same data model (currently used for passage and transfection records). Clicking a
  node selects it and shows its passage record; the status actions apply to the selected batch.
- **Passage reminders**: active batches due today are shown beside the lineage graph. The due date is the
  next passage day (the first weekday with a configured C2 value) after the batch was created. Each
  reminder can mark the batch as consumed, discarded, contaminated, dead, or frozen (X), or open the
  passage form with that batch preselected as the parent (V).
- **Cell-use-based target density planning**: supports planning C2 from the logarithmic growth range,
  desired density, and passage interval. The page and API are available; the algorithm has not yet been
  connected. See [docs/density-api.md](docs/density-api.md) and
  [docs/density-module.md](docs/density-module.md).

## Quick start

```bash
pip install -r requirements.txt

./run_server.sh          # API only; default http://127.0.0.1:8010
./run_client.sh          # in a second terminal
```

The server listens on port `8010` by default and exposes only `/api`. The main interface is provided by
the Flet client (default `http://127.0.0.1:8550`), including projects, basic counts, transfection plans
and process tracking, and process settings. The legacy page service on port `8551` has been retired; its
code is retained only for rollback and tests.
`GET /api` returns an English index of endpoints. External API error messages are in English by default
(the Flet client requests Chinese details with the `X-SplitMate-Client: flet` header).
After the first launch, configure the laboratory's process parameters in the Flet top bar under "Settings".
The database is seeded with sample values; results will be inaccurate until these values are replaced.

### Selecting a Python interpreter

Startup scripts resolve the interpreter in the following order: `$SPLITEMATE_PYTHON` → `./.venv/bin/python`
→ `python3`, and verify that dependencies are available. Using a symbolic link is recommended:

```bash
ln -s /path/to/your/venv .venv
```

### Client runtime download

`pip install flet` installs only the Python packages. The Flet desktop runtime (about 19 MB) is downloaded
from GitHub Releases on first launch, which may be slow on some networks. If the download is slow, place
the corresponding `tar.gz` file in `vendor/`; `run_client.sh` will prefer the local file (it is unpacked
and cached in `~/.flet`).

In environments without a graphical interface, the client automatically switches to browser mode at
`http://127.0.0.1:8550`.

### Long-running deployment (systemd)

`run_server.sh` and `run_client_web.sh` are intended for temporary use. For automatic startup and restart
after abnormal exit, use the provided systemd user service templates; root access is not required:

```bash
deploy/install.sh --api-url http://192.168.1.10:8010   # backend address reachable by client devices
```

This installs two service instances: `splitemate@api` (8010, API) and `splitemate@web` (8550, Flet).
Logs are written to journald. For operations and troubleshooting, see [deploy/README.md](deploy/README.md).

## Troubleshooting

See [docs/使用注意事项.md](docs/使用注意事项.md) first. It covers port conflicts, mobile connection
problems, pages that remain on the startup screen, missing Chinese glyphs, blank label previews, and
related issues.

## Interface language

The interface is in Chinese by default. It can be switched between Chinese and English from the top bar,
or started in English when Chinese font rendering is unavailable:

```bash
SPLITEMATE_LANG=en ./run_client.sh
```

## Mobile access

No APK installation is required; the application can be used directly in a browser:

```bash
# 1. Listen on all interfaces
SPLITEMATE_HOST=0.0.0.0 ./run_server.sh

# 2. In another terminal, start the web client
./run_client_web.sh
```

The startup output includes an address such as `手机浏览器打开：http://192.168.x.x:8550`. Open it from a
phone on the same LAN; the page can be added to the home screen.

The layout adapts to the window width: on narrow screens the sidebar collapses into top navigation, and
the "Result" and "Label preview" panels are stacked with inputs sized to the screen. The lineage diagram
scrolls horizontally when it is wider than the screen. Rotation and window resizing are handled
automatically without a refresh.

### Specifying the backend manually

The web client runs on the server, so the backend it connects to is determined from the server's
perspective. Multiple network interfaces, reverse proxies, or non-default ports may cause automatic
discovery to fail. In that case the top bar displays `● 后端未连接 · 点击设置`, and a notice appears at the
top of the content area. Clicking either opens the "Backend connection" dialog, which supports:

- manual entry of the server address (a bare IP is expanded to `http://<ip>:8010`)
- selection from discovered candidate backends
- a separate browser address (mobile clients need a LAN address for label images)
- per-session persistence, or direct specification with `?api=http://192.168.1.5:8010`

See [docs/使用注意事项.md](docs/使用注意事项.md#提示后端未连接或无法扫描到后端).

> The web client does not provide authentication and should be used only on a trusted network.

## Building an Android app (optional)

Android Studio is not required, but the Flutter SDK and Android SDK command-line tools are
(approximately 2–3 GB):

1. Install the Flutter SDK.
2. Run `sdkmanager --licenses` to accept the licenses, then install `platform-tools`,
   `platforms;android-34`, and `build-tools`.
3. Run `flet build apk`.

Notes: Android 9 and later block cleartext HTTP by default; cleartext traffic must be allowed in the build
configuration. The server must listen on `0.0.0.0`.

## Configuration

| Item | Location | Maintained by |
|---|---|---|
| Printer DPI, label dimensions, fonts, output directory, database path | `config.toml` | Administrator (reloaded automatically after changes) |
| Seeding density (by weekday), QC thresholds, statistical review CI half-width, batch ID template | `/settings` page or `POST /api/config` | Laboratory personnel |

## HTTP API

| Method | Path | Description |
|---|---|---|
| GET | `/api/health` | Health check |
| GET/POST | `/api/config` | Read/update process parameters (response includes effective preview `preview`) |
| GET | `/api/batches`, `/api/batches/<id>` | Batch list/detail (including lineage and action history) |
| GET | `/api/passages/due` | Active batches due today, derived from the configured C2 weekdays |
| POST | `/api/passage/calc` | Calculate only; does not write to the database; with `bottles`, returns per-bottle formulations |
| POST | `/api/passage` | Calculate, record, and generate labels; Warning/Error counts are staged for review; `review_session_key` writes a statistical review record; `bottles` enables multi-bottle splitting |
| GET | `/api/pending` | List failed count attempts staged in `/tmp` |
| POST | `/api/pending/analyze` | Merge the same session and compute a statistical review (calculate only) |
| GET/POST | `/api/growth/experiments` | Growth experiment list/create |
| GET | `/api/growth/experiments/<id>` | Growth experiment details (bottles, measurements, plotting availability) |
| POST | `/api/growth/experiments/<id>/arms` | Add a bottle to an experiment (batch + condition) |
| POST | `/api/growth/experiments/<id>/measurements` | Record a measurement (multiple bottles and multiple measurements per day supported) |
| GET | `/api/growth/experiments/<id>/series` | Growth curve data (Warning/Error points can be filtered) |
| GET | `/api/growth/experiments/<id>/plot.png` | Growth curve PNG (returns 501 when plotting is unavailable) |
| POST | `/api/density/plan` | Cell use → target density (returns 501 when the algorithm is unavailable) |
| GET | `/api/transfection/defaults` | Transfection SOP defaults and plate presets (read-only) |
| POST | `/api/transfection/calc` | Calculate transfection amounts only (does not write to the database; supports presets, two-tube splitting, multiple groups per plate) |
| POST/GET | `/api/transfection/runs` | Save transfection records / list records (`TRANSFECT` action + formulation snapshot + optional output batch) |
| GET | `/api/transfection/runs/<id>` | Transfection record details (including formulation snapshots for each group) |
| POST/GET | `/api/transfection/runs/<id>/measurements` | Record/view transfection efficiency and viability (with replicate wells and RD/CV assessment) |
| GET | `/api/transfection/runs/<id>/card` | Printable transfection protocol card (HTML) |
| GET | `/api/transfection/runs/<id>/labels/<group>/<dna\|pei>` | DNA/PEI tube label (BMP; `?download=1` downloads as an attachment) |
| GET | `/transfection/plans` | Transfection experiment plan page (batch import form) |
| GET | `/transfection/plans/<id>` | Plan details (count update, dilution/concentration, save as transfection record) |
| GET | `/transfection/plans/<id>/sheet` | A4 protocol sheet (six condition boxes per page) |
| GET/POST | `/projects/new` | Create project (1–3 groups with batch/date/passage/medium/shaker + design sheet) |
| GET | `/projects`, `/projects/<id>` | Project list / project details and per-group plan generation |
| GET/POST | `/projects/<id>/edit` | Edit an unexecuted project and recalculate group plans |
| POST | `/projects/<id>/groups/<gid>/plan` | Generate the plan for group N |
| GET/POST | `/transfection/plans/<id>/process` | Transfection process tracking (D1/D3-5/harvest/expression/purity) |
| GET/POST | `/transfection/plans/<id>/measurements` | Multiple measurements for the same condition/stage/date |
| GET/POST | `/counts`, `/counts/<id>` | Basic count list / results and target search |
| POST | `/counts/<id>/import-growth`, `import-process` | Import growth measurement / transfection process measurement |
| GET | `/api/basic-counts/<id>` | Retrieve a basic count for the client |
| GET/POST | `/api/basic-counts` | Flet count list/create |
| GET | `/api/basic-counts/<id>/targets` | Flet target search |
| POST | `/api/basic-counts/<id>/import-growth`, `.../import-process` | Flet import of growth/process measurements |
| GET/POST | `/api/transfection/plans` | Plan list / JSON creation (`csv_text`) |
| GET/PATCH | `/api/transfection/plans/<id>` | Plan details / update count or conditions |
| POST | `/api/transfection/plans/<id>/run` | Save plan as a transfection record |
| GET | `/api/transfection/plans/import-template.csv` | Long-form CSV import template |
| GET | `/api/transfection/plans/<id>/export.csv`, `export.xlsx` | Export plan metadata and details |
| GET | `/api/label/<name>` | Label BMP (`?download=1` downloads as an attachment) |
| GET | `/api/preview/<name>` | Label PNG (for UI preview) |
| GET/POST | `/settings` | Process settings page (mobile-friendly) |

## Testing

```bash
python tests/run_all.py
```

The tests start and stop the server automatically, use a temporary database throughout, and cover the
core algorithms, HTTP API, and client flows.

## Repository layout

```
config.toml      device-layer configuration
server/          Flask services, calculation logic, and SQLite
client/          Flet client
tests/           tests (single command)
docs/            design and usage documentation
deploy/          systemd templates and installation scripts (long-running deployments)
run_server.sh    start the server
run_client.sh    start the client
```

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, testing, and
submission guidelines.

## License

This project is licensed under the MIT License. You may copy, modify, redistribute, and use it
commercially, provided that the original copyright and license notices are retained.
See [LICENSE](LICENSE) for the full text.
