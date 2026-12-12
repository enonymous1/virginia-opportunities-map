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
    for name in ("index.html", "404.html"):
        text = read(name)
        assert "data-theme-picker" in text, name
        assert text.count('role="menuitemradio"') == 8, name
        for palette in ("slate", "ocean", "forest", "ember", "plum"):
            assert f'data-palette-option="{palette}"' in text, name
        assert 'data-palette="forest"' in text, name  # Forest default (D1)


def test_prepaint_stores_mode_and_forest_default():
    for name in ("index.html", "404.html"):
        text = read(name)
        assert "virginia-opportunities-map-theme-mode" in text, name
        assert "virginia-opportunities-map-theme-palette" in text, name
        assert '"forest"' in text, name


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


def test_palette_tokens_aa_contrast():
    css = read("assets/css/site.css")
    blocks = re.findall(
        r'html\[data-palette="(\w+)"\]\[data-theme="(\w+)"\]\s*\{(.*?)\}', css, flags=re.S
    )
    assert len(blocks) == 10, f"{len(blocks)} palette/theme blocks"
    pairs = (
        ("--text", "--bg"),
        ("--text", "--surface"),
        ("--muted", "--bg"),
        ("--muted", "--surface"),
        ("--accent", "--bg"),
        ("--accent", "--surface"),
        ("--accent-text", "--accent"),
    )
    for palette, theme, body in blocks:
        tokens = dict(re.findall(r"(--[\w-]+):\s*(#[0-9a-fA-F]{6})", body))
        for fg, bg in pairs:
            # No silent skip: every pair's tokens must be present.
            assert fg in tokens, (palette, theme, fg)
            assert bg in tokens, (palette, theme, bg)
            ratio = _contrast(tokens[fg], tokens[bg])
            assert ratio >= 4.5, (palette, theme, fg, bg, ratio)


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
    readme = read("README.md")
    assert f"{total:,} bytes gzip" in readme
    assert f"{explorer:,} bytes gzip" in readme


def test_map_fold_structure():
    """Fold fix structure: hero notes below the map card, zoom
    overlaying the map, definitions flowing as one paragraph.
    The measured budget itself is asserted by
    test_map_above_the_fold below."""
    index = read("index.html")
    assert index.index('class="map-card"') < index.index('class="hero-notes"')
    assert index.index('class="hero-notes"') < index.index('id="detail-card"')
    assert index.index('id="map-wrap"') < index.index('class="zoom-controls"')
    assert index.index('class="zoom-controls"') < index.index('id="va-map"')
    assert 'class="definition-lines"' in index
    css = read("assets/css/site.css")
    assert ".zoom-controls {" in css and "position: absolute" in css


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
