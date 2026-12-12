"""Capture README screenshots with a headless Chromium/Chrome.

One run writes the standard four shots — desktop (1440x900) and
mobile (390x844), each in dark and light:
screenshots/desktop-dark.png, screenshots/desktop-light.png,
screenshots/mobile-dark.png, screenshots/mobile-light.png — plus
screenshots/manifest.json listing all four with their theme and
recording the commit the shots were taken at, so a stale
screenshot is detectable (page commit newer than the manifest
commit). Dark shots use --force-dark-mode, which flips the OS
preference the site's Auto theme follows; light is the default.

Rebuilds the staged _site/ first (a stale staging directory would
photograph yesterday's page), serves it on the next available port
from a preferred one, and logs the actual URL. Uses a locally
installed Chrome/Chromium binary directly — no Playwright or other
dependency. If no browser is found, prints a clear message and
exits non-zero without touching existing shots.

The page loads no external assets, so no proxy is needed normally.
On a box whose egress requires the local CONNECT forwarder, pass
--proxy-server http://127.0.0.1:3129 (or set SCREENSHOT_PROXY);
localhost is always bypassed so the staged site is reached
directly.

Usage (single line, PowerShell-safe):
    python tools/capture_screenshots.py
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_site  # noqa: E402

SHOTS = [
    ("desktop", 1440, 900, "dark"),
    ("desktop", 1440, 900, "light"),
    ("mobile", 390, 844, "dark"),
    ("mobile", 390, 844, "light"),
]
PREFERRED_PORT = 8771


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def find_browser() -> str | None:
    for name in ["google-chrome", "chromium", "chromium-browser", "chrome"]:
        found = shutil.which(name)
        if found:
            return found
    # Playwright's downloaded Chromium, if present.
    cache = Path.home() / ".cache" / "ms-playwright"
    if cache.is_dir():
        for candidate in sorted(cache.glob("chromium-*/chrome-linux*/chrome")):
            if candidate.is_file():
                return str(candidate)
        for candidate in sorted(cache.glob("chromium_headless_shell-*/**/headless_shell")):
            if candidate.is_file():
                return str(candidate)
    # Common Windows install locations.
    for candidate in [
        Path(os.environ.get("ProgramFiles", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Google/Chrome/Application/chrome.exe",
    ]:
        if str(candidate) and candidate.is_file():
            return str(candidate)
    return None


def find_available_port(preferred: int, attempts: int = 10) -> int:
    """Next-available-port rule: the preferred port is a preference,
    not a demand. Probe upward; never kill whatever holds a port."""
    for port in range(preferred, preferred + attempts):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"no free port in {preferred}..{preferred + attempts - 1}")


def git_commit(root: Path) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "unknown"


def capture(root: Path, browser: str, proxy_server: str | None = None) -> list[Path]:
    site_dir = root / "_site"
    build_site.build(root, site_dir)
    shots_dir = root / "screenshots"
    shots_dir.mkdir(exist_ok=True)

    port = find_available_port(PREFERRED_PORT)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site_dir))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}/index.html"
    print(f"capture_screenshots: serving {site_dir} at {url}")
    if port != PREFERRED_PORT:
        print(
            f"capture_screenshots: preferred port {PREFERRED_PORT} was taken; using {port} instead"
        )
    written: list[Path] = []
    try:
        for name, width, height, theme in SHOTS:
            out = shots_dir / f"{name}-{theme}.png"
            command = [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--hide-scrollbars",
                f"--window-size={width},{height}",
                f"--screenshot={out}",
                "--virtual-time-budget=5000",
            ]
            if theme == "dark":
                command.append("--force-dark-mode")
            if proxy_server:
                command += [
                    f"--proxy-server={proxy_server}",
                    "--proxy-bypass-list=127.0.0.1;localhost",
                    "--ignore-certificate-errors",
                ]
            command.append(url)
            result = subprocess.run(command, capture_output=True, text=True, timeout=120)
            if (
                result.returncode != 0
                or not out.exists()
                or out.stat().st_size == 0
                or not out.read_bytes()[:8].startswith(b"\x89PNG")
            ):
                raise RuntimeError(f"browser failed for {name}: {result.stderr.strip()[-500:]}")
            print(f"capture_screenshots: wrote {out} ({width}x{height}, {theme})")
            written.append(out)
    finally:
        server.shutdown()
        server.server_close()

    manifest = {
        "commit": git_commit(root),
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "shots": [
            {
                "file": f"{name}-{theme}.png",
                "width": width,
                "height": height,
                "theme": theme,
            }
            for name, width, height, theme in SHOTS
        ],
    }
    (shots_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(f"capture_screenshots: manifest commit {manifest['commit']}")
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=repo_root())
    parser.add_argument(
        "--proxy-server",
        default=None,
        help="Chrome proxy, e.g. http://127.0.0.1:3129 "
        "for the local CONNECT forwarder "
        "(default: $SCREENSHOT_PROXY, else none)",
    )
    args = parser.parse_args(argv)
    browser = find_browser()
    if browser is None:
        print(
            "capture_screenshots: no Chrome/Chromium found on PATH, in "
            "the Playwright cache, or in the usual Windows locations. "
            "Install Chrome or Chromium, then re-run. Existing "
            "screenshots were left untouched.",
            file=sys.stderr,
        )
        return 1
    try:
        capture(
            args.root, browser, proxy_server=args.proxy_server or os.environ.get("SCREENSHOT_PROXY")
        )
    except RuntimeError as exc:
        print(f"capture_screenshots: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
