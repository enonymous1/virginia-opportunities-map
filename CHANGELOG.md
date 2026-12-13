# Changelog

All notable changes to Where Work Pays in Virginia are documented here.
The format follows Keep a Changelog, and versions follow
Semantic Versioning where the project is versioned.

## [Unreleased]

### Added

- Interstates + zoom labels: interstate routes (Census
  TIGER/Line 2025 primary roads, public domain) drawn thin and
  muted with a subtle casing over the ghost ring, default on
  with an aria-pressed toggle (deep link `roads=0`), shield
  labels tiered by zoom (primary I-64/66/77/81/85/95 at state
  view, auxiliaries and neighboring-state primaries as room
  allows), and U.S. routes at deep zoom. State routes are not
  shipped: their numbers repeat across bordering states and the
  primary-roads file carries only a selected subset. Zooming
  in adds collision-checked locality names (larger localities
  and independent cities first, selected/compare always), then
  the current layer's value under each name — omitted on
  wider-region layers, "not published" where withheld, never
  zero. Labels/shields are counter-scaled to screen pixels and
  pointer-events none. Orientation geometry lazy-loads after
  first paint (9,991 bytes gzip, own budget cap), so the
  initial payload stays under its 256 KiB budget. Captioned
  "Interstates shown for orientation" in the map card,
  How-to-read, Methodology, and Sources; no figure is derived
  from roads. Road lines are clipped at build time to the
  drawn geography (Virginia + grey neighbor ring), so they end
  at the ring's edge instead of wandering over empty
  background; the toggle carries an eye / crossed-eye icon.

### Changed

- Header brand carries the favicon mark left of the title on
  both pages (definite 28px size, decorative), and meta lines
  use pipe separators site-wide ("Counted where: place of
  work | Source: ... | $/week | Grey = ...") instead of
  middle dots, which nearly vanished at small size in dark
  mode. Fold (452px desktop / 692px mobile) and 0.0px card
  stability unchanged in both fonts.

- Map controls are one top-left stack: Interstates toggle,
  joined vertical zoom +/-, and an icon reset (accessible name
  "Reset zoom") below, instead of zoom/reset in the
  bottom-right corner. On the short mobile map the vertical
  stack would cover the southwest tip, so mobile puts a
  joined horizontal zoom +/- and reset in a row under the
  toggle (36px targets, no locality underneath); desktop
  targets stay 44px.

- Card header bands: every top-level card (map, locality
  detail, compare, occupation explorer, and
  definitions/methodology/sources) now opens with a full-bleed
  header band carrying its heading, muted description, and
  view switch where one exists (the perspective toggle sits
  right of the map heading on desktop); inputs stay in the
  card body. Compare, explorer, and explainers became cards
  to match. Header text contrast is computed in tests, card
  stability stays 0.0px across perspectives/metrics in both
  fonts, and the desktop map top improves while the mobile
  fold budget still holds.

- Clarity pass on the map card: the bordered "Place of work"
  pill (which looked like a button and was not one) is now a
  plain "Counted where:" label, and legend Compare/Selected
  tags and the explorer badge lost their pill borders too.
  Selects use a custom caret inset from the right edge with
  padding so text never underlaps it. Every metric's source
  line and definition now expands its acronyms at point of
  use (federal job count (QCEW), resident survey (ACS), and
  so on; official expansions in the glossary), "resident
  workers" is defined where jobs-per-100 first appears with a
  worked reading (48 = 48 jobs here per 100 resident
  workers), and the federal-share definition states that
  contractors count as private and uniformed military jobs
  are generally not in the count. Card region reserves were
  re-measured for the longer copy; map top and card height
  stay constant across perspectives/metrics in both fonts.

### Fixed

- Scrollspy reading line is now one rule everywhere (18% of
  viewport height, never above the sticky header + 20px),
  replacing the header line plus tuned tail-zone percentages
  (40%/36%/29%) that broke in CI three times as content
  shifted the page tail. At 1920×1080 in CI geometry the
  194px line centres the measured window (explainers heading
  104 after scrolling up from the Methodology landing,
  Sources heading 287 after scrolling up from the bottom),
  with ~90px clearance both sides; the guard also scrolls
  headings to line ± 60px.
- Methodology nav link now opens the Methodology accordion
  (it pointed at the section heading and opened nothing,
  while Sources opened its accordion). The scrollspy pill
  still covers the whole Definitions/methodology/sources
  block, and `#explainers` deep links still land on the
  heading. Guarded by `tools/check_scrollspy.py`, which now
  asserts the target accordion is open after nav clicks and
  hash loads.
- Nav scrollspy pill now reflects the section on screen:
  clicking Methodology or Locality no longer leaves the
  previous pill lit, Sources can light (it was missing from
  the spy list), cold clicks below the lazy-loaded occupation
  explorer wait for it before jumping, hash deep links land
  on their section, and the section hash survives URL sync.
  At tall viewports (1920×1080 and up) the Methodology
  landing clamps to max scroll, which slipped the pill to
  Sources; a click now locks the pill to the clicked section
  until the reader scrolls away from the landing.
  Guarded by `tools/check_scrollspy.py`
  (desktop, mobile, and tall viewports).

- Map card no longer jumps when switching perspective or
  metric: each card region (description, controls, basis
  line, legend, metric definition below the map, ghost
  caption, histogram title/legend/caption) reserves its
  measured maximum height, and the longest copy was trimmed
  where it saved a whole line. Map top and card height are
  constant across all 3 perspectives × 14 metrics at desktop
  and mobile, default font and DejaVu. Guarded by
  `tools/check_card_stability.py`.
- Wider region now uses the same map frame as the other
  perspectives: the 45-county ghost ring of bordering
  out-of-state counties draws grey on every layer (it was
  previously limited to the weekly-wage and unemployment
  layers, so the area view appeared to float on a different
  map). Ghost values are still claimed only where published;
  other layers label the ring "outside Virginia, context
  only (no value on this layer)".
- Charts render as `div role="img"` instead of
  `figure role="img"` (not an allowed role on `figure`;
  axe `aria-allowed-role`).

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
