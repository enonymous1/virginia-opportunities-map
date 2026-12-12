"""Stage only the publishable site files into _site/.

Uploading the repo root to GitHub Pages would also deploy .github/,
tools/, tests/ and docs/ — nothing secret, but no visitor needs
them, and a future accidental file would ship too. The allowlist
below is the whole contract: add a file here when a new top-level
page or asset directory becomes part of the site. The data/
directory ships whole (canonical CSV downloads, generated JSON,
licenses, provenance) except build-time metadata fragments, which
are merged into data/source_metadata.json before release and are
not a visitor download.

Usage (single line, PowerShell-safe):
    python tools/build_site.py
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

SITE_FILES = ["index.html", "404.html", "favicon.svg", "robots.txt", "sitemap.xml"]
SITE_DIRS = ["assets", "data"]
# Build-time only, wherever they appear under a staged directory.
IGNORE_NAMES = {"metadata_fragments", "__pycache__", ".cache", "raw"}


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def build(root: Path, output: Path) -> list[Path]:
    """Copy the allowlisted site files from root into output.

    Returns the list of staged files (paths relative to output).
    Raises FileNotFoundError listing anything allowlisted but absent.
    """
    missing = [name for name in SITE_FILES + SITE_DIRS if not (root / name).exists()]
    if missing:
        raise FileNotFoundError("missing site files: " + ", ".join(missing))
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    staged: list[Path] = []
    for name in SITE_FILES:
        shutil.copy2(root / name, output / name)
        staged.append(Path(name))
    for name in SITE_DIRS:
        shutil.copytree(
            root / name,
            output / name,
            ignore=shutil.ignore_patterns(*IGNORE_NAMES),
        )
        staged.extend(
            path.relative_to(output)
            for path in sorted((output / name).rglob("*"))
            if path.is_file()
        )
    return staged


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=repo_root())
    parser.add_argument(
        "--output", type=Path, default=None, help="staging directory (default: <root>/_site)"
    )
    args = parser.parse_args(argv)
    output = args.output if args.output is not None else args.root / "_site"
    try:
        staged = build(args.root, output)
    except FileNotFoundError as exc:
        print(f"build_site: {exc}", file=sys.stderr)
        return 1
    for path in staged:
        print(f"  {path.as_posix()}")
    print(f"build_site: staged {len(staged)} files into {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
