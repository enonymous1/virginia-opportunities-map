# Data sources

Canonical CSVs live in `data/`; `data/site_data.json` and
`data/oews_occupations.json` are generated and never hand-edited.
Exact URLs, vintages, retrieval dates, upstream sizes, SHA-256
hashes, and checker baselines are recorded in
`data/source_metadata.json`; this file is the human-readable map of
what each layer is, which geography it describes, and how it is
reached. Every source below was downloaded and joined against the
133-locality reference in the 2026-12-11 data audit; launch
vintages are the audit vintages, and the metadata file is the
authority after each refresh.

Join key everywhere: **5-digit FIPS**. Suppressed or absent cells
are explicit states in the canonical files, never zero-filled.

## Summary

| Source | Layer | Geography basis | Launch vintage | License |
| --- | --- | --- | --- | --- |
| BLS QCEW | Covered jobs, mean pay, ownership, sectors, history | Workplace, 133/133 + ghost ring | Annual 2025; quarterly 2026 Q2 panel-only | Public domain |
| BLS LAUS | Labor force, unemployment | Residence, 133/133 + ghost ring | Monthly history; latest preliminary month | Public domain |
| OEWS via Virginia Works IOWage | Occupation employment and wages | Labor-market area (14 LWDA / 15 MSA-nonmetro) | May 2025 | BLS public domain; state extensions attribution, license not specified |
| Virginia Works projections | Employment change; openings (PDFs) | LWDA (merged 14-area scheme) + state | LT 2022–2032; ST 2025–2027 state | Attribution, license not specified |
| Census ACS 5-year | Earnings, participation, education, commute, industry mix | Residence, 133/133 | 2024 5-year | Public domain |
| Census LEHD LODES8 | Commute flows, in-locality share, wage tiers | Residence ↔ workplace, block rollup | 2024 | Public domain |
| BEA CAINC | Personal income composition, residence adjustment | 105 areas: 82 standalone + 23 combined (not 133) | 2025 | Public domain |
| County Business Patterns | Establishment size concentration | Workplace (private), 133/133 | 2023 | Public domain |
| EPI Family Budget Calculator | One-adult budget — ratio denominator only | Residence locality, 133/133 | 2026 edition, 2025 dollars | **CC BY-NC-SA 4.0** |
| Census cartographic boundaries | Locality and ghost-ring geometry | — | 2025 boundary file | Public domain |
| Census TIGER/Line primary roads | Interstate/U.S.-route orientation layer, shields, label anchors | — (orientation only) | tl_2025_us_primaryroads | Public domain with acknowledgment |

## BLS QCEW — workplace foundation

- Route: `https://data.bls.gov/cew/data/api/{year}/{qtr|a}/area/{fips}.csv`
  per locality, plus `industry/10.csv` for history and the ghost
  ring. **Never `www.bls.gov` / `download.bls.gov`** — Akamai
  answers 403 to datacenter IPs (see Known blocks).
- Canonical: `qcew_locality.csv`, `qcew_history.csv`,
  `qcew_sectors.csv`, `qcew_quarterly.csv`, `ghost_counties.csv`.
  Raw per-locality files are never committed.
- What it measures: covered employment (excludes most
  self-employment, military, and some farm/domestic work) and
  **mean** pay per covered job located in the locality, including
  part-time jobs and bonuses. A mean, not the typical job.
- Suppression: total and ownership levels are unsuppressed for all
  133 localities; private 2-digit sector cells are heavily
  suppressed (986 of 2,551 present cells, 38.6%, in the 2025
  annual audit) and ship as an explicit `suppressed` state.

## BLS LAUS — residence tightness

- Route: data.virginia.gov CKAN bulk CSV
  (`virginia-labor-force-and-unemployment-estimates-by-month-by-county`,
  monthly history from 1990, 133/133) for the refresh, plus a
  one-series BLS public API probe (`https://api.bls.gov`) for
  freshness. No API key and no stored secret; the full API refresh
  route is deliberately not used.
- Canonical: `laus_monthly.csv`. Refresh **overwrites revised
  history**, never appends: annual revisions rewrite several years.
- Caveats: county series are **not seasonally adjusted** (headline
  is the annual average and the year-ago change, never
  month-to-month); the latest month is preliminary; **Oct 2025 is
  missing for all 133 localities** (federal lapse) and ships as an
  explicit missing row — the 2025 annual average is an 11-month
  average and is labeled as such.

## OEWS via Virginia Works IOWage — occupation pay, area geography

- Route: the IOWage CSV from the Virginia Works LMI Download
  Center Library
  (https://virginiaworks.gov/im-an-employer/plan/view-labor-market-information/lmi-download-center-library/),
  stream-filtered; the raw file is never committed. BLS OEWS bulk
  downloads are Akamai-blocked and are not a route.
- Canonical: `oews_areas.csv`, `oews_occupations.json` (lazy-loaded
  explorer payload).
- Geographies: state, 14 LWDAs, and 15 BLS MSA/nonmetro areas
  (with VA-Part variants for cross-state metros); both systems
  partition the 133 localities exactly once. Every figure names
  its system and area. LWDA values and entry/experienced wages are
  LEWIS-modeled by Virginia Works, not BLS-validated official
  series, and are labeled so. PDC/VCCS geographies do not partition
  and are omitted.
- Suppression/absent: an occupation not published in an area is
  "not published (small employment)", never zero. The Virginia
  Works delineation file is stale (extinct localities, old CBSA
  definitions); crosswalks are rebuilt in-repo, never copied from
  it.

## Virginia Works projections — future, openings gap stated

- Employment change: the `iomatrix` staffing-matrix file from the
  same library listing, stream-filtered to occupation totals
  (`matincode=000000`; the raw inner file is ~500 MB and is never
  committed, and unfiltered rollup rows inflate counts ~20×).
  Long-term 2022–2032 by LWDA; short-term state-only. There are no
  county projections.
- Openings: replacements/growth/total openings exist only in the
  LWDA Community Profile PDFs (major groups + top-20
  growth/declining occupations), parsed and reconciled against the
  matrix totals. **Projected openings by detailed occupation and
  region are not published in downloadable form** — the site says
  so wherever openings appear.
- Canonical: `projections_lwda.csv`, `projections_openings.csv`,
  `projections_state.csv`, `crosswalk_projections_lwda.csv`.
- Scheme check: period-32 projections already use the merged
  14-LWDA scheme (Greater Peninsula folded into Hampton Roads), so
  `crosswalk_projections_lwda.csv` is a 1:1 identity mapping. The
  separate Greater Peninsula profile PDF is a stale period-30
  vintage and is deliberately excluded.
- The CKAN projections CSV is a stale 2020–2030 vintage: **NO-GO**,
  ignored by the checker and the refresh.

## Census ACS 5-year — residence backbone

- Route: table-based summary files from
  `https://www2.census.gov/programs-surveys/acs/summary_file/`
  (the Census API is key-gated; no key is used). Heavy national
  files are stream-filtered; raw files are never committed.
- Canonical: `acs_residents.csv`, with a margin of error (90%
  confidence) for every estimate. Sentinel cells are filtered and
  counted in the metadata.
- Caveats: 5-year pooling lags turning points; small-locality
  values carry wide MOEs (shown, and rank emphasis is suppressed
  when the relative MOE exceeds 25%); ACS unemployment is a
  reference-week pooled estimate and is never mixed into the LAUS
  series; there is no both-sexes full-time year-round median in the
  detailed tables, so the all-workers median and the male/female
  FTYR pair are shown, labeled.

## Census LEHD LODES8 — commuting

- Route: `https://lehd.ces.census.gov/data/lodes/LODES8/va/`
  (OD main + aux + neighbor-state aux, RAC, WAC; per-file SHA-256
  sums published alongside). Aggregated to locality level; raw
  block-pair files are never committed.
- Canonical: `commute_locality.csv`, `commute_destinations.csv`
  (top destinations/origins per locality, including out-of-state).
- Caveats: jobs, not people (the JT00 all-jobs variant counts
  secondary jobs; the choice is documented in the metadata);
  self-employed workers are excluded; small counts are
  noise-infused (locality rollups are fine); earnings tiers are
  fixed nominal thresholds, so tier shares compare within a year,
  not across years. The 2024 vintage lag is stated wherever LODES
  sits next to fresher layers.

## BEA CAINC — income composition, combined areas

- Route: bulk zips at `https://apps.bea.gov/regional/zip/`
  (CAINC30 + CAINC91). Dead table names can answer HTML with a
  success status; content type is checked before trusting a
  download.
- Canonical: `bea_areas.csv` keyed by BEA area with member
  localities listed. **105 areas, not 133** (82 standalone plus 23
  combined areas covering 51 localities): small independent
  cities are combined with surrounding counties, and the panel
  always names the combined area. Never a 133-locality choropleth.
- Earnings-per-job / proprietor employment series ended in 2022
  and are not used as current data; proprietors' income share from
  CAINC30 is the current series.

## County Business Patterns — panel context

- Route: Census CBP release listing at
  `https://www2.census.gov/programs-surveys/cbp/datasets/`.
- Canonical: `cbp_locality.csv`. Panel row only in v1. The county
  file does **not** publish employment by establishment-size class,
  so there is no honest point estimate for the share of private
  employment in establishments with 500+ employees: the panel shows
  a bounded range ("at least X%", with min/max bounds and an
  explicit state), never a single share. Labeled private-only with
  its ~2-year lag and noise/withholding caveat. Excludes most
  government and agriculture.

## EPI Family Budget Calculator — ratio denominator only

- One-adult budget per locality (`epi_ratio.csv`), reused from the
  companion budget map's Virginia extract. It appears on this site
  **only** as the denominator of the two pay-vs-make-it ratios
  (see `docs/methodology.md` for the exact labels); it is not a
  layer of its own here.
- Licensing: **CC BY-NC-SA 4.0** for the budget and both derived
  ratios wherever they appear (`data/LICENSE`, attribution in
  `data/NOTICE`). The site is non-commercial and carries no
  sponsor solicitation; the combined dataset is never MIT.

## Roads (orientation only)

- Route: `https://www2.census.gov/geo/tiger/TIGER2025/PRIMARYROADS/tl_2025_us_primaryroads.zip`
  (38,379,400 bytes upstream; SHA-256 in `source_metadata.json`).
- Canonical: `road_paths.json`, built by `tools/build_roads.py`.
  Interstate routes are `RTTYP I` with plain `I-<number>` names
  (business/HOV variants excluded); U.S. routes `RTTYP U`; named
  duplicates of the same corridors (`RTTYP M`) and state routes
  are not shipped — state numbers repeat across bordering states
  and the primary-roads subset would read as a complete network.
- Geometry is projected with the same Virginia Albers/viewBox as
  the locality paths, clipped at build time to the drawn
  geography (133 localities + 45 ghost counties, parsed from
  the shipped path files; corridors cross the ghost ring and
  end at its edge, routes wholly outside drop out), and
  Douglas-Peucker simplified in
  viewBox pixels (0.55px interstate, 0.7px U.S.). Shield anchors
  are curated lon/lat snapped to their route at build time (fail
  loud past 12px); locality label anchors are largest-polygon
  centroids. Lazy-loaded after first paint, default on.
- No figure is derived from roads; they imply nothing about why
  a value is high or low.

## Boundaries and crosswalks

- Locality geometry from the Census cartographic boundary file,
  reused via the companion sales-tax map; ghost-ring geometry from
  the same boundary vintage for bordering out-of-state counties.
  Boundaries are statistical, not legal land descriptions.
- `crosswalk_lwda.csv` (14 areas), `crosswalk_msa.csv` (15 areas),
  `crosswalk_bea.csv` (105 areas), and
  `crosswalk_projections_lwda.csv` (1:1 onto the merged 14 LWDAs)
  are canonical
  CSVs built and partition-guarded in-repo, never hand-maintained
  in JavaScript.

## Rejected / link-out

- **Job postings** (Virginia Workforce Connection counts, NLx,
  LinkedIn, Glassdoor): scrape-only or approved-user-only, with
  dedup/ghost opacity. Link out to Virginia Workforce Connection
  (https://vawc.virginia.gov) for applying; never present posting
  counts as openings.
- **WARN layoff notices**: link-out in v1 (federal thresholds
  only, multi-location rows, revisions, no bulk download).
- **FRED county series**: mirrors of BLS/BEA/Census; fetch the
  underlying series for clean provenance.
- **VEDP announcements**: promised jobs, no realized/verification
  field. Not data.

## Known blocks

- `www.bls.gov` HTML/bulk and `download.bls.gov` flat files:
  Akamai 403 from datacenter IPs. Machine routes are
  `data.bls.gov` (QCEW) and `api.bls.gov` (LAUS probe).
- Census API: key-gated. ACS uses summary files; the Census WAF
  serves a "Request Rejected" page with HTTP 206 for
  not-yet-published files, so the checker requires the `GEO_ID|`
  pipe header as the publication signal.
- CKAN projections CSV: stale vintage, NO-GO (above).
- Virginia Works upload URLs embed the upload month: probe the
  library listing, never a constructed URL.
