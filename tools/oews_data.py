"""Build OEWS canonical extracts from the Virginia Works IOWage CSV.

Source: Virginia Works LMI Download Center, IOWage-2025-00.csv
(May 2025 OEWS, annual rows, Total All Industries). BLS bulk files
are Akamai-403 from datacenter IPs, so this state extract is the
primary route (audit section 3). PDC and community-college (VCCS)
geographies are omitted entirely (spec decision D3): they do not
partition the 133 localities. Kept geographies are the state, the
14 LWDAs, the 11 MSAs plus VA-Part variants for the 4 cross-state
MSAs, and the 4 OEWS nonmetropolitan areas. The 15-area partition
is 7 Virginia-only MSAs + 4 VA-Parts + 4 nonmetro areas; full
cross-state MSA rows are kept as labelled non-partition records.

Outputs:
    data/oews_areas.csv         all-occupation row per area
    data/oews_occupations.json  occupation explorer payload
    data/metadata_fragments/oews_projections.json (oews/high_demand keys)

Occupation codes are hyphenated SOC (15-1252). Major groups
(XX-0000) and detailed occupations are kept; minor groups
(XX-X000) and the all-occupation total are not occupation rows.
Suppressed employment/wages stay explicit (status="suppressed",
value null, never zero-filled). An occupation with no row in an
area is omitted from that area dict, which means "not published"
(absent), never zero jobs. Entry/experienced wages are LEWIS
constructs (mean of the bottom third / top two-thirds) and are
published at state level here. LWDA figures are LEWIS-modeled,
not BLS-validated. IOWage truncates occupation titles at 50
characters upstream; titles are kept verbatim.

Virginia High Demand flags come from the Virginia 2024 High
Demand Occupations list (VBWD/VOEE) as exported on
data.virginia.gov (CKAN datastore). That export has 387 rows:
361 unique SOC codes plus 26 rows with a blank SOC code (extra
career-cluster rows); blank-code rows are ignored and counted in
the metadata fragment. If the list cannot be fetched and no
cache exists, every flag is false and the fragment says so;
flags are never invented.

Cache: --cache-dir is the raw-cache root (default <repo>/.cache/raw);
files live under <cache-dir>/oews/. Lookup order per file: cache,
then the audit scratch directory, then download (unless --offline,
which fails loud for the IOWage file and degrades high-demand
flags to all-false with a fragment note). Re-running this tool
preserves proj_*/openings_note fields written by
tools/projections_data.py.

Usage:
    python3 tools/oews_data.py [--offline] [--cache-dir DIR]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import ssl
import sys
import urllib.request
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
AUDIT_SCRATCH = Path.home() / "workspace" / ".scratch" / "va-opp-audit" / "oews-proj"
IOWAGE_NAME = "IOWage-2025-00.csv"
IOWAGE_URL = "https://virginiaworks.gov/wp-content/uploads/2026/06/IOWage-2025-00.csv"
HIGH_DEMAND_NAME = "high_demand_2024.json"
HIGH_DEMAND_URL = (
    "https://data.virginia.gov/api/3/action/datastore_search"
    "?resource_id=f27dc857-af9c-451b-ad01-bc9b54a26934&limit=2000"
)
HIGH_DEMAND_DATASET = "https://data.virginia.gov/dataset/8ac68028-0c32-4db8-a652-ad2ad1ef32b7"
KEEP_AREA_TYPES = {"01", "15", "31", "50"}  # state, LWDA, MSA, nonmetro


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    cafile = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
    context = ssl.create_default_context(
        cafile=cafile if cafile and Path(cafile).exists() else None
    )
    request = urllib.request.Request(url, headers={"User-Agent": "virginia-opportunities-map"})
    with urllib.request.urlopen(request, context=context, timeout=300) as response:
        data = response.read()
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(dest)


def locate(cache_dir: Path, source: str, name: str, url: str, offline: bool) -> Path | None:
    """Cache first, then audit scratch, then download. None if unavailable."""
    cached = cache_dir / source / name
    if cached.exists() and cached.stat().st_size > 0:
        return cached
    scratch = AUDIT_SCRATCH / name
    if scratch.exists() and scratch.stat().st_size > 0:
        # Seed the cache so later offline runs do not depend on scratch.
        cached.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(scratch, cached)
        return cached
    if offline:
        return None
    download(url, cached)
    return cached


def soc(code6: str) -> str:
    """000000 -> 00-0000, 151252 -> 15-1252."""
    return f"{code6[:2]}-{code6[2:]}"


def is_major(code6: str) -> bool:
    return code6 != "000000" and code6[2:] == "0000"


def is_minor(code6: str) -> bool:
    return code6[3:] == "000" and not is_major(code6) and code6 != "000000"


def num(value: str) -> int | None:
    value = value.strip()
    if value in ("", "NULL", "***"):
        return None
    return int(round(float(value)))


def entry_for(row: dict, area_emp: int | None) -> dict:
    """One area x occupation cell with explicit suppression state."""
    emp_suppressed = row["SuppressEmp"] == "1"
    wage_suppressed = row["SuppressWage"] == "1"
    emp = None if emp_suppressed else num(row["EmpCount"])
    if emp == 0:
        emp = None
        emp_suppressed = True
    share = None
    if emp is not None and area_emp:
        share = round(100.0 * emp / area_emp, 2)
    return {
        "emp": emp,
        "median": None if wage_suppressed else num(row["MedianWage"]),
        "p25": None if wage_suppressed else num(row["Percentile25Wage"]),
        "p75": None if wage_suppressed else num(row["Percentile75Wage"]),
        "share_pct": share,
        "status": "suppressed" if (emp_suppressed or wage_suppressed) else "ok",
    }


def load_high_demand(cache_dir: Path, offline: bool) -> tuple[set[str], dict]:
    """Return (high-demand SOC codes, provenance dict). Degrades to empty."""
    info: dict = {
        "name": "Virginia 2024 High Demand Occupations (VBWD/VOEE) via data.virginia.gov",
        "url": HIGH_DEMAND_DATASET,
        "api_url": HIGH_DEMAND_URL,
        "vintage": "2024 list (361 occupations claimed by VBWD/VOEE)",
        "license": "License not specified on CKAN dataset; attribution to VBWD/VOEE",
    }
    path = locate(cache_dir, "oews", HIGH_DEMAND_NAME, HIGH_DEMAND_URL, offline)
    if path is None:
        info["notes"] = "Unavailable (offline, no cache): all high_demand flags false."
        info["codes"] = 0
        return set(), info
    raw = path.read_bytes()
    info["upstream_bytes"] = len(raw)
    info["upstream_sha256"] = hashlib.sha256(raw).hexdigest()
    info["retrieved_at"] = date.today().isoformat()
    records = json.loads(raw)["result"]["records"]
    codes = {
        r["SOC Code"].strip()
        for r in records
        if r.get("SOC Code") and str(r.get("High Demand")).lower() == "true"
    }
    blank = sum(1 for r in records if not r.get("SOC Code"))
    info["rows"] = len(records)
    info["codes"] = len(codes)
    info["blank_soc_rows_ignored"] = blank
    info["notes"] = (
        "CKAN datastore export of the VOEE dashboard list; "
        f"{blank} rows carry a blank SOC code (extra career-cluster rows) "
        "and are ignored. Unique non-blank codes match the published "
        "361-occupation count."
    )
    return codes, info


def load_preserved_projection_fields(out_json: Path) -> dict[str, dict]:
    """proj_*/openings_note fields from the previous payload.

    A corrupt previous payload fails loud: silently treating it
    as empty would strip every field projections_data.py wrote,
    with no signal.
    """
    if not out_json.exists():
        return {}
    try:
        previous = json.loads(out_json.read_text(encoding="utf-8"))
        return {
            occ["code"]: {
                k: occ.get(k) for k in ("proj_state_pct", "proj_lwda_pct", "openings_note")
            }
            for occ in previous.get("occupations", [])
        }
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise SystemExit(
            f"previous {out_json} is corrupt ({exc}); refusing to "
            "rebuild over it and silently drop projection fields -- "
            "restore it from git or delete it deliberately first"
        ) from exc


def build(cache_dir: Path, offline: bool) -> dict:
    iowage = locate(cache_dir, "oews", IOWAGE_NAME, IOWAGE_URL, offline)
    if iowage is None:
        raise SystemExit(
            f"IOWage file not in cache ({cache_dir}/oews/{IOWAGE_NAME}) "
            f"or audit scratch ({AUDIT_SCRATCH}) and --offline given; failing loud."
        )

    rows: list[dict] = []
    with iowage.open(newline="", encoding="utf-8-sig") as handle:
        for raw in csv.DictReader(handle):
            row = {k: (v.strip() if isinstance(v, str) else v) for k, v in raw.items()}
            if row["IndCode"] != "000000":
                continue
            if not row["RateTypeDesc"].startswith("Annual"):
                continue
            if row["AreaType"] not in KEEP_AREA_TYPES:
                continue
            rows.append(row)

    # Area registry + all-occupation employment (share denominator).
    areas: dict[tuple[str, str], dict] = {}
    for row in rows:
        key = (row["AreaType"], row["Area"])
        areas.setdefault(key, {"id": row["Area"], "name": row["AreaName"], "type": row["AreaType"]})
        if row["OccCode"] == "000000":
            areas[key]["all_occ"] = row
    missing_total = [k for k, v in areas.items() if "all_occ" not in v]
    if missing_total:
        raise SystemExit(f"areas without all-occupation row: {missing_total}")
    for area in areas.values():
        area["employment"] = num(area["all_occ"]["EmpCount"])

    def system_of(area: dict) -> str:
        if area["type"] == "01":
            return "state"
        if area["type"] == "15":
            return "lwda"
        if area["id"].startswith("S"):
            return "msa_va_part"
        return "msa"

    def is_partition(area: dict) -> bool:
        # Full cross-state MSAs (numeric id with a VA-Part sibling) are
        # non-partition records; VA-Parts, VA-only MSAs, nonmetro partition.
        if area["type"] != "31":
            return area["type"] == "50"
        if area["id"].startswith("S"):
            return True
        return ("31", "S" + area["id"][1:]) not in areas

    area_rows = []
    for area in sorted(areas.values(), key=lambda a: (system_of(a), a["id"])):
        total = area["all_occ"]
        area_rows.append(
            {
                "area_system": system_of(area),
                "area_id": area["id"],
                "area_name": area["name"],
                "employment": area["employment"],
                "mean_wage": num(total["MeanWage"]),
                "median_wage": num(total["MedianWage"]),
                "p25_wage": num(total["Percentile25Wage"]),
                "p75_wage": num(total["Percentile75Wage"]),
                "va_part": 1 if system_of(area) == "msa_va_part" else 0,
                "partition": 1 if is_partition(area) else 0,
            }
        )

    lwda_areas = sorted((a for a in areas.values() if a["type"] == "15"), key=lambda a: a["id"])
    msa_areas = sorted(
        (a for a in areas.values() if a["type"] in ("31", "50")), key=lambda a: a["id"]
    )
    if len(lwda_areas) != 14:
        raise SystemExit(f"expected 14 LWDAs, found {len(lwda_areas)}")
    partition_count = sum(1 for a in msa_areas if is_partition(a))
    if partition_count != 15:
        raise SystemExit(f"expected 15-area MSA/nonmetro partition, found {partition_count}")

    # Occupations: major + detailed (minor groups and total excluded).
    titles: dict[str, str] = {}
    cells: dict[str, dict[tuple[str, str], dict]] = {}
    for row in rows:
        code = row["OccCode"]
        if code == "000000" or is_minor(code):
            continue
        titles.setdefault(code, row["OccCodeTitle"])
        cells.setdefault(code, {})[(row["AreaType"], row["Area"])] = row

    high_demand, hd_info = load_high_demand(cache_dir, offline)

    # Preserve projection enrichment from a previous projections run.
    out_json = REPO / "data" / "oews_occupations.json"
    preserved = load_preserved_projection_fields(out_json)

    occupations = []
    suppressed_cells = 0
    for code in sorted(titles):
        cell_map = cells[code]
        state_row = cell_map.get(("01", "000000"))
        if state_row is None:
            state = {
                "emp": None,
                "median": None,
                "p25": None,
                "p75": None,
                "mean": None,
                "entry": None,
                "experienced": None,
                "share_pct": None,
                "status": "absent",
            }
        else:
            state = entry_for(state_row, areas[("01", "000000")]["employment"])
            wage_suppressed = state_row["SuppressWage"] == "1"
            state["mean"] = None if wage_suppressed else num(state_row["MeanWage"])
            state["entry"] = None if wage_suppressed else num(state_row["EntryWage"])
            state["experienced"] = None if wage_suppressed else num(state_row["ExperiencedWage"])
            # Contract field order: emp, median, p25, p75, mean, entry, ...
            state = {
                "emp": state["emp"],
                "median": state["median"],
                "p25": state["p25"],
                "p75": state["p75"],
                "mean": state["mean"],
                "entry": state["entry"],
                "experienced": state["experienced"],
                "share_pct": state["share_pct"],
                "status": state["status"],
            }
        lwda: dict[str, dict] = {}
        for area in lwda_areas:
            row = cell_map.get(("15", area["id"]))
            if row is not None:
                lwda[area["id"]] = entry_for(row, area["employment"])
        msa: dict[str, dict] = {}
        for area in msa_areas:
            row = cell_map.get((area["type"], area["id"]))
            if row is not None:
                msa[area["id"]] = entry_for(row, area["employment"])
        suppressed_cells += sum(
            1 for cell in list(lwda.values()) + list(msa.values()) if cell["status"] == "suppressed"
        )
        prior = preserved.get(soc(code), {})
        occupations.append(
            {
                "code": soc(code),
                "title": titles[code],
                "major_code": soc(code[:2] + "0000"),
                "level": "major" if is_major(code) else "detailed",
                "state": state,
                "lwda": lwda,
                "msa": msa,
                "proj_state_pct": prior.get("proj_state_pct"),
                "proj_lwda_pct": prior.get("proj_lwda_pct") or {},
                "openings_note": prior.get("openings_note"),
                "high_demand": soc(code) in high_demand,
            }
        )

    matched_hd = sum(1 for occ in occupations if occ["high_demand"])
    hd_info["matched_occupations"] = matched_hd
    hd_info["unmatched_codes"] = sorted(high_demand - {occ["code"] for occ in occupations})

    payload = {
        "meta": {
            "vintage": "May 2025 OEWS (IOWage-2025-00, annual, Total All Industries)",
            "source": IOWAGE_URL,
            "notes": (
                "LWDA figures are LEWIS-modeled, not BLS-validated. "
                "Entry wage = mean of bottom third, experienced = mean of "
                "top two-thirds (LEWIS constructs, state level here). "
                "A missing area entry means not published (absent), never "
                "zero. status=suppressed keeps the published half of the "
                "cell and nulls the suppressed half. share_pct is percent "
                "of the area's all-occupation employment. Occupation "
                "titles are truncated at 50 characters upstream. "
                "proj_* and openings_note are filled by "
                "tools/projections_data.py (LT 2022-2032). high_demand is "
                "the Virginia 2024 High Demand Occupations list."
            ),
        },
        "areas": {
            "lwda": [{"id": a["id"], "name": a["name"]} for a in lwda_areas],
            "msa": [
                {
                    "id": a["id"],
                    "name": a["name"],
                    "va_part": system_of(a) == "msa_va_part",
                    "partition": is_partition(a),
                }
                for a in msa_areas
            ],
        },
        "occupations": occupations,
    }

    data_dir = REPO / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    with (data_dir / "oews_areas.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(area_rows[0]))
        writer.writeheader()
        writer.writerows(area_rows)
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    out_json.write_text(text + "\n", encoding="utf-8")

    fragment_path = data_dir / "metadata_fragments" / "oews_projections.json"
    fragment_path.parent.mkdir(parents=True, exist_ok=True)
    fragment = {}
    if fragment_path.exists():
        try:
            fragment = json.loads(fragment_path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise SystemExit(
                f"metadata fragment {fragment_path} is corrupt ({exc}); "
                "refusing to overwrite the projections provenance in it"
            ) from exc
    state_total = areas[("01", "000000")]["all_occ"]
    fragment["oews"] = {
        "name": "Virginia Works IOWage (May 2025 OEWS extract)",
        "url": IOWAGE_URL,
        "vintage": "May 2025",
        "retrieved_at": date.today().isoformat(),
        "upstream_bytes": iowage.stat().st_size,
        "upstream_sha256": sha256_of(iowage),
        "extract_files": ["data/oews_areas.csv", "data/oews_occupations.json"],
        "extract_rows": {
            "oews_areas.csv": len(area_rows),
            "oews_occupations.json_occupations": len(occupations),
            "oews_occupations.json_bytes": len(text.encode("utf-8")) + 1,
            "kept_source_rows": len(rows),
            "suppressed_area_cells": suppressed_cells,
        },
        "license": (
            "BLS OEWS public domain; Virginia Works LEWIS-modeled sub-state "
            "extensions license not specified - attribution + source link"
        ),
        "notes": (
            "Annual rows, Total All Industries, area types state/LWDA/MSA/"
            "nonmetro only; PDC and VCCS omitted per spec D3. 15-area "
            "partition = 7 VA-only MSAs + 4 VA-Parts + 4 nonmetro; full "
            "cross-state MSAs kept with partition=0. Minor occupation "
            "groups excluded from the explorer payload. Titles truncated "
            "at 50 chars upstream."
        ),
        "checker_baseline": {
            "file_name": IOWAGE_NAME,
            "state_employment": num(state_total["EmpCount"]),
            "state_median_wage": num(state_total["MedianWage"]),
            "state_mean_wage": num(state_total["MeanWage"]),
            "lwda_count": len(lwda_areas),
            "msa_partition_count": partition_count,
            "occupation_count": len(occupations),
        },
    }
    fragment["high_demand"] = hd_info
    fragment_path.write_text(json.dumps(fragment, indent=2) + "\n", encoding="utf-8")

    return {
        "areas": len(area_rows),
        "occupations": len(occupations),
        "json_bytes": len(text.encode("utf-8")) + 1,
        "high_demand_matched": matched_hd,
        "suppressed_cells": suppressed_cells,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--offline", action="store_true", help="cache/scratch only")
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=REPO / ".cache" / "raw",
        help="raw-cache root (default <repo>/.cache/raw)",
    )
    args = parser.parse_args(argv)
    result = build(args.cache_dir, args.offline)
    print(
        "oews: {areas} area rows, {occupations} occupations, "
        "json {json_bytes} bytes, high-demand matched {high_demand_matched}, "
        "suppressed area cells {suppressed_cells}".format(**result)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
