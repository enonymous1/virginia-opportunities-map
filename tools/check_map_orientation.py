"""Assert the orientation layer (interstates + zoom labels) works.

Regression guard for the 2026-12-12 interstates/zoom-labels
build. Drives the real page in headless Chrome (CDP pipe, shared
with check_map_fold.py) at desktop and mobile sizes and checks,
with real mouse clicks:

  * interstates load lazy, default ON, toggle aria-pressed
    flips and hides/shows roads + shields, eye / crossed-eye
    icon swaps with it, and a roads=0 deep link starts hidden
    with the crossed eye;
  * road geometry is clipped to the drawn geography (sampled
    points inside Virginia + ghost ring, state and deep zoom);
  * state view: primary shields only, no locality names;
  * mid zoom (two zoom-in clicks): locality names appear,
    no values yet, auxiliary shields join;
  * deep zoom (four clicks): name + value labels, U.S. routes
    appear;
  * drag pans when zoomed; plain wheel does not zoom the map
    (page scroll rule); Ctrl+wheel zooms; Reset restores the
    state view;
  * labels are pointer-events none: clicking through a label
    still selects the locality beneath;
  * one control stack top-left (Interstates, joined zoom +/-,
    reset below, in focus order), bottom-right empty, stack
    clear of the southwest localities at state view.

--shots DIR also writes state/mid/deep screenshots per viewport
for eyeballing collision sanity (not part of the standard
four-shot set). --theme dark|light emulates the color scheme.

Usage (single line, PowerShell-safe):
    python tools/check_map_orientation.py
"""

from __future__ import annotations

import argparse
import base64
import functools
import http.server
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_site  # noqa: E402
import capture_screenshots  # noqa: E402
from check_map_fold import CdpPipe  # noqa: E402

VIEWPORTS = [("desktop", 1440, 900), ("mobile", 390, 844)]

STATE_EXPR = """
(() => {
  const svg = document.querySelector("#va-map");
  const view = svg.getAttribute("viewBox").split(" ").map(Number);
  const visible = (sel) => {
    const el = document.querySelector(sel);
    return !!el && getComputedStyle(el).display !== "none";
  };
  return JSON.stringify({
    view: view,
    pressed: document.querySelector("#roads-toggle")
      .getAttribute("aria-pressed"),
    roadPaths: document.querySelectorAll(
      "#interstate-layer path.road-line").length,
    usPaths: document.querySelectorAll(
      "#us-road-layer path.road-line").length,
    roadsVisible: visible("#road-layer"),
    usVisible: visible("#us-road-layer"),
    shields: [...document.querySelectorAll(".road-shield")]
      .map((s) => s.dataset.route),
    labels: document.querySelectorAll(".locality-label").length,
    labelValues: document.querySelectorAll(
      ".locality-label-value").length,
    labelNames: [...document.querySelectorAll(
      ".locality-label-name")].map((t) => t.textContent),
    selected: (document.querySelector("path.locality.selected")
      || {}).dataset?.slug || null,
    caption: document.querySelector("#roads-caption").textContent,
    basis: document.querySelector("#basis-line").textContent,
    captionUnderMap: (() => {
      const cap = document.querySelector("#roads-caption");
      const def = document.querySelector("#metric-definition");
      const wrap = document.querySelector("#map-wrap");
      return (wrap.compareDocumentPosition(cap) &
                Node.DOCUMENT_POSITION_FOLLOWING) !== 0 &&
             (cap.compareDocumentPosition(def) &
                Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
    })(),
    eyeOn: visible("#roads-toggle .roads-eye-on"),
    eyeOff: visible("#roads-toggle .roads-eye-off"),
    toggleText: document.querySelector("#roads-toggle").textContent.trim(),
    controls: (() => {
      const wrap = document.querySelector("#map-wrap")
        .getBoundingClientRect();
      const rect = (sel) => {
        const r = document.querySelector(sel).getBoundingClientRect();
        return {left: r.left - wrap.left, top: r.top - wrap.top,
                right: r.right - wrap.left, bottom: r.bottom - wrap.top,
                width: r.width, height: r.height};
      };
      const order = [...document.querySelectorAll(
        ".map-controls button")].map((b) => b.id);
      /* Southwest localities must not sit under the stack:
         their rendered boxes stay clear of every control. */
      const sw = ["lee-county", "wise-county", "scott-county"]
        .map((slug) => {
          const el = document.querySelector(
            `path.locality[data-slug="${slug}"]`);
          const r = el.getBoundingClientRect();
          return {slug, left: r.left - wrap.left, top: r.top - wrap.top,
                  right: r.right - wrap.left,
                  bottom: r.bottom - wrap.top};
        });
      const buttons = ["#roads-toggle", "#zoom-in", "#zoom-out",
                       "#zoom-reset"].map(rect);
      const localityHits = [];
      document.querySelectorAll("path.locality").forEach((el) => {
        const r = el.getBoundingClientRect();
        const box = {left: r.left - wrap.left, top: r.top - wrap.top,
                     right: r.right - wrap.left,
                     bottom: r.bottom - wrap.top};
        for (const b of buttons) {
          const ox = Math.min(box.right, b.right) -
                     Math.max(box.left, b.left);
          const oy = Math.min(box.bottom, b.bottom) -
                     Math.max(box.top, b.top);
          if (ox > 2 && oy > 2) {
            localityHits.push(el.dataset.slug);
            break;
          }
        }
      });
      return {mapWidth: wrap.width, mapHeight: wrap.height, order,
              toggle: rect("#roads-toggle"), zoomIn: rect("#zoom-in"),
              zoomOut: rect("#zoom-out"), reset: rect("#zoom-reset"),
              stack: rect(".map-controls"), sw, localityHits,
              resetLabel: document.querySelector("#zoom-reset")
                .getAttribute("aria-label")};
    })()
  });
})()
"""


class Probe:
    def __init__(self, root: Path, browser: str, theme: str | None):
        site_dir = root / "_site"
        build_site.build(root, site_dir)
        port = capture_screenshots.find_available_port(8775)

        class QuietHandler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

        handler = functools.partial(QuietHandler, directory=str(site_dir))
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{port}/index.html"
        self.cdp = CdpPipe(browser)
        targets = self.cdp.call("Target.getTargets")["targetInfos"]
        page = next(t for t in targets if t["type"] == "page")
        self.session = self.cdp.call(
            "Target.attachToTarget",
            {"targetId": page["targetId"], "flatten": True},
        )["sessionId"]
        self.cdp.call("Page.enable", session=self.session)
        self.cdp.call("Runtime.enable", session=self.session)
        if theme:
            self.cdp.call(
                "Emulation.setEmulatedMedia",
                {"features": [{"name": "prefers-color-scheme", "value": theme}]},
                session=self.session,
            )

    def close(self) -> None:
        self.cdp.close()
        self.server.shutdown()
        self.server.server_close()

    def evaluate(self, expression: str):
        result = self.cdp.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True},
            session=self.session,
        )
        if result.get("exceptionDetails"):
            raise RuntimeError(f"page JS failed: {result['exceptionDetails']}")
        return result["result"].get("value")

    def state(self) -> dict:
        return json.loads(self.evaluate(STATE_EXPR))

    def navigate(self, width: int, height: int, suffix: str = "") -> None:
        self.cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False},
            session=self.session,
        )
        self.cdp.call("Page.navigate", {"url": self.url + suffix}, session=self.session)
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                state = self.state()
            except Exception:
                time.sleep(0.2)
                continue
            if state["roadPaths"] > 0 and (state["shields"] or suffix):
                return
            time.sleep(0.2)
        raise TimeoutError("orientation layer never loaded")

    def click(self, selector: str) -> None:
        point = json.loads(
            self.evaluate(
                f"""(() => {{
                  const el = document.querySelector({json.dumps(selector)});
                  el.scrollIntoView({{block: "center"}});
                  const r = el.getBoundingClientRect();
                  return JSON.stringify({{x: r.left + r.width / 2,
                                          y: r.top + r.height / 2}});
                }})()"""
            )
        )
        for kind in ("mousePressed", "mouseReleased"):
            self.cdp.call(
                "Input.dispatchMouseEvent",
                {"type": kind, "x": point["x"], "y": point["y"], "button": "left", "clickCount": 1},
                session=self.session,
            )
        time.sleep(0.15)

    def screenshot(self, path: Path) -> None:
        self.evaluate('document.querySelector("#va-map").scrollIntoView({block: "center"})')
        time.sleep(0.2)
        shot = self.cdp.call("Page.captureScreenshot", {"format": "png"}, session=self.session)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(shot["data"]))


CLIP_EXPR = """
(() => {
  const svg = document.querySelector("#va-map");
  const drawn = [...document.querySelectorAll("path.locality, path.ghost")];
  const boxes = drawn.map((el) => el.getBBox());
  const pt = svg.createSVGPoint();
  const inside = (x, y) => {
    pt.x = x; pt.y = y;
    for (let i = 0; i < drawn.length; i += 1) {
      const b = boxes[i];
      if (x < b.x || x > b.x + b.width || y < b.y || y > b.y + b.height) {
        continue;
      }
      if (drawn[i].isPointInFill(pt)) { return true; }
    }
    return false;
  };
  let sampled = 0;
  let outside = 0;
  const offenders = [];
  document.querySelectorAll("#road-layer path.road-line").forEach((path) => {
    const total = path.getTotalLength();
    for (let d = 0; d <= total; d += 4) {
      const p = path.getPointAtLength(d);
      sampled += 1;
      if (inside(p.x, p.y)) { continue; }
      /* 3 viewBox px tolerance: path rounding at the boundary
         and bridge stubs over water notches. */
      const near = [[3, 0], [-3, 0], [0, 3], [0, -3],
                    [2.1, 2.1], [-2.1, 2.1], [2.1, -2.1], [-2.1, -2.1]]
        .some(([dx, dy]) => inside(p.x + dx, p.y + dy));
      if (!near) {
        outside += 1;
        if (offenders.length < 5) {
          offenders.push(path.dataset.route + "@" +
            p.x.toFixed(0) + "," + p.y.toFixed(0));
        }
      }
    }
  });
  return JSON.stringify({sampled, outside, offenders});
})()
"""


def check(root: Path, browser: str, shots: Path | None, theme: str | None) -> list[str]:
    errors: list[str] = []
    probe = Probe(root, browser, theme)
    try:
        for name, width, height in VIEWPORTS:
            probe.navigate(width, height)
            state = probe.state()
            print(
                f"check_map_orientation: {name} state view: "
                f"{state['roadPaths']} interstate paths, "
                f"shields {state['shields']}, labels {state['labels']}"
            )
            if state["pressed"] != "true" or not state["roadsVisible"]:
                errors.append(f"{name}: interstates not default-on")
            if not state["eyeOn"] or state["eyeOff"] or state["toggleText"] != "Interstates":
                errors.append(f"{name}: eye icon/label wrong when on: {state}")
            clip = json.loads(probe.evaluate(CLIP_EXPR))
            print(
                f"check_map_orientation: {name} clip: {clip['sampled']} sampled, "
                f"{clip['outside']} outside drawn geography"
            )
            if clip["sampled"] < 1000 or clip["outside"]:
                errors.append(f"{name}: road geometry outside drawn geography: {clip}")
            if state["labels"] != 0:
                errors.append(f"{name}: locality names at state view")
            if state["usVisible"]:
                errors.append(f"{name}: U.S. routes visible at state view")
            for route in ("64", "66", "77", "81", "85", "95"):
                if route not in state["shields"]:
                    errors.append(f"{name}: primary shield I-{route} missing")
            if "orientation" not in state["caption"]:
                errors.append(f"{name}: orientation caption missing")
            if not state["captionUnderMap"]:
                errors.append(f"{name}: orientation caption not directly under map")
            if "Grey = outside Virginia, context only" not in state["basis"]:
                errors.append(f"{name}: grey context missing from basis line: {state['basis']}")
            ctl = state["controls"]
            print(
                f"check_map_orientation: {name} control stack "
                f"{ctl['stack']['width']:.0f}x{ctl['stack']['height']:.0f}px "
                f"on {ctl['mapWidth']:.0f}x{ctl['mapHeight']:.0f}px map; "
                f"targets toggle {ctl['toggle']['height']:.0f}px, "
                f"zoom {ctl['zoomIn']['width']:.0f}x"
                f"{ctl['zoomIn']['height']:.0f}px, "
                f"reset {ctl['reset']['width']:.0f}x"
                f"{ctl['reset']['height']:.0f}px"
            )
            if ctl["order"] != ["roads-toggle", "zoom-in", "zoom-out", "zoom-reset"]:
                errors.append(f"{name}: control focus order wrong: {ctl['order']}")
            if ctl["resetLabel"] != "Reset zoom":
                errors.append(f"{name}: reset accessible name wrong: {ctl['resetLabel']}")
            # Top-left cluster: stack hugs the corner. Desktop
            # descends toggle -> zoom in -> zoom out -> reset
            # with the zoom pair joined vertically; mobile (map
            # ~178px tall, vertical stack would cover the
            # southwest tip) puts a joined horizontal zoom +/-
            # and reset in a row under the toggle.
            if ctl["stack"]["left"] > 16 or ctl["stack"]["top"] > 16:
                errors.append(f"{name}: control stack not top-left: {ctl['stack']}")
            chain = [ctl["toggle"], ctl["zoomIn"], ctl["zoomOut"], ctl["reset"]]
            if name == "desktop":
                if any(b["top"] < a["bottom"] - 1 for a, b in zip(chain, chain[1:])):
                    errors.append(f"{name}: control stack order/geometry wrong: {chain}")
                if abs(ctl["zoomOut"]["top"] - ctl["zoomIn"]["bottom"]) > 1.5:
                    errors.append(f"{name}: zoom +/- not joined: {chain}")
            else:
                row = chain[1:]
                if any(b["top"] < ctl["toggle"]["bottom"] - 1 for b in row):
                    errors.append(f"{name}: zoom row not under toggle: {chain}")
                if max(b["top"] for b in row) - min(b["top"] for b in row) > 1.5:
                    errors.append(f"{name}: zoom/reset not one row: {chain}")
                if abs(ctl["zoomOut"]["left"] - ctl["zoomIn"]["right"]) > 1.5:
                    errors.append(f"{name}: zoom +/- not joined: {chain}")
                if ctl["reset"]["left"] < ctl["zoomOut"]["right"]:
                    errors.append(f"{name}: reset not beside zoom: {chain}")
            # Bottom-right empty: every control ends left of the
            # map centre and above the bottom quarter.
            if any(
                b["right"] > ctl["mapWidth"] / 2 or b["bottom"] > ctl["mapHeight"] * 0.85
                for b in chain
            ):
                errors.append(f"{name}: controls stray from top-left: {chain}")
            if ctl["stack"]["height"] > ctl["mapHeight"] * 0.85:
                errors.append(
                    f"{name}: control stack {ctl['stack']['height']:.0f}px "
                    f"swallows {ctl['mapHeight']:.0f}px map"
                )
            if ctl["localityHits"]:
                errors.append(f"{name}: controls cover localities {ctl['localityHits']}")
            for county in ctl["sw"]:
                for button in chain:
                    overlap_x = min(county["right"], button["right"]) - max(
                        county["left"], button["left"]
                    )
                    overlap_y = min(county["bottom"], button["bottom"]) - max(
                        county["top"], button["top"]
                    )
                    if overlap_x > 2 and overlap_y > 2:
                        errors.append(
                            f"{name}: control covers {county['slug']} "
                            f"by {overlap_x:.0f}x{overlap_y:.0f}px"
                        )
            if shots:
                probe.screenshot(shots / f"{name}-state.png")

            # Keyboard: Tab walks toggle -> zoom in -> zoom out
            # -> reset, with a visible focus outline.
            probe.evaluate('document.querySelector("#roads-toggle").focus()')
            walked = []
            for _ in range(3):
                for kind in ("keyDown", "keyUp"):
                    probe.cdp.call(
                        "Input.dispatchKeyEvent",
                        {"type": kind, "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9},
                        session=probe.session,
                    )
                time.sleep(0.1)
                walked.append(
                    json.loads(
                        probe.evaluate(
                            """JSON.stringify({id: document.activeElement.id,
                              outline: getComputedStyle(document.activeElement)
                                .outlineStyle})"""
                        )
                    )
                )
            if [w["id"] for w in walked] != ["zoom-in", "zoom-out", "zoom-reset"]:
                errors.append(f"{name}: Tab order wrong: {walked}")
            if any(w["outline"] in ("none", "") for w in walked):
                errors.append(f"{name}: focus outline not visible: {walked}")

            probe.click("#roads-toggle")
            state = probe.state()
            if state["pressed"] != "false" or state["roadsVisible"] or state["shields"]:
                errors.append(f"{name}: toggle off did not hide roads/shields")
            if state["eyeOn"] or not state["eyeOff"]:
                errors.append(f"{name}: crossed eye not shown when off")
            probe.click("#roads-toggle")
            state = probe.state()
            if state["pressed"] != "true" or not state["roadsVisible"]:
                errors.append(f"{name}: toggle on did not restore roads")
            if not state["eyeOn"] or state["eyeOff"]:
                errors.append(f"{name}: eye not restored when on")

            probe.click("#zoom-in")
            probe.click("#zoom-in")
            state = probe.state()
            print(
                f"check_map_orientation: {name} mid zoom view "
                f"{state['view'][2]:.0f}: labels {state['labels']}, "
                f"values {state['labelValues']}, shields {len(state['shields'])}"
            )
            if state["labels"] == 0:
                errors.append(f"{name}: no locality names at mid zoom")
            if state["labelValues"] != 0:
                errors.append(f"{name}: values shown at mid zoom")
            if shots:
                probe.screenshot(shots / f"{name}-mid.png")

            probe.click("#zoom-in")
            probe.click("#zoom-in")
            state = probe.state()
            print(
                f"check_map_orientation: {name} deep zoom view "
                f"{state['view'][2]:.0f}: labels {state['labels']}, "
                f"values {state['labelValues']}, U.S. visible {state['usVisible']}"
            )
            if state["labelValues"] == 0:
                errors.append(f"{name}: no value labels at deep zoom")
            if not state["usVisible"] or state["usPaths"] == 0:
                errors.append(f"{name}: U.S. routes missing at deep zoom")
            if shots:
                probe.screenshot(shots / f"{name}-deep.png")

            # Click through a label: the locality beneath selects.
            point = json.loads(
                probe.evaluate(
                    """(() => {
                      const label = document.querySelector(
                        ".locality-label-name");
                      if (!label) return "null";
                      const r = label.getBoundingClientRect();
                      const x = r.left + r.width / 2;
                      const y = r.top + r.height / 2;
                      const hit = document.elementFromPoint(x, y);
                      return JSON.stringify({x, y,
                        hit: hit ? (hit.getAttribute("class") || hit.tagName) : null,
                        slug: label.parentNode.dataset.slug});
                    })()"""
                )
            )
            if point and "locality-label" in str(point["hit"]):
                errors.append(f"{name}: label intercepts pointer ({point['hit']})")
            if point:
                for kind in ("mousePressed", "mouseReleased"):
                    probe.cdp.call(
                        "Input.dispatchMouseEvent",
                        {
                            "type": kind,
                            "x": point["x"],
                            "y": point["y"],
                            "button": "left",
                            "clickCount": 1,
                        },
                        session=probe.session,
                    )
                time.sleep(0.2)
                state = probe.state()
                if state["selected"] != point["slug"]:
                    errors.append(
                        f"{name}: click through label selected "
                        f"{state['selected']}, want {point['slug']}"
                    )

            # Drag pans when zoomed.
            before = probe.state()["view"]
            probe.evaluate('document.querySelector("#va-map").scrollIntoView({block: "center"})')
            time.sleep(0.2)
            center = json.loads(
                probe.evaluate(
                    """(() => { const r = document.querySelector("#va-map")
                      .getBoundingClientRect();
                      return JSON.stringify({x: r.left + r.width / 2,
                                             y: r.top + r.height / 2}); })()"""
                )
            )
            probe.cdp.call(
                "Input.dispatchMouseEvent",
                {
                    "type": "mousePressed",
                    "x": center["x"],
                    "y": center["y"],
                    "button": "left",
                    "clickCount": 1,
                },
                session=probe.session,
            )
            probe.cdp.call(
                "Input.dispatchMouseEvent",
                {
                    "type": "mouseMoved",
                    "x": center["x"] - 80,
                    "y": center["y"] - 40,
                    "button": "left",
                    "buttons": 1,
                },
                session=probe.session,
            )
            probe.cdp.call(
                "Input.dispatchMouseEvent",
                {
                    "type": "mouseReleased",
                    "x": center["x"] - 80,
                    "y": center["y"] - 40,
                    "button": "left",
                    "buttons": 1,
                },
                session=probe.session,
            )
            time.sleep(0.2)
            after = probe.state()["view"]
            if after[:2] == before[:2]:
                errors.append(f"{name}: drag did not pan when zoomed")

            # Plain wheel scrolls the page, never zooms the map.
            before = probe.state()["view"]
            probe.cdp.call(
                "Input.dispatchMouseEvent",
                {
                    "type": "mouseWheel",
                    "x": center["x"],
                    "y": center["y"],
                    "deltaX": 0,
                    "deltaY": 300,
                },
                session=probe.session,
            )
            time.sleep(0.2)
            if probe.state()["view"] != before:
                errors.append(f"{name}: plain wheel zoomed the map")
            # Ctrl+wheel zooms (recompute center: plain wheel
            # scrolled the page, moving the map).
            probe.evaluate('document.querySelector("#va-map").scrollIntoView({block: "center"})')
            time.sleep(0.2)
            center = json.loads(
                probe.evaluate(
                    """(() => { const r = document.querySelector("#va-map")
                      .getBoundingClientRect();
                      return JSON.stringify({x: r.left + r.width / 2,
                                             y: r.top + r.height / 2}); })()"""
                )
            )
            probe.cdp.call(
                "Input.dispatchKeyEvent",
                {
                    "type": "rawKeyDown",
                    "key": "Control",
                    "code": "ControlLeft",
                    "windowsVirtualKeyCode": 17,
                    "modifiers": 2,
                },
                session=probe.session,
            )
            probe.cdp.call(
                "Input.dispatchMouseEvent",
                {
                    "type": "mouseWheel",
                    "x": center["x"],
                    "y": center["y"],
                    "deltaX": 0,
                    "deltaY": -300,
                    "modifiers": 2,
                },
                session=probe.session,
            )
            probe.cdp.call(
                "Input.dispatchKeyEvent",
                {
                    "type": "keyUp",
                    "key": "Control",
                    "code": "ControlLeft",
                    "windowsVirtualKeyCode": 17,
                },
                session=probe.session,
            )
            time.sleep(0.2)
            if probe.state()["view"][2] >= before[2]:
                errors.append(f"{name}: Ctrl+wheel did not zoom")

            clip = json.loads(probe.evaluate(CLIP_EXPR))
            if clip["outside"]:
                errors.append(f"{name}: deep-zoom road geometry outside drawn geography: {clip}")

            probe.click("#zoom-reset")
            state = probe.state()
            if state["view"] != [0, 0, 960, 510] or state["labels"] != 0:
                errors.append(f"{name}: reset did not restore state view")

            # roads=0 deep link: hidden + crossed eye from the start.
            probe.navigate(width, height, "?roads=0")
            state = probe.state()
            if state["pressed"] != "false" or state["roadsVisible"] or state["shields"]:
                errors.append(f"{name}: roads=0 deep link not hidden: {state}")
            if state["eyeOn"] or not state["eyeOff"]:
                errors.append(f"{name}: roads=0 deep link eye wrong: {state}")
            probe.click("#roads-toggle")
            state = probe.state()
            if state["pressed"] != "true" or not state["roadsVisible"] or not state["eyeOn"]:
                errors.append(f"{name}: roads=0 toggle on did not restore")
    finally:
        probe.close()
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=capture_screenshots.repo_root())
    parser.add_argument("--shots", type=Path, default=None)
    parser.add_argument("--theme", choices=["dark", "light"], default=None)
    args = parser.parse_args(argv)
    if os.name != "posix":
        print(
            "check_map_orientation: the DevTools pipe transport is "
            "POSIX-only; run this guard on Linux/macOS or in CI.",
            file=sys.stderr,
        )
        return 2
    browser = capture_screenshots.find_browser()
    if not browser:
        print("check_map_orientation: no Chrome/Chromium found", file=sys.stderr)
        return 2
    errors = check(args.root, browser, args.shots, args.theme)
    for error in errors:
        print(f"check_map_orientation: ERROR {error}", file=sys.stderr)
    if errors:
        print(f"check_map_orientation: {len(errors)} error(s)", file=sys.stderr)
        return 1
    print("check_map_orientation: all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
