"""Assert the map is above the fold at desktop and mobile sizes.

Regression guard for the 2026-12-11 fold fix. Before it, the map
top sat at 861px on a 1440x900 desktop viewport (39px of map
visible) and 1101px on 390x844 mobile (none visible), so the
README screenshots showed no map at all. After it: 451px desktop
(449px visible) and 695px mobile (149px of the 178px-tall map
visible). That mobile headroom proved font-dependent: on GitHub
Actions, system-ui resolves to DejaVu Sans and the same page
measured 739px top / 105px visible, failing this guard
(2026-12-12). The CI fold fix made the h1 wrap-robust and
reclaimed headroom — 628px mobile top locally, 665px with
DejaVu Sans forced, full map visible both ways — and the mobile
top budget tightened 760 -> 700 to lock that in. Budgets below
carry headroom over those measurements; raising one needs a
stated reason, like the payload budget.

Method: stage _site, serve it locally, and read layout rects from
headless Chrome over the DevTools protocol pipe
(--remote-debugging-pipe, stdlib only, no Playwright) with
Emulation.setDeviceMetricsOverride pinning the exact viewports.
--window-size cannot do this: in dump-dom mode Chrome reports a
500px minimum width and a chrome-shortened height. Browser
discovery is shared with capture_screenshots.py. The pipe
transport is POSIX-only; on Windows this tool exits with a clear
message instead of measuring the wrong viewport.

Usage (single line, PowerShell-safe):
    python tools/check_map_fold.py
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import os
import select
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_site  # noqa: E402
import capture_screenshots  # noqa: E402

# (name, width, height, max map top px, min visible map height px)
BUDGETS = [
    ("desktop", 1440, 900, 520, 380),
    ("mobile", 390, 844, 700, 120),
]

MEASURE_EXPR = """
(() => {
  const legend = document.querySelector("#legend");
  const basis = document.querySelector("#basis-line");
  if (!legend || !legend.children.length || !basis || !basis.textContent.trim()) {
    return JSON.stringify({ready: false});
  }
  const rect = (sel) => {
    const b = document.querySelector(sel).getBoundingClientRect();
    return {
      top: Math.round(b.top + window.scrollY),
      bottom: Math.round(b.bottom + window.scrollY),
      height: Math.round(b.height)
    };
  };
  const map = rect("#va-map");
  const mark = document.querySelector(".brand-mark");
  const brandText = document.querySelector(".brand-text");
  const markRect = mark ? mark.getBoundingClientRect() : null;
  const textRect = brandText ? brandText.getBoundingClientRect() : null;
  return JSON.stringify({
    brand: {
      markW: markRect ? Math.round(markRect.width) : 0,
      markH: markRect ? Math.round(markRect.height) : 0,
      markLeftOfText: !!(markRect && textRect &&
        markRect.right <= textRect.left + 1),
      textTruncated: brandText
        ? brandText.scrollWidth > brandText.clientWidth + 1 : true,
      pageHScroll: document.documentElement.scrollWidth >
        window.innerWidth + 1
    },
    ready: true,
    viewportW: window.innerWidth,
    viewportH: window.innerHeight,
    map: map,
    visibleMapH: Math.max(
      0, Math.min(window.innerHeight, map.bottom) - Math.max(0, map.top)
    ),
    perspective: rect(".perspective-control"),
    controls: rect(".map-card .controls"),
    legend: rect("#legend"),
    standard: rect(".standard-line"),
    freshness: rect("#freshness-line")
  });
})()
"""


class CdpPipe:
    """Minimal DevTools-protocol client over --remote-debugging-pipe.

    Chrome reads commands on fd 3 and writes replies on fd 4,
    messages are JSON terminated by a NUL byte.
    """

    def __init__(self, browser: str):
        self._to_chrome_r, self._to_chrome_w = os.pipe()
        self._from_chrome_r, self._from_chrome_w = os.pipe()

        def preexec() -> None:
            os.dup2(self._to_chrome_r, 3)
            os.dup2(self._from_chrome_w, 4)

        self._proc = subprocess.Popen(
            [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--remote-debugging-pipe",
                "about:blank",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            pass_fds=(3, 4),
            preexec_fn=preexec,
        )
        os.close(self._to_chrome_r)
        os.close(self._from_chrome_w)
        self._writer = os.fdopen(self._to_chrome_w, "wb", buffering=0)
        self._buffer = b""
        self._pending: dict[int, dict] = {}
        self._next_id = 1

    def call(self, method: str, params: dict | None = None, session: str | None = None) -> dict:
        message_id = self._next_id
        self._next_id += 1
        message: dict = {"id": message_id, "method": method, "params": params or {}}
        if session:
            message["sessionId"] = session
        self._writer.write(json.dumps(message).encode() + b"\0")
        deadline = time.time() + 30
        while message_id not in self._pending:
            if time.time() > deadline:
                raise TimeoutError(f"CDP {method} timed out")
            readable, _, _ = select.select([self._from_chrome_r], [], [], 1)
            if not readable:
                continue
            chunk = os.read(self._from_chrome_r, 65536)
            if not chunk:
                raise RuntimeError("Chrome closed the DevTools pipe")
            self._buffer += chunk
            while b"\0" in self._buffer:
                raw, self._buffer = self._buffer.split(b"\0", 1)
                if not raw:
                    continue
                reply = json.loads(raw)
                if "id" in reply:
                    self._pending[reply["id"]] = reply
        reply = self._pending.pop(message_id)
        if "error" in reply:
            raise RuntimeError(f"CDP {method}: {reply['error']}")
        return reply.get("result", {})

    def close(self) -> None:
        try:
            self.call("Browser.close")
            self._proc.wait(timeout=10)
        except Exception:
            self._proc.kill()


def measure(root: Path, browser: str) -> dict[str, dict]:
    site_dir = root / "_site"
    build_site.build(root, site_dir)
    port = capture_screenshots.find_available_port(8773)

    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

    handler = functools.partial(QuietHandler, directory=str(site_dir))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    cdp = CdpPipe(browser)
    try:
        targets = cdp.call("Target.getTargets")["targetInfos"]
        page = next(t for t in targets if t["type"] == "page")
        session = cdp.call(
            "Target.attachToTarget",
            {"targetId": page["targetId"], "flatten": True},
        )["sessionId"]
        cdp.call("Page.enable", session=session)
        cdp.call("Runtime.enable", session=session)
        results: dict[str, dict] = {}
        for name, width, height, _max_top, _min_visible in BUDGETS:
            cdp.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False},
                session=session,
            )
            cdp.call(
                "Page.navigate", {"url": f"http://127.0.0.1:{port}/index.html"}, session=session
            )
            deadline = time.time() + 30
            while True:
                evaluated = cdp.call(
                    "Runtime.evaluate",
                    {"expression": MEASURE_EXPR, "returnByValue": True},
                    session=session,
                )
                value = json.loads(evaluated["result"]["value"])
                if value.get("ready"):
                    break
                if time.time() > deadline:
                    raise TimeoutError(f"fold probe: {name} page never rendered the legend")
                time.sleep(0.2)
            if (value["viewportW"], value["viewportH"]) != (width, height):
                raise RuntimeError(
                    f"fold probe: {name} viewport is "
                    f"{value['viewportW']}x{value['viewportH']}, expected {width}x{height}"
                )
            results[name] = value
        return results
    finally:
        cdp.close()
        server.shutdown()
        server.server_close()


def check(root: Path, browser: str) -> list[str]:
    errors: list[str] = []
    results = measure(root, browser)
    for name, _width, _height, max_top, min_visible in BUDGETS:
        got = results[name]
        print(
            f"check_map_fold: {name} ({got['viewportW']}x{got['viewportH']}) "
            f"map top {got['map']['top']}px (budget <= {max_top}), "
            f"visible {got['visibleMapH']}px of {got['map']['height']}px "
            f"(budget >= {min_visible})"
        )
        if got["map"]["top"] > max_top:
            errors.append(f"{name}: map top {got['map']['top']}px exceeds budget {max_top}px")
        if got["visibleMapH"] < min_visible:
            errors.append(
                f"{name}: visible map {got['visibleMapH']}px below budget {min_visible}px"
            )
        # The controls that must stay above the map, and the hero
        # notes that moved below it, stay where the fix put them.
        for key in ("perspective", "controls", "legend"):
            if got[key]["bottom"] > got["map"]["top"]:
                errors.append(f"{name}: {key} ends below the map top")
        for key in ("standard", "freshness"):
            if got[key]["top"] < got["map"]["bottom"]:
                errors.append(f"{name}: {key} line is back above the map")
        # Header brand mark (2026-12-12): favicon image left of the
        # title at definite size, title not truncated, no page
        # horizontal scroll from the wider brand group.
        brand = got["brand"]
        print(
            f"check_map_fold: {name} brand mark {brand['markW']}x"
            f"{brand['markH']}px left-of-title={brand['markLeftOfText']} "
            f"title-truncated={brand['textTruncated']} "
            f"h-scroll={brand['pageHScroll']}"
        )
        if brand["markW"] < 20 or brand["markH"] < 20:
            errors.append(f"{name}: brand mark missing or unsized {brand}")
        if not brand["markLeftOfText"]:
            errors.append(f"{name}: brand mark is not left of the title")
        if brand["textTruncated"]:
            errors.append(f"{name}: brand title is truncated")
        if brand["pageHScroll"]:
            errors.append(f"{name}: page scrolls horizontally")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=capture_screenshots.repo_root())
    args = parser.parse_args(argv)
    if os.name != "posix":
        print(
            "check_map_fold: the DevTools pipe transport is POSIX-only; "
            "run this guard on Linux/macOS or in CI.",
            file=sys.stderr,
        )
        return 1
    browser = capture_screenshots.find_browser()
    if browser is None:
        print(
            "check_map_fold: no Chrome/Chromium found on PATH, in the "
            "Playwright cache, or in the usual Windows locations.",
            file=sys.stderr,
        )
        return 1
    try:
        errors = check(args.root, browser)
    except (RuntimeError, TimeoutError) as exc:
        print(f"check_map_fold: {exc}", file=sys.stderr)
        return 1
    for error in errors:
        print(f"check_map_fold: ERROR {error}", file=sys.stderr)
    if errors:
        return 1
    print("check_map_fold: map above the fold at both viewports")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
