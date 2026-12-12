#!/usr/bin/env python3
"""Check external links in the site, README, docs, and data for rot.

Stdlib-only, consistent with the other checkers: extract every
https:// URL from the site page, README, docs/*.md, and
data/site_data.json (where the generated official-source links
live -- unscanned, a dead source URL there ships silently), dedupe, and
probe each politely (HEAD, falling back to a ranged GET when a
server rejects HEAD). It never edits anything; the weekly
workflow opens one tracking issue when links break.

Bot-blocked domains are reported separately, not as breakage:
some hosts return HTTP 403 to datacenter IPs (see
docs/updating-data.md) while working in a browser, so 403/429 from
an allowlisted host is "blocked -- verify by hand", not "broken".
Any other 4xx/5xx or network failure is broken.

Exit codes:
    0  every link ok (allowlisted blocks noted, not failing)
    2  broken links found
    3  could not extract links (no URLs found -- structure changed)

Usage:
    python3 tools/check_links.py [--json] [--output-md PATH]
    python3 tools/check_links.py --offline   # list links only
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

USER_AGENT = (
    "virginia-opportunities-map link checker "
    "(+https://github.com/enonymous1/virginia-opportunities-map; "
    "weekly external-link check, contact via GitHub issues)"
)
TIMEOUT_SECONDS = 20

EXIT_OK = 0
EXIT_BROKEN = 2
EXIT_PARSE_FAILURE = 3

# Hosts that bot-block datacenter IPs: 403/429 there means "verify
# by hand", not rot. Keep reasons documented per host.
BLOCK_ALLOWLIST = {
    "data.virginia.gov": (
        "CKAN portal returns HTTP 403 to datacenter probes while "
        "dataset pages and the CKAN API work; verify by hand"
    ),
    "www.epi.org": (
        "Cloudflare 403s datacenter probes on www.epi.org pages "
        "(files.epi.org downloads work); verify by hand"
    ),
    "www.bls.gov": (
        "Akamai 403s datacenter probes on www.bls.gov HTML and bulk "
        "files; data.bls.gov and api.bls.gov are the machine routes. "
        "Verify by hand in a browser"
    ),
    "download.bls.gov": (
        "Akamai 403s datacenter probes on download.bls.gov flat files; verify by hand in a browser"
    ),
}

# Bare-host / bare-directory URLs quoted in the docs as route
# names, not as documents: they answer 403 to probes while the
# real endpoints under them work. Allowlisted by exact URL only,
# so a 403 on an actual file under the same host (a BEA zip, a
# BLS API series) still reports as broken.
BLOCK_ALLOWLIST_URLS = {
    "https://api.bls.gov": (
        "bare BLS API host quoted as a route name; it 403s probes "
        "while api.bls.gov/publicAPI series endpoints work (the "
        "LAUS checker probes one); verify by hand"
    ),
    "https://apps.bea.gov/regional/zip/": (
        "bare BEA zip directory quoted as a route name; it 403s "
        "probes while the CAINC30/CAINC91 zips under it download "
        "fine; verify by hand"
    ),
}

URL_RE = re.compile(r"https://[^\s\"'<>)\]]+")
TRAILING_PUNCT = ".,;:!?`"


def link_sources() -> list[Path]:
    candidates = [
        REPO_ROOT / "index.html",
        REPO_ROOT / "README.md",
        REPO_ROOT / "CHANGELOG.md",
        REPO_ROOT / "CONTRIBUTING.md",
        REPO_ROOT / "SECURITY.md",
        *sorted((REPO_ROOT / "docs").glob("*.md")),
        # Generated official-source links live in the site payloads;
        # unscanned, a dead source URL there ships silently.
        REPO_ROOT / "data" / "site_data.json",
        REPO_ROOT / "data" / "oews_occupations.json",
        REPO_ROOT / "data" / "source_metadata.json",
    ]
    return [path for path in candidates if path.exists()]


def extract_links(paths: list[Path]) -> dict[str, list[str]]:
    """URL -> files it appears in, deduped and sorted."""
    found: dict[str, set[str]] = {}
    for path in paths:
        text = path.read_text(encoding="utf-8").replace("&amp;", "&")
        for match in URL_RE.findall(text):
            url = match.rstrip(TRAILING_PUNCT)
            # Badge/image URLs with query strings are real links;
            # template placeholders are not.
            if "{" in url or "}" in url:
                continue
            found.setdefault(url, set()).add(str(path.relative_to(REPO_ROOT)))
    return {url: sorted(files) for url, files in sorted(found.items())}


def _probe(url: str, method: str) -> int:
    request = urllib.request.Request(  # noqa: S310 - https only, extracted
        url, method=method, headers={"User-Agent": USER_AGENT}
    )
    if method == "GET":
        request.add_header("Range", "bytes=0-1023")
    try:
        with urllib.request.urlopen(  # noqa: S310
            request, timeout=TIMEOUT_SECONDS
        ) as response:
            response.read(1024)
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def check_url(url: str, probe=_probe) -> dict:
    """Classify one URL: ok / blocked (allowlisted) / broken."""
    host = urllib.request.urlparse(url).netloc
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            try:
                status = probe(url, "HEAD")
            except (urllib.error.URLError, TimeoutError, OSError):
                # Some CDNs drop HEAD connections outright
                # (img.shields.io, observed 2026-12-11); a ranged
                # GET is the honest second opinion before retrying.
                status = probe(url, "GET")
            if status in (405, 501):  # HEAD not supported; try GET
                status = probe(url, "GET")
            break
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            last_error = error
            status = None
            if attempt == 0:
                time.sleep(3)
    if status is None:
        return {"url": url, "status": "broken", "detail": str(last_error)}
    if 200 <= status < 400:
        return {"url": url, "status": "ok", "http_status": status}
    if status in (403, 429) and host in BLOCK_ALLOWLIST:
        return {
            "url": url,
            "status": "blocked",
            "http_status": status,
            "detail": BLOCK_ALLOWLIST[host],
        }
    if status in (403, 429) and url in BLOCK_ALLOWLIST_URLS:
        return {
            "url": url,
            "status": "blocked",
            "http_status": status,
            "detail": BLOCK_ALLOWLIST_URLS[url],
        }
    return {"url": url, "status": "broken", "http_status": status}


def render_markdown(results: list[dict], sources: dict[str, list[str]]) -> str:
    broken = [r for r in results if r["status"] == "broken"]
    blocked = [r for r in results if r["status"] == "blocked"]
    lines = ["# External link check", ""]
    lines.append(
        f"{len(results)} unique external URLs checked: "
        f"{len(results) - len(broken) - len(blocked)} ok, "
        f"{len(blocked)} bot-blocked (verify by hand), "
        f"{len(broken)} broken."
    )
    if broken:
        lines += ["", "## Broken", ""]
        for result in broken:
            detail = result.get("http_status") or result.get("detail")
            lines.append(f"- {result['url']} ({detail}) — in {', '.join(sources[result['url']])}")
        lines += [
            "",
            "- [ ] Fix or replace each broken link; if an official "
            "source moved, update docs/data-sources.md and any "
            "watcher URL in the same commit",
        ]
    if blocked:
        lines += ["", "## Bot-blocked (allowlisted, verify by hand)", ""]
        for result in blocked:
            lines.append(f"- {result['url']} (HTTP {result['http_status']}): {result['detail']}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--output-md", type=Path)
    parser.add_argument("--offline", action="store_true", help="list links, do not probe")
    args = parser.parse_args(argv)

    sources = extract_links(link_sources())
    if not sources:
        print("parse failure: no external URLs found", file=sys.stderr)
        return EXIT_PARSE_FAILURE
    if args.offline:
        for url, files in sources.items():
            print(f"{url}  ({', '.join(files)})")
        print(f"{len(sources)} unique external URLs")
        return EXIT_OK

    results = [check_url(url) for url in sources]
    markdown = render_markdown(results, sources)
    if args.output_md:
        args.output_md.write_text(markdown, encoding="utf-8")
    if args.json:
        print(json.dumps({"results": results}, indent=2))
    else:
        print(markdown, end="")
    broken = any(r["status"] == "broken" for r in results)
    return EXIT_BROKEN if broken else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
