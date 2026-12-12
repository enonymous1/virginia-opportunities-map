#!/usr/bin/env python3
"""Build QCEW canonical CSVs from data.bls.gov open-data files.

Route (audit 2026-12-11): ``data.bls.gov/cew/data/api/{year}/a/area/
{fips}.csv`` per locality for the annual layer (total + ownership +
private 2-digit sectors) and ``.../industry/10.csv`` (all areas,
total covered) for history, the quarterly freshness panel, and the
ghost neighbor ring. Never www.bls.gov / download.bls.gov (403).

Outputs:
- data/qcew_locality.csv   annual layer, 133 localities, ownership shares
- data/qcew_sectors.csv    private 2-digit sectors, explicit suppressed state
- data/qcew_history.csv    2014-latest annual totals: 133 + state + ghost
- data/qcew_quarterly.csv  latest quarter panel (employment = mean of the
                           3 monthly levels; over-the-year % computed from
                           the file's month-level oty changes)
- data/ghost_counties.csv  ghost ring QCEW values (LAUS columns are filled
                           by tools/laus_data.py; existing values preserved)

Suppression: disclosure_code 'N' -> suppressed=1 with empty values,
never zero-filled. Total/ownership suppression is asserted 0 (audit
baseline); any appearance fails the build for human review.

Usage:
    python3 tools/qcew_data.py [--offline] [--cache-dir DIR]
        [--annual-year 2025] [--quarter 2026Q2] [--history-start 2014]

Raw files resolve cache (.cache/raw/qcew/) -> 2026-12-11 audit
scratch -> download. --offline fails loud when a file is absent.
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from crosswalks import (  # noqa: E402
    AUDIT_SCRATCH,
    DATA,
    GHOST_BASIS,
    GHOST_COUNTIES,
    read_localities,
    resolve,
    sha256_of,
    update_fragment,
    write_csv,
)

BASE = "https://data.bls.gov/cew/data/api"
OWNERSHIP = {"1": "federal", "2": "state", "3": "local", "5": "private"}
SECTOR_NAMES = {
    "11": "Agriculture, forestry, fishing and hunting",
    "21": "Mining, quarrying, and oil and gas extraction",
    "22": "Utilities",
    "23": "Construction",
    "31-33": "Manufacturing",
    "42": "Wholesale trade",
    "44-45": "Retail trade",
    "48-49": "Transportation and warehousing",
    "51": "Information",
    "52": "Finance and insurance",
    "53": "Real estate and rental and leasing",
    "54": "Professional, scientific, and technical services",
    "55": "Management of companies and enterprises",
    "56": "Administrative and waste management services",
    "61": "Educational services",
    "62": "Health care and social assistance",
    "71": "Arts, entertainment, and recreation",
    "72": "Accommodation and food services",
    "81": "Other services (except public administration)",
    "99": "Unclassified",
}
GHOST_FIELDS = [
    "fips",
    "name",
    "state",
    "adjacency_basis",
    "qcew_year",
    "qcew_employment",
    "qcew_avg_weekly_wage",
    "laus_annual_year",
    "laus_annual_rate",
    "laus_latest_label",
    "laus_latest_rate",
    "laus_latest_preliminary",
]


def area_file(cache_dir: Path, year: int, fips: str, offline: bool) -> Path:
    return resolve(
        cache_dir,
        "qcew",
        f"area{year}a/{fips}.csv",
        [AUDIT_SCRATCH / "qcew-laus" / f"area{year}a" / f"{fips}.csv"],
        f"{BASE}/{year}/a/area/{fips}.csv",
        offline,
    )


def industry10_file(cache_dir: Path, year: int, qtr: str, offline: bool) -> Path:
    label = f"{year}a" if qtr == "a" else f"{year}q{qtr}"
    return resolve(
        cache_dir,
        "qcew",
        f"qcew_{label}_ind10.csv",
        [AUDIT_SCRATCH / "qcew-laus" / f"qcew_{label}_ind10.csv"],
        f"{BASE}/{year}/{qtr}/industry/10.csv",
        offline,
    )


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--cache-dir", type=Path, default=DATA.parent / ".cache" / "raw")
    parser.add_argument("--annual-year", type=int, default=2025)
    parser.add_argument("--quarter", default="2026Q2", help="e.g. 2026Q2")
    parser.add_argument("--history-start", type=int, default=2014)
    args = parser.parse_args(argv)
    year = args.annual_year
    q_year, q_num = int(args.quarter[:4]), args.quarter[-1]
    localities = read_localities()
    fips_list = [row["fips"] for row in localities]
    ghost_fips = [fips for fips, _name, _state in GHOST_COUNTIES]
    used_files: list[Path] = []

    # --- Annual locality + ownership + sectors (per-locality area files) ---
    locality_rows, sector_rows = [], []
    total_suppressed = ownership_suppressed = 0
    sector_present = sector_suppressed = 0
    for fips in fips_list:
        path = area_file(args.cache_dir, year, fips, args.offline)
        used_files.append(path)
        total = None
        ownership: dict[str, dict[str, str]] = {}
        for row in read_rows(path):
            if row["industry_code"] == "10" and row["agglvl_code"] in ("70", "71"):
                if row["disclosure_code"] == "N":
                    if row["own_code"] == "0":
                        total_suppressed += 1
                    else:
                        ownership_suppressed += 1
                if row["own_code"] == "0":
                    total = row
                elif row["own_code"] in OWNERSHIP:
                    ownership[OWNERSHIP[row["own_code"]]] = row
            elif row["own_code"] == "5" and row["agglvl_code"] == "74":
                sector_present += 1
                suppressed = 1 if row["disclosure_code"] == "N" else 0
                sector_suppressed += suppressed
                sector_rows.append(
                    {
                        "fips": fips,
                        "sector_code": row["industry_code"],
                        "sector_name": SECTOR_NAMES[row["industry_code"]],
                        "employment": "" if suppressed else row["annual_avg_emplvl"],
                        "avg_weekly_wage": "" if suppressed else row["annual_avg_wkly_wage"],
                        "suppressed": suppressed,
                    }
                )
        if total is None or len(ownership) != 4:
            raise SystemExit(f"{fips}: missing total/ownership rows in {path}")
        employment = int(total["annual_avg_emplvl"])
        record = {
            "fips": fips,
            "year": year,
            "employment": employment,
            "establishments": total["annual_avg_estabs"],
            "avg_weekly_wage": total["annual_avg_wkly_wage"],
            "avg_annual_pay": total["avg_annual_pay"],
            "total_wages": total["total_annual_wages"],
        }
        for label in ("federal", "state", "local", "private"):
            emp = int(ownership[label]["annual_avg_emplvl"])
            record[f"{label}_emp"] = emp
            record[f"{label}_share"] = f"{100.0 * emp / employment:.2f}"
        locality_rows.append(record)
    if total_suppressed or ownership_suppressed:
        raise SystemExit(
            f"total/ownership suppression appeared ({total_suppressed}/"
            f"{ownership_suppressed}); audit baseline is 0 -- review before shipping"
        )
    sector_rows.sort(key=lambda r: (r["fips"], r["sector_code"]))

    # --- History + ghost latest (industry-10 annual files) ---
    history_rows = []
    ghost_latest: dict[str, dict[str, str]] = {}
    state_latest = None
    unknown_latest = None
    wanted = set(fips_list) | set(ghost_fips) | {"51000"}
    for hist_year in range(args.history_start, year + 1):
        path = industry10_file(args.cache_dir, hist_year, "a", args.offline)
        used_files.append(path)
        seen = set()
        for row in read_rows(path):
            fips = row["area_fips"]
            if fips == "51999" and row["own_code"] == "0" and hist_year == year:
                unknown_latest = row  # statewide/unknown-county reporting
            if fips not in wanted or row["own_code"] != "0":
                continue
            if row["disclosure_code"] == "N":
                raise SystemExit(f"history {hist_year} {fips} suppressed; review")
            seen.add(fips)
            history_rows.append(
                {
                    "fips": fips,
                    "year": hist_year,
                    "employment": row["annual_avg_emplvl"],
                    "avg_weekly_wage": row["annual_avg_wkly_wage"],
                    "avg_annual_pay": row["avg_annual_pay"],
                    "establishments": row["annual_avg_estabs"],
                    "is_ghost": 1 if fips in ghost_fips else 0,
                }
            )
            if hist_year == year and fips in ghost_fips:
                ghost_latest[fips] = row
            if hist_year == year and fips == "51000":
                state_latest = row
        if seen != wanted:
            raise SystemExit(f"history {hist_year}: missing {sorted(wanted - seen)}")
    history_rows.sort(key=lambda r: (r["fips"], r["year"]))
    # Reconcile: sum of localities vs state (unknown-county remainder).
    locality_emp_sum = sum(int(r["employment"]) for r in locality_rows)
    state_emp = int(state_latest["annual_avg_emplvl"]) if state_latest else 0

    # --- Quarterly freshness panel ---
    q_path = industry10_file(args.cache_dir, q_year, q_num, args.offline)
    used_files.append(q_path)
    quarterly_rows = []
    for row in read_rows(q_path):
        if row["area_fips"] not in fips_list or row["own_code"] != "0":
            continue
        months = [int(row[f"month{i}_emplvl"]) for i in (1, 2, 3)]
        prior = [m - int(row[f"oty_month{i}_emplvl_chg"]) for i, m in enumerate(months, start=1)]
        employment = round(sum(months) / 3)
        oty_emp = 100.0 * (sum(months) - sum(prior)) / sum(prior)
        quarterly_rows.append(
            {
                "fips": row["area_fips"],
                "quarter_label": args.quarter,
                "employment": employment,
                "avg_weekly_wage": row["avg_wkly_wage"],
                "oty_emp_pct": f"{oty_emp:.2f}",
                "oty_wage_pct": row["oty_avg_wkly_wage_pct_chg"],
            }
        )
    if len(quarterly_rows) != 133:
        raise SystemExit(f"quarterly rows {len(quarterly_rows)} != 133")
    quarterly_rows.sort(key=lambda r: r["fips"])

    # --- Ghost counties (preserve LAUS columns from laus_data.py) ---
    existing_ghost = {}
    ghost_path = DATA / "ghost_counties.csv"
    if ghost_path.exists():
        existing_ghost = {r["fips"]: r for r in read_rows(ghost_path)}
    ghost_rows = []
    for fips, name, state in GHOST_COUNTIES:
        latest = ghost_latest[fips]
        prior = existing_ghost.get(fips, {})
        ghost_rows.append(
            {
                "fips": fips,
                "name": name,
                "state": state,
                "adjacency_basis": GHOST_BASIS,
                "qcew_year": year,
                "qcew_employment": latest["annual_avg_emplvl"],
                "qcew_avg_weekly_wage": latest["annual_avg_wkly_wage"],
                "laus_annual_year": prior.get("laus_annual_year", ""),
                "laus_annual_rate": prior.get("laus_annual_rate", ""),
                "laus_latest_label": prior.get("laus_latest_label", ""),
                "laus_latest_rate": prior.get("laus_latest_rate", ""),
                "laus_latest_preliminary": prior.get("laus_latest_preliminary", ""),
            }
        )

    write_csv(DATA / "qcew_locality.csv", list(locality_rows[0]), locality_rows)
    write_csv(DATA / "qcew_sectors.csv", list(sector_rows[0]), sector_rows)
    write_csv(DATA / "qcew_history.csv", list(history_rows[0]), history_rows)
    write_csv(DATA / "qcew_quarterly.csv", list(quarterly_rows[0]), quarterly_rows)
    write_csv(ghost_path, GHOST_FIELDS, ghost_rows)

    update_fragment(
        "qcew",
        {
            "name": "BLS QCEW (Quarterly Census of Employment and Wages)",
            "url": f"{BASE}/{{year}}/a/area/{{fips}}.csv and /industry/10.csv",
            "vintage": f"annual {year}; quarterly {args.quarter}; history "
            f"{args.history_start}-{year}",
            "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "upstream_bytes": sum(p.stat().st_size for p in used_files),
            "upstream_sha256": [
                {"file": p.name, "bytes": p.stat().st_size, "sha256": sha256_of(p)}
                for p in used_files
                if "ind10" in p.name
            ],
            "extract_files": [
                "data/qcew_locality.csv",
                "data/qcew_sectors.csv",
                "data/qcew_history.csv",
                "data/qcew_quarterly.csv",
                "data/ghost_counties.csv (QCEW columns)",
            ],
            "extract_rows": {
                "locality": len(locality_rows),
                "sectors": len(sector_rows),
                "history": len(history_rows),
                "quarterly": len(quarterly_rows),
                "ghost": len(ghost_rows),
            },
            "license": "BLS public domain",
            "notes": (
                "Mean pay per covered job at place of work (includes part-time and "
                "bonuses). Sectors are private-ownership 2-digit NAICS (agglvl 74) "
                "incl. 99 Unclassified; public administration sits under government "
                "ownership, not sectors. Quarterly employment is the mean of the "
                "three monthly levels; oty_emp_pct recomputed from month-level "
                "over-the-year changes. State total exceeds the locality sum by "
                "the 51999 unknown-county row (statewide/multi-establishment "
                "reporting not assigned to a locality); locality shares and "
                "jobs-per-100 therefore use locality employment as published, "
                "never grossed up. Ghost ring: see crosswalks GHOST_BASIS."
            ),
            "checker_baseline": {
                "annual_year": year,
                "quarter": args.quarter,
                "total_suppressed": total_suppressed,
                "ownership_suppressed": ownership_suppressed,
                "sector_present": sector_present,
                "sector_suppressed": sector_suppressed,
                "state_employment": state_emp,
                "locality_employment_sum": locality_emp_sum,
                "unknown_county_51999_employment": (
                    int(unknown_latest["annual_avg_emplvl"]) if unknown_latest else None
                ),
                "unknown_county_remainder": state_emp - locality_emp_sum,
                "ghost_counties": len(ghost_rows),
            },
        },
    )
    print(
        f"QCEW {year}: sectors {sector_suppressed}/{sector_present} suppressed; "
        f"state emp {state_emp:,}, locality sum {locality_emp_sum:,}, "
        f"remainder {state_emp - locality_emp_sum:,}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
