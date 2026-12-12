#!/usr/bin/env python3
"""ACS 2024 5-year residence backbone -> data/acs_residents.csv.

Source: Census table-based summary files (keyless; the Census API is
key-gated and deliberately not used). Tables B20017 (earnings), B23025
(employment status), B15003 (attainment), B08301 (transport / work from
home), B08013 (aggregate commute minutes), C24030 (resident industry).
Median household income + median gross rent are reused from the make-it
sibling extract (B19013/B25064, same vintage); if that sibling file is
absent, those two summary files are downloaded and parsed directly.

Cache order: --cache-dir, then the audit scratch directory (seeded
downloads from the 2026-12-11 data audit), then download. --offline
forbids downloading and fails loud if a file is in neither place.

Derived shares use the Census ratio-MOE approximation
sqrt(MOE_num^2 - p^2 * MOE_den^2) / den (plus-sign variant when the
radicand is negative); numerator MOEs for summed cells are root-sum-of-
squares. Sentinel cells (negative values) are filtered to empty and
counted in the metadata fragment, never zero-filled.
"""

import argparse
import csv
import datetime
import hashlib
import json
import math
import os
import ssl
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BASE_URL = (
    "https://www2.census.gov/programs-surveys/acs/summary_file/2024/table-based-SF/data/5YRData/"
)
TABLES = ["b08013", "b08301", "b15003", "b20017", "b23025", "c24030"]
FALLBACK_TABLES = ["b19013", "b25064"]  # only if make-it extract absent
AUDIT_DIR = Path.home() / "workspace/.scratch/va-opp-audit/acs-lodes-bea"

# C24030 major industry groups: (slug, label, male line); female = male+27.
INDUSTRY_GROUPS = [
    ("agriculture_mining", "Agriculture, forestry, fishing, hunting and mining", 3),
    ("construction", "Construction", 6),
    ("manufacturing", "Manufacturing", 7),
    ("wholesale_trade", "Wholesale trade", 8),
    ("retail_trade", "Retail trade", 9),
    ("transportation_utilities", "Transportation, warehousing and utilities", 10),
    ("information", "Information", 13),
    ("finance_real_estate", "Finance, insurance, real estate and leasing", 14),
    ("professional_admin", "Professional, scientific, management and admin services", 17),
    ("education_health", "Educational services, health care and social assistance", 21),
    ("arts_food", "Arts, entertainment, recreation, accommodation and food", 24),
    ("other_services", "Other services, except public administration", 27),
    ("public_administration", "Public administration", 28),
]


def relative_label(path):
    """Companion-repo-relative label for provenance; never an
    absolute home-directory path in committed metadata."""
    path = Path(path)
    for base, prefix in ((REPO, ""), (REPO.parent, "../")):
        try:
            return prefix + path.resolve().relative_to(base.resolve()).as_posix()
        except ValueError:
            continue
    return path.name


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
    # Census WAF serves an HTML rejection page with HTTP 206 for missing
    # files; a real summary file starts with the GEO_ID pipe header.
    with open(tmp, "rb") as fh:
        head = fh.read(8)
    if head != b"GEO_ID|":
        tmp.unlink()
        raise SystemExit(f"download of {url} did not return a summary file (head={head!r})")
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
    download(BASE_URL + filename, cached)
    return cached, "downloaded"


def parse_table(path, wanted_fips):
    """Stream a .dat summary file; keep only wanted VA county rows."""
    rows = {}
    sentinels = 0
    with open(path, encoding="utf-8", errors="replace") as fh:
        header = fh.readline().rstrip("\n").split("|")
        if header[0] != "GEO_ID":
            raise SystemExit(f"{path}: unexpected header {header[:3]}")
        for line in fh:
            if not line.startswith("0500000US51"):
                continue
            parts = line.rstrip("\n").split("|")
            fips = parts[0][-5:]
            if fips not in wanted_fips:
                continue
            row = {}
            for col, val in zip(header[1:], parts[1:]):
                try:
                    num = int(float(val)) if val not in ("", ".") else None
                except ValueError:
                    num = None
                if num is not None and num < 0:  # ACS sentinel
                    sentinels += 1
                    num = None
                row[col] = num
            rows[fips] = row
    return rows, sentinels


def ratio_moe(num, num_moe, den, den_moe):
    """Census derived-proportion MOE (90% level), in proportion units."""
    if None in (num, num_moe, den, den_moe) or not den:
        return None
    p = num / den
    radicand = num_moe**2 - (p * den_moe) ** 2
    if radicand < 0:
        radicand = num_moe**2 + (p * den_moe) ** 2
    return math.sqrt(radicand) / den


def rss(values):
    if any(v is None for v in values):
        return None
    return math.sqrt(sum(v * v for v in values))


def pct(num, den):
    if num is None or not den:
        return None
    return round(100.0 * num / den, 3)


def pct_moe(num, num_moe, den, den_moe):
    moe = ratio_moe(num, num_moe, den, den_moe)
    return None if moe is None else round(100.0 * moe, 3)


def fmt(value):
    return "" if value is None else value


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--cache-dir", type=Path, default=REPO / ".cache/raw/acs")
    ap.add_argument(
        "--acs-context",
        type=Path,
        default=REPO.parent / "virginia-make-it-map/data/acs_context.csv",
        help="make-it sibling extract with hh income + rent (reused)",
    )
    args = ap.parse_args(argv)

    with open(REPO / "data/localities.csv", newline="", encoding="utf-8") as fh:
        localities = list(csv.DictReader(fh))
    wanted = {r["fips"] for r in localities}

    tables = {}
    upstream = []
    sentinel_total = 0
    for table in TABLES:
        filename = f"acsdt5y2024-{table}.dat"
        path, origin = locate(filename, args.cache_dir, args.offline)
        rows, sentinels = parse_table(path, wanted)
        if set(rows) != wanted:
            raise SystemExit(
                f"{table}: joined {len(rows)}/133; missing {sorted(wanted - set(rows))}"
            )
        tables[table] = rows
        sentinel_total += sentinels
        upstream.append(
            {
                "file": filename,
                "url": BASE_URL + filename,
                "origin": origin,
                "bytes": path.stat().st_size,
                "sha256": sha256_of(path),
                "sentinel_cells_filtered": sentinels,
            }
        )
        print(f"{table}: 133/133 ({origin}, sentinels={sentinels})")

    # Household income + rent: reuse make-it extract, else parse B19013/B25064.
    hh = {}
    hh_source = None
    if args.acs_context.exists():
        with open(args.acs_context, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                hh[r["fips"]] = (
                    int(r["median_household_income"]),
                    int(r["median_household_income_moe"]),
                    int(r["median_gross_rent"]),
                    int(r["median_gross_rent_moe"]),
                )
        hh_source = (
            f"reused make-it extract {relative_label(args.acs_context)} "
            "(B19013/B25064, same vintage)"
        )
    else:
        parsed = {}
        for table in FALLBACK_TABLES:
            filename = f"acsdt5y2024-{table}.dat"
            path, origin = locate(filename, args.cache_dir, args.offline)
            rows, sentinels = parse_table(path, wanted)
            if set(rows) != wanted:
                raise SystemExit(f"{table}: joined {len(rows)}/133")
            parsed[table] = rows
            sentinel_total += sentinels
            upstream.append(
                {
                    "file": filename,
                    "url": BASE_URL + filename,
                    "origin": origin,
                    "bytes": path.stat().st_size,
                    "sha256": sha256_of(path),
                    "sentinel_cells_filtered": sentinels,
                }
            )
        for fips in wanted:
            inc = parsed["b19013"][fips]
            rent = parsed["b25064"][fips]
            hh[fips] = (
                inc["B19013_E001"],
                inc["B19013_M001"],
                rent["B25064_E001"],
                rent["B25064_M001"],
            )
        hh_source = "parsed B19013/B25064 summary files directly (sibling extract absent)"
    if set(hh) != wanted:
        raise SystemExit(f"hh income/rent joined {len(hh)}/133")

    out_rows = []
    for loc in sorted(localities, key=lambda r: r["fips"]):
        fips = loc["fips"]
        earn = tables["b20017"][fips]
        status = tables["b23025"][fips]
        attain = tables["b15003"][fips]
        transport = tables["b08301"][fips]
        commute = tables["b08013"][fips]
        industry = tables["c24030"][fips]

        ba_num = sum(attain[f"B15003_E{n:03d}"] or 0 for n in (22, 23, 24, 25))
        ba_num_moe = rss([attain[f"B15003_M{n:03d}"] for n in (22, 23, 24, 25)])
        workers = transport["B08301_E001"]
        wfh = transport["B08301_E021"]
        non_wfh = None if None in (workers, wfh) else workers - wfh
        non_wfh_moe = rss([transport["B08301_M001"], transport["B08301_M021"]])
        agg_min = commute["B08013_E001"]
        mean_commute = None
        mean_commute_moe = None
        if agg_min is not None and non_wfh:
            mean_commute = round(agg_min / non_wfh, 2)
            moe = ratio_moe(agg_min, commute["B08013_M001"], non_wfh, non_wfh_moe)
            mean_commute_moe = None if moe is None else round(moe, 2)

        row = {
            "fips": fips,
            "median_earnings": earn["B20017_E001"],
            "median_earnings_moe": earn["B20017_M001"],
            "ftyr_male": earn["B20017_E003"],
            "ftyr_male_moe": earn["B20017_M003"],
            "ftyr_female": earn["B20017_E006"],
            "ftyr_female_moe": earn["B20017_M006"],
            "lfpr": pct(status["B23025_E002"], status["B23025_E001"]),
            "lfpr_moe": pct_moe(
                status["B23025_E002"],
                status["B23025_M002"],
                status["B23025_E001"],
                status["B23025_M001"],
            ),
            "acs_unemp_rate": pct(status["B23025_E005"], status["B23025_E003"]),
            "acs_unemp_moe": pct_moe(
                status["B23025_E005"],
                status["B23025_M005"],
                status["B23025_E003"],
                status["B23025_M003"],
            ),
            "ba_plus_share": pct(ba_num, attain["B15003_E001"]),
            "ba_plus_moe": pct_moe(
                ba_num, ba_num_moe, attain["B15003_E001"], attain["B15003_M001"]
            ),
            "wfh_share": pct(wfh, workers),
            "wfh_moe": pct_moe(wfh, transport["B08301_M021"], workers, transport["B08301_M001"]),
            "mean_commute_min": mean_commute,
            "mean_commute_moe": mean_commute_moe,
            "hh_income": hh[fips][0],
            "hh_income_moe": hh[fips][1],
            "median_rent": hh[fips][2],
            "median_rent_moe": hh[fips][3],
            "population16plus": status["B23025_E001"],
            "population25plus": attain["B15003_E001"],
            "civilian_labor_force": status["B23025_E003"],
            "workers16plus": workers,
            "resident_employed": industry["C24030_E001"],
        }
        ind_total = industry["C24030_E001"]
        for slug, _label, male_line in INDUSTRY_GROUPS:
            male = industry[f"C24030_E{male_line:03d}"]
            female = industry[f"C24030_E{male_line + 27:03d}"]
            both = None if None in (male, female) else male + female
            row[f"ind_{slug}_share"] = pct(both, ind_total)
        out_rows.append({k: fmt(v) for k, v in row.items()})

    out_path = REPO / "data/acs_residents.csv"
    with open(out_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(out_rows[0]))
        writer.writeheader()
        writer.writerows(out_rows)

    samples = {
        r["fips"]: {
            k: r[k]
            for k in (
                "median_earnings",
                "lfpr",
                "ba_plus_share",
                "wfh_share",
                "mean_commute_min",
                "hh_income",
            )
        }
        for r in out_rows
        if r["fips"] in ("51177", "51013", "51185", "51590")
    }
    fragment = {
        "name": "ACS 2024 5-year table-based summary files (residence backbone)",
        "url": BASE_URL,
        "vintage": "ACS 2024 5-year (2020-2024 pooled)",
        "retrieved_at": datetime.date.today().isoformat(),
        "upstream_files": upstream,
        "upstream_bytes": sum(u["bytes"] for u in upstream),
        "extract_files": ["data/acs_residents.csv"],
        "extract_rows": len(out_rows),
        "license": "Public domain (U.S. Census Bureau).",
        "notes": (
            "Tables B20017/B23025/B15003/B08301/B08013/C24030 filtered to "
            "GEO_ID 0500000US51xxx, joined 133/133. Census API not used "
            "(key-gated). " + hh_source + ". No both-sexes FTYR median "
            "exists in detailed tables: median_earnings is all workers "
            "(B20017_001), ftyr_male/female are the sex-specific FTYR "
            "medians. lfpr = B23025 labor force / population 16+; "
            "acs_unemp_rate = unemployed / civilian labor force "
            "(reference-week, pooled; never mix with LAUS). ba_plus = "
            "B15003 bachelor's+master's+professional+doctorate / "
            "population 25+. wfh_share = B08301 worked-from-home / "
            "workers 16+. mean_commute_min = B08013 aggregate minutes / "
            "(workers - worked-from-home). Resident industry shares are "
            "C24030 male+female major groups / civilian employed 16+; "
            "groups: "
            + "; ".join(f"ind_{s}_share={label}" for s, label, _ in INDUSTRY_GROUPS)
            + ". Derived MOEs use the Census ratio approximation; MOEs "
            "are 90% confidence level. Sentinel (negative) cells "
            "filtered to empty and counted per file; never zero-filled. "
            "Cache order: --cache-dir, local audit scratch (not "
            "committed), then download; --offline forbids download."
        ),
        "checker_baseline": {
            "rows": len(out_rows),
            "sentinel_count": sentinel_total,
            "samples": samples,
        },
    }
    frag_path = REPO / "data/metadata_fragments/residence.json"
    frag_path.parent.mkdir(parents=True, exist_ok=True)
    merged = {}
    if frag_path.exists():
        merged = json.loads(frag_path.read_text(encoding="utf-8"))
    merged["acs"] = fragment
    frag_path.write_text(json.dumps(merged, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {out_path} ({len(out_rows)} rows), sentinels={sentinel_total}")
    print("samples:", json.dumps(samples))
    return 0


if __name__ == "__main__":
    sys.exit(main())
