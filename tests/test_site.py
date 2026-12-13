"""Guards for the pages, theme picker, workflows, and identity."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_site  # noqa: E402


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_check_site_passes():
    assert check_site.check(ROOT) == []


def test_both_pages_carry_theme_picker():
    """Mode picker only: the palette is fixed Slate (owner's pick
    2026-12-12), so no palette options or data-palette anywhere."""
    for name in ("index.html", "404.html"):
        text = read(name)
        assert "data-theme-picker" in text, name
        assert text.count('role="menuitemradio"') == 3, name
        assert "data-palette" not in text, name
        assert "Forest" not in text, name
    css = read("assets/css/site.css")
    assert "data-palette" not in css
    assert ".palette-" not in css


def test_prepaint_stores_mode_and_drops_legacy_palette():
    """Stored-palette migration: a returning visitor with another
    palette stored lands on Slate because both pages' pre-paint
    scripts (and theme-picker.js) remove the legacy key and
    nothing reads it back."""
    for name in ("index.html", "404.html"):
        text = read(name)
        assert "virginia-opportunities-map-theme-mode" in text, name
        assert 'removeItem("virginia-opportunities-map-theme-palette")' in text, name
        assert 'getItem("virginia-opportunities-map-theme-palette")' not in text, name
    picker = read("assets/js/theme-picker.js")
    assert "removeItem(LEGACY_PALETTE_STORAGE_KEY)" in picker
    assert "getItem(LEGACY_PALETTE_STORAGE_KEY)" not in picker
    assert "data-palette" not in picker


def test_nav_right_aligned_segmented_and_perspective_radiogroup():
    """Navbar/perspective structure (2026-12-12): nav group is
    right-aligned against the theme button, sibling links are
    marked external behind a divider, and the perspective
    control is a radiogroup with roving tabindex + arrow keys.
    Pixel alignment is measured by the browser probes."""
    index = read("index.html")
    css = read("assets/css/site.css")
    app = read("assets/js/app.js")
    # Brand no longer pushes; the nav group pulls itself right.
    brand_block = css.split(".brand {", 1)[1].split("}", 1)[0]
    assert "margin-right: auto" not in brand_block
    nav_block = css.split(".site-nav {", 1)[1].split("}", 1)[0]
    assert "margin-left: auto" in nav_block
    assert "border-radius: 999px" in nav_block  # joined pill group
    assert 'class="nav-external nav-external-first"' in index
    assert index.count('class="nav-external"') == 1
    assert ".site-nav a.nav-external-first::before" in css  # divider
    # Perspective radiogroup semantics in markup and JS.
    assert 'role="radiogroup"' in index
    assert index.count('role="radio"') == 3
    assert 'data-perspective="workplace" aria-checked="true" tabindex="0"' in index
    assert "aria-checked" in app and "b.tabIndex = active ? 0 : -1" in app
    for key in ("ArrowRight", "ArrowLeft", "Home", "End"):
        assert key in app, key
    # Joined button-group geometry: square inner corners.
    assert ".perspective-control button:first-child" in css
    assert "border-radius: 999px 0 0 999px" in css
    assert "margin-left: -1px" in css


def test_no_external_assets():
    for name in ("index.html", "404.html"):
        for ref in check_site.ASSET_REF.findall(read(name)):
            assert not check_site._is_external(ref), (name, ref)


def test_identity_and_attribution():
    index = read("index.html")
    assert "Where Work Pays in Virginia" in index
    assert "Economic Policy Institute. 2026. Family Budget Calculator" in index
    assert "creativecommons.org/licenses/by-nc-sa/4.0" in index
    assert "github.com/sponsors" not in index
    # Sibling links are allowed; template/make-it identity as THIS repo is not.
    assert "enonymous1/virginia-opportunities-map" in index
    readme = read("README.md")
    assert "virginia-opportunities-map" in readme
    assert "CC BY-NC-SA" in readme


def test_perspective_and_explorer_controls_present():
    index = read("index.html")
    app = read("assets/js/app.js")
    for marker in ("Jobs located here", "Workers who live here", "Wider region"):
        assert marker in index or marker in app, marker
    assert "15-1252" in app  # Software Developers default (D5)
    assert "not published" in app
    assert "outside Virginia" in app  # ghost-ring caption


def test_scrollbar_styling_present():
    css = read("assets/css/site.css")
    assert "scrollbar-width" in css
    assert "scrollbar-gutter" in css


def _luminance(hex_color):
    channels = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(foreground, background):
    lum_fg, lum_bg = _luminance(foreground), _luminance(background)
    lighter, darker = max(lum_fg, lum_bg), min(lum_fg, lum_bg)
    return (lighter + 0.05) / (darker + 0.05)


def test_slate_tokens_aa_contrast():
    """Fixed Slate palette: exactly the light and dark token
    blocks (the ramp blocks carry no text tokens and are keyed
    the same way, so select blocks that define --text)."""
    css = read("assets/css/site.css")
    blocks = [
        (theme, body)
        for theme, body in re.findall(r'html\[data-theme="(\w+)"\]\s*\{(.*?)\}', css, flags=re.S)
        if "--text:" in body
    ]
    assert [theme for theme, _ in blocks] == ["light", "dark"], blocks
    pairs = (
        ("--text", "--bg"),
        ("--text", "--surface"),
        ("--muted", "--bg"),
        ("--muted", "--surface"),
        ("--accent", "--bg"),
        ("--accent", "--surface"),
        ("--accent-text", "--accent"),
        # Card header band: heading, description, and the
        # focus-ring accent on the raised header surface.
        ("--text", "--card-header-bg"),
        ("--muted", "--card-header-bg"),
        ("--accent", "--card-header-bg"),
    )
    for theme, body in blocks:
        tokens = dict(re.findall(r"(--[\w-]+):\s*(#[0-9a-fA-F]{6})", body))
        for fg, bg in pairs:
            # No silent skip: every pair's tokens must be present.
            assert fg in tokens, (theme, fg)
            assert bg in tokens, (theme, bg)
            ratio = _contrast(tokens[fg], tokens[bg])
            assert ratio >= 4.5, (theme, fg, bg, ratio)


def test_pages_workflow_split_jobs():
    text = read(".github/workflows/pages.yml")
    jobs = check_site._job_blocks(text)
    assert {"validate", "build", "deploy"} <= set(jobs)
    upload = {n for n, b in jobs.items() if "upload-pages-artifact" in b}
    deploy = {n for n, b in jobs.items() if "deploy-pages" in b}
    assert upload and deploy and not (upload & deploy)


def test_asset_cache_bust_consistent():
    """Every JS/CSS ref in both pages carries ?v=, one value
    everywhere, equal to app.js VERSION (a changed asset without a
    bump serves stale from cache)."""
    app = read("assets/js/app.js")
    match = re.search(r'var VERSION = "([0-9-]+)"', app)
    assert match, "VERSION not found in app.js"
    version = match.group(1)
    for name in ("index.html", "404.html"):
        text = read(name)
        refs = [
            ref
            for ref in check_site.ASSET_REF.findall(text)
            if ref.split("?", 1)[0].endswith((".js", ".css"))
        ]
        assert refs, name
        for ref in refs:
            assert "?v=" in ref, (name, ref)
            assert ref.rsplit("?v=", 1)[1] == version, (name, ref, version)
        # Any other versioned ref (favicon) must agree too.
        assert set(re.findall(r"\?v=([0-9-]+)", text)) == {version}, name


def test_header_mark_and_pipe_meta_separators():
    """Header carries the favicon mark left of the title on both
    pages (owner's pick 2026-12-12): definite CSS size (an unsized
    SVG img contributes nothing to flex intrinsic width),
    decorative alt. Meta lines use " | " separators site-wide;
    no middle-dot meta separator remains in the shipped UI.
    Exceptions: none in UI copy -- every former middle dot was a
    meta separator. (Docs/README prose is out of scope.)"""
    for name in ("index.html", "404.html"):
        text = read(name)
        assert 'class="brand-mark"' in text, name
        assert 'src="favicon.svg?v=' in text, name
        assert 'alt=""' in text, name
        assert "·" not in text, name
        assert "&middot;" not in text, name
    css = read("assets/css/site.css")
    assert ".brand-mark {" in css
    assert "width: 1.75rem; height: 1.75rem" in css
    app = read("assets/js/app.js")
    assert "\\u00B7" not in app
    assert "·" not in app
    assert '" | "' in app  # counted-where / detail-sub joins
    index = read("index.html")
    assert "three geographies | fixed color ranges" in index


def test_js_syntax():
    result = subprocess.run(
        ["node", "--check", "assets/js/app.js"], cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    result = subprocess.run(
        ["node", "--check", "assets/js/theme-picker.js"], cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


def test_readme_payload_figures_match_measured():
    """README payload numbers are recomputed, not hand-typed: a data
    or asset change that moves the payload must update the README
    in the same commit."""
    import gzip

    total = sum(len(gzip.compress((ROOT / name).read_bytes())) for name in check_site.PAYLOAD_FILES)
    explorer = len(gzip.compress((ROOT / check_site.EXPLORER_FILE).read_bytes()))
    roads = len(gzip.compress((ROOT / check_site.ROADS_FILE).read_bytes()))
    readme = read("README.md")
    assert f"{total:,} bytes gzip" in readme
    assert f"{explorer:,} bytes gzip" in readme
    assert f"{roads:,} bytes gzip" in readme


def test_map_fold_structure():
    """Fold fix structure: hero notes below the map card, zoom
    overlaying the map, definitions flowing as one paragraph.
    The measured budget itself is asserted by
    test_map_above_the_fold below."""
    index = read("index.html")
    assert index.index('class="map-card card-shell"') < index.index('class="hero-notes"')
    assert index.index('class="hero-notes"') < index.index('id="detail-card"')
    assert index.index('id="map-wrap"') < index.index('class="map-controls"')
    assert index.index('class="map-controls"') < index.index('id="roads-toggle"')
    assert index.index('id="roads-toggle"') < index.index('class="zoom-controls"')
    assert index.index('class="zoom-controls"') < index.index('id="zoom-reset"')
    assert index.index('id="zoom-reset"') < index.index('id="va-map"')
    assert 'id="zoom-reset" aria-label="Reset zoom"' in index
    assert 'class="definition-lines"' in index
    css = read("assets/css/site.css")
    assert ".map-controls {" in css and "position: absolute" in css
    assert "right: 0.5rem; bottom: 0.5rem" not in css  # no bottom-right cluster
    assert "right: 0.35rem; bottom: 0.35rem" not in css


def test_map_above_the_fold():
    """Measured guard (tools/check_map_fold.py): map top and
    visible height budgets at 1440x900 and 390x844. Skips only
    where the probe cannot run (no Chrome, or non-POSIX pipe)."""
    import os

    import pytest

    import capture_screenshots
    import check_map_fold

    if os.name != "posix":
        pytest.skip("DevTools pipe transport is POSIX-only")
    browser = capture_screenshots.find_browser()
    if browser is None:
        pytest.skip("no Chrome/Chromium available for the fold probe")
    assert check_map_fold.check(ROOT, browser) == []


def test_nav_scrollspy_and_static_hero():
    """Measured guard (tools/check_scrollspy.py): clicking every
    nav item lights its own pill at both viewports (incl. the
    cold click below the lazy explorer), boundary/bottom/hash
    states are reflective, exactly one aria-current, and the
    perspective toggle changes only the in-card heading and
    description, never the static hero. Skips only where the
    probe cannot run."""
    import os

    import pytest

    import capture_screenshots
    import check_scrollspy

    if os.name != "posix":
        pytest.skip("DevTools pipe transport is POSIX-only")
    browser = capture_screenshots.find_browser()
    if browser is None:
        pytest.skip("no Chrome/Chromium available for the scrollspy probe")
    assert check_scrollspy.check(ROOT, browser) == []


def test_map_card_does_not_jump_between_views():
    """Measured guard (tools/check_card_stability.py): switching
    through all perspectives x metrics (both region systems,
    selected/compare legend tags present) keeps map top, card
    height/bottom, SVG viewBox/bounding box, and the visible
    45-county ghost ring constant within 1px at desktop and
    mobile, default font and DejaVu forced. Skips only where
    the probe cannot run."""
    import os

    import pytest

    import capture_screenshots
    import check_card_stability

    if os.name != "posix":
        pytest.skip("DevTools pipe transport is POSIX-only")
    browser = capture_screenshots.find_browser()
    if browser is None:
        pytest.skip("no Chrome/Chromium available for the card probe")
    assert check_card_stability.check(ROOT, browser) == []


def test_orientation_layer_toggle_and_zoom_tiers():
    """Measured guard (tools/check_map_orientation.py): real
    clicks flip the Interstates toggle aria-pressed and hide/show
    roads + shields; state view has primary shields and no
    locality names; mid zoom adds names without values; deep
    zoom adds values and U.S. routes; drag pans, plain wheel
    never zooms, Ctrl+wheel zooms, Reset restores; clicking
    through a label selects the locality beneath. Skips only
    where the probe cannot run."""
    import os

    import pytest

    import capture_screenshots
    import check_map_orientation

    if os.name != "posix":
        pytest.skip("DevTools pipe transport is POSIX-only")
    browser = capture_screenshots.find_browser()
    if browser is None:
        pytest.skip("no Chrome/Chromium available for the orientation probe")
    assert check_map_orientation.check(ROOT, browser, None, None) == []


def test_hero_static_card_heading_structure():
    """Hero above the card is static; the dynamic perspective
    heading (H2) and description live inside the card."""
    index = read("index.html")
    assert 'id="perspective-lede"' not in index
    hero = index[index.index('<section class="hero">') : index.index("</section>")]
    assert hero.count("<h1>") == 1
    assert "Three views of work" in hero
    card = index.index('class="map-card card-shell"')
    heading = index.index('id="map-heading"')
    toggle = index.index('class="perspective-control"')
    assert card < heading < toggle
    assert 'class="perspective-heading"' in index
    app = read("assets/js/app.js")
    assert "perspective-lede" not in app
    assert '"sources"' in app.split("SPY_SECTIONS")[1][:200]


def _ui_strings():
    """Visible UI text only: index.html text (no tags/scripts),
    app.js string literals (no comments/code), and the metric
    meta + data-period strings shipped in site_data.json.
    Docs, CSVs, comments, and data field names are not UI."""
    import html as html_lib
    import json

    index = read("index.html")
    index = re.sub(r"<!--.*?-->", " ", index, flags=re.S)
    index = re.sub(r"<(script|style)\b.*?</\1>", " ", index, flags=re.S)
    # Attribute text a visitor can meet (aria-labels, placeholders).
    attrs = re.findall(r'(?:aria-label|placeholder|title)="([^"]*)"', index)
    visible = html_lib.unescape(re.sub(r"<[^>]+>", " ", index))
    app = read("assets/js/app.js")
    app = re.sub(r"/\*.*?\*/", " ", app, flags=re.S)
    # Regex literals (the esc() character class holds both quote
    # marks and would derail literal pairing); they are code, not UI.
    app = re.sub(r"/\[[^\]]*\]/[gimsuy]*", " ", app)
    literals = re.findall(r'"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\'', app)
    js_text = " ".join(a or b for a, b in literals)
    data = json.loads(read("data/site_data.json"))
    meta_text = []
    for metric in data["metrics"].values():
        meta_text += [metric["label"], metric["definition"], metric["basis"], metric["vintage"]]
    meta_text += list(data["meta"]["vintages"].values())
    return visible + " " + " ".join(attrs) + " " + js_text + " " + " ".join(meta_text)


def _glossary():
    import json

    result = subprocess.run(
        [
            "node",
            "-e",
            "const m=require('./assets/js/app.js');"
            "console.log(JSON.stringify({glossary:m.GLOSSARY,"
            "order:m.GLOSSARY_ORDER}))",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_glossary_coverage_and_banned_jargon():
    """Bundle A guard: every abbreviation that reaches the UI has
    a glossary entry (the one object behind both term-buttons and
    the Definitions accordion); banned internal terms never reach
    UI strings at all. New jargon cannot ship undefined."""
    ui = _ui_strings()
    payload = _glossary()
    glossary, order = payload["glossary"], payload["order"]
    assert set(order) == set(glossary), "glossary order/keys drift"
    for key, entry in glossary.items():
        assert entry["term"] and entry["gloss"], key
        assert entry["anchor"] == f"def-{key}", key
    # Abbreviation -> glossary key that defines it at point of use.
    covered = {
        "QCEW": "qcew",
        "LAUS": "laus",
        "OEWS": "oews",
        "LWDA": "lwda",
        "ACS": "acs",
        "LODES": "lodes",
        "BEA": "bea",
        "EPI": "epi-budget",
        "BLS": "bls",
        "FIPS": "fips",
        "CBP": "cbp",
        "WARN": "warn",
    }
    for abbr, key in covered.items():
        if re.search(rf"\b{abbr}\b", ui):
            assert key in glossary, (abbr, key)
    # Removed from the UI entirely (kept in docs/CSVs only):
    # internal dataset/model names, bare MSA/SOC, bare pp,
    # quantile, and vintage (UI says "data period").
    # Abbreviations are case-sensitive: lowercase "msa"/"soc" are
    # internal system ids in code, never shown to a visitor.
    for banned in ("RAC", "LEWIS", "CAINC", "LEHD", "MSA", "SOC"):
        assert not re.search(rf"\b{banned}\b", ui), banned
    for banned in ("quantile", "vintage"):
        assert not re.search(rf"\b{banned}\b", ui, flags=re.I), banned
    assert not re.search(r"\bpp\b", ui), "bare pp in UI strings"
    # Every term-button, static or JS-rendered, names a real entry.
    index = read("index.html")
    app = read("assets/js/app.js")
    used = set(re.findall(r'data-term="([^"]+)"', index))
    used |= set(re.findall(r'termButton\("([^"]+)"', app))
    assert used <= set(glossary), used - set(glossary)
    # The load-bearing terms all have point-of-use buttons.
    for key in (
        "covered-jobs",
        "lwda",
        "suppressed",
        "margin-of-error",
        "mean",
        "median",
        "labor-force",
        "seasonally-adjusted",
        "replacements",
        "per-capita",
        "transfer-receipts",
        "percentile",
        "epi-budget",
        "independent-city",
    ):
        assert key in used, key
    # Definitions accordion renders from the same object.
    assert 'id="glossary-list"' in index
    assert "GLOSSARY_ORDER.map" in app


def test_acronyms_expanded_and_no_fake_buttons():
    """Clarity pass guard (2026-12-12): no acronym stands bare at
    first appearance in any dynamic state, and nothing that is
    not clickable looks like a button.

    Dynamic states matter: switching metric can make an acronym
    the first one on screen, so every metric's basis source line
    (vintage) and definition must carry a plain descriptor or
    the official expansion beside each acronym it uses. The
    glossary term (popover + Definitions list) carries the
    official expansion for each covered acronym. Documented
    exceptions: download filenames (qcew_locality.csv etc. are
    file names, each described in plain words beside the link)
    and acronyms repeated after an expansion in the same panel.
    """
    import json

    # acronym -> phrases that count as defining it at point of use
    defining = {
        "QCEW": ("federal job", "Quarterly Census of Employment and Wages"),
        "LAUS": ("resident", "Local Area Unemployment Statistics"),
        "ACS": ("resident survey", "American Community Survey"),
        "OEWS": (
            "pay by occupation",
            "pay-by-occupation",
            "Occupational Employment and Wage Statistics",
        ),
        "LWDA": ("workforce region", "Local Workforce Development Area"),
        "LODES": ("Census job flows", "Origin-Destination"),
        "BEA": ("Bureau of Economic Analysis",),
        "EPI": ("Economic Policy Institute",),
        "BLS": ("Bureau of Labor Statistics",),
        "CBP": ("County Business Patterns",),
        "WARN": ("Worker Adjustment and Retraining Notification",),
        "FIPS": ("federal ID", "Federal Information Processing Standards"),
    }
    data = json.loads(read("data/site_data.json"))
    for metric_id, metric in data["metrics"].items():
        for field in ("vintage", "definition", "basis"):
            text = metric[field]
            for abbr, phrases in defining.items():
                if re.search(rf"\b{abbr}\b", text):
                    assert any(ph.lower() in text.lower() for ph in phrases), (
                        metric_id,
                        field,
                        abbr,
                        text,
                    )
    # Glossary terms carry the official expansions.
    glossary = _glossary()["glossary"]
    for key, expansion in (
        ("qcew", "Quarterly Census of Employment and Wages"),
        ("laus", "Local Area Unemployment Statistics"),
        ("oews", "Occupational Employment and Wage Statistics"),
        ("acs", "American Community Survey"),
        ("bea", "Bureau of Economic Analysis"),
        ("bls", "Bureau of Labor Statistics"),
        ("epi-budget", "Economic Policy Institute"),
        ("lwda", "Local Workforce Development Area"),
        ("cbp", "County Business Patterns"),
        ("warn", "Worker Adjustment and Retraining Notification"),
    ):
        assert expansion in glossary[key]["term"], key
    # Jobs-per-100 and federal-share readings stay explicit.
    jobs = data["metrics"]["jobs_per_100"]["definition"]
    assert "48 = 48 jobs here per 100 resident workers" in jobs
    assert "working or actively looking" in jobs
    federal = data["metrics"]["federal_share"]["definition"]
    assert "contractors count as private" in federal
    assert "uniformed military" in federal
    # Basis line is a plain label, never the old pill tag; legend
    # tags and the explorer badge carry no pill border/fill.
    app = read("assets/js/app.js")
    assert "Counted where:" in app
    assert "basis-tag" not in app
    css = read("assets/css/site.css")
    assert ".basis-tag" not in css
    legend_tag = re.search(r"\.legend-tag \{([^}]*)\}", css).group(1)
    assert "border" not in legend_tag and "999px" not in legend_tag
    # Selects: custom caret inset with room for text under it.
    assert "appearance: none" in css
    assert "background-position: right 0.75rem center" in css
    assert css.count("padding-right: 2.3rem") >= 3


def test_chart_data_honesty():
    """Bundle B guard (audit section 4 item 4): chart models
    recompute from the shipped data -- area histograms count
    14/15 areas (never 133 duplicated locality values), dumbbell
    markers equal the shipped ratios (themselves recomputed
    from pay / budget), commute/ownership/destination/industry
    shares sum to 100 within rounding, and not-published
    explorer regions carry no band values at all."""
    script = """
const fs = require("fs");
const m = require("./assets/js/app.js");
const data = JSON.parse(fs.readFileSync("data/site_data.json", "utf8"));
const occ = JSON.parse(
  fs.readFileSync("data/oews_occupations.json", "utf8"));
function assert(cond, msg) { if (!cond) { throw new Error(msg); } }
function near(a, b, tol, msg) {
  assert(Math.abs(a - b) <= tol, msg + ": " + a + " vs " + b);
}
// Histogram denominators: areas once each, localities 133.
for (const metric of ["area_median_wage", "proj_growth",
                      "openings_per_1000"]) {
  const d = m.metricDistribution(data, metric, "lwda");
  assert(d.values.length === 14, metric + " lwda " + d.values.length);
  assert(d.label === "14 workforce regions", d.label);
}
const msa = m.metricDistribution(data, "area_median_wage", "msa");
assert(msa.values.length === 15, "msa " + msa.values.length);
assert(msa.label === "15 metro/nonmetro areas", msa.label);
// Projections stay on the workforce-region scheme even when the
// toggle says metro: never relabeled, denominator stays 14.
assert(m.metricDistribution(data, "proj_growth", "msa")
  .values.length === 14, "proj msa denominator");
const loc = m.metricDistribution(data, "weekly_wage", "lwda");
assert(loc.values.length === 133, "locality denominator");
// Skew handling is explicit: federal share log, weekly pay and
// area median wage capped with annotated overflow, bins total n.
const fed = m.distributionModel(
  m.metricDistribution(data, "federal_share", "lwda").values, 14);
assert(fed.log && fed.bins.reduce((a, b) => a + b, 0) === 133,
       "federal log bins");
const weekly = m.distributionModel(loc.values, 14);
assert(weekly.over > 0 && weekly.max > weekly.hi,
       "weekly overflow annotated");
assert(weekly.bins.reduce((a, b) => a + b, 0) + weekly.over === 133,
       "weekly bins + overflow");
const areaWage = m.distributionModel(msa.values, 9);
assert(areaWage.n === 15 && areaWage.over === 2 &&
       areaWage.bins.reduce((a, b) => a + b, 0) + areaWage.over === 15,
       "area bins + overflow");
for (const place of data.localities) {
  const p = place.pay_vs_make_it;
  const model = m.dumbbellModel(p, place.workplace.annual_pay,
    place.area.lwda_median_wage, place.lwda.name);
  // Markers equal the shipped ratios exactly...
  assert(model.markers[0].ratio === p.ratio_qcew_mean, place.slug);
  assert(model.markers[1].ratio === p.ratio_oews_median, place.slug);
  // ...and the shipped ratios recompute from pay / budget.
  near(place.workplace.annual_pay / p.epi_budget,
       p.ratio_qcew_mean, 0.01, place.slug + " mean ratio");
  near(place.area.lwda_median_wage / p.epi_budget,
       p.ratio_oews_median, 0.01, place.slug + " median ratio");
  for (const marker of model.markers) {
    near(marker.pos, Math.min(100, marker.ratio / 2 * 100), 1e-9,
         place.slug + " marker position");
    assert(marker.offScale === (marker.ratio > 2),
           place.slug + " off-scale flag");
  }
  // Stacks and share bars sum to 100 within rounding.
  const sum = (rows) => rows.reduce((s, r) => s + r.value, 0);
  near(sum(m.commuteSegments(place.commute)), 100, 0.15,
       place.slug + " commute stack");
  near(sum(m.ownershipSegments(place.workplace.shares)), 100, 0.15,
       place.slug + " ownership stack");
  const dests = m.destinationRows(place.commute);
  assert(dests[dests.length - 1].label === "All other places",
         place.slug + " destination remainder");
  near(sum(dests), 100, 0.15, place.slug + " destinations");
  near(sum(m.industryRows(place.residence.industry_mix)), 100, 0.3,
       place.slug + " industry mix");
}
// Explorer ranges: sorted by median, not-published = no band.
for (const system of ["lwda", "msa"]) {
  const areas = occ.areas[system].filter((a) => a.partition !== false);
  assert(areas.length === (system === "lwda" ? 14 : 15), system);
  for (const occupation of occ.occupations) {
    const rows = m.rangeModel(areas, occupation, system);
    assert(rows.length === areas.length, occupation.code);
    let lastMedian = Infinity;
    for (const row of rows) {
      if (row.published) {
        assert(row.median <= lastMedian,
               occupation.code + " sort order");
        lastMedian = row.median;
        assert(row.p25 <= row.median && row.median <= row.p75,
               occupation.code + " band order");
      } else {
        // Never a zero-length band: no values to draw one from.
        assert(row.p25 === null && row.median === null &&
               row.p75 === null,
               occupation.code + " not-published band");
      }
    }
  }
}
console.log("chart honesty ok");
"""
    result = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "chart honesty ok" in result.stdout
    # Markup contract: containers exist, charts carry role="img"
    # with an aria-label, and the not-published explorer row is a
    # text row (no range-band element in that branch).
    index = read("index.html")
    assert 'id="metric-chart"' in index
    assert 'id="explorer-range"' in index
    # Histogram sits under the map: it cannot push the map down.
    assert index.index('id="va-map"') < index.index('id="metric-chart"')
    app = read("assets/js/app.js")
    assert 'role="img" aria-label="' in app
    missing_branch = app.split("range-missing", 1)[1].split("}", 1)[0]
    assert "not published" in missing_branch
    assert "range-band" not in missing_branch


def test_bundle_c_chart_honesty():
    """Bundle C guard: sector bars are counts only and withheld
    industries carry no width/value/rank; BEA segments sum to
    100 with proprietors excluded from the stack; openings
    components reconcile to the canonical CSV totals per region
    (growth + replacements = total, negative growth preserved);
    compare dumbbell values equal the shipped metric values,
    with same-area pairs flagged identical-correct."""
    import csv
    import json

    data = json.loads(read("data/site_data.json"))

    # Openings reconcile to projections_openings.csv per region
    # and to the statewide LT row in projections_state.csv.
    with (ROOT / "data" / "projections_openings.csv").open(newline="", encoding="utf-8") as handle:
        opening_rows = {
            row["proj_lwda_id"]: row
            for row in csv.DictReader(handle)
            if row["occupation_code"] == "00-0000"
        }
    assert len(opening_rows) == 14
    for area in data["areas"]["lwda"]:
        shipped = area["openings"]
        row = opening_rows[area["id"]]
        assert shipped["replacements"] == int(row["replacements"]), area["id"]
        assert shipped["growth_openings"] == int(row["growth_openings"]), area["id"]
        assert shipped["total_openings"] == int(row["total_openings"]), area["id"]
        assert shipped["replacements"] + shipped["growth_openings"] == shipped["total_openings"], (
            area["id"]
        )
    southwest = next(a for a in data["areas"]["lwda"] if a["id"] == "000441")
    assert southwest["openings"]["growth_openings"] < 0  # never floored
    with (ROOT / "data" / "projections_state.csv").open(newline="", encoding="utf-8") as handle:
        state_row = next(
            row
            for row in csv.DictReader(handle)
            if row["period_label"] == "LT 2022-2032" and row["occupation_code"] == "00-0000"
        )
    state_openings = data["meta"]["state"]["openings"]
    assert state_openings["replacements"] == int(state_row["replacements"])
    assert state_openings["growth_openings"] == int(state_row["growth_openings"])
    assert (
        state_openings["replacements"] + state_openings["growth_openings"]
        == state_openings["total_openings"]
        == int(state_row["total_openings"])
    )

    # Withheld sector names match qcew_sectors.csv exactly, and
    # no withheld value ships anywhere in the payload.
    with (ROOT / "data" / "qcew_sectors.csv").open(newline="", encoding="utf-8") as handle:
        withheld_by_fips = {}
        for row in csv.DictReader(handle):
            if row["suppressed"] == "1":
                assert row["employment"] == "" and row["avg_weekly_wage"] == ""
                withheld_by_fips.setdefault(row["fips"], []).append(row["sector_name"])
    for loc in data["localities"]:
        assert loc["workplace"]["suppressed_sectors"] == sorted(
            withheld_by_fips.get(loc["fips"], [])
        ), loc["slug"]

    script = """
const fs = require("fs");
const m = require("./assets/js/app.js");
const data = JSON.parse(fs.readFileSync("data/site_data.json", "utf8"));
function assert(cond, msg) { if (!cond) { throw new Error(msg); } }
function near(a, b, tol, msg) {
  assert(Math.abs(a - b) <= tol, msg + ": " + a + " vs " + b);
}
for (const place of data.localities) {
  const w = place.workplace;
  // Sector bars: counts only, sorted, widths proportional to
  // count; withheld rows have no width, value, or rank place.
  const sectors = m.sectorModel(w);
  assert(sectors.rows.length <= 8, place.slug + " sector top-8");
  assert(sectors.withheld.length === w.suppressed_sector_count,
         place.slug + " withheld count");
  assert(sectors.withheldCount === w.suppressed_sector_count,
         place.slug + " withheld caption count");
  let last = Infinity;
  for (const row of sectors.rows) {
    assert(!row.suppressed && row.employment <= last,
           place.slug + " sector sort");
    last = row.employment;
    near(row.width, row.employment / sectors.rows[0].employment * 100,
         1e-9, place.slug + " sector width is count-proportional");
  }
  for (const row of sectors.withheld) {
    assert(row.suppressed && row.width === null &&
           row.employment === null && row.weeklyWage === null,
           place.slug + " withheld row carries no size: " + row.name);
  }
  // BEA: three segments sum to 100, proprietors NOT a segment.
  const bea = m.beaModel(place.bea);
  assert(bea.segments.length === 3, place.slug + " bea segments");
  near(bea.segments.reduce((s, x) => s + x.value, 0), 100, 0.15,
       place.slug + " bea sum");
  assert(bea.segments.every((x) =>
           !/proprietor/i.test(x.label)),
         place.slug + " proprietors excluded from stack");
  near(bea.segments[2].value,
       100 - place.bea.net_earnings_share - place.bea.transfer_share,
       0.15, place.slug + " bea residual is computed remainder");
  assert(bea.proprietors === place.bea.proprietors_share,
         place.slug + " proprietors separate row value");
  // Wage-tier gap and growth bars recompute from shipped fields.
  const tier = m.wageTierModel(place.commute);
  near(tier.gap, tier.resident - tier.workplace, 0.15,
       place.slug + " wage-tier gap");
  const growth = m.growthModel(w);
  for (const row of growth.rows) {
    near(row.width, Math.abs(row.value) / growth.scale * 50, 1e-9,
         place.slug + " growth width");
    assert((row.value >= 0) === (row.left >= 50),
           place.slug + " growth side of zero");
  }
}
// Openings model: components reconcile, negative preserved,
// per-1,000 total matches the shipped openings_per_1000.
for (const area of data.areas.lwda) {
  const model = m.openingsModel(area.openings);
  assert(model.replacements + model.growth === model.total,
         area.id + " openings reconcile");
  near(model.annual.total * 10, model.total, 1e-9,
       area.id + " annual is decade/10");
  near(model.per1000.total, area.openings_per_1000, 0.06,
       area.id + " per-1000 matches shipped metric");
}
const sw = m.openingsModel(
  data.areas.lwda.find((a) => a.id === "000441").openings);
assert(sw.growth < 0 && sw.annual.growth < 0 &&
       sw.per1000.growth < 0, "southwest negative growth preserved");
assert(sw.replacements > Math.abs(sw.growth) * 10,
       "southwest replacements dwarf negative growth");
// Compare dumbbell: values equal shipped metric values for
// every metric; same-area pairs flagged, values identical.
const bySlug = {};
for (const loc of data.localities) { bySlug[loc.slug] = loc; }
const slugs = ["spotsylvania-county", "arlington-county",
               "wise-county", "norton-city"];
for (const metric of Object.keys(data.metrics)) {
  for (const system of ["lwda", "msa"]) {
    const model = m.compareModel(data, metric, system,
                                 slugs[0], slugs[1]);
    const expected = (slug) => {
      const loc = bySlug[slug];
      if (metric === "area_median_wage") {
        const ref = system === "msa" ? loc.msa : loc.lwda;
        const area = data.areas[system]
          .find((x) => String(x.id) === String(ref.id));
        return area.median_wage;
      }
      return loc.metrics[metric];
    };
    assert(model.a.value === expected(slugs[0]),
           metric + "/" + system + " compare A value");
    assert(model.b.value === expected(slugs[1]),
           metric + "/" + system + " compare B value");
  }
}
// Wise County + Norton City share the Southwest workforce
// region: area-metric values identical and flagged same-area.
for (const metric of ["proj_growth", "openings_per_1000",
                      "area_median_wage"]) {
  const model = m.compareModel(data, metric, "lwda",
                               "wise-county", "norton-city");
  assert(model.sameArea, metric + " same-area flag");
  assert(model.a.value === model.b.value,
         metric + " same-area identical values");
  assert(model.a.pos === model.b.pos, metric + " same-area dots");
}
const apart = m.compareModel(data, "proj_growth", "lwda",
                             "wise-county", "arlington-county");
assert(!apart.sameArea, "different regions not flagged");
const localityMetric = m.compareModel(data, "weekly_wage", "lwda",
                                      "wise-county", "norton-city");
assert(!localityMetric.sameArea && localityMetric.system === null,
       "locality metric has no area warning");
assert(localityMetric.state.value ===
       data.meta.state.weekly_wage, "state value shipped, not derived");
console.log("bundle c honesty ok");
"""
    result = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "bundle c honesty ok" in result.stdout

    # Markup/caption contract: compare chart above its table,
    # withheld sector branch emits no width, honesty captions
    # travel with the charts.
    index = read("index.html")
    assert 'id="compare-chart"' in index
    assert index.index('id="compare-chart"') < index.index('id="compare-table"')
    app = read("assets/js/app.js")
    withheld_branch = app.split("sector-withheld-row", 1)[1].split("}).join", 1)[0]
    assert "withheld for privacy" in withheld_branch
    assert "width:" not in withheld_branch
    for phrase in (
        "industries withheld for privacy",
        "a withheld ",
        "could be larger than some shown",
        "Bars are job counts ",
        "Projected, 2022",
        "average year. Most ",
        "openings are replacements",
        "computed remainder",
        "already counted ",
        "inside net earnings, so it is shown separately",
        "identical values are correct, ",
        "not seasonally adjusted",
        "Oct 2025 missing",
        "preliminary, will be revised",
        "2020 trough",
        "pandemic trough year, is marked",
        "over $3,333/month",
        "percentage points",
        "starts at the 2020 pandemic trough",
    ):
        assert phrase in app, phrase


def test_card_header_bands():
    """Card header bands (2026-12-12): every top-level card
    opens with a .card-header band (identity + view switch)
    over a .card-body; inputs stay in the body. The map
    heading/toggle/description sit in the band, compare and
    explorer selects in the body, explainers tools in the
    band over the accordions."""
    index = read("index.html")
    assert index.count('class="card-header"') == 5
    assert index.count('class="card-body"') == 5
    # Map: heading < toggle < description < body controls.
    order = [
        index.index('class="map-card card-shell"'),
        index.index('id="map-heading"'),
        index.index('class="perspective-control"'),
        index.index('id="perspective-definition"'),
        index.index('class="card-body"'),
        index.index('id="metric-select"'),
        index.index('id="locality-search"'),
    ]
    assert order == sorted(order)
    # Detail: both header states in the band, bodies below.
    assert index.index('id="detail-placeholder-head"') < index.index('id="detail-placeholder"')
    assert index.index('id="detail-head"') < index.index('id="detail-body"')
    # Compare/explorer are cards; their inputs are body content.
    for section, control in (
        ("compare-section", "compare-a"),
        ("explorer-section", "occupation-search"),
    ):
        start = index.index(f'id="{section}"')
        header = index.index('class="card-header"', start)
        body = index.index('class="card-body"', start)
        assert start < header < body < index.index(f'id="{control}"', start)
    # Explainers: expand/collapse tools in the band, accordions
    # (own summary styling) in the body.
    start = index.index('id="explainers"')
    assert (
        index.index('id="expand-all"', start)
        < index.index('class="card-body"', start)
        < index.index('id="how-to-read"', start)
    )
    css = read("assets/css/site.css")
    assert "--card-header-bg:" in css
    assert ".card-header {" in css and ".card-body {" in css
    # Print: bands do not flood dark.
    print_block = css.rsplit("@media print", 1)[1]
    assert ".card-header" in print_block and "background: #fff" in print_block


def test_orientation_label_tier_logic():
    """Pure label-tier/collision logic (Node): tier thresholds,
    greedy collision placement with priority + forced
    selected/compare, out-of-view culling, short names, and the
    toggle markup contract (real button, aria-pressed)."""
    script = r"""
const m = require("./assets/js/app.js");
function assert(cond, msg) { if (!cond) throw new Error(msg); }
assert(m.labelTier(960) === "state", "state tier");
assert(m.labelTier(561) === "state", "state boundary");
assert(m.labelTier(560) === "mid", "mid boundary");
assert(m.labelTier(470) === "mid", "two zoom clicks = mid");
assert(m.labelTier(301) === "mid", "mid lower boundary");
assert(m.labelTier(300) === "deep", "deep boundary");
assert(m.labelTier(230) === "deep", "four zoom clicks = deep");
assert(m.shortLocalityName("Spotsylvania County") ===
       "Spotsylvania Co.", "county short name");
assert(m.shortLocalityName("Richmond City") === "Richmond city",
       "city short name keeps city marker");
const view = [0, 0, 400, 220];
const cands = [
  {slug: "big", x: 100, y: 100, w: 80, h: 20, priority: 500},
  {slug: "overlap", x: 110, y: 105, w: 80, h: 20, priority: 400},
  {slug: "far", x: 300, y: 100, w: 80, h: 20, priority: 300},
  {slug: "outside", x: 900, y: 100, w: 80, h: 20, priority: 999},
  {slug: "forced", x: 105, y: 102, w: 80, h: 20, priority: 1,
   force: true},
];
const placed = m.selectLabels(cands, view).map((c) => c.slug);
assert(placed[0] === "forced", "forced labels first");
assert(!placed.includes("big"), "forced wins its collision");
assert(!placed.includes("overlap"), "overlap culled");
assert(placed.includes("far"), "non-overlap placed");
assert(!placed.includes("outside"), "out of view culled");
console.log("orientation logic ok");
"""
    result = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "orientation logic ok" in result.stdout
    index = read("index.html")
    assert 'id="roads-toggle" aria-pressed="true"' in index
    # Eye / crossed-eye state icons: decorative, label kept, the
    # accessible name still starts with the visible text.
    assert 'class="roads-eye roads-eye-on" aria-hidden="true"' in index
    assert 'class="roads-eye roads-eye-off" aria-hidden="true"' in index
    assert 'aria-label="Interstates: show routes for orientation"' in index
    assert "Interstates shown for orientation" in index
    app = read("assets/js/app.js")
    assert "data/road_paths.json?v=" in app
    assert '"roads", "0"' in app  # deep-link param, off only
    css = read("assets/css/site.css")
    assert "#road-layer, #locality-labels, #shield-layer { pointer-events: none; }" in css
    assert '#roads-toggle[aria-pressed="true"] .roads-eye-off' in css
    assert '#roads-toggle[aria-pressed="false"] .roads-eye-on' in css
    assert "vector-effect: non-scaling-stroke" in css
