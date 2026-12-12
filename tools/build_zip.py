"""Build the push-ready release zip (working tree including .git).

The zip is what gets extracted fresh and pushed from, so it must be
a faithful copy of the committed repo: nested under a top folder
``virginia-opportunities-map/``, ``.git`` included (a ``git archive`` zip
has no ``.git`` and cannot be pushed), explicit directory entries
(after ``git gc`` packs all refs, ``.git/refs/`` is empty and a
file-only walk would drop it, leaving an extraction git rejects as
"not a git repository"), and every git-tracked file asserted
present before anything is written.

A dirty tree is an error, not a warning: uncommitted changes would
ship in the working-tree files while the bundled ``.git`` does not
contain them, so the extraction would be inconsistent with its own
history. Commit first, or pass ``--allow-dirty`` knowingly.

Usage (single line, PowerShell-safe):
    python tools/build_zip.py
    python tools/build_zip.py --version 1.0.0
    python tools/build_zip.py --output C:\\path\\to\\out.zip --dry-run

Default output is ``virginia-opportunities-map-v<version>.zip`` beside the
repo directory. Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

TOP_FOLDER = "virginia-opportunities-map"
# Directory names pruned wherever they appear in the walk. A tracked
# file under one of these would fail the tracked-file assertion
# loudly rather than silently vanish from the zip.
SKIP_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "node_modules",
    "_site",
    ".cache",
    "raw",
    "build",
    "dist",
}
SKIP_SUFFIXES = (".pyc", ".pyo")
DIR_EXTERNAL_ATTR = 0o40755 << 16
# zipfile cannot store timestamps before 1980; clamp instead of crash.
ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}"
        )
    return result.stdout


def dirty_paths(root: Path, output: Path) -> list[str]:
    """Porcelain status lines, minus the output zip itself if in-tree."""
    lines = [line for line in git(root, "status", "--porcelain").splitlines() if line.strip()]
    try:
        output_rel = output.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return lines
    return [line for line in lines if line[3:].strip().strip('"') != output_rel]


def tracked_files(root: Path) -> list[str]:
    out = git(root, "ls-files", "-z")
    return [name for name in out.split("\0") if name]


def collect(root: Path, output: Path) -> tuple[list[Path], list[Path]]:
    """Walk root; return (directories, files) as paths relative to root."""
    directories: list[Path] = []
    files: list[Path] = []
    output_resolved = output.resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name not in SKIP_DIRS
            and not name.startswith(".venv")
            and not name.endswith(".egg-info")
        )
        if current != root:
            directories.append(current.relative_to(root))
        for name in sorted(filenames):
            if name.endswith(SKIP_SUFFIXES):
                continue
            path = current / name
            if path.resolve() == output_resolved:
                continue
            files.append(path.relative_to(root))
    return sorted(directories), sorted(files)


def zip_info(arcname: str, source: Path | None) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(arcname)
    info.create_system = 3  # Unix, so external_attr modes are honoured.
    if source is None:  # directory entry
        info.date_time = ZIP_EPOCH
        info.external_attr = DIR_EXTERNAL_ATTR
        info.compress_type = zipfile.ZIP_STORED
    else:
        mtime = time.localtime(source.stat().st_mtime)[:6]
        info.date_time = max(mtime, ZIP_EPOCH)
        info.external_attr = (source.stat().st_mode & 0xFFFF) << 16
        info.compress_type = zipfile.ZIP_DEFLATED
    return info


def build(root: Path, output: Path, allow_dirty: bool, dry_run: bool) -> int:
    if not (root / ".git").is_dir():
        print(
            f"error: {root / '.git'} is not a directory; a push-ready zip "
            "needs the real .git directory (worktrees/submodules unsupported).",
            file=sys.stderr,
        )
        return 1

    branch = git(root, "branch", "--show-current").strip() or "(detached HEAD)"
    head = git(root, "rev-parse", "--short", "HEAD").strip()
    if branch != "main":
        print(f"warning: current branch is {branch!r}, not 'main'.", file=sys.stderr)

    dirty = dirty_paths(root, output)
    if dirty and not allow_dirty:
        print(
            "error: working tree is dirty; refusing to build a push-ready zip.\n"
            "Uncommitted changes would ship in the files but not in the bundled\n"
            ".git, so the extraction would not match its own history. Commit\n"
            "first, or re-run with --allow-dirty if you really mean it.\n"
            "Dirty paths:\n" + "\n".join(f"  {line}" for line in dirty),
            file=sys.stderr,
        )
        return 1
    if dirty:
        print(
            f"warning: --allow-dirty with {len(dirty)} dirty path(s); "
            "the zip will not match its bundled .git history.",
            file=sys.stderr,
        )

    directories, files = collect(root, output)
    included = {path.as_posix() for path in files}
    missing = [name for name in tracked_files(root) if name not in included]
    if missing:
        print(
            "error: git-tracked files missing from the zip walk "
            "(skipped directory?):\n" + "\n".join(f"  {name}" for name in missing),
            file=sys.stderr,
        )
        return 1

    print(f"repo:    {root} (branch {branch}, HEAD {head})")
    print(
        f"entries: {len(directories) + 1} directories, {len(files)} files "
        f"({len(tracked_files(root))} tracked, all present)"
    )
    print(f"output:  {output}")
    if dry_run:
        print("dry run: nothing written.")
        return 0

    if output.exists():
        print(f"warning: overwriting existing {output}", file=sys.stderr)
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(zip_info(f"{TOP_FOLDER}/", None), b"")
        for directory in directories:
            arcname = f"{TOP_FOLDER}/{directory.as_posix()}/"
            archive.writestr(zip_info(arcname, None), b"")
        for relative in files:
            arcname = f"{TOP_FOLDER}/{relative.as_posix()}"
            with open(root / relative, "rb") as source:
                with archive.open(zip_info(arcname, root / relative), "w") as dest:
                    shutil.copyfileobj(source, dest)

    # Verify what was actually written: CRC of every entry, tracked
    # files present under the top folder, .git/refs/ dir entry kept.
    with zipfile.ZipFile(output) as archive:
        bad = archive.testzip()
        names = set(archive.namelist())
    if bad is not None:
        print(f"error: CRC check failed on {bad}", file=sys.stderr)
        return 1
    absent = [name for name in tracked_files(root) if f"{TOP_FOLDER}/{name}" not in names]
    if absent or f"{TOP_FOLDER}/.git/refs/" not in names:
        print(
            "error: written zip is missing entries: "
            + ", ".join(
                absent
                + ([] if f"{TOP_FOLDER}/.git/refs/" in names else [".git/refs/ directory entry"])
            ),
            file=sys.stderr,
        )
        return 1

    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    print(f"size:    {output.stat().st_size:,} bytes")
    print(f"sha256:  {digest}")
    print("CRC check passed; every tracked file present.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root", type=Path, default=repo_root(), help="repository root (default: parent of tools/)"
    )
    parser.add_argument(
        "--version", default="1.0.0", help="version for the default output name (default: 1.0.0)"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="output zip path (default: <repo parent>/virginia-opportunities-map-v<version>.zip)",
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="build despite uncommitted changes (zip will not match its bundled .git history)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="report what would be zipped; write nothing"
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()
    output = args.output
    if output is None:
        output = root.parent / f"{TOP_FOLDER}-v{args.version}.zip"
    elif not output.is_absolute():
        output = (Path.cwd() / output).resolve()
    try:
        return build(root, output, args.allow_dirty, args.dry_run)
    except RuntimeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
