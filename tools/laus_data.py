#!/usr/bin/env python3
"""Build LAUS canonical CSVs (residence-basis unemployment).

Virginia localities: data.virginia.gov CKAN bulk CSV (BLS LAUS county
series, Jan 1990-latest, monthly + M13 annual averages). Refresh
semantics: overwrite revised history wholesale, never append (annual
revisions rewrite ~5 years).

Design rules from the audit: county series are not seasonally
adjusted; Oct 2025 is missing for all 133 localities (federal lapse)
and is emitted as an explicit missing=1 row with empty values; the
2025 annual average (month=13) is an 11-month average excluding
October; the latest month carries preliminary=1.

Ghost ring: BLS Public Data API series LAUCN{fips}0000000003 (rate)
for the 45 bordering counties, annualaverage=true, latest two years;
annual-average + latest-month rates land in data/ghost_counties.csv
(QCEW columns preserved). Note the API runs about a month fresher
than the CKAN bulk file, so ghost latest-month labels can differ
from Virginia latest-month labels -- both are labeled, never blended.

Usage:
    python3 tools/laus_data.py [--offline] [--cache-dir DIR] [--skip-ghost]

Raw files resolve cache (.cache/raw/laus/) -> 2026-12-11 audit
scratch -> download. --offline fails loud when absent (use
--skip-ghost to rebuild Virginia rows without the API cache).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import urllib.request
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
from qcew_data import GHOST_FIELDS  # noqa: E402

CKAN_URL = (
    "https://data.virginia.gov/dataset/71db87d7-3ca8-42f4-8b80-aa02904d0d5d"
    "/resource/acd5877f-6891-45d1-8e98-81cf2743c477/download"
    "/bls_unemployment_by_month_county.csv"
)
API_URL = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
MONTH_NAMES = [
    "",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
]


def clean(value: str) -> str:
    value = value.strip()
    return "" if value in ("-", "") else value


def ghost_rates(cache_dir: Path, offline: bool) -> tuple[dict[str, dict], list[Path]]:
    """Annual-average + latest-month LAUS rate per ghost county via BLS API."""
    series = [f"LAUCN{fips}0000000003" for fips, _n, _s in GHOST_COUNTIES]
    batches = [series[i : i + 25] for i in range(0, len(series), 25)]
    used: list[Path] = []
    by_fips: dict[str, dict] = {}
    for index, batch in enumerate(batches):
        path = cache_dir / "laus" / f"ghost_api_batch{index}.json"
        if not path.exists():
            if offline:
                raise SystemExit(f"missing {path} and --offline set (or pass --skip-ghost)")
            payload = json.dumps(
                {
                    "seriesid": batch,
                    "startyear": "2024",
                    "endyear": "2026",
                    "annualaverage": True,
                }
            ).encode()
            request = urllib.request.Request(
                API_URL,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "virginia-opportunities-map",
                },
            )
            print(f"POST {API_URL} batch {index} ({len(batch)} series)")
            with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310
                body = response.read()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        used.append(path)
        document = json.loads(path.read_text(encoding="utf-8"))
        if document.get("status") != "REQUEST_SUCCEEDED":
            raise SystemExit(f"BLS API batch {index}: {document.get('message')}")
        for entry in document["Results"]["series"]:
            fips = entry["seriesID"][5:10]
            annual = None
            latest = None
            for point in entry["data"]:
                if point["period"] == "M13" and point["value"] != "-":
                    if annual is None or int(point["year"]) > annual[0]:
                        annual = (int(point["year"]), point["value"])
                elif point["period"] != "M13" and point["value"] != "-":
                    key = (int(point["year"]), int(point["period"][1:]))
                    if latest is None or key > latest[0]:
                        prelim = any(note.get("code") == "P" for note in point.get("footnotes", []))
                        latest = (key, point["value"], prelim)
            if annual is None or latest is None:
                raise SystemExit(f"ghost LAUS incomplete for {fips}")
            (l_year, l_month), l_rate, l_prelim = latest
            by_fips[fips] = {
                "laus_annual_year": annual[0],
                "laus_annual_rate": annual[1],
                "laus_latest_label": f"{MONTH_NAMES[l_month]} {l_year}",
                "laus_latest_rate": l_rate,
                "laus_latest_preliminary": 1 if l_prelim else 0,
            }
    if len(by_fips) != len(GHOST_COUNTIES):
        raise SystemExit(f"ghost LAUS {len(by_fips)} != {len(GHOST_COUNTIES)}")
    return by_fips, used


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--cache-dir", type=Path, default=DATA.parent / ".cache" / "raw")
    parser.add_argument("--skip-ghost", action="store_true")
    args = parser.parse_args(argv)
    localities = read_localities()
    known = {row["fips"] for row in localities}

    ckan_path = resolve(
        args.cache_dir,
        "laus",
        "bls_unemployment_by_month_county.csv",
        [AUDIT_SCRATCH / "qcew-laus" / "bls_unemployment_by_month_county.csv"],
        CKAN_URL,
        args.offline,
    )
    rows = []
    with ckan_path.open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            fips = row["StateCode"] + row["CountyCode"]
            if fips not in known:
                raise SystemExit(f"CKAN row for unknown locality {fips}")
            month = int(row["Period"][1:])
            rate = clean(row["UnemploymentRate"])
            missing = 1 if rate == "" else 0
            rows.append(
                {
                    "fips": fips,
                    "year": int(row["Year"]),
                    "month": month,
                    "labor_force": clean(row["LaborForce"]),
                    "employed": clean(row["Employment"]),
                    "unemployed": clean(row["Unemployment"]),
                    "rate": rate,
                    "preliminary": 1 if "Preliminary" in row["Footnote"] else 0,
                    "missing": missing,
                }
            )
    rows.sort(key=lambda r: (r["fips"], r["year"], r["month"]))

    monthly = [r for r in rows if r["month"] <= 12]
    latest_key = max((r["year"], r["month"]) for r in monthly)
    prelim = [r for r in rows if r["preliminary"]]
    if {(r["year"], r["month"]) for r in prelim} != {latest_key} or len(prelim) != 133:
        raise SystemExit(f"preliminary rows not exactly latest month {latest_key}")
    missing_rows = [r for r in rows if r["missing"]]
    if {(r["year"], r["month"]) for r in missing_rows} != {(2025, 10)} or len(missing_rows) != 133:
        raise SystemExit(
            f"missing rows are not exactly Oct 2025 x133: "
            f"{sorted({(r['year'], r['month']) for r in missing_rows})}"
        )
    for row in rows:
        if row["missing"]:
            continue
        rate = float(row["rate"])
        # Band is 40, not 30: Bath County hit 30.2% in Apr 2020 (COVID).
        if not 0.0 <= rate <= 40.0:
            raise SystemExit(f"rate out of band: {row}")
        if row["month"] <= 12:
            total = int(row["employed"]) + int(row["unemployed"])
            if abs(total - int(row["labor_force"])) > 2:
                raise SystemExit(f"labor force identity broken: {row}")

    write_csv(DATA / "laus_monthly.csv", list(rows[0]), rows)

    ghost_used: list[Path] = []
    ghost_note = "skipped (--skip-ghost)"
    if not args.skip_ghost:
        rates, ghost_used = ghost_rates(args.cache_dir, args.offline)
        ghost_path = DATA / "ghost_counties.csv"
        existing = {}
        if ghost_path.exists():
            with ghost_path.open(newline="", encoding="utf-8") as handle:
                existing = {r["fips"]: r for r in csv.DictReader(handle)}
        ghost_rows = []
        for fips, name, state in GHOST_COUNTIES:
            prior = existing.get(fips, {})
            record = {
                "fips": fips,
                "name": name,
                "state": state,
                "adjacency_basis": GHOST_BASIS,
                "qcew_year": prior.get("qcew_year", ""),
                "qcew_employment": prior.get("qcew_employment", ""),
                "qcew_avg_weekly_wage": prior.get("qcew_avg_weekly_wage", ""),
            }
            record.update(rates[fips])
            ghost_rows.append(record)
        write_csv(ghost_path, GHOST_FIELDS, ghost_rows)
        labels = sorted({r["laus_latest_label"] for r in ghost_rows})
        ghost_note = f"BLS API LAUCN rate series; latest labels {labels}"

    update_fragment(
        "laus",
        {
            "name": "BLS LAUS county unemployment (via Virginia CKAN; ghost via BLS API)",
            "url": CKAN_URL,
            "vintage": f"monthly 1990-{latest_key[0]}-{latest_key[1]:02d} "
            f"(latest preliminary) + annual averages",
            "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "upstream_bytes": ckan_path.stat().st_size,
            "upstream_sha256": sha256_of(ckan_path),
            "extract_files": ["data/laus_monthly.csv", "data/ghost_counties.csv (LAUS columns)"],
            "extract_rows": {"laus_monthly": len(rows)},
            "license": "BLS public domain; Virginia CKAN attribution",
            "notes": (
                "Not seasonally adjusted. month=13 is the annual average; the 2025 "
                "annual average is an 11-month average excluding Oct 2025 (federal "
                "lapse), emitted as explicit missing=1 rows. Refresh overwrites "
                f"revised history. Ghost ring: {ghost_note}."
            ),
            "checker_baseline": {
                "rows": len(rows),
                "localities": 133,
                "latest_month": f"{latest_key[0]}-{latest_key[1]:02d}",
                "preliminary_rows": len(prelim),
                "missing_rows": len(missing_rows),
                "ghost_api_files": [p.name for p in ghost_used],
            },
        },
    )
    print(
        f"LAUS: {len(rows)} rows, latest {latest_key[0]}-{latest_key[1]:02d} "
        f"preliminary, {len(missing_rows)} missing (Oct 2025)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
