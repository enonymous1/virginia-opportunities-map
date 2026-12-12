#!/usr/bin/env python3
"""County Business Patterns 2023 -> data/cbp_locality.csv (panel context).

Official route: Census CBP datasets page county file
cbp23co.zip (https://www2.census.gov/programs-surveys/cbp/datasets/
2023/cbp23co.zip), all-industries row naics='------' per Virginia
locality. The fipscty=999 row (county not allocated statewide) is
excluded and recorded, not assigned to any locality.

What the file does and does not publish (county record layout
2020-2023): total mid-March employment WITH NOISE (emp, flag emp_nf:
G = 0-<2% noise, H = 2-<5%, J = >=5%), annual/first-quarter payroll
with noise, total establishments, and establishment COUNTS by
employment-size class. Employment BY size class is not published in
this file, so an exact "share of employment in 500+ establishments"
cannot be computed from it. Size-class count cells are 'N' (not
available) when withheld; in the Virginia extract every published
size-class cell is >= 3, so a withheld cell holds 0, 1 or 2
establishments (inferred from the extract, stated as such).

This tool therefore ships explicit states instead of a fabricated
point estimate: establishments_500plus exact when the published cells
plus the residual (est - sum of published size cells) pin it down,
else min/max bounds; employment_500plus_share empty with
state=not_published_bounds_only plus min/max share bounds enumerated
over every withheld-cell assignment consistent with the residual
(class lower bounds for the minimum; total employment minus minimum
employment outside 500+ establishments for the maximum). The one
exact case is a pinned zero. Private employer establishments with
paid employees; most government and agriculture excluded; ~2-year lag.
"""

import argparse
import csv
import datetime
import hashlib
import io
import itertools
import json
import os
import ssl
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CBP_URL = "https://www2.census.gov/programs-surveys/cbp/datasets/2023/cbp23co.zip"
LAYOUT_URL = (
    "https://www2.census.gov/programs-surveys/cbp/technical-documentation/"
    "records-layouts/2020_record_layouts/county-layout-2020.txt"
)
AUDIT_DIR = Path.home() / "workspace/.scratch/va-opp-audit/acs-lodes-bea"
# (column, class low, class high or None)
SIZE_CLASSES = [
    ("n<5", 1, 4),
    ("n5_9", 5, 9),
    ("n10_19", 10, 19),
    ("n20_49", 20, 49),
    ("n50_99", 50, 99),
    ("n100_249", 100, 249),
    ("n250_499", 250, 499),
    ("n500_999", 500, 999),
    ("n1000", 1000, None),
]
IDX_500 = 7  # first 500+ class index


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


def locate(cache_dir, offline):
    filename = "cbp23co.zip"
    cached = cache_dir / filename
    if cached.exists():
        return cached, "cache"
    audit = AUDIT_DIR / filename
    if audit.exists():
        return audit, "audit-scratch"
    if offline:
        raise SystemExit(f"--offline: {filename} not in {cache_dir} or {AUDIT_DIR}")
    download(CBP_URL, cached)
    return cached, "downloaded"


def bounds(row):
    """Enumerate withheld size cells (0-2 each) summing to the residual.

    Returns dict with establishments_500plus exact-or-bounds and
    employment share bounds (percent).
    """
    est = int(row["est"])
    emp = int(row["emp"])
    published = {}
    withheld = []
    for idx, (col, _low, _high) in enumerate(SIZE_CLASSES):
        raw = row[col].strip()
        if raw.isdigit():
            published[idx] = int(raw)
        elif raw == "N":
            withheld.append(idx)
        else:
            raise SystemExit(f"unexpected size-class cell {col}={raw!r}")
    residual = est - sum(published.values())
    if residual < 0 or residual > 2 * len(withheld):
        raise SystemExit(
            f"fipscty {row['fipscty']}: residual {residual} inconsistent with "
            f"{len(withheld)} withheld cells (0-2 each assumption broken)"
        )
    est500_values = []
    share_mins = []
    share_maxs = []
    for assignment in itertools.product(range(3), repeat=len(withheld)):
        if sum(assignment) != residual:
            continue
        counts = [published.get(i, 0) for i in range(len(SIZE_CLASSES))]
        for idx, value in zip(withheld, assignment):
            counts[idx] = value
        est500 = counts[IDX_500] + counts[IDX_500 + 1]
        est500_values.append(est500)
        if est500 == 0:
            share_mins.append(0.0)
            share_maxs.append(0.0)
            continue
        min_emp_500 = 500 * counts[IDX_500] + 1000 * counts[IDX_500 + 1]
        min_emp_smaller = sum(SIZE_CLASSES[i][1] * counts[i] for i in range(IDX_500))
        if counts[IDX_500 + 1] == 0:
            max_emp_500 = min(999 * counts[IDX_500], emp - min_emp_smaller)
        else:
            max_emp_500 = emp - min_emp_smaller
        max_emp_500 = max(max_emp_500, min_emp_500)
        share_mins.append(100.0 * min_emp_500 / emp)
        share_maxs.append(min(100.0, 100.0 * max_emp_500 / emp))
    if not est500_values:
        raise SystemExit(f"fipscty {row['fipscty']}: no consistent assignment")
    est500_min, est500_max = min(est500_values), max(est500_values)
    exact = est500_min == est500_max
    if not withheld:
        state = "published"
    elif exact:
        state = "residual_exact"
    else:
        state = "bounded_withheld"
    share_min = round(min(share_mins), 3)
    share_max = round(max(share_maxs), 3)
    if share_min == share_max == 0.0:
        share, share_state = 0.0, "exact_zero"
    else:
        share, share_state = "", "not_published_bounds_only"
    return {
        "establishments_500plus": est500_min if exact else "",
        "establishments_500plus_min": est500_min,
        "establishments_500plus_max": est500_max,
        "establishments_500plus_state": state,
        "employment_500plus_share": share,
        "employment_500plus_share_min": share_min,
        "employment_500plus_share_max": share_max,
        "employment_500plus_share_state": share_state,
        "withheld_size_cells": len(withheld),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--cache-dir", type=Path, default=REPO / ".cache/raw/cbp")
    args = ap.parse_args(argv)

    with open(REPO / "data/localities.csv", newline="", encoding="utf-8") as fh:
        localities = list(csv.DictReader(fh))
    wanted = {r["fips"] for r in localities}

    path, origin = locate(args.cache_dir, args.offline)
    rows = {}
    unallocated = None
    with zipfile.ZipFile(path) as zf:
        member = [n for n in zf.namelist() if n.endswith(".txt")][0]
        text = io.TextIOWrapper(zf.open(member), encoding="utf-8", errors="replace")
        for row in csv.DictReader(text):
            if row["fipstate"] != "51" or row["naics"] != "------":
                continue
            if row["fipscty"] == "999":
                unallocated = row
                continue
            rows["51" + row["fipscty"]] = row
    if set(rows) != wanted:
        raise SystemExit(
            f"CBP joined {len(rows)}/133; missing {sorted(wanted - set(rows))} "
            f"extra {sorted(set(rows) - wanted)}"
        )
    print(
        f"cbp23co.zip ({origin}): 133/133 localities, unallocated row "
        f"{'present' if unallocated else 'absent'}"
    )

    out_rows = []
    for loc in sorted(localities, key=lambda r: r["fips"]):
        row = rows[loc["fips"]]
        out = {
            "fips": loc["fips"],
            "year": 2023,
            "establishments": int(row["est"]),
            "employment": int(row["emp"]),
            "employment_noise_flag": row["emp_nf"],
            "annual_payroll_1000": int(row["ap"]),
            "annual_payroll_noise_flag": row["ap_nf"],
        }
        out.update(bounds(row))
        out_rows.append(out)

    out_path = REPO / "data/cbp_locality.csv"
    with open(out_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(out_rows[0]))
        writer.writeheader()
        writer.writerows(out_rows)
    print(f"wrote {out_path} ({len(out_rows)} rows)")

    from collections import Counter

    states = Counter(r["establishments_500plus_state"] for r in out_rows)
    share_states = Counter(r["employment_500plus_share_state"] for r in out_rows)
    noise = Counter(r["employment_noise_flag"] for r in out_rows)
    samples = {r["fips"]: r for r in out_rows if r["fips"] in ("51177", "51013", "51185", "51590")}
    fragment = {
        "name": "County Business Patterns 2023, county file, all industries",
        "url": CBP_URL,
        "layout_url": LAYOUT_URL,
        "vintage": "CBP 2023 (released 2025-06-26)",
        "retrieved_at": datetime.date.today().isoformat(),
        "upstream_files": [
            {
                "file": "cbp23co.zip",
                "url": CBP_URL,
                "origin": origin,
                "bytes": path.stat().st_size,
                "sha256": sha256_of(path),
            }
        ],
        "upstream_bytes": path.stat().st_size,
        "extract_files": ["data/cbp_locality.csv"],
        "extract_rows": len(out_rows),
        "license": "Public domain (U.S. Census Bureau).",
        "notes": (
            "Fields used: fipstate/fipscty/naics='------', est, emp + "
            "emp_nf, ap + ap_nf, and size-class establishment counts "
            "n<5..n1000. Employment by size class is NOT published in "
            "the county file, so employment_500plus_share is empty "
            "with state not_published_bounds_only (exact_zero where "
            "500+ establishments are pinned to zero) and min/max "
            "bounds are enumerated over withheld ('N') size cells, "
            "each 0-2 establishments (every published Virginia size "
            "cell is >=3; inferred withholding rule, residual check "
            "asserted per locality). Noise flags: G 0-<2%, H 2-<5%, "
            "J >=5% noise on employment/payroll. Private employer "
            "establishments with paid employees; most government/"
            "agriculture excluded. fipscty=999 county-not-allocated "
            "row excluded (recorded in checker_baseline). Panel "
            "label must say bounds, e.g. 'at least X% of CBP "
            "employment is in 500+ establishments (employment by "
            "size class not published)'."
        ),
        "checker_baseline": {
            "rows": len(out_rows),
            "establishments_500plus_states": dict(states),
            "employment_share_states": dict(share_states),
            "employment_noise_flags": dict(noise),
            "unallocated_999": (
                {"establishments": int(unallocated["est"]), "employment": int(unallocated["emp"])}
                if unallocated
                else None
            ),
            "samples": samples,
        },
    }
    frag_path = REPO / "data/metadata_fragments/residence.json"
    frag_path.parent.mkdir(parents=True, exist_ok=True)
    merged = {}
    if frag_path.exists():
        merged = json.loads(frag_path.read_text(encoding="utf-8"))
    merged["cbp"] = fragment
    frag_path.write_text(json.dumps(merged, indent=1) + "\n", encoding="utf-8")
    print("states:", dict(states), dict(share_states), "noise:", dict(noise))
    print("samples:", json.dumps(samples))
    return 0


if __name__ == "__main__":
    sys.exit(main())
