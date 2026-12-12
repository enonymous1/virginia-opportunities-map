# Where Work Pays in Virginia

[![CI](https://github.com/enonymous1/virginia-opportunities-map/actions/workflows/ci.yml/badge.svg)](https://github.com/enonymous1/virginia-opportunities-map/actions/workflows/ci.yml)
[![Pages](https://github.com/enonymous1/virginia-opportunities-map/actions/workflows/pages.yml/badge.svg)](https://github.com/enonymous1/virginia-opportunities-map/actions/workflows/pages.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![EPI-derived data: CC BY-NC-SA 4.0](https://img.shields.io/badge/EPI--derived%20data-CC%20BY--NC--SA%204.0-lightgrey.svg)](data/LICENSE)

Interactive map of jobs, pay, unemployment, commuting, and projected growth across Virginia's 133 counties and independent cities — workplace, residence, and labor-market-area views with open data.

**Licensing split (read before reusing anything):** the code is
[MIT](LICENSE). The EPI-derived fields — the one-adult budget used
as the denominator of the two pay-vs-make-it ratios, and the ratios
themselves, wherever they appear — are **CC BY-NC-SA 4.0**
(Economic Policy Institute, Family Budget Calculator; attribution
and changes note in [data/NOTICE](data/NOTICE)). This is a
non-commercial site: no ads, paywall, or sponsor solicitation, and
the combined dataset is never relicensed MIT. Every other layer
keeps its source's terms — federal layers are public domain, the
Virginia Works layers carry attribution with no license specified
upstream; see [data/NOTICE](data/NOTICE) and
[docs/data-sources.md](docs/data-sources.md). Downloadable is not
the same as unrestricted.

Live site: https://enonymous1.github.io/virginia-opportunities-map/

Companions: the [Virginia sales tax map](https://enonymous1.github.io/virginia-sales-tax-map/)
and [What It Takes to Make It in Virginia](https://enonymous1.github.io/virginia-make-it-map/).

## What it looks like

| <img src="screenshots/desktop-dark.png" width="480" alt="Where Work Pays in Virginia on desktop, dark mode: perspective toggle and controls above the map"> | <img src="screenshots/desktop-light.png" width="480" alt="The same page, light mode"> |
| --- | --- |

| <img src="screenshots/mobile-dark.png" width="300" alt="Where Work Pays in Virginia on a phone, dark mode"> | <img src="screenshots/mobile-light.png" width="300" alt="The same page, light mode"> |
| --- | --- |

Four screenshots — desktop (1440×900) and mobile (390×844), each in
dark and light — captured from the real site by
`tools/capture_screenshots.py`; `screenshots/manifest.json` records
the commit they were taken at, so a stale shot is detectable.

## The question, and the three geographies

*Where is the work in Virginia, what does it pay, how tight is the
local labor market, and where is it growing?* The honest answer
depends on which geography a number describes, so the headline
control is a perspective toggle and every figure names its basis
and vintage:

- **Jobs located here** (workplace) — QCEW covered employment and
  mean pay per job located in the locality, jobs per 100 resident
  workers, employment growth, ownership shares, and mean pay
  against a one-adult budget.
- **Workers who live here** (residence) — LAUS unemployment, ACS
  median earnings (with margins of error), labor-force
  participation, degree share, share working in the home locality,
  commute and work-from-home.
- **Labor-market area** — OEWS median wage and Virginia Works
  projected growth and openings for the surrounding LWDA (or BLS
  metro/nonmetro area), labeled as area figures, never as locality
  figures.

There is no composite "opportunity score" and this is not a job
board: no live postings, no posting counts, no employer ratings.
Job search links out to Virginia Workforce Connection.

Why the separation matters, in one locality (audit figures, each
labeled): Spotsylvania County has 38,037 covered jobs paying a
mean $1,044/week (BLS QCEW, 2025 annual, place of work), a labor
force of 76,355 residents (BLS LAUS, Sep 2026 preliminary,
residence), only 25.7% of resident job-holders working in-county
(Census LEHD LODES8, 2024), a 37.7-minute mean commute (ACS 2024
5-year), and a +$3.25B BEA residence adjustment for the combined
Spotsylvania + Fredericksburg area (BEA CAINC, 2025). Any single
"opportunity" number for Spotsylvania would be a lie by omission.

<!-- GENERATED:stats -->
## Headline figures (measured from the canonical data)

- **133 of 133** Virginia counties and independent cities in every
  locality layer; **14** LWDAs, **15** BLS metro/nonmetro areas,
  **105** BEA areas, and a **45**-county out-of-state ghost ring.
- Virginia covered employment was **4,149,424** jobs in
  QCEW 2025 annual data, with mean pay of **$1,540/week**
  per covered job (place of work; includes part-time jobs and bonuses).
- The statewide OEWS median annual wage for all occupations was
  **$55,690** in May 2025 (mean $74,040/year).
- Initial page payload is **221,751 bytes gzip** for HTML, CSS,
  JavaScript, site data, and map geometry; the occupation explorer's
  lazy-loaded data adds **259,883 bytes gzip** only when opened.
<!-- /GENERATED:stats -->

## What the map shows

- **Choropleth of all 133 localities** for the workplace and
  residence metrics, with fixed legend breaks per metric (switching
  locality or perspective never silently re-scales color meaning),
  plus a muted ghost ring of bordering out-of-state counties on the
  QCEW/LAUS layers — context only, hover values, no ratio.
- **Locality detail panel** — the three-geography profile: jobs
  located here (employment, establishments, mean pay, growth,
  ownership and sector mix with suppressed cells shown as
  suppressed), workers who live here (unemployment, earnings ±MOE,
  participation, education, industry mix), commute destinations and
  origins, area pay and projected growth/openings, both
  pay-vs-make-it ratios with their exact labels, and BEA income
  composition for the named combined area. Rank/percentile per
  metric; compare-two localities; deep links.
- **Occupation explorer** — pick an occupation (default Software
  Developers, 15-1252) for its LWDA map and table (employment,
  median wage, 25th–75th percentiles), statewide figures, projected
  change, openings where published, and a Virginia High Demand
  badge where listed. Geography toggle LWDA / BLS MSA-nonmetro
  renames every figure; an occupation absent in an area renders
  "not published", never zero. Projected openings by detailed
  occupation and region are not published in downloadable form —
  the site shows detailed-occupation growth and major-group/top-20
  openings, and says which is which.

Methodology, assumptions, and caveats:
[docs/methodology.md](docs/methodology.md). Sources and provenance:
[docs/data-sources.md](docs/data-sources.md) and
`data/source_metadata.json`. Refresh runbook:
[docs/updating-data.md](docs/updating-data.md).

## Data

Canonical CSVs in `data/` (downloadable from the site), joined on
5-digit FIPS, suppressed/absent cells kept as explicit states and
never zero-filled:

- Workplace: `qcew_locality.csv`, `qcew_history.csv`,
  `qcew_sectors.csv`, `qcew_quarterly.csv`, `ghost_counties.csv`,
  `cbp_locality.csv`
- Residence: `laus_monthly.csv`, `acs_residents.csv`,
  `commute_locality.csv`, `commute_destinations.csv`
- Area: `oews_areas.csv`, `oews_occupations.json`,
  `projections_lwda.csv`, `projections_openings.csv`,
  `projections_state.csv`, `bea_areas.csv`
- Crosswalks and reference: `localities.csv`,
  `crosswalk_lwda.csv`, `crosswalk_msa.csv`, `crosswalk_bea.csv`,
  `crosswalk_projections_lwda.csv`, boundaries
  (`virginia-localities.geojson`, `map_paths.json`,
  `ghost_paths.json`), provenance (`source_metadata.json`)
- Ratio denominator (CC BY-NC-SA 4.0): `epi_ratio.csv`

`data/site_data.json` is generated from the canonical CSVs;
`tools/validate_data.py` enforces build-failing guards (133/133
FIPS joins, crosswalk partitions, suppression states, derived
fields recomputed, attribution present). A monthly checker probes
the nine upstream sources and opens one tracking issue — it never
auto-commits figures, and refresh moves beyond the drift
thresholds (wage ±15%, employment ±10%, unemployment ±2pp) flag
human review. See [docs/updating-data.md](docs/updating-data.md).

## Themes

The header picker has two groups: **Mode** (Light / Dark / Auto)
and **Palette** — five palettes, each with a light and a dark
variant, previewable live from the picker (swatches show the
palette's background, surface, and accent for the current mode).
Every palette's text, muted, and accent-text colors meet WCAG AA
contrast (at least 4.5:1) on its background, surface, and accent
in both modes; a test computes the ratios from the CSS tokens.
Forest is this site's default palette.

| Palette | Light accent | Dark accent |
| --- | --- | --- |
| Slate | `#0b5cad` | `#4da3e8` |
| Ocean | `#0e7490` | `#38bdf8` |
| Forest (default) | `#2f7d32` | `#7bc96f` |
| Ember | `#b45309` | `#f59e0b` |
| Plum | `#7e22ce` | `#c084fc` |

## Local development

Serve the repo root (next-available-port rule; the printed URL is
the one to open):

```powershell
python tools/serve.py
```

## Checks

Install the dev tools first (pytest and the pinned ruff; the site
and tools themselves have no runtime dependencies), then run the
same gates CI runs. The JavaScript syntax checks need Node.

```powershell
pip install -r requirements-dev.txt
```

```powershell
python tools/validate_data.py
```

```powershell
python tools/build_data.py --check
```

```powershell
python tools/check_site.py
```

```powershell
python tools/check_map_fold.py
```

The fold check measures the map's position in headless Chrome
(DevTools pipe, POSIX only) and asserts it stays above the fold
at 1440x900 and 390x844; it also runs inside the pytest suite
where a browser is available.

```powershell
python tools/build_site.py
```

```powershell
node --check assets/js/theme-picker.js
```

```powershell
node --check assets/js/app.js
```

```powershell
python -m pytest
```

```powershell
ruff check --no-cache tools/ tests/
```

## Deployment

Pushing to `main` runs CI and the Pages workflow (validate →
build → deploy as separate jobs; only staged site files are
published). See [docs/workflows.md](docs/workflows.md) for every
workflow and action used, with vendor, link, and typical usage.

First-push / deployment checklist:

1. Create the empty GitHub repository, extract the delivery zip
   fresh, and push `main`. Until the repo exists, the CI/Pages
   badges at the top of this README do not resolve.
2. In the GitHub repo settings, set the Pages source to
   **GitHub Actions**. Until Pages is enabled and the first deploy
   finishes, the live-site link above does not resolve.
3. Enable **private vulnerability reporting** (repo **Security**
   tab → **Report a vulnerability** setup), so the reporting route
   in [SECURITY.md](SECURITY.md) actually works.
4. Set the repository description and topics (single line,
   PowerShell-safe):

   ```powershell
   gh repo edit enonymous1/virginia-opportunities-map --description "Where Work Pays in Virginia: jobs, pay, unemployment, commuting, and projected growth across 133 counties and independent cities" --add-topic virginia --add-topic labor-market --add-topic open-data --add-topic choropleth --add-topic qcew
   ```

5. Confirm the badges and the live link resolve after the first CI
   and Pages runs complete, then tag `v1.0.0-rc.1`, verify the
   release assets, and tag `v1.0.0` on the same commit.

## Project layout

```text
index.html                 map page
404.html                   not-found page
assets/css/site.css        styles, theming, scrollbars, ramps
assets/js/app.js           map application
assets/js/theme-picker.js  mode + palette picker
data/                      canonical CSVs, generated JSON, licenses
tools/                     stdlib-only Python tools
tests/                     pytest guards
docs/                      methodology, sources, updating, workflows
screenshots/               README shots + manifest
.github/                   workflows + Dependabot config
pyproject.toml             ruff/pytest configuration
requirements-dev.txt       dev-only tools (pytest, pinned ruff)
CHANGELOG.md               release history
CONTRIBUTING.md            contribution gates and ground rules
SECURITY.md                vulnerability reporting
LICENSE                    MIT license for the code
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Security reports:
[SECURITY.md](SECURITY.md).

## License

Code: [MIT](LICENSE). EPI-derived fields (budget denominator and
both ratios): [CC BY-NC-SA 4.0](data/LICENSE) with attribution in
[data/NOTICE](data/NOTICE). Other data keeps its sources' terms.
