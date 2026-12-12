#!/usr/bin/env python3
"""BEA CAINC30 + CAINC91 -> data/bea_areas.csv + data/crosswalk_bea.csv.

BEA combines small independent cities with surrounding counties, so the
geography is combined areas, not 133 localities: the 2025 Virginia file
holds 82 standalone localities + 23 combined areas (519xx codes)
covering the other 51 localities = 105 areas. (The data audit said
106 areas / 24 combined; that count includes the Virginia state row.
This tool asserts the file's own arithmetic and records the deviation
in the fragment rather than inventing an area.)

Combined-area members are derived by matching the BEA GeoName tokens
against the localities that are NOT standalone in the file (that
restriction disambiguates e.g. Fairfax County vs Fairfax City, Roanoke
County vs Roanoke City). bea_name is then generated from the member
locality list, never hand-typed: "Spotsylvania + Fredericksburg City".

Shares are percent of personal income (CAINC30 line 10): transfers
(line 50), net earnings by residence (45), proprietors' income (210).
Residence adjustment / inflows / outflows are CAINC91 lines 30/10/20,
converted from thousands of dollars to dollars. Suppression cells
((D), (NA), ...) in any used line are counted and fail the build if
present, per spec guard 9.
"""

import argparse
import csv
import datetime
import hashlib
import io
import json
import os
import re
import ssl
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BEA_BASE = "https://apps.bea.gov/regional/zip"
AUDIT_DIR = Path.home() / "workspace/.scratch/va-opp-audit/acs-lodes-bea"
CAINC30_LINES = {"10", "45", "50", "90", "100", "110", "180", "210"}
CAINC91_LINES = {"10", "20", "30"}
SUPPRESSION = {"(D)", "(NA)", "(L)", "(NM)", "--", ""}


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url, dest):
    ctx = None
    ca = os.environ.get("SSL_CERT_FILE")
    if ca and Path(ca).exists():
        ctx = ssl.create_default_context(cafile=ca)
    req = urllib.request.Request(url, headers={"User-Agent": "virginia-opportunities-map"})
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(req, context=ctx, timeout=300) as resp, open(tmp, "wb") as out:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
    tmp.replace(dest)


def locate(filename, cache_dir, offline):
    cached = cache_dir / filename
    if cached.exists():
        return cached, "cache"
    audit = AUDIT_DIR / filename
    if audit.exists():
        return audit, "audit-scratch"
    if offline:
        raise SystemExit(f"--offline: {filename} not in {cache_dir} or {AUDIT_DIR}")
    download(f"{BEA_BASE}/{filename}", cached)
    return cached, "downloaded"


def parse_bea_zip(path, table, wanted_lines):
    """Return ({geofips: {line: int}}, year, suppressed_count, footer)."""
    with zipfile.ZipFile(path) as zf:
        members = [n for n in zf.namelist() if re.match(rf"{table}_VA_\d+_\d+\.csv$", n)]
        if len(members) != 1:
            raise SystemExit(f"{path}: VA members {members}")
        text = zf.read(members[0]).decode("utf-8-sig", errors="replace")
    rows = list(csv.DictReader(io.StringIO(text)))
    year_cols = [c for c in rows[0] if c and c.isdigit()]
    year = max(year_cols)
    data = {}
    names = {}
    suppressed = 0
    footer = ""
    for row in rows:
        geofips = (row["GeoFIPS"] or "").strip().strip('"')
        if not re.fullmatch(r"\d{5}", geofips):
            if "Last updated" in (row["GeoFIPS"] or ""):
                footer = row["GeoFIPS"].strip()
            continue
        names[geofips] = row["GeoName"]
        if row["LineCode"] not in wanted_lines:
            continue
        raw = (row[year] or "").strip()
        if raw in SUPPRESSION:
            suppressed += 1
            value = None
        else:
            value = int(raw.replace(",", ""))
        data.setdefault(geofips, {})[row["LineCode"]] = value
    return data, names, int(year), suppressed, footer


def base_name(locality):
    return re.sub(r" (County|City)$", "", locality)


def match_members(geoname, missing):
    """Map a combined GeoName to member locality rows.

    Tokens are split on ', ' and ' + '; trailing ', VA*' is dropped.
    Candidates are restricted to localities absent as standalone BEA
    areas, which resolves county/city name collisions.
    """
    cleaned = re.sub(r", VA\*?$", "", geoname)
    tokens = [t.strip() for t in re.split(r", | \+ ", cleaned) if t.strip()]
    members = []
    for token in tokens:
        token = re.sub(r" \(Independent City\)$", "", token)
        # Prefer exact, then County, then City: a bare token in a
        # combined name is the county when both county and city are
        # members (Fairfax), and the city when only it is missing
        # from standalone areas (Franklin, Danville).
        matches = []
        for candidate in (token, f"{token} County", f"{token} City"):
            matches = [loc for loc in missing if loc["locality"] == candidate]
            if matches:
                break
        if not matches:
            matches = [loc for loc in missing if base_name(loc["locality"]) == token]
        if len(matches) != 1:
            raise SystemExit(f"BEA name {geoname!r} token {token!r}: matches {matches}")
        members.append(matches[0])
    return members


def generated_name(members):
    if len(members) == 1:
        return members[0]["locality"]
    parts = []
    for loc in members:
        name = loc["locality"]
        parts.append(name[: -len(" County")] if name.endswith(" County") else name)
    return " + ".join(parts)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--cache-dir", type=Path, default=REPO / ".cache/raw/bea")
    args = ap.parse_args(argv)

    with open(REPO / "data/localities.csv", newline="", encoding="utf-8") as fh:
        localities = list(csv.DictReader(fh))
    by_fips = {r["fips"]: r for r in localities}

    upstream = []
    parsed = {}
    for table, lines in (("CAINC30", CAINC30_LINES), ("CAINC91", CAINC91_LINES)):
        filename = f"{table}.zip"
        path, origin = locate(filename, args.cache_dir, args.offline)
        data, names, year, suppressed, footer = parse_bea_zip(path, table, lines)
        parsed[table] = (data, names, year, suppressed)
        upstream.append(
            {
                "file": filename,
                "url": f"{BEA_BASE}/{filename}",
                "origin": origin,
                "bytes": path.stat().st_size,
                "sha256": sha256_of(path),
                "footer": footer,
                "suppressed_cells_used_lines": suppressed,
            }
        )
        print(f"{table}: year {year}, geos {len(data)}, suppressed {suppressed} ({origin})")

    c30, c30_names, year, supp30 = parsed["CAINC30"]
    c91, _c91_names, year91, supp91 = parsed["CAINC91"]
    if year != year91:
        raise SystemExit(f"CAINC30 year {year} != CAINC91 year {year91}")
    if supp30 or supp91:
        raise SystemExit(f"suppression cells in used lines: CAINC30={supp30} CAINC91={supp91}")

    state = c30.pop("51000", None)
    standalone = {f for f in c30 if f in by_fips}
    combined = {f for f in c30 if f not in by_fips}
    missing = [loc for loc in localities if loc["fips"] not in standalone]
    print(
        f"standalone {len(standalone)}, combined {len(combined)}, "
        f"combined members expected {len(missing)}"
    )

    areas = {}  # bea_id -> [member locality rows]
    for fips in sorted(standalone):
        areas[fips] = [by_fips[fips]]
    for bea_id in sorted(combined):
        areas[bea_id] = match_members(c30_names[bea_id], missing)
    member_fips = [loc["fips"] for members in areas.values() for loc in members]
    if sorted(member_fips) != sorted(by_fips):
        raise SystemExit(
            f"members {len(member_fips)} do not partition 133 localities; "
            f"dupes/missing: {sorted(set(by_fips) ^ set(member_fips))}"
        )
    if set(c91) != set(areas):
        raise SystemExit(f"CAINC91 geos differ from CAINC30 areas: {sorted(set(c91) ^ set(areas))}")

    area_rows = []
    crosswalk_rows = []
    for bea_id in sorted(areas):
        members = sorted(areas[bea_id], key=lambda r: r["fips"])
        name = generated_name(members)
        lines = c30[bea_id]
        flows = c91[bea_id]
        personal_income = lines["10"]  # thousands of dollars
        area_rows.append(
            {
                "bea_id": bea_id,
                "bea_name": name,
                "member_fips": ";".join(loc["fips"] for loc in members),
                "member_count": len(members),
                "year": year,
                "per_capita_pi": lines["110"],
                "transfer_share": round(100.0 * lines["50"] / personal_income, 3),
                "net_earnings_share": round(100.0 * lines["45"] / personal_income, 3),
                "proprietors_share": round(100.0 * lines["210"] / personal_income, 3),
                "residence_adjustment": flows["30"] * 1000,
                "earnings_inflow": flows["10"] * 1000,
                "earnings_outflow": flows["20"] * 1000,
                "population": lines["100"],
            }
        )
        for loc in members:
            crosswalk_rows.append(
                {
                    "fips": loc["fips"],
                    "slug": loc["slug"],
                    "bea_id": bea_id,
                    "bea_name": name,
                }
            )
    crosswalk_rows.sort(key=lambda r: r["fips"])

    for filename, rows in (
        ("bea_areas.csv", area_rows),
        ("crosswalk_bea.csv", crosswalk_rows),
    ):
        with open(REPO / "data" / filename, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        print(f"wrote data/{filename} ({len(rows)} rows)")

    samples = {
        r["bea_id"]: r for r in area_rows if r["bea_id"] in ("51951", "51013", "51185", "51939")
    }
    fragment = {
        "name": "BEA CAINC30 economic profile + CAINC91 gross flow of earnings",
        "url": f"{BEA_BASE}/CAINC30.zip",
        "also_url": f"{BEA_BASE}/CAINC91.zip",
        "vintage": f"CAINC through {year}",
        "retrieved_at": datetime.date.today().isoformat(),
        "upstream_files": upstream,
        "upstream_bytes": sum(u["bytes"] for u in upstream),
        "extract_files": ["data/bea_areas.csv", "data/crosswalk_bea.csv"],
        "extract_rows": len(area_rows) + len(crosswalk_rows),
        "license": "Public domain (U.S. Bureau of Economic Analysis).",
        "notes": (
            f"{len(area_rows)} areas = {len(standalone)} standalone + "
            f"{len(combined)} combined covering {len(missing)} localities; "
            "members partition 133/133. DEVIATION from audit/spec: the "
            "audit's '106 areas, 24 combined' counts the Virginia state "
            "row (51000) as an area; the file itself has 105 areas. "
            "Spec guard 2/9 numbers need coordinator correction to "
            "105/23. bea_name generated from member localities (county "
            "suffix dropped in combined names, city suffix kept). "
            "Shares are percent of personal income (CAINC30 line 10): "
            "transfers 50, net earnings by residence 45, proprietors' "
            "income 210. Residence adjustment/inflow/outflow are "
            "CAINC91 lines 30/10/20 converted to dollars. Zero "
            "suppression cells in used lines (asserted). Proprietors' "
            "share can be negative (Norfolk City 2025: -4.086% of "
            "personal income). Panel-only "
            "layer: never a silent 133 choropleth. Earnings-per-job / "
            "proprietor employment (ended 2022) not used."
        ),
        "checker_baseline": {
            "areas": len(area_rows),
            "standalone": len(standalone),
            "combined": len(combined),
            "combined_members": len(missing),
            "crosswalk_rows": len(crosswalk_rows),
            "suppressed_cells": supp30 + supp91,
            "state_per_capita_pi": state["110"] if state else None,
            "samples": samples,
        },
    }
    frag_path = REPO / "data/metadata_fragments/residence.json"
    frag_path.parent.mkdir(parents=True, exist_ok=True)
    merged = {}
    if frag_path.exists():
        merged = json.loads(frag_path.read_text(encoding="utf-8"))
    merged["bea"] = fragment
    frag_path.write_text(json.dumps(merged, indent=1) + "\n", encoding="utf-8")
    print("samples:", json.dumps(samples))
    return 0


if __name__ == "__main__":
    sys.exit(main())
