"""Validate the site and the repo guards around it.

Checks, all standard-library only:
  * required files exist (pages, assets, workflows, docs);
  * internal links and asset references in the HTML resolve to
    files in the repo, and no page loads an external http(s) asset
    (fonts/CDNs would break the no-external-requests property);
  * both pages carry the theme picker markup, the color-scheme
    meta, and the pre-paint theme script;
  * the Pages workflow keeps validate / build / deploy as separate
    jobs, with the artifact upload and the deploy in different jobs,
    and the pinned action versions the template promises.

Usage (single line, PowerShell-safe):
    python tools/check_site.py
"""

from __future__ import annotations

import argparse
import gzip
import re
import sys
from pathlib import Path

REQUIRED_FILES = [
    "index.html",
    "404.html",
    "favicon.svg",
    "robots.txt",
    "sitemap.xml",
    "assets/css/site.css",
    "assets/js/theme-picker.js",
    "assets/js/app.js",
    "assets/og-image.png",
    "data/site_data.json",
    "data/map_paths.json",
    "data/ghost_paths.json",
    "data/road_paths.json",
    "data/oews_occupations.json",
    "data/source_metadata.json",
    "data/localities.csv",
    "data/qcew_locality.csv",
    "data/laus_monthly.csv",
    "data/acs_residents.csv",
    "data/commute_locality.csv",
    "data/oews_areas.csv",
    "data/projections_lwda.csv",
    "data/projections_openings.csv",
    "data/bea_areas.csv",
    "data/cbp_locality.csv",
    "data/epi_ratio.csv",
    "data/crosswalk_lwda.csv",
    "data/crosswalk_msa.csv",
    "data/crosswalk_bea.csv",
    "data/crosswalk_projections_lwda.csv",
    "data/LICENSE",
    "data/NOTICE",
    ".github/workflows/check-data-updates.yml",
    ".github/workflows/check-links.yml",
    ".github/workflows/release.yml",
    ".github/workflows/ci.yml",
    ".github/workflows/check.yml",
    ".github/workflows/pages.yml",
    ".github/dependabot.yml",
    "docs/data-sources.md",
    "docs/methodology.md",
    "docs/updating-data.md",
    "docs/workflows.md",
    "README.md",
    "CHANGELOG.md",
    "LICENSE",
]

PAGES = ["index.html", "404.html"]

# Asset-bearing attributes only: a plain <a href="https://..."> link
# to GitHub is fine, a <script src="https://..."> is not.
ASSET_REF = re.compile(r'<(?:script|link|img)[^>]+(?:src|href)="([^"]+)"')
LINK_REF = re.compile(r'<a[^>]+href="([^"]+)"')

EXPECTED_ACTIONS = [
    "actions/checkout@v7",
    "actions/setup-python@v7",
    "actions/setup-node@v7",
    "actions/configure-pages@v6",
    "actions/upload-pages-artifact@v5",
    "actions/deploy-pages@v5",
    "softprops/action-gh-release@v3",
]


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _is_external(ref: str) -> bool:
    return ref.startswith(("http://", "https://", "//"))


def _local_target(root: Path, page: Path, ref: str) -> Path | None:
    """Resolve an internal reference to a path, or None to skip it."""
    if _is_external(ref) or ref.startswith(("#", "mailto:", "tel:", "data:")):
        return None
    clean = ref.split("#", 1)[0].split("?", 1)[0]
    if not clean:
        return None
    if clean.startswith("/"):
        return root / clean.lstrip("/")
    return (page.parent / clean).resolve()


def check_pages(root: Path, errors: list[str]) -> None:
    for name in PAGES:
        page = root / name
        if not page.exists():
            continue  # already reported by the required-files check
        text = page.read_text(encoding="utf-8")
        for marker in [
            '<meta name="color-scheme" content="light dark">',
            "data-theme-picker",
            "data-theme-picker-button",
            "data-theme-picker-menu",
            'role="menuitemradio"',
            "data-theme-mode",
            "prefers-color-scheme: dark",
        ]:
            if marker not in text:
                errors.append(f"{name}: missing theme marker {marker!r}")
        # Palette is fixed Slate (2026-12-12): mode options only,
        # no palette picker markup may come back.
        if text.count('role="menuitemradio"') != 3:
            errors.append(f"{name}: expected 3 menuitemradio options (modes only)")
        for mode in ["light", "dark", "auto"]:
            if f'data-theme-option="{mode}"' not in text:
                errors.append(f"{name}: missing theme option {mode!r}")
        if "data-palette" in text:
            errors.append(f"{name}: palette picker markup present (Slate is fixed)")
        for ref in ASSET_REF.findall(text):
            if _is_external(ref):
                errors.append(f"{name}: external asset reference {ref!r}")
                continue
            target = _local_target(root, page, ref)
            if target is not None and not target.exists():
                errors.append(f"{name}: asset {ref!r} does not exist")
        for ref in LINK_REF.findall(text):
            target = _local_target(root, page, ref)
            if target is not None and not target.exists():
                errors.append(f"{name}: link {ref!r} does not exist")


def _job_blocks(workflow_text: str) -> dict[str, str]:
    """Split a workflow into {job_name: block_text} by indentation.

    Deliberately simple: job names sit at two spaces under `jobs:`.
    Good enough for the split-jobs guard, and stdlib-only.
    """
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    in_jobs = False
    for line in workflow_text.splitlines():
        if line.rstrip() == "jobs:":
            in_jobs = True
            continue
        if not in_jobs:
            continue
        match = re.match(r"^  ([A-Za-z0-9_-]+):[ ]*$", line)
        if match:
            current = match.group(1)
            blocks[current] = []
        elif current is not None:
            blocks[current].append(line)
    return {name: "\n".join(lines) for name, lines in blocks.items()}


def check_workflows(root: Path, errors: list[str]) -> None:
    pages = root / ".github/workflows/pages.yml"
    if pages.exists():
        text = pages.read_text(encoding="utf-8")
        jobs = _job_blocks(text)
        for job in ["validate", "build", "deploy"]:
            if job not in jobs:
                errors.append(f"pages.yml: missing {job!r} job (split-jobs rule)")
        upload_jobs = [n for n, b in jobs.items() if "upload-pages-artifact" in b]
        deploy_jobs = [n for n, b in jobs.items() if "deploy-pages" in b]
        if not upload_jobs:
            errors.append("pages.yml: no job uploads the Pages artifact")
        if not deploy_jobs:
            errors.append("pages.yml: no job deploys to Pages")
        shared = set(upload_jobs) & set(deploy_jobs)
        if shared:
            errors.append(
                "pages.yml: upload and deploy share job(s) "
                + ", ".join(sorted(shared))
                + " (split-jobs rule: same-job deploy can hit the "
                "'Found 0 artifact(s)' transient)"
            )
    all_workflows = ""
    workflow_dir = root / ".github/workflows"
    if workflow_dir.is_dir():
        for path in sorted(workflow_dir.glob("*.yml")):
            all_workflows += path.read_text(encoding="utf-8")
    for action in EXPECTED_ACTIONS:
        if action not in all_workflows:
            errors.append(f"workflows: expected pinned action {action!r} not found")


# First-load payload budget (gzip bytes): index + CSS + JS + the
# JSON payloads. Raising it requires a stated reason in the commit.
PAYLOAD_FILES = [
    "index.html",
    "assets/css/site.css",
    "assets/js/app.js",
    "assets/js/theme-picker.js",
    "data/site_data.json",
    "data/map_paths.json",
    "data/ghost_paths.json",
]
# Measured 228,529 gzip bytes after the plain-language pass,
# then 236,072 after Bundle B added the readability charts
# (per-metric distribution histogram, pay-vs-budget dumbbell,
# commute/ownership stacks, industry/destination bars, explorer
# wage ranges -- hand-rolled divs, no chart library), then
# 246,017 after Bundle C (sector bars with withheld rows,
# openings replacements-vs-growth, BEA composition, compare
# dumbbell, labeled mini line charts, wage-tier/growth bars,
# plus the openings split and withheld-industry names in
# site_data). Budget raised 224 -> 256 KiB for those charts;
# the next raise needs its own stated reason in the commit.
PAYLOAD_BUDGET_GZIP = 256 * 1024
# Occupation explorer payload is lazy-loaded; capped separately.
EXPLORER_FILE = "data/oews_occupations.json"
EXPLORER_BUDGET_GZIP = 320 * 1024
# Orientation geometry (interstates/U.S. routes/shields/label
# anchors) is lazy-loaded after first paint, default on, so it
# stays out of the initial budget above; capped separately.
# Measured 14,096 gzip bytes at introduction (2026-12-12);
# 9,991 after the drawn-geography clip the same day.
ROADS_FILE = "data/road_paths.json"
ROADS_BUDGET_GZIP = 20 * 1024


def check_payload(root: Path, errors: list[str]) -> None:
    total = 0
    for name in PAYLOAD_FILES:
        path = root / name
        if path.is_file():
            total += len(gzip.compress(path.read_bytes()))
    if total > PAYLOAD_BUDGET_GZIP:
        errors.append(
            f"payload budget: {total} gzip bytes exceeds "
            f"{PAYLOAD_BUDGET_GZIP} (see PAYLOAD_BUDGET_GZIP)"
        )


def check_attribution(root: Path, errors: list[str]) -> None:
    index = root / "index.html"
    if index.exists():
        text = index.read_text(encoding="utf-8")
        for marker in [
            "Economic Policy Institute. 2026. Family Budget Calculator",
            "creativecommons.org/licenses/by-nc-sa/4.0",
        ]:
            if marker not in text:
                errors.append(f"index.html: missing attribution {marker!r}")
        if "github.com/sponsors" in text:
            errors.append("index.html: Sponsors link present (NC license)")
    notice = root / "data/NOTICE"
    if notice.exists() and "CC BY-NC-SA" not in notice.read_text(encoding="utf-8"):
        errors.append("data/NOTICE: missing CC BY-NC-SA statement")
    explorer = root / EXPLORER_FILE
    if explorer.is_file():
        size = len(gzip.compress(explorer.read_bytes()))
        if size > EXPLORER_BUDGET_GZIP:
            errors.append(
                f"explorer payload budget: {size} gzip bytes exceeds {EXPLORER_BUDGET_GZIP}"
            )
    roads = root / ROADS_FILE
    if roads.is_file():
        size = len(gzip.compress(roads.read_bytes()))
        if size > ROADS_BUDGET_GZIP:
            errors.append(f"roads payload budget: {size} gzip bytes exceeds {ROADS_BUDGET_GZIP}")


def check(root: Path) -> list[str]:
    errors: list[str] = []
    for name in REQUIRED_FILES:
        if not (root / name).exists():
            errors.append(f"missing required file: {name}")
    check_pages(root, errors)
    check_workflows(root, errors)
    check_payload(root, errors)
    check_attribution(root, errors)
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=repo_root())
    args = parser.parse_args(argv)
    errors = check(args.root)
    if errors:
        for error in errors:
            print(f"check_site: ERROR {error}", file=sys.stderr)
        print(f"check_site: {len(errors)} error(s)", file=sys.stderr)
        return 1
    print("check_site: all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
