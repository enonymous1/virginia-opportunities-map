"""Assert the nav scrollspy pill reflects the section on screen.

Regression guard for the 2026-12-12 scrollspy bugs: clicking
Methodology (or Locality) left the previous pill lit, Sources
could never light (it was missing from the spy list), and a cold
click below the lazy-loaded occupation explorer landed short
because the explorer render pushed the target down after the
anchor jump. The fix is deterministic scroll math in app.js
(last section past a trigger line under the sticky header,
Sources at page bottom, cold clicks wait for the explorer).

Second bug, same day: at tall viewports (1920x1080 and up) the
Methodology landing clamps to max scroll -- the page tail is
shorter than the viewport -- so the bottom rule slipped the
pill to Sources. Geometrically that landing is identical to a
manual scroll to the bottom, so app.js locks the pill to the
clicked section until the reader scrolls away from the
landing. The tall-viewport scenario below is the regression
test: cold/repeated/from-Sources Methodology clicks settle on
Methodology, manual bottom is Sources, and scrolling up from
the bottom through Methodology lights Methodology.

Third geometry failure, same day (CI at f478d76): the spy
read at header+20px with the trigger dropping to a tuned
percentage inside a tail zone near the bottom, and every
content addition shifted the tail until the constants broke
-- up-300 from the Methodology landing fell just outside the
tail zone (Occupations lit, Methodology heading on screen)
and up-300 from the bottom left Sources past the tail
trigger. The fix is one reading line everywhere: 18% of
viewport height, never above header+20px, boundaries at
section headings. 18% centres the measured CI window at
1920x1080 (explainers heading 104 after up-300 from the
landing, Sources heading 287 after up-300 from the bottom;
194px trigger, ~90px clearance both sides). The scenarios
below assert >= 15px clearance in the fixed-300 positions
and scroll headings to trigger +/- 60px, so content growth
fails with a diagnosis instead of flipping a pill.

Third bug, same day: the Methodology nav link pointed at the
#explainers section heading and opened nothing, while Sources
pointed at its <details> and auto-opened. Methodology now
targets #methodology (opens that accordion, parity with
Sources); the spy section remains the whole #explainers block,
so the pill is Methodology anywhere in it, and #explainers
deep links still land on the heading. The scenarios below
assert the target details is open after nav clicks and hash
loads, including after Collapse all.

Method mirrors check_map_fold.py: stage _site, serve locally,
drive headless Chrome over the DevTools pipe at exact desktop,
mobile, and tall viewports, click every nav item, scroll across
each section boundary, and load hash deep links.

Usage (single line, PowerShell-safe):
    python tools/check_scrollspy.py
"""

from __future__ import annotations

import argparse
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
import check_map_fold  # noqa: E402

VIEWPORTS = [("desktop", 1440, 900), ("mobile", 390, 844)]
NAV = [
    ("Map", "map-section"),
    ("Locality", "detail-card"),
    ("Compare", "compare-section"),
    ("Occupations", "explorer-section"),
    ("Methodology", "explainers"),
    ("Sources", "sources"),
]

STATE_EXPR = """
(() => {
  const tops = {};
  for (const id of ["map-section", "detail-card", "compare-section",
                    "explorer-section", "explainers", "methodology",
                    "sources"]) {
    const el = document.getElementById(id);
    if (el) {
      const b = el.getBoundingClientRect();
      tops[id] = {top: Math.round(b.top),
                  docTop: Math.round(b.top + scrollY)};
    }
  }
  return JSON.stringify({
    scrollY: Math.round(scrollY),
    maxScroll: document.documentElement.scrollHeight - innerHeight,
    hash: location.hash,
    active: [...document.querySelectorAll(
      '.site-nav a[aria-current]')].map(a => a.textContent.trim()),
    headerBottom: Math.round(
      document.querySelector('.site-header')
        .getBoundingClientRect().bottom),
    heroH1: document.querySelector('.hero h1')?.textContent.trim(),
    heroLede: document.querySelector('.hero .lede')?.textContent.trim(),
    cardHeading: document.getElementById('map-heading')
      ?.textContent.trim(),
    cardDesc: document.getElementById('perspective-definition')
      ?.textContent.trim(),
    open: Object.fromEntries(
      [...document.querySelectorAll('details.explainer')]
        .map(d => [d.id, d.open])),
    tops
  });
})()
"""


class Probe:
    def __init__(self, root: Path, browser: str):
        build_site.build(root, root / "_site")
        self.port = capture_screenshots.find_available_port(8793)

        class QuietHandler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

        handler = functools.partial(QuietHandler, directory=str(root / "_site"))
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.cdp = check_map_fold.CdpPipe(browser)
        targets = self.cdp.call("Target.getTargets")["targetInfos"]
        page = next(t for t in targets if t["type"] == "page")
        self.session = self.cdp.call(
            "Target.attachToTarget",
            {"targetId": page["targetId"], "flatten": True},
        )["sessionId"]
        self.cdp.call("Page.enable", session=self.session)
        self.cdp.call("Runtime.enable", session=self.session)
        self.errors: list[str] = []

    def close(self) -> None:
        self.cdp.close()
        self.server.shutdown()
        self.server.server_close()

    def ev(self, expr: str):
        result = self.cdp.call(
            "Runtime.evaluate",
            {"expression": expr, "returnByValue": True},
            session=self.session,
        )
        if "exceptionDetails" in result:
            raise RuntimeError(json.dumps(result["exceptionDetails"])[:400])
        return result["result"].get("value")

    def state(self) -> dict:
        return json.loads(self.ev(STATE_EXPR))

    def settle(self, timeout: float = 8) -> dict:
        last = None
        stable = 0
        deadline = time.time() + timeout
        while time.time() < deadline:
            current = self.state()
            if current["scrollY"] == last:
                stable += 1
            else:
                stable = 0
                last = current["scrollY"]
            if stable >= 3:
                return current
            time.sleep(0.12)
        return self.state()

    def navigate(self, width: int, height: int, suffix: str) -> dict:
        self.cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False},
            session=self.session,
        )
        self.cdp.call(
            "Page.navigate",
            {"url": f"http://127.0.0.1:{self.port}/index.html{suffix}"},
            session=self.session,
        )
        deadline = time.time() + 30
        while time.time() < deadline:
            ready = self.ev(
                "!!(document.querySelector('#legend')?.children.length && "
                "document.querySelector('#basis-line')?.textContent.trim())"
            )
            if ready:
                return self.settle()
            time.sleep(0.2)
        raise TimeoutError("page never rendered the legend")

    def click_nav(self, label: str) -> dict:
        self.ev(
            "[...document.querySelectorAll('.site-nav a')]"
            f".find(a => a.textContent.trim() === {json.dumps(label)}).click()"
        )
        return self.settle()

    def expect(self, where: str, state: dict, label: str) -> None:
        print(
            f"check_scrollspy: {where}: scrollY={state['scrollY']} "
            f"active={state['active']} (want [{label!r}])"
        )
        if state["active"] != [label]:
            self.errors.append(f"{where}: active pill is {state['active']}, want [{label!r}]")

    def expect_open(self, where: str, state: dict, details_id: str) -> None:
        print(
            f"check_scrollspy: {where}: #{details_id} open="
            f"{state['open'].get(details_id)} (want True)"
        )
        if state["open"].get(details_id) is not True:
            self.errors.append(
                f"{where}: #{details_id} details is not open (open={state['open'].get(details_id)})"
            )

    def run_viewport(self, name: str, width: int, height: int) -> None:
        # Cold click below the lazy explorer, with compare params
        # (the reported screenshot's URL shape).
        state = self.navigate(width, height, "?compare=spotsylvania-county,arlington-county")
        self.expect(f"{name} load", state, "Map")
        state = self.click_nav("Methodology")
        self.expect(f"{name} cold click Methodology", state, "Methodology")
        self.expect_open(f"{name} cold click Methodology", state, "methodology")
        top = state["tops"]["methodology"]["top"]
        if not 0 <= top <= 200:
            self.errors.append(
                f"{name} cold click Methodology: accordion landed at "
                f"viewport top {top}px, want 0..200"
            )
        # Every nav item, in order.
        for label, _section in NAV:
            state = self.click_nav(label)
            self.expect(f"{name} click {label}", state, label)
            if label in ("Methodology", "Sources"):
                self.expect_open(f"{name} click {label}", state, label.lower())
        # Boundary scrolls: heading 60px below the reading line
        # keeps the previous pill; 60px past it flips. The line
        # is one rule everywhere (18% of viewport height, never
        # above header+20px) -- mirror of app.js updateScrollspy.
        for index in range(1, len(NAV)):
            label, section = NAV[index]
            previous = NAV[index - 1][0]
            state = self.state()
            trigger = max(state["headerBottom"] + 20, height * 0.18)
            doc_top = state["tops"][section]["docTop"]
            self.ev(f"scrollTo(0, {doc_top - trigger - 60})")
            state = self.settle()
            self.expect(f"{name} scroll above {label}", state, previous)
            self.ev(f"scrollTo(0, {doc_top - trigger + 60})")
            state = self.settle()
            self.expect(f"{name} scroll past {label}", state, label)
        self.ev("scrollTo(0, document.documentElement.scrollHeight)")
        self.expect(f"{name} scroll bottom", self.settle(), "Sources")
        self.ev("scrollTo(0, 0)")
        self.expect(f"{name} scroll top", self.settle(), "Map")
        # Hash deep-link loads land on the section, pill lit.
        for label, section in [
            ("Methodology", "methodology"),
            ("Methodology", "explainers"),
            ("Sources", "sources"),
        ]:
            state = self.navigate(width, height, f"#{section}")
            self.expect(f"{name} hash load #{section}", state, label)
            if section in ("methodology", "sources"):
                self.expect_open(f"{name} hash load #{section}", state, section)
            top = state["tops"][section]["top"]
            if not 0 <= top <= 200:
                self.errors.append(
                    f"{name} hash load #{section}: heading at viewport top {top}px, want 0..200"
                )
        # Perspective toggle: hero static, card heading/description
        # dynamic (2026-12-12 hero/card split).
        state = self.navigate(width, height, "?perspective=residence")
        hero = (state["heroH1"], state["heroLede"])
        seen = {(state["cardHeading"], state["cardDesc"])}
        for perspective in ("workplace", "area", "residence"):
            self.ev(f"document.querySelector('[data-perspective=\"{perspective}\"]').click()")
            state = self.settle()
            if (state["heroH1"], state["heroLede"]) != hero:
                self.errors.append(f"{name} perspective {perspective}: hero text changed")
            seen.add((state["cardHeading"], state["cardDesc"]))
        print(f"check_scrollspy: {name} perspective card variants: {sorted(h for h, _d in seen)}")
        if len(seen) != 3:
            self.errors.append(
                f"{name}: card heading/description did not change "
                f"per perspective ({len(seen)} variants)"
            )

    def run_tall_viewport(self, name: str, width: int, height: int) -> None:
        # The Methodology->Sources slip: the landing clamps to
        # max scroll, so click intent (not geometry) must keep
        # Methodology lit, while a manual scroll to the same
        # bottom position lights Sources.
        state = self.navigate(width, height, "?compare=spotsylvania-county,arlington-county")
        self.expect(f"{name} load", state, "Map")
        state = self.click_nav("Methodology")
        self.expect(f"{name} cold click Methodology", state, "Methodology")
        self.expect_open(f"{name} cold click Methodology", state, "methodology")
        print(
            f"check_scrollspy: {name} methodology landing scrollY="
            f"{state['scrollY']} maxScroll={state['maxScroll']} "
            f"explainersTop={state['tops']['explainers']['top']} "
            f"methodologyTop={state['tops']['methodology']['top']} "
            f"sourcesTop={state['tops']['sources']['top']}"
        )
        state = self.click_nav("Methodology")
        self.expect(f"{name} repeated click Methodology", state, "Methodology")
        self.expect_open(f"{name} repeated click Methodology", state, "methodology")
        state = self.click_nav("Sources")
        self.expect(f"{name} click Sources", state, "Sources")
        self.expect_open(f"{name} click Sources", state, "sources")
        state = self.click_nav("Methodology")
        self.expect(f"{name} click Methodology from Sources", state, "Methodology")
        self.expect_open(f"{name} click Methodology from Sources", state, "methodology")
        # Manual scroll: up through Methodology is Methodology
        # (this also releases the click lock; at tall-1440 the
        # Methodology landing IS the bottom, so a no-op scroll
        # to the bottom there correctly changes nothing), then
        # bottom is Sources, up again is Methodology, and
        # clicking Methodology from there (hash already
        # #methodology) re-locks it.
        state = self.state()
        trigger = max(state["headerBottom"] + 20, height * 0.18)
        self.ev("scrollTo(0, scrollY - 300)")
        state = self.settle()
        self.expect(f"{name} manual scroll up 300", state, "Methodology")
        top = state["tops"]["explainers"]["top"]
        print(
            f"check_scrollspy: {name} up-300 explainersTop={top} "
            f"trigger={trigger:.0f} clearance={trigger - top:.0f}"
        )
        if trigger - top < 15:
            self.errors.append(
                f"{name} manual scroll up 300: explainers heading "
                f"at {top}px is within 15px of the {trigger:.0f}px "
                "reading line; font drift could flip the pill"
            )
        self.ev("scrollTo(0, document.documentElement.scrollHeight)")
        self.expect(f"{name} manual scroll bottom", self.settle(), "Sources")
        self.ev("scrollTo(0, scrollY - 300)")
        state = self.settle()
        self.expect(f"{name} manual scroll up from bottom", state, "Methodology")
        top = state["tops"]["sources"]["top"]
        print(
            f"check_scrollspy: {name} up-from-bottom sourcesTop={top} "
            f"trigger={trigger:.0f} clearance={top - trigger:.0f}"
        )
        if top - trigger < 15:
            self.errors.append(
                f"{name} manual scroll up from bottom: sources "
                f"heading at {top}px is within 15px of the "
                f"{trigger:.0f}px reading line; font drift could "
                "flip the pill to Sources"
            )
        # Boundary-derived positions (in addition to the fixed
        # 300px scenarios above): scroll each tail heading to
        # reading-line +/- 60px and assert the pill flips there,
        # so the boundary rule itself -- not a tuned scroll
        # distance -- is what is guarded. The Sources "above"
        # position is unreachable when it would clamp to the
        # bottom (tall-1440: bottom rule owns that position);
        # say so instead of asserting the impossible.
        for label, section, previous in [
            ("Methodology", "explainers", "Occupations"),
            ("Sources", "sources", "Methodology"),
        ]:
            state = self.state()
            doc_top = state["tops"][section]["docTop"]
            above_y = doc_top - trigger - 60
            if above_y <= state["maxScroll"] - 2:
                self.ev(f"scrollTo(0, {above_y})")
                state = self.settle()
                self.expect(f"{name} boundary above {label}", state, previous)
            else:
                print(
                    f"check_scrollspy: {name} boundary above {label}: "
                    f"unreachable (would clamp to bottom, "
                    f"maxScroll={state['maxScroll']})"
                )
            self.ev(f"scrollTo(0, {doc_top - trigger + 60})")
            state = self.settle()
            self.expect(f"{name} boundary past {label}", state, label)
        state = self.click_nav("Methodology")
        self.expect(f"{name} click Methodology after manual scroll", state, "Methodology")
        # Accordion states: expand all, then the same clicks.
        self.ev("document.getElementById('expand-all').click()")
        state = self.settle()
        self.expect(f"{name} expand all keeps Methodology", state, "Methodology")
        state = self.click_nav("Sources")
        self.expect(f"{name} expand-all click Sources", state, "Sources")
        self.expect_open(f"{name} expand-all click Sources", state, "sources")
        state = self.click_nav("Methodology")
        self.expect(f"{name} expand-all click Methodology", state, "Methodology")
        self.expect_open(f"{name} expand-all click Methodology", state, "methodology")
        self.ev("document.getElementById('collapse-all').click()")
        state = self.settle()
        self.expect(f"{name} collapse all keeps Methodology", state, "Methodology")
        if state["open"].get("methodology") is not False:
            self.errors.append(f"{name} collapse all: #methodology still open")
        state = self.click_nav("Methodology")
        self.expect(f"{name} click Methodology after collapse all", state, "Methodology")
        self.expect_open(f"{name} click Methodology after collapse all", state, "methodology")
        # Cold click on Occupations: the explorer render grows
        # the page without a scroll event; the pill must not
        # stick on the pre-render bottom rule.
        state = self.navigate(width, height, "")
        state = self.click_nav("Occupations")
        self.expect(f"{name} cold click Occupations", state, "Occupations")
        # Hash deep links at tall viewports.
        for label, section in [
            ("Methodology", "methodology"),
            ("Methodology", "explainers"),
            ("Sources", "sources"),
        ]:
            state = self.navigate(width, height, f"#{section}")
            self.expect(f"{name} hash load #{section}", state, label)
            if section in ("methodology", "sources"):
                self.expect_open(f"{name} hash load #{section}", state, section)


def check(root: Path, browser: str) -> list[str]:
    probe = Probe(root, browser)
    try:
        for name, width, height in VIEWPORTS:
            probe.run_viewport(name, width, height)
        for name, width, height in [("tall-1080", 1920, 1080), ("tall-1440", 2560, 1440)]:
            probe.run_tall_viewport(name, width, height)
        return probe.errors
    finally:
        probe.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=capture_screenshots.repo_root())
    args = parser.parse_args(argv)
    if os.name != "posix":
        print(
            "check_scrollspy: the DevTools pipe transport is POSIX-only; "
            "run this guard on Linux/macOS or in CI.",
            file=sys.stderr,
        )
        return 1
    browser = capture_screenshots.find_browser()
    if browser is None:
        print("check_scrollspy: no Chrome/Chromium found.", file=sys.stderr)
        return 1
    try:
        errors = check(args.root, browser)
    except (RuntimeError, TimeoutError) as exc:
        print(f"check_scrollspy: {exc}", file=sys.stderr)
        return 1
    for error in errors:
        print(f"check_scrollspy: ERROR {error}", file=sys.stderr)
    if errors:
        return 1
    print("check_scrollspy: nav pill matches the section on screen")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
