"""Probe upstream data sources for new editions; never auto-commit.

One checker, nine sources (spec section 10): LAUS, QCEW, OEWS,
Virginia Works projections, ACS 5-year, LODES, BEA CAINC, County
Business Patterns, and the EPI budget file that is the denominator
of the pay-vs-make-it ratios. Every probe compares a live signal
against the baseline recorded in data/source_metadata.json (flat
fields on the source entry, overridden by its checker_baseline
object when present; see docs/updating-data.md for the schema).
Current vintages are read from that metadata, never hardcoded
here, so a refresh only edits source_metadata.json.

A missing baseline is an actionable finding, never a silent pass
and never a crash: a watcher that cannot diff cannot fire. Writes
a markdown report; exit 0 = nothing changed, 2 = changes found
(the workflow opens or updates ONE tracking issue), 3 = probe
failure. Figures are only ever updated by a human-reviewed commit
after the drift review in the report (wage moves beyond +/-15%,
employment beyond +/-10%, unemployment beyond +/-2 percentage
points are flagged for review, never auto-accepted).

Known-block routes are designed around, not retried blindly:
bls.gov HTML/bulk and download.bls.gov answer Akamai 403 from
datacenter IPs, so QCEW uses data.bls.gov and LAUS freshness uses
api.bls.gov; the Census API is key-gated, so ACS uses table-based
summary files; the CKAN projections CSV is a stale vintage and is
ignored in favour of the Virginia Works library listing.

Usage (single line, PowerShell-safe):
    python tools/check_updates.py [--output-md findings.md] [--offline]
    python tools/check_updates.py --only laus,qcew
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USER_AGENT = (
    "virginia-opportunities-map data checker (github.com/enonymous1/virginia-opportunities-map)"
)
CKAN_API = "https://data.virginia.gov/api/3/action/package_show?id="
LAUS_CKAN_ID = "virginia-labor-force-and-unemployment-estimates-by-month-by-county"
# One-series freshness probe only (Spotsylvania unemployment rate);
# the CKAN bulk file is the refresh route, so no API key is needed.
LAUS_BLS_SERIES = "LAUCN511770000000003"
BLS_API = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
QCEW_BASE = "https://data.bls.gov/cew/data/api"
LIBRARY_URL = (
    "https://virginiaworks.gov/im-an-employer/plan/"
    "view-labor-market-information/lmi-download-center-library/"
)
LODES_VA_BASE = "https://lehd.ces.census.gov/data/lodes/LODES8/va"
BEA_ZIP_BASE = "https://apps.bea.gov/regional/zip"
CBP_LISTING_URL = "https://www2.census.gov/programs-surveys/cbp/datasets/"

# Refresh drift thresholds (spec guard 12): a locality headline
# metric moving beyond these at refresh flags human review in the
# tracking issue. They are review triggers, not acceptance rules.
DRIFT_THRESHOLDS = {
    "wage_pct": 15.0,
    "employment_pct": 10.0,
    "unemployment_pp": 2.0,
}


@dataclass(frozen=True)
class Finding:
    text: str
    actionable: bool = False


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict = field(default_factory=dict)
    body: bytes = b""


def actionable_findings(findings: list[Finding]) -> list[Finding]:
    return [finding for finding in findings if finding.actionable]


def fetch(
    url: str, timeout: int = 60, headers: dict[str, str] | None = None, method: str = "GET"
) -> Response:
    """Request url, returning status/headers/body even on HTTP errors.

    Probes need the status and body of error responses to tell
    "not published yet" (404, 401, or a WAF rejection page served
    with a success status) apart from a real file, so HTTP errors
    are data here, not exceptions. Transport failures still raise.
    """
    request = urllib.request.Request(
        url, method=method, headers={"User-Agent": USER_AGENT, **(headers or {})}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = b"" if method == "HEAD" else response.read()
            return Response(
                response.status, {k.lower(): v for k, v in response.headers.items()}, body
            )
    except urllib.error.HTTPError as exc:
        body = b"" if method == "HEAD" else exc.read(262144)
        headers_out = {}
        if exc.headers is not None:
            headers_out = {k.lower(): v for k, v in exc.headers.items()}
        return Response(exc.code, headers_out, body)


def _response(result) -> Response:
    """Normalise a fetcher result (Response or legacy tuple)."""
    if isinstance(result, Response):
        return result
    if len(result) == 2:
        return Response(result[0], {}, result[1])
    return Response(result[0], {k.lower(): v for k, v in result[1].items()}, result[2])


def _get(fetcher, url: str, **kwargs) -> Response:
    return _response(fetcher(url, **kwargs))


def baseline(metadata: dict, *keys: str) -> dict:
    """Recorded baseline for a source: flat entry fields overridden
    by its checker_baseline object. Missing source -> empty dict."""
    for key in keys:
        entry = metadata.get(key)
        if isinstance(entry, dict):
            merged = dict(entry)
            extra = entry.get("checker_baseline")
            if isinstance(extra, dict):
                merged.update(extra)
            return merged
    return {}


def missing_baseline(label: str, fields: str) -> Finding:
    return Finding(
        f"{label}: no {fields} recorded in data/source_metadata.json, "
        "so changes cannot be detected; record the baseline "
        "(docs/updating-data.md) and re-run the checker.",
        actionable=True,
    )


def next_vintage_url(url: str, current_year: int) -> str:
    """The same source URL one vintage later (the year usually
    appears in both path and filename; replace every occurrence)."""
    return url.replace(str(current_year), str(current_year + 1))


# --- drift review ----------------------------------------------------


def pct_change(old: float, new: float) -> float | None:
    if old == 0:
        return None
    return (new - old) / abs(old) * 100.0


def drift_exceeded(kind: str, old: float, new: float) -> bool:
    """True when a refresh move crosses its review threshold.

    kind is "wage" or "employment" (percent change) or
    "unemployment" (percentage-point change). A move from a zero
    base to anything non-zero always flags: the percent change is
    undefined, which is itself worth a human look.
    """
    if kind == "unemployment":
        return abs(new - old) > DRIFT_THRESHOLDS["unemployment_pp"]
    change = pct_change(old, new)
    if change is None:
        return new != old
    return abs(change) > DRIFT_THRESHOLDS[f"{kind}_pct"]


def drift_review_lines() -> list[str]:
    return [
        "## Drift review (human, never auto-accept)",
        "",
        "Before accepting any refresh below, compare every locality "
        "headline metric against the committed vintage and flag for "
        "review: wage moves beyond "
        f"+/-{DRIFT_THRESHOLDS['wage_pct']:.0f}%, employment moves "
        f"beyond +/-{DRIFT_THRESHOLDS['employment_pct']:.0f}%, and "
        "unemployment moves beyond "
        f"+/-{DRIFT_THRESHOLDS['unemployment_pp']:.0f} percentage "
        "points. A flagged move is a prompt to check for a source "
        "revision, a geography change, or a parse error -- not a "
        "reason to reject real change, and never a reason to edit "
        "figures by hand. This checker never edits data.",
        "",
    ]


# --- LAUS (CKAN bulk + BLS API freshness probe) ----------------------


def ckan_baseline(result: dict) -> dict:
    return {
        "metadata_modified": result.get("metadata_modified"),
        "resources": [
            {"id": resource.get("id"), "name": resource.get("name")}
            for resource in result.get("resources", [])
        ],
    }


def diff_ckan(label: str, recorded: dict | None, live: dict) -> list[Finding]:
    if not recorded or not recorded.get("metadata_modified"):
        return [missing_baseline(label, "CKAN metadata_modified/resource baseline")]
    diffs = []
    if live["metadata_modified"] != recorded.get("metadata_modified"):
        diffs.append(
            f"metadata_modified {recorded.get('metadata_modified')} -> {live['metadata_modified']}"
        )
    recorded_resources = {r["id"]: r["name"] for r in recorded.get("resources", [])}
    live_resources = {r["id"]: r["name"] for r in live["resources"]}
    for resource_id in sorted(live_resources.keys() - recorded_resources.keys()):
        diffs.append(f"resource added: {live_resources[resource_id]} ({resource_id})")
    for resource_id in sorted(recorded_resources.keys() - live_resources.keys()):
        diffs.append(f"resource removed: {recorded_resources[resource_id]} ({resource_id})")
    for resource_id in sorted(recorded_resources.keys() & live_resources.keys()):
        if recorded_resources[resource_id] != live_resources[resource_id]:
            diffs.append(
                f"resource renamed: {recorded_resources[resource_id]} "
                f"-> {live_resources[resource_id]} ({resource_id})"
            )
    if diffs:
        return [
            Finding(
                f"{label} CKAN package changed: "
                + "; ".join(diffs)
                + ". Re-run the LAUS ingest (it overwrites revised history, "
                "never appends), then update the recorded baseline.",
                actionable=True,
            )
        ]
    return [
        Finding(
            f"{label} CKAN package unchanged (metadata_modified="
            f"{live['metadata_modified']}, {len(live['resources'])} resources)."
        )
    ]


def parse_bls_latest(body: bytes) -> str | None:
    """Latest period 'YYYY-MM' from a BLS API single-series reply."""
    try:
        payload = json.loads(body)
        data = payload["Results"]["series"][0]["data"]
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    for row in data:
        period = str(row.get("period", ""))
        if period.startswith("M") and period[1:].isdigit():
            month = int(period[1:])
            if 1 <= month <= 12:
                return f"{row.get('year')}-{month:02d}"
    return None


def probe_laus(metadata: dict, findings: list[Finding], fetcher=fetch) -> None:
    recorded = baseline(metadata, "laus")
    ckan = recorded.get("ckan") if isinstance(recorded.get("ckan"), dict) else {}
    dataset_id = recorded.get("ckan_dataset_id") or ckan.get("dataset_id") or LAUS_CKAN_ID
    response = _get(fetcher, CKAN_API + dataset_id, timeout=60)
    if response.status != 200:
        raise RuntimeError(f"LAUS CKAN fetch returned HTTP {response.status}")
    live = ckan_baseline(json.loads(response.body).get("result", {}))
    recorded_ckan = {
        "metadata_modified": (recorded.get("metadata_modified") or ckan.get("metadata_modified")),
        "resources": recorded.get("resources") or ckan.get("resources") or [],
    }
    findings.extend(diff_ckan("LAUS", recorded_ckan, live))
    # Freshness probe: one BLS API series. The API runs about a
    # month ahead of CKAN; a failure here is noted, not fatal,
    # because the CKAN diff above is the authoritative signal and
    # unregistered API limits are fragile from shared runner IPs.
    series = recorded.get("bls_series_id") or LAUS_BLS_SERIES
    try:
        api = _get(fetcher, f"{BLS_API}{series}?latest=true", timeout=30)
        latest = parse_bls_latest(api.body) if api.status == 200 else None
    except Exception as exc:  # noqa: BLE001 - noted, CKAN diff stands
        latest = None
        findings.append(
            Finding(
                f"LAUS BLS API freshness probe could not be read ({exc}); "
                "the CKAN diff above is the authoritative signal."
            )
        )
    if latest is None:
        if not any("freshness probe" in f.text for f in findings):
            findings.append(
                Finding(
                    "LAUS BLS API freshness probe returned no readable "
                    "latest period; the CKAN diff above is the "
                    "authoritative signal."
                )
            )
        return
    # The API runs about a month ahead of the CKAN bulk file, so
    # the two latest periods are baselined separately: shipped /
    # CKAN latest (latest_period, alias ckan_latest_period) and
    # api_latest_period (the API month already known at refresh).
    # Comparing the API month to the shipped month alone would
    # make the known launch state false-actionable every run.
    recorded_latest = recorded.get("ckan_latest_period") or recorded.get("latest_period")
    recorded_api_latest = recorded.get("api_latest_period")
    if not recorded_latest:
        findings.append(
            missing_baseline("LAUS", f"latest_period baseline (BLS API latest is {latest})")
        )
    elif not recorded_api_latest:
        findings.append(
            missing_baseline(
                "LAUS",
                f"api_latest_period baseline (BLS API latest is {latest}, "
                f"shipped/CKAN latest is {recorded_latest})",
            )
        )
    elif latest > str(recorded_api_latest):
        findings.append(
            Finding(
                f"LAUS BLS API latest period is {latest}, ahead of the "
                f"recorded API baseline {recorded_api_latest} "
                f"(shipped/CKAN latest {recorded_latest}); refresh "
                "laus_monthly.csv (overwrite revised history) once "
                "CKAN carries it, then update both baselines per "
                "docs/updating-data.md.",
                actionable=True,
            )
        )
    elif latest > str(recorded_latest):
        findings.append(
            Finding(
                f"LAUS BLS API latest period {latest} is ahead of the "
                f"shipped/CKAN latest {recorded_latest} but matches "
                f"the recorded API baseline {recorded_api_latest}; "
                "known CKAN lag, not a new finding -- refresh when "
                "the CKAN package diff above fires."
            )
        )
    else:
        findings.append(
            Finding(
                f"LAUS BLS API latest period {latest} matches the "
                f"recorded API baseline {recorded_api_latest} "
                f"(shipped/CKAN latest {recorded_latest})."
            )
        )


# --- QCEW (data.bls.gov next-period 404 -> 200) ----------------------


def next_quarter(year: int, quarter: int) -> tuple[int, int]:
    return (year + 1, 1) if quarter == 4 else (year, quarter + 1)


def parse_quarter_label(label: str) -> tuple[int, int] | None:
    match = re.fullmatch(r"([0-9]{4})Q([1-4])", str(label).strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def probe_qcew(metadata: dict, findings: list[Finding], fetcher=fetch) -> None:
    recorded = baseline(metadata, "qcew")
    annual_year = recorded.get("annual_year") or recorded.get("vintage_year")
    quarterly = parse_quarter_label(
        recorded.get("quarterly_label") or recorded.get("latest_quarter_label") or ""
    )
    if not annual_year and not quarterly:
        findings.append(missing_baseline("QCEW", "annual_year/quarterly_label baseline"))
        return
    candidates = []
    if annual_year:
        candidates.append(
            (
                f"{int(annual_year) + 1} annual",
                f"{QCEW_BASE}/{int(annual_year) + 1}/a/area/51000.csv",
            )
        )
    if quarterly:
        year, quarter = next_quarter(*quarterly)
        candidates.append((f"{year} Q{quarter}", f"{QCEW_BASE}/{year}/{quarter}/area/51000.csv"))
    for label, url in candidates:
        response = _get(fetcher, url, timeout=60, headers={"Range": "bytes=0-255"})
        # Require the CSV header: a soft-404 page served with a
        # success status must not read as a published period.
        if response.status in (200, 206) and b"area_fips" in response.body:
            findings.append(
                Finding(
                    f"QCEW {label} appears published at {url}; re-run the "
                    "QCEW ingest (annual is a layer update, quarterly is "
                    "panel freshness only) per docs/updating-data.md.",
                    actionable=True,
                )
            )
        elif response.status == 404:
            findings.append(
                Finding(f"QCEW {label} not published yet (probe of {url} returned HTTP 404).")
            )
        else:
            findings.append(
                Finding(
                    f"QCEW {label} probe of {url} returned HTTP "
                    f"{response.status} without a CSV header; verify by "
                    "hand whether the period has landed (data.bls.gov "
                    "only -- www.bls.gov bulk is Akamai-blocked).",
                    actionable=True,
                )
            )


# --- Virginia Works library listing (OEWS + projections) -------------


def extract_iowage_files(body: bytes) -> list[str]:
    return sorted(
        set(re.findall(r"IOWage-[0-9]{4}-[0-9]{2}\.csv", body.decode("utf-8", "replace")))
    )


def extract_iomatrix_urls(body: bytes) -> list[str]:
    text = body.decode("utf-8", "replace")
    return sorted(
        set(
            re.findall(
                r"https://virginiaworks\.gov/wp-content/uploads/"
                r"[0-9]{4}/[0-9]{2}/iomatrix\.zip",
                text,
            )
        )
    )


LIBRARY_MAX_PAGES = 20


def fetch_library(fetcher, library_url: str, max_pages: int = LIBRARY_MAX_PAGES) -> bytes:
    """Library listing HTML, following its pagination.

    Upload URLs embed the upload month, so the listing -- never a
    constructed URL -- is the probe target. The listing paginates
    with ?mla_paginate_current=N and the two targets sit deep in
    it (at launch: iomatrix on page 7, IOWage on page 8), so
    paginate until BOTH an IOWage file and an iomatrix upload
    have been seen, pagination ends (a page with no pagination
    links), or the page cap is hit -- never stop on either/or.
    """
    bodies = []
    seen_iowage = seen_iomatrix = False
    for page in range(1, max_pages + 1):
        url = library_url if page == 1 else f"{library_url}?mla_paginate_current={page}"
        response = _get(fetcher, url, timeout=60)
        if response.status != 200:
            if page == 1:
                raise RuntimeError(
                    f"Virginia Works library listing returned HTTP {response.status}: {url}"
                )
            break
        bodies.append(response.body)
        seen_iowage = seen_iowage or bool(extract_iowage_files(response.body))
        seen_iomatrix = seen_iomatrix or bool(extract_iomatrix_urls(response.body))
        if seen_iowage and seen_iomatrix:
            break
        if b"mla_paginate_current" not in response.body:
            break
    return b"\n".join(bodies)


def fetch_library_shared(fetcher, library_url: str, cache: dict | None = None) -> bytes:
    """fetch_library, shared across the OEWS/projections arms.

    One run paginates the listing once; both arms read the same
    bytes from the per-run cache the driver passes in.
    """
    if cache is None:
        return fetch_library(fetcher, library_url)
    if library_url not in cache:
        cache[library_url] = fetch_library(fetcher, library_url)
    return cache[library_url]


def probe_oews(
    metadata: dict, findings: list[Finding], fetcher=fetch, library_cache: dict | None = None
) -> None:
    recorded = baseline(metadata, "oews")
    library_url = recorded.get("library_url") or LIBRARY_URL
    body = fetch_library_shared(fetcher, library_url, library_cache)
    files = extract_iowage_files(body)
    recorded_file = recorded.get("iowage_file") or recorded.get("file")
    recorded_year = recorded.get("vintage_year")
    if not recorded_file and not recorded_year:
        findings.append(
            missing_baseline("OEWS", f"iowage_file/vintage_year baseline (listing names {files})")
        )
        return
    if not files:
        findings.append(
            Finding(
                "OEWS: no IOWage file named in the Virginia Works library "
                f"listing at {library_url}; the listing layout may have "
                "changed -- verify by hand (BLS OEWS bulk is "
                "Akamai-blocked; do not design around it).",
                actionable=True,
            )
        )
        return
    newest = max(files)
    newest_year = int(newest.split("-")[1])
    if recorded_file and newest != recorded_file:
        findings.append(
            Finding(
                f"OEWS IOWage file in the library listing is {newest}, "
                f"recorded baseline is {recorded_file}; re-run the OEWS "
                "ingest and re-verify the area crosswalks (CBSA "
                "redefinitions ride along with new vintages).",
                actionable=True,
            )
        )
    elif not recorded_file and recorded_year and newest_year > int(recorded_year):
        findings.append(
            Finding(
                f"OEWS IOWage {newest_year} ({newest}) is in the library "
                f"listing, ahead of the recorded vintage {recorded_year}; "
                "re-run the OEWS ingest per docs/updating-data.md.",
                actionable=True,
            )
        )
    else:
        findings.append(Finding(f"OEWS IOWage unchanged in the library listing ({newest})."))


def probe_projections(
    metadata: dict, findings: list[Finding], fetcher=fetch, library_cache: dict | None = None
) -> None:
    recorded = baseline(metadata, "projections")
    library_url = recorded.get("library_url") or LIBRARY_URL
    body = fetch_library_shared(fetcher, library_url, library_cache)
    urls = extract_iomatrix_urls(body)
    recorded_url = recorded.get("iomatrix_url")
    if not urls:
        findings.append(
            Finding(
                "Projections: no iomatrix upload named in the Virginia "
                f"Works library listing at {library_url}; verify by hand. "
                "The CKAN projections CSV is a stale vintage and is not "
                "a fallback.",
                actionable=True,
            )
        )
    elif not recorded_url:
        findings.append(
            missing_baseline("Projections", f"iomatrix_url baseline (listing names {urls})")
        )
    elif urls != [recorded_url]:
        findings.append(
            Finding(
                f"Projections iomatrix upload in the listing is {urls}, "
                f"recorded baseline is {recorded_url}; re-run the "
                "projections ingest and its PDF-vs-matrix reconciliation "
                "guard per docs/updating-data.md.",
                actionable=True,
            )
        )
    else:
        findings.append(Finding(f"Projections iomatrix upload unchanged ({recorded_url})."))
    # Date/size of the matrix file itself; a missing baseline is
    # actionable, never a silent skip of the HEAD diff.
    if not recorded.get("iomatrix_last_modified") or not recorded.get("iomatrix_bytes"):
        findings.append(
            missing_baseline(
                "Projections",
                "iomatrix_last_modified/iomatrix_bytes baseline "
                "(HEAD the iomatrix upload and record both)",
            )
        )
    target = urls[0] if urls else recorded_url
    if target and (recorded.get("iomatrix_last_modified") or recorded.get("iomatrix_bytes")):
        head = _get(fetcher, target, timeout=60, method="HEAD")
        live_modified = head.headers.get("last-modified")
        live_bytes = head.headers.get("content-length")
        diffs = []
        if (
            recorded.get("iomatrix_last_modified")
            and live_modified != recorded["iomatrix_last_modified"]
        ):
            diffs.append(f"Last-Modified {recorded['iomatrix_last_modified']} -> {live_modified}")
        if (
            recorded.get("iomatrix_bytes")
            and live_bytes
            and int(live_bytes) != int(recorded["iomatrix_bytes"])
        ):
            diffs.append(f"size {recorded['iomatrix_bytes']} -> {live_bytes}")
        if diffs:
            findings.append(
                Finding(
                    "Projections iomatrix file changed: "
                    + "; ".join(diffs)
                    + "; re-run the projections ingest.",
                    actionable=True,
                )
            )
    # Community Profile PDFs carry the openings; watch their dates.
    profiles = recorded.get("profile_pdfs") or recorded.get("profile_urls")
    if not profiles:
        findings.append(
            missing_baseline(
                "Projections",
                "profile_pdfs baseline (LWDA Community Profile PDF URLs with Last-Modified dates)",
            )
        )
        return
    undated = [
        profile.get("name") or profile.get("url")
        for profile in profiles
        if not isinstance(profile, dict) or not profile.get("last_modified")
    ]
    if undated:
        findings.append(
            missing_baseline(
                "Projections",
                "profile_pdfs last_modified baseline for "
                + ", ".join(str(name) for name in undated)
                + " (HEAD each Community Profile PDF and record it)",
            )
        )
    changed = []
    for profile in profiles:
        if isinstance(profile, dict):
            url, recorded_modified = profile.get("url"), profile.get("last_modified")
            name = profile.get("name") or url
        else:
            url, recorded_modified, name = profile, None, profile
        if not url:
            continue
        head = _get(fetcher, url, timeout=60, method="HEAD")
        live_modified = head.headers.get("last-modified")
        if head.status != 200:
            changed.append(f"{name}: HTTP {head.status}")
        elif recorded_modified and live_modified != recorded_modified:
            changed.append(f"{name}: Last-Modified {recorded_modified} -> {live_modified}")
    if changed:
        findings.append(
            Finding(
                "Projections Community Profile PDFs changed: "
                + "; ".join(changed)
                + ". Re-parse the openings tables and "
                "re-run the PDF-vs-matrix reconciliation guard.",
                actionable=True,
            )
        )
    elif not undated:
        findings.append(
            Finding(f"Projections Community Profile PDFs unchanged ({len(profiles)} watched).")
        )


# --- ACS 5-year summary files ----------------------------------------


def classify_acs(listing_body: bytes, file_status: int, file_body: bytes) -> str:
    """'published', 'staged', or 'not_published' for the next vintage.

    Status codes alone lie here: the Census WAF answers a request
    for a not-yet-published 5-year file with HTTP 206 and a
    "Request Rejected" HTML page (it does the same for vintages
    years away), and the missing 5YRData directory answers 401
    rather than 404. A real summary file starts with its pipe
    header, so that header is the publication signal; the data/
    directory listing naming 5YRData/ is the staging signal. The
    Census API is key-gated, so summary files are the route.
    """
    if file_status in (200, 206) and file_body.startswith(b"GEO_ID|"):
        return "published"
    if b"5YRData/" in listing_body:
        return "staged"
    return "not_published"


def probe_acs(metadata: dict, findings: list[Finding], fetcher=fetch) -> None:
    recorded = baseline(metadata, "acs")
    vintage_year = recorded.get("vintage_year")
    url = recorded.get("url")
    if not vintage_year or not url:
        findings.append(missing_baseline("ACS", "vintage_year/url baseline"))
        return
    next_year = int(vintage_year) + 1
    file_url = next_vintage_url(url, int(vintage_year))
    listing_url = file_url.split("/5YRData/")[0] + "/"
    listing = _get(fetcher, listing_url, timeout=30)
    summary = _get(fetcher, file_url, timeout=30, headers={"Range": "bytes=0-99"})
    state = classify_acs(listing.body, summary.status, summary.body)
    if state == "published":
        findings.append(
            Finding(
                f"ACS {next_year} 5-year summary files are published at "
                f"{file_url}; refresh acs_residents.csv per "
                "docs/updating-data.md.",
                actionable=True,
            )
        )
    elif state == "staged":
        findings.append(
            Finding(
                f"ACS {next_year} 5-year directory is listed at "
                f"{listing_url} but {file_url} is not readable yet "
                f"(HTTP {summary.status}); verify by hand whether the "
                "release has landed.",
                actionable=True,
            )
        )
    else:
        rejected = b"Request Rejected" in summary.body
        findings.append(
            Finding(
                f"ACS {next_year} 5-year not published yet (data/ listing "
                f"HTTP {listing.status} with no 5YRData/ entry; summary "
                f"file HTTP {summary.status}"
                + (", WAF rejection page, which is not a publication signal" if rejected else "")
                + ")."
            )
        )


# --- LODES (version.txt + next-year file + sha256) -------------------


def parse_lodes_version(body: bytes) -> str | None:
    """Data-vintage token from va/version.txt.

    The real file is multi-line ("LEHD Origin-Destination ... /
    VA (Virginia) / Data Vintage: YYYYMMDD_HHMM / Release Format
    Version 8.5"); comparing the whole body to the recorded
    vintage token can never match. Parse the Data Vintage line;
    a bare single-token body is accepted as-is.
    """
    text = body.decode("utf-8", "replace")
    match = re.search(r"Data Vintage:\s*(\S+)", text)
    if match:
        return match.group(1)
    stripped = text.strip()
    if stripped and len(stripped.split()) == 1:
        return stripped
    return None


def probe_lodes(metadata: dict, findings: list[Finding], fetcher=fetch) -> None:
    recorded = baseline(metadata, "lodes")
    version_url = recorded.get("version_url") or f"{LODES_VA_BASE}/version.txt"
    response = _get(fetcher, version_url, timeout=30)
    if response.status != 200:
        raise RuntimeError(f"LODES version.txt returned HTTP {response.status}: {version_url}")
    live_version = parse_lodes_version(response.body)
    recorded_version = recorded.get("version") or recorded.get("vintage")
    if live_version is None:
        findings.append(
            Finding(
                "LODES Virginia version.txt carries no readable "
                f"'Data Vintage:' line at {version_url}; verify the "
                "vintage by hand before trusting this probe.",
                actionable=True,
            )
        )
    elif not recorded_version:
        findings.append(
            missing_baseline("LODES", f"version baseline (live Data Vintage: {live_version!r})")
        )
    elif live_version != str(recorded_version).strip():
        findings.append(
            Finding(
                f"LODES Virginia version.txt changed: {recorded_version!r} "
                f"-> {live_version!r}; re-run the LODES ingest and verify "
                "per-file sha256 sums.",
                actionable=True,
            )
        )
    else:
        findings.append(Finding(f"LODES Virginia version unchanged ({live_version})."))
    latest_year = recorded.get("latest_year") or recorded.get("vintage_year")
    if not latest_year:
        findings.append(missing_baseline("LODES", "latest_year baseline"))
        return
    latest_year = int(latest_year)
    next_url = f"{LODES_VA_BASE}/od/va_od_main_JT00_{latest_year + 1}.csv.gz"
    probe = _get(fetcher, next_url, timeout=30, headers={"Range": "bytes=0-1"})
    if probe.status in (200, 206) and probe.body.startswith(b"\x1f\x8b"):
        findings.append(
            Finding(
                f"LODES {latest_year + 1} appears published at {next_url}; "
                "re-run the LODES ingest per docs/updating-data.md.",
                actionable=True,
            )
        )
    else:
        findings.append(
            Finding(
                f"LODES {latest_year + 1} not published yet (probe of "
                f"{next_url} returned HTTP {probe.status})."
            )
        )
    recorded_sha = recorded.get("od_main_sha256") or recorded.get("sha256")
    if not recorded_sha:
        findings.append(
            missing_baseline(
                "LODES",
                f"od_main_sha256 baseline (record the published "
                f"va_od_main_JT00_{latest_year}.csv.sha256sum value)",
            )
        )
    if recorded_sha:
        sha_url = f"{LODES_VA_BASE}/od/va_od_main_JT00_{latest_year}.csv.sha256sum"
        sha = _get(fetcher, sha_url, timeout=30)
        live_sha = (
            sha.body.decode("utf-8", "replace").split()[0]
            if sha.status == 200 and sha.body.split()
            else None
        )
        if live_sha is None:
            findings.append(
                Finding(
                    f"LODES sha256 file for {latest_year} could not be "
                    f"read (HTTP {sha.status} at {sha_url}); verify the "
                    "recorded hash by hand.",
                    actionable=True,
                )
            )
        elif live_sha != recorded_sha:
            findings.append(
                Finding(
                    f"LODES va_od_main_JT00_{latest_year} sha256 changed: "
                    f"{str(recorded_sha)[:12]}... -> {live_sha[:12]}...; "
                    "the vintage was reissued -- re-run the LODES ingest.",
                    actionable=True,
                )
            )
        else:
            findings.append(Finding(f"LODES va_od_main_JT00_{latest_year} sha256 unchanged."))


# --- BEA CAINC (zip HEAD + Virginia CSV footer) ----------------------


def parse_bea_zip_footer(data: bytes) -> dict:
    """Virginia member name, its year span, and trailing lines."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = [name for name in archive.namelist() if "_VA_" in name and name.endswith(".csv")]
        if not members:
            return {"member": None, "years": [], "footer": ""}
        member = sorted(members)[0]
        text = archive.read(member).decode("utf-8", "replace")
    lines = [line for line in text.splitlines() if line.strip()]
    years = sorted({int(y) for y in re.findall(r"[0-9]{4}", member)})
    return {"member": member, "years": years, "footer": " | ".join(lines[-3:])[:300]}


def probe_bea(metadata: dict, findings: list[Finding], fetcher=fetch) -> None:
    recorded = baseline(metadata, "bea")
    tables = recorded.get("tables")
    if not isinstance(tables, dict) or not tables:
        tables = {"CAINC30": {}, "CAINC91": {}}
        if isinstance(recorded.get("last_modified"), dict):
            for name, modified in recorded["last_modified"].items():
                tables[name] = {"last_modified": modified}
    for table in sorted(tables):
        entry = tables[table] if isinstance(tables[table], dict) else {}
        url = entry.get("url") or f"{BEA_ZIP_BASE}/{table}.zip"
        head = _get(fetcher, url, timeout=60, method="HEAD")
        if head.status != 200:
            findings.append(
                Finding(
                    f"BEA {table} zip HEAD returned HTTP {head.status} "
                    f"at {url}; verify by hand (a dead table name can "
                    "answer HTML with a success status -- check the "
                    "content type before trusting a download).",
                    actionable=True,
                )
            )
            continue
        live_modified = head.headers.get("last-modified")
        recorded_modified = entry.get("last_modified")
        if not recorded_modified:
            findings.append(
                missing_baseline(f"BEA {table}", f"last_modified baseline (live: {live_modified})")
            )
            continue
        if live_modified == recorded_modified:
            findings.append(Finding(f"BEA {table} zip unchanged (Last-Modified {live_modified})."))
            continue
        note = ""
        if table == "CAINC30":
            # Only pay the full download once HEAD says it moved;
            # the Virginia CSV footer/member years confirm the
            # vintage actually advanced (vs a re-zip).
            try:
                download = _get(fetcher, url, timeout=300)
                footer = parse_bea_zip_footer(download.body)
                note = (
                    f" Virginia member {footer['member']} spans "
                    f"{footer['years']}; footer: {footer['footer']}"
                )
            except Exception as exc:  # noqa: BLE001 - reported in finding
                note = f" Footer check failed ({exc}); verify by hand."
        findings.append(
            Finding(
                f"BEA {table} zip changed: Last-Modified "
                f"{recorded_modified} -> {live_modified}.{note} Re-run "
                "the BEA ingest (assert the combined-area count) per "
                "docs/updating-data.md.",
                actionable=True,
            )
        )


# --- County Business Patterns (release listing) ----------------------


def probe_cbp(metadata: dict, findings: list[Finding], fetcher=fetch) -> None:
    recorded = baseline(metadata, "cbp")
    vintage_year = recorded.get("vintage_year") or recorded.get("year")
    if not vintage_year:
        findings.append(missing_baseline("CBP", "vintage_year baseline"))
        return
    next_year = int(vintage_year) + 1
    listing_url = recorded.get("listing_url") or CBP_LISTING_URL
    listing = _get(fetcher, listing_url, timeout=30)
    file_url = f"{CBP_LISTING_URL}{next_year}/cbp{str(next_year)[-2:]}co.zip"
    probe = _get(fetcher, file_url, timeout=30, headers={"Range": "bytes=0-3"})
    # Require zip magic: the Census WAF can serve a rejection page
    # with a success status for files that do not exist yet.
    if probe.status in (200, 206) and probe.body.startswith(b"PK"):
        findings.append(
            Finding(
                f"County Business Patterns {next_year} appears published "
                f"at {file_url}; refresh cbp_locality.csv per "
                "docs/updating-data.md.",
                actionable=True,
            )
        )
    elif f"{next_year}/" in listing.body.decode("utf-8", "replace"):
        findings.append(
            Finding(
                f"County Business Patterns {next_year} directory is "
                f"listed at {listing_url} but {file_url} is not readable "
                f"yet (HTTP {probe.status}); verify by hand.",
                actionable=True,
            )
        )
    else:
        findings.append(
            Finding(
                f"County Business Patterns {next_year} not published yet "
                f"(listing HTTP {listing.status} with no {next_year}/ "
                f"entry; county file HTTP {probe.status})."
            )
        )


# --- EPI budgets (ratio denominator only) ----------------------------


def probe_epi(metadata: dict, findings: list[Finding], fetcher=fetch) -> None:
    recorded = baseline(metadata, "epi")
    url = recorded.get("url")
    edition_year = recorded.get("edition_year")
    if not url or not edition_year:
        findings.append(missing_baseline("EPI", "url/edition_year baseline"))
        return
    response = _get(fetcher, url, timeout=180)
    if response.status != 200:
        raise RuntimeError(f"EPI workbook fetch returned HTTP {response.status}: {url}")
    digest = hashlib.sha256(response.body).hexdigest()
    if not recorded.get("upstream_sha256") or not recorded.get("upstream_bytes"):
        findings.append(
            missing_baseline(
                "EPI",
                f"upstream_sha256/upstream_bytes baseline for the "
                f"workbook itself (live: {len(response.body)} bytes, "
                f"sha256 {digest[:12]}...; the sibling extract CSV "
                "size is not the workbook baseline)",
            )
        )
    elif digest != recorded["upstream_sha256"] or len(response.body) != int(
        recorded["upstream_bytes"]
    ):
        findings.append(
            Finding(
                f"EPI workbook changed: {len(response.body)} bytes, "
                f"sha256 {digest[:12]}... (recorded "
                f"{recorded.get('upstream_bytes')} bytes, "
                f"{str(recorded['upstream_sha256'])[:12]}...). The budget "
                "is only the pay-vs-make-it ratio denominator here; "
                "refresh it after the companion budget map refreshes, "
                "then re-derive both ratios (CC BY-NC-SA fields).",
                actionable=True,
            )
        )
    else:
        findings.append(
            Finding(
                f"EPI workbook unchanged (sha256 {digest[:12]}..., {len(response.body)} bytes)."
            )
        )
    next_url = next_vintage_url(url, int(edition_year))
    probe = _get(fetcher, next_url, timeout=60, headers={"Range": "bytes=0-3"})
    # Require the xlsx zip magic: a soft-404 or WAF page served with
    # a success status must not read as a published edition.
    if probe.status in (200, 206) and probe.body.startswith(b"PK"):
        findings.append(
            Finding(
                f"EPI {int(edition_year) + 1} edition appears published "
                f"at {next_url}; refresh the ratio denominator per "
                "docs/updating-data.md.",
                actionable=True,
            )
        )
    else:
        findings.append(
            Finding(
                f"EPI {int(edition_year) + 1} edition not published yet "
                f"(probe of {next_url} returned HTTP {probe.status})."
            )
        )


# --- driver ----------------------------------------------------------

PROBES = [
    ("laus", "LAUS", probe_laus),
    ("qcew", "QCEW", probe_qcew),
    ("oews", "OEWS", probe_oews),
    ("projections", "Projections", probe_projections),
    ("acs", "ACS", probe_acs),
    ("lodes", "LODES", probe_lodes),
    ("bea", "BEA", probe_bea),
    ("cbp", "CBP", probe_cbp),
    ("epi", "EPI", probe_epi),
]


def probe_plan(metadata: dict) -> list[str]:
    def year(key: str, *fields: str) -> str:
        recorded = baseline(metadata, key)
        for field_name in fields:
            if recorded.get(field_name):
                return str(int(recorded[field_name]) + 1)
        return "?"

    return [
        "LAUS CKAN package diff + BLS API latest-period probe",
        f"QCEW next annual ({year('qcew', 'annual_year', 'vintage_year')}) "
        "and next quarter data.bls.gov 404->200 probes",
        "OEWS Virginia Works library listing for a new IOWage file",
        "Projections library listing iomatrix upload + Community Profile PDF dates",
        f"ACS {year('acs', 'vintage_year')} 5-year summary file (WAF fake-206 header guard)",
        f"LODES version.txt + {year('lodes', 'latest_year')} file + sha256",
        "BEA CAINC zip HEAD Last-Modified (+ Virginia CSV footer on change)",
        f"County Business Patterns {year('cbp', 'vintage_year')} listing",
        f"EPI {year('epi', 'edition_year')} edition file + workbook hash (ratio denominator)",
    ]


def build_report(findings: list[Finding], failures: list[str]) -> str:
    actionable = actionable_findings(findings)
    lines = ["# Data update check", ""]
    if actionable:
        lines += (
            ["## Changes detected", ""] + [f"- {finding.text}" for finding in actionable] + [""]
        )
        lines += drift_review_lines()
    lines += ["## Probe results", ""] + [f"- {finding.text}" for finding in findings]
    if failures:
        lines += ["", "## Probe failures (verify by hand)", ""] + [
            f"- {failure}" for failure in failures
        ]
    lines += ["", "Refresh runbook: docs/updating-data.md. This checker never edits data."]
    return "\n".join(lines) + "\n"


def load_metadata(root: Path = ROOT) -> dict:
    path = root / "data" / "source_metadata.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-md", type=Path, default=None)
    parser.add_argument(
        "--offline", action="store_true", help="print the probe plan without network access"
    )
    parser.add_argument(
        "--only",
        default=None,
        help="comma-separated probe keys: " + ",".join(key for key, _, _ in PROBES),
    )
    args = parser.parse_args(argv)
    metadata = load_metadata()
    if args.offline:
        print("probes: " + "; ".join(probe_plan(metadata)))
        return 0
    selected = PROBES
    if args.only:
        wanted = {key.strip() for key in args.only.split(",") if key.strip()}
        selected = [probe for probe in PROBES if probe[0] in wanted]
        if not selected:
            print(f"no probes match --only {args.only!r}")
            return 3
    findings: list[Finding] = []
    failures: list[str] = []
    library_cache: dict = {}
    for key, label, probe in selected:
        try:
            if key in ("oews", "projections"):
                probe(metadata, findings, library_cache=library_cache)
            else:
                probe(metadata, findings)
        except Exception as exc:  # noqa: BLE001 - report, never crash silent
            failures.append(f"{label} probe failed: {exc}")
    report = build_report(findings, failures)
    if args.output_md:
        args.output_md.write_text(report, encoding="utf-8")
    print(report)
    if actionable_findings(findings):
        return 2
    if failures:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
