# Contributing

Thanks for helping improve Where Work Pays in Virginia.

## Before you open a pull request

Install the dev tools first (pytest and the pinned ruff; the site
and tools themselves have no runtime dependencies), then run the
same gates CI runs (`.github/workflows/check.yml`; single-line
commands, PowerShell-safe). The JavaScript syntax checks need
Node.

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

## Ground rules

- **Name the basis.** Every figure on the page, in the docs, and in
  the README carries its source, vintage, and geography basis
  (workplace / residence / labor-market area). A figure that
  cannot name its basis does not ship. Area figures name their
  area system and area; they are never presented as locality
  figures.
- **No invented or hand-typed derived numbers.** Derived fields
  are computed from the canonical CSVs and recomputed in tests;
  README headline stats come from the generated-stats block.
  Suppressed or absent cells stay explicit states — never
  zero-filled, never ranked as if present.
- **Descriptive, not a job board.** No live postings, posting
  counts, employer ratings, or composite opportunity score. Job
  search links out.
- **Licensing split stays intact.** Code MIT; EPI-derived fields
  (budget denominator and both ratios) CC BY-NC-SA 4.0 with the
  attribution in `data/NOTICE`; no monetization or sponsor
  solicitation. Other data keeps its sources' terms.
- The site stays dependency-free: plain HTML/CSS/JS, no external
  assets, Python tools standard-library only. A change that adds
  a dependency needs to argue for itself in the PR description.
- Keep the theme picker behavior intact: Light/Dark/Auto, Auto
  follows the OS live, the stored value is the mode, no flash on
  load. The tests guard the markup; behavior changes need test
  updates in the same PR.
- Keep the Pages workflow split into validate / build / deploy
  jobs. See `docs/workflows.md` for why, and update that file in
  the same commit as any workflow change.
- Data refreshes follow `docs/updating-data.md`: checkers open one
  tracking issue and never auto-commit figures; refresh moves
  beyond the drift thresholds (wage ±15%, employment ±10%,
  unemployment ±2pp) get human review before acceptance.
- Recapture README screenshots when the UI changes visibly:

```powershell
python tools/capture_screenshots.py
```

- Add a CHANGELOG entry under Unreleased for user-visible
  changes.
