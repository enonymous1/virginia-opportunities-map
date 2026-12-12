# Changelog

All notable changes to Where Work Pays in Virginia are documented here.
The format follows Keep a Changelog, and versions follow
Semantic Versioning where the project is versioned.

## [Unreleased]

### Fixed

- Nav scrollspy pill now reflects the section on screen:
  clicking Methodology or Locality no longer leaves the
  previous pill lit, Sources can light (it was missing from
  the spy list), cold clicks below the lazy-loaded occupation
  explorer wait for it before jumping, hash deep links land
  on their section, and the section hash survives URL sync.
  Guarded by `tools/check_scrollspy.py`.

### Changed

- Hero above the map card is static (title + three-views
  lede); the perspective heading and description moved
  inside the card with the toggle that changes them.

- Navbar is a right-aligned joined pill group hugging the theme
  button (AdminLTE/Bootstrap nav-pills pattern adapted to the
  site's own CSS), sibling-map links separated by a divider with
  an external mark; the perspective toggle is a joined
  button-group radiogroup with arrow-key navigation.
- Palette fixed to Slate: the five-palette picker was removed
  (Light/Dark/Auto remains), and a stored palette choice from
  before is cleared on load.

## 1.0.0 - 2026-12-11

### Added

- Perspective toggle as the headline control — jobs located here
  (workplace), workers who live here (residence), labor-market
  area — with the metric list, legend, and definition line swapped
  per perspective; no number is silently reused across bases.
- Choropleth of all 133 Virginia localities: QCEW mean weekly wage
  (default view), covered jobs per 100 resident workers,
  employment growth, ownership shares, and mean pay against a
  one-adult budget; LAUS unemployment, ACS median earnings,
  participation, degree share, in-locality work share, commute and
  work-from-home; OEWS area median wage, projected growth, and
  annual openings per 1,000 jobs. Fixed legend breaks per metric.
- Ghost neighbor ring of bordering out-of-state counties on the
  QCEW/LAUS layers (muted, hover values, context only).
- Locality detail panel: three-geography profile with sector mix
  (suppressed cells explicit), commute destinations/origins, area
  pay and projections, both pay-vs-make-it ratios with exact
  labels, BEA combined-area income composition, ranks, and
  compare-two localities with deep links.
- Occupation explorer (LWDA primary, BLS MSA/nonmetro toggle):
  employment, median and percentile wages, projected change,
  major-group/top-20 openings with the detailed-openings gap
  stated, high-demand badge, suppressed/absent rendered as
  "not published".
- Canonical CSVs with build-failing validation guards, generated
  site payload, monthly data checker (nine sources, one tracking
  issue, drift thresholds, never auto-commits) and weekly link
  checker.
- Light/Dark/Auto theme picker with five palettes (Forest
  default), themed scrollbars, split validate/build/deploy Pages
  workflow, grouped monthly Dependabot, standard four-screenshot
  set.
- Licensing split: code MIT, EPI-derived ratio fields
  CC BY-NC-SA 4.0, other layers keep their sources' terms.
