# Methodology

What the numbers mean, which geography each one describes, and
what they leave out. The site's methodology accordion is the short
version; this is the full one. Provenance (URLs, vintages, hashes,
checker baselines) is in `data/source_metadata.json`; source routes
and licenses are in `docs/data-sources.md`.

## The three geographies

Every figure on the site belongs to exactly one basis, and the
basis is printed with the figure:

1. **Jobs located here (workplace).** Jobs are counted where the
   establishment sits, whoever holds them. A job center (an
   independent city, a federal campus, a single large plant) looks
   large on this basis even if few residents work there.
2. **Workers who live here (residence).** People are counted where
   they live, wherever they work. A bedroom county looks prosperous
   on this basis even if it has few local jobs.
3. **Labor-market area.** Occupation pay and projections are only
   published for areas (14 LWDAs; 15 BLS metro/nonmetro areas), so
   those figures describe the surrounding area and are named as
   such — never as the locality's own figure. The choice of system
   can move the number a lot: at audit time Spotsylvania's area
   median wage was $49,590 (Bay Consortium LWDA, OEWS May 2025)
   versus $65,550 (Washington metro VA-Part, OEWS May 2025),
   because BLS assigns Spotsylvania to the Washington metro. The
   site shows the system toggle instead of blending the two.

Switching perspective swaps the metric list, legend, and definition
line. No number is silently reused across bases, and compare-two
rows keep their basis labels when they cross perspectives.

## Metrics by perspective

| Perspective | Metric | Source | Geography |
| --- | --- | --- | --- |
| Jobs located here | Average weekly wage (default view) | QCEW | 133 + ghost ring |
| | Covered jobs per 100 resident workers | QCEW ÷ LAUS | 133 |
| | Employment growth (1/5/10-year) | QCEW | 133 |
| | Federal share of jobs (state/local/private selectable) | QCEW | 133 |
| | Mean pay per local job ÷ one-adult budget | QCEW ÷ EPI | 133 |
| Workers who live here | Unemployment rate, annual average (year-ago change) | LAUS | 133 + ghost ring |
| | Median earnings, all workers (±MOE) | ACS | 133 |
| | Labor-force participation | ACS | 133 |
| | Bachelor's degree or higher share | ACS | 133 |
| | Share working in home locality | LODES | 133 |
| | Mean commute / work-from-home share | ACS | 133 |
| Labor-market area | Median annual wage, all occupations | OEWS LWDA (MSA toggle) | 14 / 15 areas |
| | Projected employment growth | Projections LWDA | 14 areas |
| | Annual openings per 1,000 jobs | Projections PDFs | 14 areas |

Legend breaks are **fixed per metric** (recorded with the metric
definition in the generated site data), not per-selection
quantiles: switching locality or perspective must not silently
re-scale what a color means. Diverging ramps are used only where
the metric has a meaningful midpoint (growth at 0, the pay ratio
at 1.0), and the midpoint is labeled.

## Derived fields (formulas)

- **Covered jobs per 100 resident workers** = QCEW covered
  employment ÷ LAUS annual-average labor force × 100. The numerator
  is covered jobs (excludes most self-employment and military);
  values above 100 mark job centers, low values bedroom counties.
  Audit examples (QCEW 2025 ÷ LAUS): Spotsylvania 48.4, Danville
  141.0.
- **Employment growth** = QCEW annual employment change over
  1/5/10 years; total percent is the headline, CAGR is available
  in the panel data.
- **Ownership shares** = federal/state/local/private QCEW
  employment ÷ total covered employment; they sum to 100 ±
  rounding (guarded).
- **Pay vs make-it, two ratios, never blended:**
  1. *Average pay per job located here vs. one-adult budget* —
     QCEW mean annual pay per covered job (place of work, includes
     part-time jobs and bonuses) ÷ EPI one-adult family budget. A
     mean, not the typical job.
  2. *Typical pay in the surrounding labor market vs. one-adult
     budget* — OEWS median annual wage, all occupations, named
     area ÷ EPI one-adult budget for the locality. The wage is an
     area figure, not a locality figure.
  The two can flip the conclusion (shipped figures, QCEW 2025 /
  OEWS May 2025, LWDA medians): Spotsylvania 0.79 on the mean
  ratio versus 0.72 on the LWDA-median ratio (Bay Consortium
  median $49,590 ÷ one-adult budget $68,678); Arlington 1.69
  versus 1.07 (Alexandria/Arlington LWDA median $82,860 ÷
  budget $77,517). The metro-system variant of the second ratio
  is not shipped: the MSA toggle changes the area median wage
  layer, but the ratio denominator pairing stays on the named
  LWDA so the two ratios remain comparable locality by locality.
  Neither ratio
  answers "can a worker afford to live here" — the denominator is
  a one-adult budget and the numerators are a mean and an area
  median respectively. Both ratios are CC BY-NC-SA 4.0 fields.
- **Wage-tier gap** = LODES resident top-tier share − workplace
  top-tier share, in percentage points. Tiers are fixed nominal
  monthly earnings thresholds; compare within the LODES year only.
- **Annual openings per 1,000 jobs** = major-group total annual
  openings (period total ÷ period years, labeled an annual
  average) ÷ area base employment × 1,000. Most openings are
  replacements, not growth (95.1% of total openings in the Bay
  LWDA; in shrinking LWDAs replacements exceed the total because
  growth openings are negative). The panel shows openings per
  1,000 jobs and states that most openings are replacements; the
  exact replacements/growth split per area is in
  `projections_openings.csv`, not repeated in the panel.
- **Rank/percentile** per metric among the 133 localities; area
  metrics rank among the areas themselves (14 LWDAs, and the
  median-wage layer also among the 15 BLS metro/nonmetro areas
  under that toggle), never among 133. A rank is flagged where
  the ACS margin of error exceeds 25% of the estimate (relative
  MOE > 0.25): rank emphasis is suppressed and the flag is
  shown, while the value itself stays, with its MOE.

Rounding in display: weekly wages to the nearest $10, annual
wages/earnings to the nearest $100 (legend breaks compact to
$1k above $10,000), rates and shares to 0.1 percentage point,
ratios to two decimals, commute minutes and openings per 1,000
to one decimal, counts whole. MOEs display in the same format
as their estimate. Exact values are in the CSV downloads.

## Why the pay numbers disagree

Three different "pay" figures appear side by side, and they are
supposed to differ:

- **QCEW mean annual pay** — total covered wages ÷ covered jobs
  located here. A mean: pulled up by high earners and bonuses,
  pulled down by part-time jobs. Statewide at audit time the QCEW
  average was about 1.44× the OEWS median, so mean-based ratios
  systematically overstate the typical job.
- **OEWS median wage** — the middle worker in the named
  labor-market area, all occupations. Typical pay, but an area
  figure: it describes the metro or LWDA, not the locality.
- **ACS median earnings** — the middle resident worker, wherever
  they work, pooled over five years with a margin of error.
  Residence-based: a bedroom county's residents can earn metro
  wages its local jobs do not pay.

Single-employer distortion is real on the workplace basis (a data
center, a plant, a federal site can dominate a small locality's
mean); the panel's sector and ownership context, and the OEWS
median one click away, are the antidote. The site never averages
the three into one number.

## Suppression, absence, and uncertainty

- QCEW private sector cells and OEWS occupation cells are
  suppressed for disclosure or small employment. They render as
  "suppressed" / "not published", are excluded from color scales
  with a legend entry, and are never zero-filled or ranked.
  Sectors are never ranked within a locality without the
  missing-cells note.
- ACS estimates ship with margins of error (90% confidence) for
  median earnings, full-time year-round medians, labor-force
  participation, degree share, work-from-home share, mean
  commute, and household income. Relative MOE above 25% flags
  the rank (emphasis suppressed, flag shown), not the value.
- LAUS latest month is preliminary and revised; annual revisions
  rewrite history, so vintages are pinned in the metadata and
  labeled on the page. Oct 2025 is missing (federal lapse): the
  sparkline shows the gap, the 2025 annual average is labeled
  11-month, and the Oct year-ago change is unavailable, not
  interpolated.
- LODES counts are noise-infused at block level; locality rollups
  are the published grain here. Jobs, not people; self-employed
  excluded.
- BEA figures describe 105 areas (82 standalone localities plus
  23 combined areas covering the other 51), not 133, and are
  panel/compare only, always under the combined-area name.
- Projections are model output, not promises: detailed-occupation
  openings by region are not published, and openings are mostly
  replacements. Period-32 projections already use the merged
  14-LWDA scheme (Greater Peninsula is folded into Hampton Roads);
  the separate Greater Peninsula profile is an older vintage and is
  excluded.

## Ghost ring and area layers

Bordering DC/MD/WV/NC/TN/KY counties appear in muted grey on
every layer with an "outside Virginia — context only" caption;
hover values are claimed only on the weekly-pay and
unemployment layers. They carry no ratio and no rank. Area
metrics are drawn by grouping member locality paths, so combined
or area geographies are visually merged and labeled rather than
painted as if each locality had its own value.

## Interstates and zoom labels (orientation only)

Interstates shown for orientation: Census TIGER/Line 2025
primary roads, simplified to map scale and clipped at build
time to the drawn geography (Virginia plus the grey neighbor
ring, so lines end at the ring's edge), default on with a
toggle (`roads=0` deep link). Shield
labels tier by zoom — primary Virginia routes at state view,
auxiliaries and neighboring-state primaries that enter the
ring at mid zoom, short
urban auxiliaries at deep zoom, where U.S. routes also appear.
State routes are not shipped (numbers repeat across bordering
states; the source subset would read as a complete network).
Locality labels appear by zoom tier with greedy
collision-checked placement (larger localities and independent
cities first; selected/compare always label): names at mid
zoom, name + current-layer value at deep zoom, formatted as in
the legend. Wider-region layers omit the value under locality
names rather than paint an area figure as a locality's;
withheld/unpublished values read "not published", never zero.
Labels and shields are counter-scaled to screen pixels and are
pointer-events none. No figure is derived from roads, and road
presence implies nothing about why a value is high or low.

## Validation guards

The build fails if violated (summary; the guards themselves are
the authority):

1. Every 133-layer joins 133/133 on FIPS; missing/extra named.
2. Crosswalks partition: exactly one LWDA and one MSA/nonmetro
   area per locality; BEA members sum to 133 across 105 areas;
   projections map 1:1 onto the same merged 14 LWDAs.
3. QCEW total/ownership suppression stays zero; sector suppression
   count is recorded and tolerance-checked; ownership shares sum
   to 100 ± rounding; state total reconciles.
4. LAUS months complete except documented gaps; rates in range;
   labor force = employed + unemployed ± rounding.
5. OEWS suppressed/absent preserved as states; state figures
   cross-checked; area medians sanity-banded.
6. Projections matrix totals reconcile with PDF major-group
   totals; openings = replacements + growth ± rounding.
7. ACS MOEs present and positive; sentinels filtered and counted.
8. LODES totals reconcile (WAC = OD main + aux); destination
   shares leave an explicit out-of-state remainder; source SHA-256
   verified.
9. BEA area count asserted; combined-area names generated from the
   member list, never hand-typed.
10. Derived fields recomputed in tests from the canonical CSVs —
    no hand-typed derived numbers anywhere, including the README.
11. License guard: `data/LICENSE` + `data/NOTICE` exist and the
    attribution strings appear in the built page.
12. Refresh drift beyond wage ±15% / employment ±10% /
    unemployment ±2pp flags human review — never auto-accepted.

## Limitations, plainly

- This is a structural map, not a job board and not advice. It
  cannot say whether a specific offer is good, whether a specific
  employer is hiring, or where anyone should live.
- Vintages differ by layer (that is the nature of the sources);
  every figure labels its vintage, and fresher quarterly QCEW is
  panel context only because Q4 bonuses distort it.
- County boundaries cut through single labor markets (independent
  city + surrounding county pairs especially); the commute panel
  and the area perspective exist to say so with numbers.
