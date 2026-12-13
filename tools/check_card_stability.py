"""Assert the map card does not jump when switching views.

Regression guard for the 2026-12-12 card-jump report: clicking
the perspective navigation (or changing metric) resized the map
card, moving the map and everything below it. Measured before
the fix, with a locality selected and a compare pair set (so
the legend carries Selected/Compare tags): map-top spread
440-566px at 1440x900 and 588-898px at 390x844 with DejaVu
Sans forced (the wider font GitHub's CI runner resolves
system-ui to). Causes: the area description wrapped an extra
line, the region-system control appeared as an extra controls
row (on mobile it sat between metric and search in DOM order,
forcing three grid rows), basis/definition text wrapped
2-10 lines, the legend took 1-6 rows, and the ghost caption
and histogram sub-regions came and went.

The fix sections the card: each varying region reserves its
measured maximum height in lines (perspective description,
controls, basis line, legend, metric definition below the
map, ghost caption, histogram title/legend/caption), the
longest copy was trimmed where it saved a whole line, and
the 45-county ghost ring now draws grey on every layer so
the map frame (viewBox, scale, position, surrounding
counties) is identical across perspectives -- ghost values
are still only claimed for the two metrics that publish
them (weekly wage, unemployment); other layers label the
ring "outside Virginia, context only (no value on this
layer)".

This probe switches through all 3 perspectives x all
14 metrics (plus both region systems for the area metrics)
with selected/compare tags present, at desktop and mobile
viewports, default font and DejaVu forced, and asserts map
top, card height/bottom, SVG viewBox and bounding box, and
visible ghost path count are constant within 1px.

Usage (single line, PowerShell-safe):
    python tools/check_card_stability.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import capture_screenshots  # noqa: E402
import check_scrollspy  # noqa: E402

VIEWPORTS = [("desktop", 1440, 900), ("mobile", 390, 844)]
PARAMS = "?locality=spotsylvania-county&compare=spotsylvania-county,arlington-county"

MEASURE_EXPR = """
(() => {
  const out = [];
  function snap(persp, metric) {
    const card = document.querySelector('.map-card')
      .getBoundingClientRect();
    const wrap = document.getElementById('map-wrap')
      .getBoundingClientRect();
    const svg = document.getElementById('va-map');
    const sb = svg.getBoundingClientRect();
    const ghosts = [...document.querySelectorAll('#va-map path.ghost')];
    const ghost = ghosts[0];
    out.push({
      persp, metric,
      mapTop: Math.round((wrap.top + scrollY) * 10) / 10,
      cardHeight: Math.round(card.height * 10) / 10,
      cardBottom: Math.round((card.bottom + scrollY) * 10) / 10,
      viewBox: svg.getAttribute('viewBox'),
      svgWidth: Math.round(sb.width * 10) / 10,
      svgHeight: Math.round(sb.height * 10) / 10,
      ghostCount: ghosts.length,
      ghostVisible: ghosts.filter(
        g => getComputedStyle(g).display !== 'none').length,
      ghostLabel: ghost ? ghost.getAttribute('aria-label') : '',
      legendGhost: document.getElementById('legend')
        .textContent.includes('outside Virginia'),
      basisContext: document.getElementById('basis-line')
        .textContent.includes('Grey = outside Virginia, context only'),
      roadsCaptionUnderMap: (() => {
        const cap = document.getElementById('roads-caption');
        const def = document.getElementById('metric-definition');
        const wrap = document.getElementById('map-wrap');
        return !!(cap && def && wrap) &&
          (wrap.compareDocumentPosition(cap) &
            Node.DOCUMENT_POSITION_FOLLOWING) !== 0 &&
          (cap.compareDocumentPosition(def) &
            Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
      })(),
    });
  }
  for (const persp of ['workplace', 'residence', 'area']) {
    document.querySelector(`[data-perspective="${persp}"]`).click();
    const sel = document.getElementById('metric-select');
    for (const opt of [...sel.options]) {
      sel.value = opt.value;
      sel.dispatchEvent(new Event('change', {bubbles: true}));
      snap(persp, opt.value);
    }
    if (persp === 'area') {
      document.querySelector('[data-area-system="msa"]').click();
      for (const value of [...sel.options].map(o => o.value)) {
        sel.value = value;
        sel.dispatchEvent(new Event('change', {bubbles: true}));
        snap(persp + '/msa', value);
      }
      document.querySelector('[data-area-system="lwda"]').click();
    }
  }
  return JSON.stringify(out);
})()
"""

# Metrics that publish ghost-county values; every other layer
# must label the ring without implying a value.
GHOST_VALUE_METRICS = {"weekly_wage", "unemployment"}


def check(root: Path, browser: str) -> list[str]:
    probe = check_scrollspy.Probe(root, browser)
    errors: list[str] = []
    try:
        for name, width, height in VIEWPORTS:
            for font in ("default", "dejavu"):
                where = f"{name} {width}x{height} {font}"
                probe.navigate(width, height, PARAMS)
                if font == "dejavu":
                    probe.ev(
                        "const s=document.createElement('style');"
                        's.textContent=\'*{font-family:"DejaVu Sans",'
                        "sans-serif !important}';document.head.append(s)"
                    )
                rows = json.loads(probe.ev(MEASURE_EXPR))
                if len(rows) < 15:
                    errors.append(f"{where}: only {len(rows)} states measured")
                    continue
                for key in ("mapTop", "cardHeight", "cardBottom", "svgWidth", "svgHeight"):
                    values = [r[key] for r in rows]
                    spread = max(values) - min(values)
                    print(
                        f"check_card_stability: {where}: {key} "
                        f"{min(values)}..{max(values)} (spread {spread:.1f}px)"
                    )
                    if spread > 1:
                        worst = max(rows, key=lambda r: r[key])
                        best = min(rows, key=lambda r: r[key])
                        errors.append(
                            f"{where}: {key} moves {spread:.1f}px "
                            f"({best['persp']}/{best['metric']}={best[key]} vs "
                            f"{worst['persp']}/{worst['metric']}={worst[key]})"
                        )
                view_boxes = {r["viewBox"] for r in rows}
                if len(view_boxes) != 1:
                    errors.append(f"{where}: viewBox varies: {sorted(view_boxes)}")
                ghost_counts = {(r["ghostCount"], r["ghostVisible"]) for r in rows}
                if len(ghost_counts) != 1 or next(iter(ghost_counts))[1] == 0:
                    errors.append(
                        f"{where}: ghost ring count/visible varies or "
                        f"absent: {sorted(ghost_counts)}"
                    )
                for r in rows:
                    if (
                        not r["legendGhost"]
                        or not r["basisContext"]
                        or not r["roadsCaptionUnderMap"]
                    ):
                        errors.append(
                            f"{where}: {r['persp']}/{r['metric']} lacks the "
                            "ghost legend item, basis-line grey context, or "
                            "orientation caption directly under the map"
                        )
                        break
                for r in rows:
                    label = r["ghostLabel"] or ""
                    if r["metric"] in GHOST_VALUE_METRICS:
                        if "outside Virginia, context only" not in label:
                            errors.append(
                                f"{where}: {r['persp']}/{r['metric']} ghost "
                                f"label lacks context note: {label!r}"
                            )
                            break
                    elif "no value on this layer" not in label:
                        errors.append(
                            f"{where}: {r['persp']}/{r['metric']} ghost label "
                            f"implies a value: {label!r}"
                        )
                        break
        return errors
    finally:
        probe.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=capture_screenshots.repo_root())
    args = parser.parse_args(argv)
    if os.name != "posix":
        print(
            "check_card_stability: the DevTools pipe transport is "
            "POSIX-only; run this guard on Linux/macOS or in CI.",
            file=sys.stderr,
        )
        return 1
    browser = capture_screenshots.find_browser()
    if browser is None:
        print("check_card_stability: no Chrome/Chromium found.", file=sys.stderr)
        return 1
    try:
        errors = check(args.root, browser)
    except (RuntimeError, TimeoutError) as exc:
        print(f"check_card_stability: {exc}", file=sys.stderr)
        return 1
    for error in errors:
        print(f"check_card_stability: ERROR {error}", file=sys.stderr)
    if errors:
        return 1
    print(
        "check_card_stability: map top, card height, viewBox, and "
        "ghost ring constant across perspectives/metrics"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
