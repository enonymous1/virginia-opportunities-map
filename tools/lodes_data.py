#!/usr/bin/env python3
"""LODES8 2024 (JT00, all jobs) -> commute_locality + commute_destinations.

Files: VA OD main (work VA, live VA), VA OD aux (work VA, live
out-of-state), neighbor-state OD aux for DC/MD/NC/TN/WV/KY (work there,
live VA subset = VA residents' out-of-state destinations; KY added to
the audit's five neighbors so the RAC gap is not inflated by a missing
border state), VA RAC (residence) and VA WAC (workplace). County names
for out-of-state destinations/origins come from the Census 2024
Gazetteer counties file.

Denominators: resident_jobs is the RAC county total (all jobs held by
residents, wherever located); workplace_jobs is the WAC county total.
OD flows therefore reconcile as: WAC total = OD main + VA aux exactly;
RAC total >= OD destinations covered here, the gap being residents
working in states beyond the six neighbors pulled (quantified in the
fragment, never hidden). in_locality_share and in_state_share use the
RAC denominator; destination shares use resident_jobs, origin shares
use workplace_jobs. Top-8 each direction, ties broken by FIPS.

Wage tiers are LODES earnings classes (CE03 / SE03: >$3,333/month,
fixed nominal threshold; within-year comparison only). Jobs, not
people; self-employed excluded; JT00 counts secondary jobs.

Each LODES file's upstream .sha256sum is fetched and verified when
network is allowed; with --offline (or a failed fetch) the local hash
is recorded and the fragment says verification did not happen.
"""

import argparse
import csv
import datetime
import gzip
import hashlib
import io
import json
import os
import ssl
import sys
import urllib.request
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LODES_BASE = "https://lehd.ces.census.gov/data/lodes/LODES8"
GAZETTEER_URL = (
    "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
    "2024_Gazetteer/2024_Gaz_counties_national.zip"
)
AUDIT_DIR = Path.home() / "workspace/.scratch/va-opp-audit/acs-lodes-bea"
YEAR = 2024
NEIGHBORS = ["dc", "md", "nc", "tn", "wv", "ky"]
STATE_USPS = {
    "11": "DC",
    "21": "KY",
    "24": "MD",
    "37": "NC",
    "47": "TN",
    "51": "VA",
    "54": "WV",
}


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_bytes(url, timeout=120):
    ctx = None
    ca = os.environ.get("SSL_CERT_FILE")
    if ca and Path(ca).exists():
        ctx = ssl.create_default_context(cafile=ca)
    req = urllib.request.Request(url, headers={"User-Agent": "virginia-opportunities-map"})
    with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
        return resp.read()


def download(url, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(fetch_bytes(url, timeout=300))
    tmp.replace(dest)


def locate(filename, url, cache_dir, offline):
    cached = cache_dir / filename
    if cached.exists():
        return cached, "cache"
    audit = AUDIT_DIR / filename
    if audit.exists():
        return audit, "audit-scratch"
    if offline:
        raise SystemExit(f"--offline: {filename} not in {cache_dir} or {AUDIT_DIR}")
    download(url, cached)
    return cached, "downloaded"


def lodes_files():
    """(filename, url) for every LODES input."""
    files = [
        (f"va_od_main_JT00_{YEAR}.csv.gz", f"{LODES_BASE}/va/od/va_od_main_JT00_{YEAR}.csv.gz"),
        (f"va_od_aux_JT00_{YEAR}.csv.gz", f"{LODES_BASE}/va/od/va_od_aux_JT00_{YEAR}.csv.gz"),
        (f"va_rac_S000_JT00_{YEAR}.csv.gz", f"{LODES_BASE}/va/rac/va_rac_S000_JT00_{YEAR}.csv.gz"),
        (f"va_wac_S000_JT00_{YEAR}.csv.gz", f"{LODES_BASE}/va/wac/va_wac_S000_JT00_{YEAR}.csv.gz"),
    ]
    for st in NEIGHBORS:
        name = f"{st}_od_aux_JT00_{YEAR}.csv.gz"
        files.append((name, f"{LODES_BASE}/{st}/od/{name}"))
    return files


def decompressed_sha256(path):
    h = hashlib.sha256()
    with gzip.open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sha256(filename, url, local_hash, offline):
    """Return (status, upstream_hash). .sha256sum sits beside the .gz
    and hashes the DECOMPRESSED csv, so local_hash must be that."""
    if offline:
        return "not_verified_offline", None
    sum_url = url[: -len(".gz")] + ".sha256sum"
    try:
        text = fetch_bytes(sum_url, timeout=60).decode("utf-8", "replace")
    except Exception as exc:  # recorded, not fatal: local hash still pinned
        return f"not_verified_fetch_failed:{type(exc).__name__}", None
    upstream = text.split()[0].lower() if text.split() else ""
    if upstream == local_hash:
        return "verified", upstream
    raise SystemExit(f"{filename}: sha256 mismatch local={local_hash} upstream={upstream}")


def county_of(geocode):
    return geocode[:5]


def aggregate_od(path, destinations, origins, va_fips):
    """Add one OD file's flows. Returns total S000 in the file."""
    total = 0
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            count = int(row["S000"])
            total += count
            home = county_of(row["h_geocode"])
            work = county_of(row["w_geocode"])
            if home in va_fips:
                destinations[(home, work)] += count
            if work in va_fips:
                origins[(work, home)] += count
    return total


def aggregate_rac_wac(path, geocode_col):
    totals = Counter()
    top_tier = Counter()
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            county = county_of(row[geocode_col])
            totals[county] += int(row["C000"])
            top_tier[county] += int(row["CE03"])
    return totals, top_tier


def load_gazetteer(cache_dir, offline):
    """fips -> (name, usps) for all US counties; {} if unavailable offline."""
    filename = "2024_Gaz_counties_national.zip"
    try:
        path, origin = locate(filename, GAZETTEER_URL, cache_dir, offline)
    except SystemExit:
        if offline:
            return {}, None
        raise
    names = {}
    with zipfile.ZipFile(path) as zf:
        member = [n for n in zf.namelist() if n.endswith(".txt")][0]
        text = io.TextIOWrapper(zf.open(member), encoding="utf-8", errors="replace")
        for row in csv.DictReader(text, delimiter="\t"):
            row = {k.strip(): (v.strip() if v else v) for k, v in row.items()}
            if row.get("GEOID"):
                names[row["GEOID"]] = (row.get("NAME", ""), row.get("USPS", ""))
    info = {
        "file": filename,
        "url": GAZETTEER_URL,
        "origin": origin,
        "bytes": path.stat().st_size,
        "sha256": sha256_of(path),
        "counties": len(names),
    }
    return names, info


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--cache-dir", type=Path, default=REPO / ".cache/raw/lodes")
    args = ap.parse_args(argv)

    with open(REPO / "data/localities.csv", newline="", encoding="utf-8") as fh:
        localities = list(csv.DictReader(fh))
    va_fips = {r["fips"] for r in localities}
    va_names = {r["fips"]: r["locality"] for r in localities}

    paths = {}
    upstream = []
    for filename, url in lodes_files():
        path, origin = locate(filename, url, args.cache_dir, args.offline)
        local_hash = sha256_of(path)
        status, upstream_hash = verify_sha256(
            filename, url, decompressed_sha256(path), args.offline
        )
        paths[filename] = path
        upstream.append(
            {
                "file": filename,
                "url": url,
                "origin": origin,
                "bytes": path.stat().st_size,
                "sha256": local_hash,
                "sha256_verification": status,
                "upstream_sha256": upstream_hash,
            }
        )
        print(f"{filename}: {origin}, sha256 {status}")

    destinations = Counter()  # (home VA fips, work fips) -> jobs
    origins = Counter()  # (work VA fips, home fips) -> jobs
    od_totals = {}
    for filename in paths:
        if "_od_" in filename:
            od_totals[filename] = aggregate_od(paths[filename], destinations, origins, va_fips)
            print(f"{filename}: S000 total {od_totals[filename]:,}")

    rac, rac_top = aggregate_rac_wac(paths[f"va_rac_S000_JT00_{YEAR}.csv.gz"], "h_geocode")
    wac, wac_top = aggregate_rac_wac(paths[f"va_wac_S000_JT00_{YEAR}.csv.gz"], "w_geocode")
    if set(rac) != va_fips or set(wac) != va_fips:
        raise SystemExit(f"RAC counties {len(rac)}, WAC counties {len(wac)}; expected 133 each")

    rac_total = sum(rac.values())
    wac_total = sum(wac.values())
    main_aux = (
        od_totals[f"va_od_main_JT00_{YEAR}.csv.gz"] + od_totals[f"va_od_aux_JT00_{YEAR}.csv.gz"]
    )
    dest_covered = sum(destinations.values())
    origin_covered = sum(origins.values())
    print(f"WAC {wac_total:,} vs OD main+aux {main_aux:,} (diff {wac_total - main_aux})")
    print(
        f"RAC {rac_total:,} vs OD destinations covered {dest_covered:,} "
        f"(gap {rac_total - dest_covered:,}: residents working beyond pulled neighbors)"
    )
    if wac_total != main_aux or origin_covered != wac_total:
        raise SystemExit("WAC reconciliation failed: WAC != OD main+aux")

    gazetteer, gaz_info = load_gazetteer(args.cache_dir, args.offline)

    def other_name_state(fips):
        if fips in va_names:
            return va_names[fips], "VA"
        if fips in gazetteer:
            return gazetteer[fips]
        return f"County {fips}", STATE_USPS.get(fips[:2], fips[:2])

    dest_by_home = defaultdict(list)
    for (home, work), count in destinations.items():
        dest_by_home[home].append((work, count))
    origin_by_work = defaultdict(list)
    for (work, home), count in origins.items():
        origin_by_work[work].append((home, count))

    locality_rows = []
    flow_rows = []
    for loc in sorted(localities, key=lambda r: r["fips"]):
        fips = loc["fips"]
        resident_jobs = rac[fips]
        workplace_jobs = wac[fips]
        in_locality = destinations.get((fips, fips), 0)
        in_state = sum(c for (h, w), c in destinations.items() if h == fips and w in va_fips)
        covered = sum(c for _w, c in dest_by_home[fips])
        resident_top_share = round(100.0 * rac_top[fips] / resident_jobs, 3)
        workplace_top_share = round(100.0 * wac_top[fips] / workplace_jobs, 3)
        locality_rows.append(
            {
                "fips": fips,
                "resident_jobs": resident_jobs,
                "workplace_jobs": workplace_jobs,
                "in_locality_count": in_locality,
                "in_locality_share": round(100.0 * in_locality / resident_jobs, 3),
                "in_state_count": in_state,
                "in_state_share": round(100.0 * in_state / resident_jobs, 3),
                "od_destination_total": covered,
                "rac_gap_count": resident_jobs - covered,
                "resident_top_tier_share": resident_top_share,
                "workplace_top_tier_share": workplace_top_share,
                "wage_tier_gap_pp": round(resident_top_share - workplace_top_share, 3),
            }
        )
        for direction, flows, denom in (
            ("destination", dest_by_home[fips], resident_jobs),
            ("origin", origin_by_work[fips], workplace_jobs),
        ):
            ranked = sorted(flows, key=lambda x: (-x[1], x[0]))[:8]
            for rank, (other, count) in enumerate(ranked, start=1):
                name, state = other_name_state(other)
                flow_rows.append(
                    {
                        "fips": fips,
                        "direction": direction,
                        "rank": rank,
                        "other_fips": other,
                        "other_name": name,
                        "other_state": state,
                        "count": count,
                        "share_pct": round(100.0 * count / denom, 3),
                    }
                )

    for filename, rows in (
        ("commute_locality.csv", locality_rows),
        ("commute_destinations.csv", flow_rows),
    ):
        with open(REPO / "data" / filename, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        print(f"wrote data/{filename} ({len(rows)} rows)")

    spots = next(r for r in locality_rows if r["fips"] == "51177")
    spots_dest = [r for r in flow_rows if r["fips"] == "51177" and r["direction"] == "destination"]
    fragment = {
        "name": "LEHD LODES8 origin-destination / RAC / WAC, JT00 all jobs",
        "url": f"{LODES_BASE}/va/",
        "vintage": f"LODES8 {YEAR} (VA vintage in file createdate)",
        "retrieved_at": datetime.date.today().isoformat(),
        "upstream_files": upstream,
        "upstream_bytes": sum(u["bytes"] for u in upstream),
        "gazetteer": gaz_info,
        "extract_files": ["data/commute_locality.csv", "data/commute_destinations.csv"],
        "extract_rows": len(locality_rows) + len(flow_rows),
        "license": "Public domain (U.S. Census Bureau LEHD).",
        "notes": (
            "JT00 all jobs (secondary jobs counted; self-employed "
            "excluded; jobs not people). resident_jobs = RAC total, "
            "workplace_jobs = WAC total; shares use those denominators. "
            "Destinations from VA OD main + neighbor aux (DC/MD/NC/TN/"
            "WV/KY; KY added beyond the audit's five neighbors). "
            "Residents working in states beyond those six are in "
            "resident_jobs but in no destination row: rac_gap_count per "
            "locality, statewide gap in checker_baseline. Origins from "
            "VA OD main+aux are complete (reconcile to WAC exactly). "
            "Top-tier = earnings >$3,333/month (CE03), fixed nominal "
            "threshold, within-year comparison only. Out-of-state "
            "county names from the Census 2024 Gazetteer. Cache order: "
            "--cache-dir, audit scratch, then download."
        ),
        "checker_baseline": {
            "wac_total": wac_total,
            "od_main_plus_aux": main_aux,
            "rac_total": rac_total,
            "od_destination_covered": dest_covered,
            "rac_gap_beyond_neighbors": rac_total - dest_covered,
            "od_file_totals": od_totals,
            "spotsylvania": spots,
            "spotsylvania_destinations": spots_dest,
            "sha256_all_verified": all(u["sha256_verification"] == "verified" for u in upstream),
            # Published .sha256sum value for the OD-main file
            # (decompressed-CSV hash); the checker diffs it live.
            # None when unverified offline -- the checker then
            # reports the missing baseline actionably.
            "od_main_sha256": next(
                (u.get("upstream_sha256") for u in upstream if u["file"].startswith("va_od_main_")),
                None,
            ),
        },
    }
    frag_path = REPO / "data/metadata_fragments/residence.json"
    frag_path.parent.mkdir(parents=True, exist_ok=True)
    merged = {}
    if frag_path.exists():
        merged = json.loads(frag_path.read_text(encoding="utf-8"))
    merged["lodes"] = fragment
    frag_path.write_text(json.dumps(merged, indent=1) + "\n", encoding="utf-8")
    print("Spotsylvania:", json.dumps(spots))
    return 0


if __name__ == "__main__":
    sys.exit(main())
