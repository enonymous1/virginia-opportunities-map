#!/usr/bin/env python3
"""Build locality -> LWDA / MSA-nonmetro crosswalks (canonical CSVs).

Membership sources (rebuilt 2026-12-11; the Virginia Works
OEWS_Delineation.xlsx is stale -- extinct Bedford City, pre-2023 CBSA
definitions, typos -- and is used only as a draft cross-check):

- Locality -> CBSA and -> workforce area: Census LEHD LODES8 Virginia
  crosswalk (va_xwalk.csv.gz), fields ``cbsa``/``cbsaname`` and
  ``stwib``/``stwibname``. The xwalk carries the current (2023 OMB)
  CBSA delineation: Spotsylvania/Stafford/Fredericksburg are in the
  Washington MSA; Caroline and Buckingham are nonmetropolitan;
  Danville/Martinsville/Bluefield/Lake of the Woods are micropolitan
  and therefore fall in BLS OEWS nonmetropolitan areas.
- Area names/IDs: Virginia Works IOWage-2025-00.csv area list
  (14 LWDAs, 11 MSAs + VA-Part variants, 4 nonmetro areas). IDs in the
  CSVs are the IOWage ``Area`` codes so OEWS extracts join directly:
  LWDA ``000441``..``000457``, MSA ``0`` + CBSA code (``047900``),
  nonmetro ``000001``..``000004``.
- Nonmetropolitan membership: BLS OEWS metropolitan/nonmetropolitan
  area definitions (bls.gov/oes/current/msa_def.htm, May 2024
  definitions page read 2026-12-11; names match IOWage 2025). The
  four lists below are asserted to be exactly the complement of the
  11 metro CBSAs in the LODES xwalk, so a delineation change fails
  loud instead of silently mis-assigning a locality.
- LWDA scheme: LODES ``stwib`` is the old 15-area scheme. OEWS 2025
  uses 14: Greater Peninsula (XIV) + Hampton Roads (XVI) merged into
  Hampton Roads (LWDA XIV); Crater renumbered XV -> V and West
  Piedmont XVII -> X, boundaries unchanged. Projections period 32
  (LT 2022-2032) already uses the merged 14-area scheme too (verified
  in iomatrix: no 000454; the separate Greater Peninsula profile PDF
  in the library is stale period 30 and is excluded);
  crosswalk_projections_lwda.csv records the 1:1 id mapping.
- Region column on data/localities.csv: copied from the sibling
  virginia-sales-tax-map data/rates.csv when that file is present
  (--rates); otherwise an existing region column is preserved.

Ghost-ring county list (GHOST_COUNTIES) also lives here so the QCEW,
LAUS, and boundary tools share one definition. Basis: county
equivalents in DC/MD/WV/NC/TN/KY sharing at least one boundary
segment with a Virginia locality in the Census cartographic boundary
file cb_2025_us_county_500k (tools/build_boundaries.py recomputes
adjacency from that file and asserts it equals this list).

Usage:
    python3 tools/crosswalks.py [--offline] [--cache-dir DIR]
        [--rates PATH]

Raw downloads go to .cache/raw/<source>/ (never committed). Lookup
order per file: cache, then the 2026-12-11 audit scratch tree, then
download (unless --offline, which fails loud when absent).
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA = REPO_ROOT / "data"
FRAGMENT = DATA / "metadata_fragments" / "qcew_laus.json"
AUDIT_SCRATCH = Path.home() / "workspace" / ".scratch" / "va-opp-audit"
XWALK_URL = "https://lehd.ces.census.gov/data/lodes/LODES8/va/va_xwalk.csv.gz"

# IOWage LWDA id -> (name, [LODES stwib suffixes that compose it]).
LWDA14: dict[str, tuple[str, list[str]]] = {
    "000441": ("Southwest Region (LWDA I)", ["441"]),
    "000442": ("New River/Mt. Rogers Region (LWDA II)", ["442"]),
    "000443": ("Greater Roanoke Region (LWDA III)", ["443"]),
    "000444": ("Shenandoah Valley Region (LWDA IV)", ["444"]),
    "000455": ("Crater Region (LWDA V)", ["455"]),
    "000446": ("Piedmont Region (LWDA VI)", ["446"]),
    "000447": ("Central Region (LWDA VII)", ["447"]),
    "000448": ("South Central Region (LWDA VIII)", ["448"]),
    "000449": ("Capital Region (LWDA IX)", ["449"]),
    "000457": ("West Piedmont Region (LWDA X)", ["457"]),
    "000451": ("Northern Region (LWDA XI)", ["451"]),
    "000452": ("Alexandria/Arlington Region (LWDA XII)", ["452"]),
    "000453": ("Bay Consortium Region (LWDA XIII)", ["453"]),
    "000456": ("Hampton Roads (LWDA XIV)", ["454", "456"]),
}
# Old 15-area (projections / LODES stwib) scheme: suffix -> LODES name.
PROJ15: dict[str, str] = {
    "441": "Southwestern Virginia LWIA I",
    "442": "New River/Mt. Rogers LWIA II",
    "443": "Western Virginia LWIA III",
    "444": "Shenandoah Valley LWIA IV",
    "446": "Piedmont Workforce Network LWIA VI",
    "447": "Region 2000/Central VA LWIA VII",
    "448": "South Central LWIA VIII",
    "449": "Capital Region Workforce Partnership LWIA IX",
    "451": "Northern Virginia LWIA XI",
    "452": "Alexandria/Arlington LWIA XII",
    "453": "Bay Consortium LWIA XIII",
    "454": "Greater Peninsula LWIA XIV",
    "455": "Crater Area LWIA XV",
    "456": "Hampton Roads LWIA XVI",
    "457": "West Piedmont LWIA XVII",
}
# Metropolitan CBSAs (IOWage MSA list): CBSA -> (name, va_part).
# va_part=1: cross-state MSA, IOWage also publishes a VA-Part variant.
MSA11: dict[str, tuple[str, int]] = {
    "13980": ("Blacksburg-Christiansburg-Radford, VA", 0),
    "16820": ("Charlottesville, VA", 0),
    "25500": ("Harrisonburg, VA", 0),
    "28700": ("Kingsport-Bristol, TN-VA", 1),
    "31340": ("Lynchburg, VA", 0),
    "40060": ("Richmond, VA", 0),
    "40220": ("Roanoke, VA", 0),
    "44420": ("Staunton-Stuarts Draft, VA", 0),
    "47260": ("Virginia Beach-Chesapeake-Norfolk, VA-NC", 1),
    "47900": ("Washington-Arlington-Alexandria, DC-VA-MD-WV", 1),
    "49020": ("Winchester, VA-WV", 1),
}
# BLS OEWS nonmetropolitan areas: IOWage id -> (name, member localities).
NONMETRO: dict[str, tuple[str, list[str]]] = {
    "000003": (
        "Northeast Virginia nonmetropolitan area",
        [
            "Accomack County",
            "Caroline County",
            "Essex County",
            "King George County",
            "Lancaster County",
            "Middlesex County",
            "Northampton County",
            "Northumberland County",
            "Richmond County",
            "Westmoreland County",
        ],
    ),
    "000004": (
        "Northwest Virginia nonmetropolitan area",
        [
            "Alleghany County",
            "Bath County",
            "Buena Vista City",
            "Covington City",
            "Highland County",
            "Lexington City",
            "Louisa County",
            "Madison County",
            "Orange County",
            "Page County",
            "Rockbridge County",
            "Shenandoah County",
        ],
    ),
    "000002": (
        "Southside Virginia nonmetropolitan area",
        [
            "Brunswick County",
            "Buckingham County",
            "Charlotte County",
            "Cumberland County",
            "Danville City",
            "Emporia City",
            "Franklin City",
            "Greensville County",
            "Halifax County",
            "Lunenburg County",
            "Mecklenburg County",
            "Nottoway County",
            "Pittsylvania County",
            "Prince Edward County",
            "Southampton County",
        ],
    ),
    "000001": (
        "Southwest Virginia nonmetropolitan area",
        [
            "Bland County",
            "Buchanan County",
            "Carroll County",
            "Dickenson County",
            "Galax City",
            "Grayson County",
            "Henry County",
            "Lee County",
            "Martinsville City",
            "Norton City",
            "Patrick County",
            "Russell County",
            "Smyth County",
            "Tazewell County",
            "Wise County",
            "Wythe County",
        ],
    ),
}
# Expected member counts; a delineation change must fail loud here.
EXPECTED_LWDA_COUNTS = {
    "000441": 8,
    "000442": 13,
    "000443": 8,
    "000444": 16,
    "000455": 9,
    "000446": 11,
    "000447": 4,
    "000448": 11,
    "000449": 8,
    "000457": 5,
    "000451": 7,
    "000452": 2,
    "000453": 16,
    "000456": 15,
}
EXPECTED_MSA_COUNTS = {
    "013980": 5,
    "016820": 5,
    "025500": 2,
    "028700": 3,
    "031340": 5,
    "040060": 17,
    "040220": 6,
    "044420": 3,
    "047260": 15,
    "047900": 17,
    "049020": 2,
    "000003": 10,
    "000004": 12,
    "000002": 15,
    "000001": 16,
}

# Ghost ring: (fips, name, state) bordering Virginia; see module docstring.
GHOST_COUNTIES: list[tuple[str, str, str]] = [
    ("11001", "District of Columbia", "DC"),
    ("21013", "Bell County", "KY"),
    ("21095", "Harlan County", "KY"),
    ("21133", "Letcher County", "KY"),
    ("21195", "Pike County", "KY"),
    ("24017", "Charles County", "MD"),
    ("24021", "Frederick County", "MD"),
    ("24031", "Montgomery County", "MD"),
    ("24033", "Prince George's County", "MD"),
    ("24039", "Somerset County", "MD"),
    ("24043", "Washington County", "MD"),
    ("24047", "Worcester County", "MD"),
    ("37005", "Alleghany County", "NC"),
    ("37009", "Ashe County", "NC"),
    ("37029", "Camden County", "NC"),
    ("37033", "Caswell County", "NC"),
    ("37053", "Currituck County", "NC"),
    ("37073", "Gates County", "NC"),
    ("37077", "Granville County", "NC"),
    ("37091", "Hertford County", "NC"),
    ("37131", "Northampton County", "NC"),
    ("37145", "Person County", "NC"),
    ("37157", "Rockingham County", "NC"),
    ("37169", "Stokes County", "NC"),
    ("37171", "Surry County", "NC"),
    ("37181", "Vance County", "NC"),
    ("37185", "Warren County", "NC"),
    ("47025", "Claiborne County", "TN"),
    ("47067", "Hancock County", "TN"),
    ("47073", "Hawkins County", "TN"),
    ("47091", "Johnson County", "TN"),
    ("47163", "Sullivan County", "TN"),
    ("54003", "Berkeley County", "WV"),
    ("54025", "Greenbrier County", "WV"),
    ("54027", "Hampshire County", "WV"),
    ("54031", "Hardy County", "WV"),
    ("54037", "Jefferson County", "WV"),
    ("54047", "McDowell County", "WV"),
    ("54055", "Mercer County", "WV"),
    ("54059", "Mingo County", "WV"),
    ("54063", "Monroe County", "WV"),
    ("54065", "Morgan County", "WV"),
    ("54071", "Pendleton County", "WV"),
    ("54075", "Pocahontas County", "WV"),
    ("54089", "Summers County", "WV"),
]
GHOST_BASIS = (
    "shares a boundary segment with a Virginia locality in Census "
    "cb_2025_us_county_500k cartographic boundary file"
)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve(
    cache_dir: Path,
    source: str,
    filename: str,
    audit_candidates: list[Path],
    url: str | None,
    offline: bool,
) -> Path:
    """Cache -> audit scratch -> download; fail loud when offline/absent."""
    cached = cache_dir / source / filename
    if cached.exists():
        return cached
    for candidate in audit_candidates:
        if candidate.exists():
            return candidate
    if offline or url is None:
        raise SystemExit(
            f"missing {filename}: not in {cached} or audit scratch and "
            f"{'--offline set' if offline else 'no download URL known'}"
        )
    cached.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "virginia-opportunities-map"})
    with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310
        payload = response.read()
    cached.write_bytes(payload)
    return cached


def update_fragment(key: str, entry: dict) -> None:
    FRAGMENT.parent.mkdir(parents=True, exist_ok=True)
    fragment = {}
    if FRAGMENT.exists():
        fragment = json.loads(FRAGMENT.read_text(encoding="utf-8"))
    fragment.setdefault("sources", {})[key] = entry
    FRAGMENT.write_text(json.dumps(fragment, indent=2) + "\n", encoding="utf-8")


def read_localities() -> list[dict[str, str]]:
    with (DATA / "localities.csv").open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {path.relative_to(REPO_ROOT)}: {len(rows)} rows")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--offline", action="store_true", help="cache/audit only")
    parser.add_argument("--cache-dir", type=Path, default=REPO_ROOT / ".cache" / "raw")
    parser.add_argument(
        "--rates",
        type=Path,
        default=REPO_ROOT.parent / "virginia-sales-tax-map" / "data" / "rates.csv",
        help="sibling tax-map rates.csv for the region column",
    )
    args = parser.parse_args(argv)

    localities = read_localities()
    if len(localities) != 133:
        raise SystemExit(f"localities.csv has {len(localities)} rows, expected 133")
    by_fips = {row["fips"]: row for row in localities}
    by_name = {row["locality"]: row for row in localities}

    xwalk_path = resolve(
        args.cache_dir,
        "lodes",
        "va_xwalk.csv.gz",
        [AUDIT_SCRATCH / "acs-lodes-bea" / "va_xwalk.csv.gz"],
        XWALK_URL,
        args.offline,
    )
    # Per-county CBSA + workforce area from the block-level xwalk.
    county: dict[str, tuple[str, str]] = {}
    with gzip.open(xwalk_path, "rt", newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            fips = row["cty"]
            pair = (row["cbsa"], row["stwib"])
            if county.setdefault(fips, pair) != pair:
                raise SystemExit(f"xwalk assigns {fips} to two areas: {county[fips]} {pair}")
    if set(county) != set(by_fips):
        raise SystemExit(
            f"xwalk counties != localities: extra={sorted(set(county) - set(by_fips))} "
            f"missing={sorted(set(by_fips) - set(county))}"
        )

    stwib_to_lwda = {
        suffix: lwda_id for lwda_id, (_name, suffixes) in LWDA14.items() for suffix in suffixes
    }
    nonmetro_by_fips: dict[str, str] = {}
    for area_id, (_name, members) in NONMETRO.items():
        for name in members:
            if name not in by_name:
                raise SystemExit(f"nonmetro member {name!r} not in localities.csv")
            nonmetro_by_fips[by_name[name]["fips"]] = area_id

    lwda_rows, msa_rows = [], []
    lwda_counts: dict[str, int] = {}
    msa_counts: dict[str, int] = {}
    for loc in localities:
        fips, slug = loc["fips"], loc["slug"]
        cbsa, stwib = county[fips]
        suffix = stwib[-3:]
        if suffix not in stwib_to_lwda:
            raise SystemExit(f"unknown stwib {stwib} for {fips}")
        lwda_id = stwib_to_lwda[suffix]
        lwda_counts[lwda_id] = lwda_counts.get(lwda_id, 0) + 1
        lwda_rows.append(
            {"fips": fips, "slug": slug, "lwda_id": lwda_id, "lwda_name": LWDA14[lwda_id][0]}
        )
        if cbsa in MSA11:
            name, va_part = MSA11[cbsa]
            msa_id = "0" + cbsa
            if fips in nonmetro_by_fips:
                raise SystemExit(f"{fips} in both metro {cbsa} and nonmetro list")
        else:
            # Micropolitan (14140/19260/29470/32300) or 99999 non-CBSA:
            # BLS OEWS places these in a nonmetropolitan balance area.
            if fips not in nonmetro_by_fips:
                raise SystemExit(f"{fips} cbsa={cbsa} not in any nonmetro list")
            msa_id = nonmetro_by_fips[fips]
            name, va_part = NONMETRO[msa_id][0], 0
        msa_counts[msa_id] = msa_counts.get(msa_id, 0) + 1
        msa_rows.append(
            {"fips": fips, "slug": slug, "msa_id": msa_id, "msa_name": name, "va_part": va_part}
        )
    if lwda_counts != EXPECTED_LWDA_COUNTS:
        raise SystemExit(f"LWDA counts drifted: {lwda_counts} != {EXPECTED_LWDA_COUNTS}")
    if msa_counts != EXPECTED_MSA_COUNTS:
        raise SystemExit(f"MSA counts drifted: {msa_counts} != {EXPECTED_MSA_COUNTS}")
    # Spot checks named in the spec/audit.
    msa_by_fips = {row["fips"]: row for row in msa_rows}
    spots = {
        "51177": "047900",
        "51179": "047900",
        "51630": "047900",
        "51033": "000003",
        "51029": "000002",
        "51185": "000001",
        "51590": "000002",
        "51013": "047900",
    }
    for fips, expected in spots.items():
        if msa_by_fips[fips]["msa_id"] != expected:
            raise SystemExit(f"spot check {fips}: {msa_by_fips[fips]} != {expected}")

    proj_rows = []
    for suffix in sorted(PROJ15):
        if suffix == "454":
            continue  # merged into 000456 in OEWS and projections period 32
        lwda_id = stwib_to_lwda[suffix]
        if suffix == "456":
            note = (
                "Hampton Roads merged area (former Greater Peninsula XIV + "
                "Hampton Roads XVI) in both the 14-area OEWS scheme and "
                "projections period 32; stale separate Peninsula profile "
                "PDF (period 30) excluded"
            )
        elif suffix == "455":
            note = "renumbered LWDA XV -> V in the 14-area scheme; boundary unchanged"
        elif suffix == "457":
            note = "renumbered LWDA XVII -> X in the 14-area scheme; boundary unchanged"
        else:
            note = "same boundary in old 15-area and current 14-area schemes"
        proj_rows.append(
            {
                "proj_lwda_id": "000" + suffix,
                "proj_lwda_name": PROJ15[suffix],
                "lwda_id": lwda_id,
                "lwda_name": LWDA14[lwda_id][0],
                "note": note,
            }
        )

    write_csv(DATA / "crosswalk_lwda.csv", ["fips", "slug", "lwda_id", "lwda_name"], lwda_rows)
    write_csv(
        DATA / "crosswalk_msa.csv", ["fips", "slug", "msa_id", "msa_name", "va_part"], msa_rows
    )
    write_csv(
        DATA / "crosswalk_projections_lwda.csv",
        ["proj_lwda_id", "proj_lwda_name", "lwda_id", "lwda_name", "note"],
        proj_rows,
    )

    # Region column from the sibling tax map (verbatim values).
    region_source = "preserved existing column"
    if args.rates.exists():
        with args.rates.open(newline="", encoding="utf-8") as handle:
            regions = {row["fips"]: row["region"] for row in csv.DictReader(handle)}
        if set(regions) != set(by_fips):
            raise SystemExit("rates.csv FIPS set != localities FIPS set")
        for loc in localities:
            loc["region"] = regions[loc["fips"]]
        # Companion-repo-relative provenance, never an absolute
        # home-directory path in committed metadata.
        try:
            region_source = (
                "../" + args.rates.resolve().relative_to(REPO_ROOT.parent.resolve()).as_posix()
            )
        except ValueError:
            region_source = args.rates.name
    elif not all(loc.get("region") for loc in localities):
        raise SystemExit(f"no rates file at {args.rates} and no existing region column")
    write_csv(
        DATA / "localities.csv",
        ["fips", "locality", "locality_type", "slug", "region"],
        [
            {key: loc[key] for key in ["fips", "locality", "locality_type", "slug", "region"]}
            for loc in localities
        ],
    )

    update_fragment(
        "crosswalks",
        {
            "name": "Locality -> LWDA / MSA-nonmetro crosswalks",
            "url": XWALK_URL,
            "vintage": "LODES8 va_xwalk (2023 OMB CBSA delineation); IOWage 2025 area names",
            "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "upstream_bytes": xwalk_path.stat().st_size,
            "upstream_sha256": sha256_of(xwalk_path),
            "extract_files": [
                "data/crosswalk_lwda.csv",
                "data/crosswalk_msa.csv",
                "data/crosswalk_projections_lwda.csv",
                "data/localities.csv (region)",
            ],
            "extract_rows": {
                "lwda": len(lwda_rows),
                "msa": len(msa_rows),
                "projections_map": len(proj_rows),
            },
            "license": "Census LEHD / BLS public domain; Virginia Works area names attributed",
            "notes": (
                "Membership: LODES xwalk cbsa + stwib per county. Names/IDs: IOWage-2025-00 "
                "area list (lwda_id/msa_id are IOWage Area codes). Nonmetro membership: BLS "
                "OEWS area definitions (bls.gov/oes/current/msa_def.htm), asserted equal to "
                "the complement of the 11 metro CBSAs. Micropolitan counties (Bluefield/"
                "Danville/Lake of the Woods/Martinsville CBSAs) sit in nonmetro areas per "
                "BLS OEWS practice. OEWS_Delineation.xlsx NOT used (stale: Bedford City, "
                "pre-2023 CBSAs incl. Buckingham/Caroline/Mathews in metros, typos). "
                f"Region column source: {region_source}."
            ),
            "checker_baseline": {
                "lwda_areas": 14,
                "msa_areas": 15,
                "localities": 133,
                "lwda_counts": EXPECTED_LWDA_COUNTS,
                "msa_counts": EXPECTED_MSA_COUNTS,
                "ghost_counties": len(GHOST_COUNTIES),
            },
        },
    )
    print("Crosswalks partition 133 localities into 14 LWDAs and 15 MSA/nonmetro areas.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
