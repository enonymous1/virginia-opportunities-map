# Updating the data

Checkers open **one tracking issue** per checker and **never
auto-commit figures**. A human reviews every refresh, and refresh
moves beyond the drift thresholds — wage ±15%, employment ±10%,
unemployment ±2 percentage points for any locality headline metric
— flag review in the issue before anything is accepted. This file
is the runbook the tracking issues point at.

## The checkers

| Checker | Schedule | Probe | Refresh action |
| --- | --- | --- | --- |
| LAUS | Monthly | CKAN `package_show` metadata/resource diff + one-series BLS API latest-period probe | Re-run the LAUS ingest; it **overwrites revised history**, never appends |
| QCEW | Monthly probe (quarterly + annual releases) | Next-period `data.bls.gov` file 404→200 (CSV header required) | Re-run the QCEW ingest; annual is a layer update, quarterly is panel freshness only |
| OEWS | Annual (~May–Jun) | Virginia Works LMI library listing for a new `IOWage-YYYY-00` file (the listing paginates deep — both targets are searched across pages, one shared fetch for the OEWS + projections arms) | Re-run the OEWS ingest; re-verify area crosswalks (CBSA redefinitions ride along) |
| Projections | LT biennial, ST annual, profiles ~annual | Library listing `iomatrix` upload URL/date/size + Community Profile PDF Last-Modified dates (recorded by HEAD at build/metadata time; a missing date is an actionable baseline finding) | Re-run the projections ingest; PDF-vs-matrix reconciliation guard must pass |
| ACS 5-year | Annual (Dec; next 5-year release may slip to Jan) | Summary-file listing + next-vintage file header (WAF fake-206 guard) | Re-run the ACS ingest |
| LODES | Annual (fall) | `va/version.txt` vintage + next-year OD file + recorded SHA-256 | Re-run the LODES ingest; verify per-file SHA-256 |
| BEA CAINC | Annual (late Nov/Dec) | Zip HEAD Last-Modified; on change, Virginia CSV member/footer confirms the vintage | Re-run the BEA ingest; assert the combined-area count |
| County Business Patterns | Annual | Census CBP release listing + next-vintage county zip (zip-magic guard) | Re-run the CBP ingest |
| EPI budgets | Annual (March) | Workbook hash + next-edition file; shared outcome with the companion budget map | Refresh the ratio denominator after the companion map refreshes; re-derive both ratios |

All nine probes run in the one monthly workflow
(`check-data-updates.yml`, 3rd of the month) because the annual
probes are cheap HEAD/range requests; LAUS sets the cadence. The
link checker (`check-links.yml`) runs weekly. Exit codes:
0 = nothing changed, 2 = changes found, 3 = probe failure. Both 2
and 3 open or update the single tracking issue; a probe failure is
"verify by hand", never silently green.

Run a probe locally (single line, PowerShell-safe):

```powershell
python tools/check_updates.py --offline
```

```powershell
python tools/check_updates.py --only laus,qcew --output-md findings.md
```

## Baselines: `data/source_metadata.json`

Probes diff live signals against recorded baselines, never against
hardcoded vintages. Each source entry carries provenance (name,
URL, vintage, retrieved date, upstream bytes/SHA-256, extract
files/rows, license, notes) and a `checker_baseline` object; flat
fields on the entry are read too, with `checker_baseline` winning.
A missing baseline is an actionable finding ("record the
baseline"), not a crash and not a silent pass — a watcher that
cannot diff cannot fire.

Baseline fields the checker reads, per source:

```json
{
  "laus": {"checker_baseline": {
    "ckan_dataset_id": "virginia-labor-force-and-unemployment-estimates-by-month-by-county",
    "metadata_modified": "<CKAN metadata_modified at refresh>",
    "resources": [{"id": "...", "name": "..."}],
    "latest_period": "YYYY-MM",
    "ckan_latest_period": "YYYY-MM (shipped/CKAN bulk latest)",
    "api_latest_period": "YYYY-MM (BLS API latest already known;
      the API runs about a month ahead of CKAN, and that known
      lag is not a change finding)",
    "bls_series_id": "LAUCN511770000000003"}},
  "qcew": {"checker_baseline": {
    "annual_year": 0, "quarterly_label": "YYYYQn"}},
  "oews": {"checker_baseline": {
    "iowage_file": "IOWage-YYYY-00.csv", "vintage_year": 0,
    "library_url": "<LMI Download Center Library URL>"}},
  "projections": {"checker_baseline": {
    "iomatrix_url": "<uploads/YYYY/MM/iomatrix.zip URL from the listing>",
    "iomatrix_last_modified": "<HEAD Last-Modified>",
    "iomatrix_bytes": 0,
    "profile_pdfs": [{"name": "...", "url": "...",
                      "last_modified": "<HEAD Last-Modified>"}]}},
  "acs": {"checker_baseline": {
    "vintage_year": 0,
    "url": "<.../summary_file/YYYY/table-based-SF/data/5YRData/acsdt5yYYYY-....dat>"}},
  "lodes": {"checker_baseline": {
    "version": "<Data Vintage token from va/version.txt>",
    "latest_year": 0,
    "od_main_sha256": "<published va_od_main_JT00_YYYY.csv.sha256sum
      value (hash of the decompressed CSV)>"}},
  "bea": {"checker_baseline": {"tables": {
    "CAINC30": {"last_modified": "<HEAD Last-Modified>"},
    "CAINC91": {"last_modified": "<HEAD Last-Modified>"}}}},
  "cbp": {"checker_baseline": {"vintage_year": 0}},
  "epi": {"checker_baseline": {
    "edition_year": 0, "url": "<fbc_data_YYYY.xlsx URL>",
    "upstream_bytes": 0, "upstream_sha256": "... (both describe
      the workbook itself, never the sibling extract CSV)"}}
}
```

## Refresh procedure (every source)

1. Read the tracking issue; confirm the new vintage is real (the
   probe signals are header/magic-guarded, but a human eyeballs the
   source page before a refresh commit).
2. Archive the prior canonical CSVs' vintage in the metadata
   (the metadata entry is replaced, the git history is the
   archive; do not keep stale copies in `data/`).
3. Re-run that source's ingest tool. Tools are standard-library
   only, download to `.cache/raw/<source>/` if missing, and support
   `--offline` (cache only, fail loud if absent) and `--cache-dir`.
   Heavy raw pulls (iomatrix, ACS summary files, IOWage) are
   stream-filtered and never committed.
4. Run the full gate, unpiped: data validation, generated-data
   sync, site checks, pytest, ruff. The guards in
   `docs/methodology.md` must pass; a guard failure means the
   refresh is wrong or the source changed shape — investigate,
   never loosen a guard to make a refresh pass.
5. **Drift review:** compare every locality headline metric against
   the committed vintage. Flag wage moves beyond ±15%, employment
   beyond ±10%, unemployment beyond ±2pp. For each flag, decide:
   real change, source revision, geography change, or parse error.
   Record the decision in the commit message. Never edit figures
   by hand to smooth a move.
6. Update `data/source_metadata.json`: new vintage, retrieval
   date, upstream bytes/SHA-256, extract rows, and the checker
   baseline, so the next probe diffs against the new vintage.
7. Regenerate the site payloads and the README generated-stats
   block from the canonical CSVs; update any vintage labels in
   docs. No hand-typed derived numbers.
8. Recapture screenshots if the UI or headline view changed
   visibly (`python tools/capture_screenshots.py`), and add a
   CHANGELOG entry under Unreleased.
9. Commit as one refresh commit per source; close the tracking
   issue with the commit reference. The checker never does any of
   this itself.

## Source-specific notes

- **LAUS:** refresh overwrites revised history. Keep the Oct 2025
  missing rows explicit; label the latest month preliminary and
  any 11-month annual average. Headline stays annual average /
  year-ago change (county data is not seasonally adjusted).
- **QCEW:** annual refresh updates the map layer and history;
  quarterly refresh updates the panel freshness line only, with
  over-the-year comparisons (Q4 is bonus-inflated). Sector
  suppression count is recorded and tolerance-checked.
- **OEWS:** a new vintage can carry CBSA redefinitions — rebuild
  and re-partition the crosswalks, and re-check the LWDA/MSA
  median sanity bands. Absent occupations stay "not published".
- **Projections:** filter `matincode=000000` for occupation totals
  (unfiltered rollups inflate ~20×); PDF openings must reconcile
  with matrix major-group totals or the build fails. Watch the
  15-vs-14 LWDA mapping when Hampton Roads boundaries move.
- **ACS:** summary files only (Census API is key-gated). MOEs for
  every estimate; sentinel cells filtered and counted. The WAF
  fake-206 means status codes are not a publication signal — the
  `GEO_ID|` header is.
- **LODES:** verify per-file SHA-256 against the published sums;
  keep the JT00/JT01 choice documented and guarded; destination
  shares keep an explicit out-of-state remainder.
- **BEA:** assert the area count (105 at launch: 82 standalone +
  23 combined) and that
  no suppressed cells appeared in the lines used; combined-area
  names are generated from member lists. A dead table name can
  answer HTML with a success status — check content type.
- **CBP:** panel concentration row only; employment by size class
  is not published in the county file, so keep the bounded-range
  presentation (never a point share) plus the private-only, lag,
  and noise/withholding labels with the figure.
- **Roads:** annual TIGER/Line primary-roads vintage; rerun
  `tools/build_roads.py` (shield anchors snap to their routes
  and fail loud past 12px, so a renumbering surfaces), then
  `tools/build_metadata.py`. Orientation only — the monthly
  checker does not probe it.
- **EPI:** denominator only. Refresh after the companion budget
  map, re-derive both ratios, and keep the CC BY-NC-SA attribution
  and changes note current. No monetization change rides along
  with a data refresh.

## Known-block paths (do not retry blindly)

- `www.bls.gov` HTML/bulk (including OEWS bulk zips) and
  `download.bls.gov` flat files: Akamai 403 from datacenter IPs.
  Use `data.bls.gov` (QCEW) and `api.bls.gov` (LAUS probe);
  OEWS comes from Virginia Works IOWage.
- Census API: key-gated (302 to a missing-key page). ACS uses
  table-based summary files; no secret is stored for this repo.
- CKAN projections CSV: stale 2020–2030 vintage, NO-GO. Projections
  come from the Virginia Works library listing (iomatrix + PDFs).
- Virginia Works upload URLs embed the upload month: probe the
  library listing, never a constructed URL. The OEWS delineation
  file there is stale; crosswalks are rebuilt in-repo.
- Bot-blocked link-check hosts (data.virginia.gov, www.epi.org,
  www.bls.gov, download.bls.gov) report as verify-by-hand in the
  weekly link check, not as broken links. The bare route names
  `https://api.bls.gov` and `https://apps.bea.gov/regional/zip/`
  quoted in the docs are allowlisted by exact URL for the same
  reason (403 to probes, real endpoints under them work); a 403
  on an actual file under those hosts still reports broken.
