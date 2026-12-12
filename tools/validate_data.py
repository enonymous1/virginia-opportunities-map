"""Build-failing data guards (spec section 9, audit-corrected).

Scope, honestly: these guards check the canonical data files'
shape and joins, the generated payload's counts, license-file
presence, EPI ratio-field placement, and absolute home-directory
paths in tracked text. They do not re-derive every derived field
(that is tests/test_data.py + build_data --check), do not verify
upstream provenance hashes (the ingest tools and checker do), and
do not check the page itself (tools/check_site.py does).

Corrections from the audit spec text, verified at build:
- BEA has 105 areas (82 standalone + 23 combined covering 51
  localities), not 106/24 -- the audit counted the state row.
- LAUS rate band is [0, 40]: Bath County hit 30.2% in Apr 2020.
- Projections period 32 already uses the merged 14-LWDA scheme.

Usage (single line, PowerShell-safe):
    python tools/validate_data.py
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

LAYER_FILES = [
    "qcew_locality.csv",
    "qcew_quarterly.csv",
    "acs_residents.csv",
    "commute_locality.csv",
    "cbp_locality.csv",
    "epi_ratio.csv",
    "crosswalk_lwda.csv",
    "crosswalk_msa.csv",
    "crosswalk_bea.csv",
]


def read_csv(name: str) -> list[dict]:
    with (DATA / name).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


TEXT_SUFFIXES = {
    ".py",
    ".md",
    ".json",
    ".csv",
    ".html",
    ".css",
    ".js",
    ".yml",
    ".yaml",
    ".txt",
    ".toml",
    ".svg",
}
TEXT_NAMES = {"LICENSE", "NOTICE", ".gitignore"}


def tracked_text_files(root: Path) -> list[Path]:
    """Tracked text files via git when available; a bounded walk
    (no _site/.cache/.git) otherwise, so the guard also runs in
    an extracted zip without a .git directory."""
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        names = result.stdout.splitlines() if result.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        names = []
    if names:
        return [
            root / name
            for name in names
            if (root / name).is_file()
            and (Path(name).suffix in TEXT_SUFFIXES or Path(name).name in TEXT_NAMES)
        ]
    skip = {"_site", ".git", ".cache", "__pycache__", ".pytest_cache", ".ruff_cache"}
    return [
        path
        for path in sorted(root.rglob("*"))
        if path.is_file()
        and not skip.intersection(path.relative_to(root).parts)
        and (path.suffix in TEXT_SUFFIXES or path.name in TEXT_NAMES)
    ]


def validate(root: Path = ROOT) -> list[str]:
    global DATA
    DATA = root / "data"
    errors: list[str] = []
    localities = read_csv("localities.csv")
    fips_set = {row["fips"] for row in localities}
    if len(localities) != 133 or len(fips_set) != 133:
        errors.append(
            f"localities.csv: {len(localities)} rows, {len(fips_set)} unique FIPS (want 133/133)"
        )

    # Guard 1: every 133-layer joins exactly.
    for name in LAYER_FILES:
        rows = read_csv(name)
        got = {row["fips"] for row in rows}
        if got != fips_set or len(rows) != 133:
            errors.append(
                f"{name}: {len(rows)} rows; missing "
                f"{sorted(fips_set - got)[:5]} extra {sorted(got - fips_set)[:5]}"
            )

    # Guard 2: crosswalks partition; BEA members sum to 133 over 105 areas.
    lwda = read_csv("crosswalk_lwda.csv")
    if len({r["lwda_id"] for r in lwda}) != 14:
        errors.append("crosswalk_lwda: not 14 LWDAs")
    msa = read_csv("crosswalk_msa.csv")
    partition_ids = {("S" + r["msa_id"][1:]) if r["va_part"] == "1" else r["msa_id"] for r in msa}
    if len(partition_ids) != 15:
        errors.append(f"crosswalk_msa: {len(partition_ids)} partition areas (want 15)")
    bea = read_csv("bea_areas.csv")
    if len(bea) != 105:
        errors.append(f"bea_areas: {len(bea)} areas (want 105)")
    if sum(int(r["member_count"]) for r in bea) != 133:
        errors.append("bea_areas: member counts do not sum to 133")
    proj_x = read_csv("crosswalk_projections_lwda.csv")
    if len(proj_x) != 14 or {r["proj_lwda_id"] for r in proj_x} != {r["lwda_id"] for r in proj_x}:
        errors.append("crosswalk_projections_lwda: not a 14-area 1:1 mapping")

    # Guard 3: QCEW suppression baseline + ownership shares + state sum.
    sectors = read_csv("qcew_sectors.csv")
    suppressed = sum(1 for r in sectors if r["suppressed"] == "1")
    if not (900 <= suppressed <= 1100):
        errors.append(
            f"qcew_sectors: {suppressed} suppressed cells "
            "(audit baseline 986/2551; drift beyond tolerance)"
        )
    for row in sectors:
        if row["suppressed"] == "1" and (row["employment"] or row["avg_weekly_wage"]):
            errors.append(
                f"qcew_sectors {row['fips']}/{row['sector_code']}: suppressed cell carries values"
            )
            break
    qcew = read_csv("qcew_locality.csv")
    for row in qcew:
        total_share = sum(
            float(row[k]) for k in ("federal_share", "state_share", "local_share", "private_share")
        )
        if abs(total_share - 100) > 0.2:
            errors.append(f"qcew_locality {row['fips']}: ownership shares sum {total_share:.2f}")
            break
    history = read_csv("qcew_history.csv")
    state_emp = next(
        int(r["employment"]) for r in history if r["fips"] == "51000" and r["year"] == "2025"
    )
    locality_emp = sum(int(r["employment"]) for r in qcew)
    if not (0 < state_emp - locality_emp < 400_000):
        errors.append(
            "qcew: state/locality employment gap outside unknown-county (51999) expectation"
        )

    # Guard 4: LAUS completeness, Oct 2025 hole, preliminary latest only.
    laus = read_csv("laus_monthly.csv")
    missing = [r for r in laus if r["missing"] == "1"]
    if len(missing) != 133 or {r["year"] + r["month"] for r in missing} != {"202510"}:
        errors.append(f"laus: {len(missing)} missing rows (want 133, Oct 2025)")
    prelim = [r for r in laus if r["preliminary"] == "1"]
    if len(prelim) != 133 or len({(r["year"], r["month"]) for r in prelim}) != 1:
        errors.append("laus: preliminary flag is not exactly the latest month")
    for row in laus:
        if row["missing"] == "1":
            continue
        rate = float(row["rate"])
        if not (0 <= rate <= 40):
            errors.append(
                f"laus {row['fips']} {row['year']}-{row['month']}: rate {rate} outside [0,40]"
            )
            break
        if abs(int(row["labor_force"]) - int(row["employed"]) - int(row["unemployed"])) > 2:
            errors.append(f"laus {row['fips']}: LF != employed + unemployed")
            break

    # Guard 5: OEWS areas + occupations suppression states preserved.
    oews = read_csv("oews_areas.csv")
    systems = {}
    for row in oews:
        systems[row["area_system"]] = systems.get(row["area_system"], 0) + 1
    if systems.get("lwda") != 14 or systems.get("state") != 1:
        errors.append(f"oews_areas: system counts {systems}")
    occ = json.loads((DATA / "oews_occupations.json").read_text(encoding="utf-8"))
    if len(occ["occupations"]) < 700:
        errors.append(f"oews_occupations: {len(occ['occupations'])} occupations")
    sd = next((o for o in occ["occupations"] if o["code"] == "15-1252"), None)
    if not sd or sd["state"]["median"] != 136460:
        errors.append("oews_occupations: Software Developers state median drift")

    # Guard 6: projections openings identity + totals present.
    openings = read_csv("projections_openings.csv")
    for row in openings:
        if row["suppressed"] == "1":
            continue
        if (
            abs(
                float(row["replacements"])
                + float(row["growth_openings"])
                - float(row["total_openings"])
            )
            > 1
        ):
            errors.append(
                f"projections_openings {row['proj_lwda_id']}/"
                f"{row['occupation_code']}: openings identity fails"
            )
            break
    totals = [r for r in openings if r["occupation_code"] == "00-0000"]
    if len(totals) != 14:
        errors.append(f"projections_openings: {len(totals)} LWDA totals (want 14)")

    # Guard 7: ACS MOEs present/positive, sanity bands.
    for row in read_csv("acs_residents.csv"):
        for column in ("median_earnings_moe", "hh_income_moe"):
            if not row[column] or float(row[column]) <= 0:
                errors.append(f"acs {row['fips']}: {column} missing/non-positive")
                break
        # Band is wide: Lexington City median earnings is a
        # small-sample ACS estimate with ~49% relative MOE.
        if not (10_000 <= float(row["median_earnings"]) <= 160_000):
            errors.append(f"acs {row['fips']}: median earnings out of band")
            break

    # Guard 8: LODES destination shares bounded; commute sanity.
    for row in read_csv("commute_locality.csv"):
        if not (0 <= float(row["in_locality_share"]) <= 100):
            errors.append(f"commute {row['fips']}: in-locality share out of range")
            break
    dest_share: dict[tuple, float] = {}
    for row in read_csv("commute_destinations.csv"):
        key = (row["fips"], row["direction"])
        dest_share[key] = dest_share.get(key, 0) + float(row["share_pct"])
    over = [k for k, v in dest_share.items() if v > 100.5]
    if over:
        errors.append(f"commute_destinations: shares exceed 100 for {over[:3]}")

    # Guard 9: BEA combined names generated from members (spot check).
    bea_x = {r["fips"]: r for r in read_csv("crosswalk_bea.csv")}
    if (
        "Spotsylvania" not in bea_x["51177"]["bea_name"]
        or "Fredericksburg" not in bea_x["51177"]["bea_name"]
    ):
        errors.append("crosswalk_bea: Spotsylvania combined-area name wrong")

    # Guard 11: license files + attribution.
    for name in ("LICENSE", "NOTICE", "source_metadata.json"):
        if not (DATA / name).exists():
            errors.append(f"missing data/{name}")
    if (DATA / "LICENSE").exists() and "CC BY-NC-SA" not in (DATA / "LICENSE").read_text(
        encoding="utf-8"
    ):
        errors.append("data/LICENSE: missing CC BY-NC-SA statement")

    # Guard: no absolute home-directory paths in tracked text.
    # Companion-repo references are relative (../virginia-...);
    # a leaked local path is both a privacy slip and a broken
    # provenance pointer for every other reader. Patterns are
    # built dynamically so this file does not flag itself.
    home_patterns = ["/" + "home" + "/", "C:" + chr(92) + "Users" + chr(92)]
    for path in tracked_text_files(root):
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern in home_patterns:
            if pattern in text:
                errors.append(
                    f"{path.relative_to(root)}: absolute home-directory "
                    f"path ({pattern}...) in tracked text; use a "
                    "companion-repo-relative path"
                )
                break

    # Guard: EPI-derived ratio/budget fields live only in the
    # flagged files (CC BY-NC-SA fields must not leak into the
    # public-domain/MIT-shaped extracts unlabelled).
    ratio_tokens = ("epi_budget", "ratio_qcew", "ratio_oews", "pay_ratio")
    ratio_allowed = {
        "data/epi_ratio.csv",
        "data/site_data.json",
        "data/source_metadata.json",
        "data/metadata_fragments/residence.json",
    }
    data_dir = root / "data"
    if data_dir.is_dir():
        for path in sorted(data_dir.rglob("*")):
            if not path.is_file() or path.suffix not in (".csv", ".json"):
                continue
            relative = path.relative_to(root).as_posix()
            if relative in ratio_allowed:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for token in ratio_tokens:
                if token in text:
                    errors.append(
                        f"{relative}: EPI ratio field {token!r} outside "
                        "the flagged CC BY-NC-SA files"
                    )
                    break

    # Site payload shape (when built).
    site_path = DATA / "site_data.json"
    if site_path.exists():
        site = json.loads(site_path.read_text(encoding="utf-8"))
        if len(site["localities"]) != 133 or len(site["metrics"]) != 14:
            errors.append("site_data: locality/metric count wrong")
        if len(site["areas"]["lwda"]) != 14 or len(site["areas"]["msa"]) != 15:
            errors.append("site_data: area counts wrong")
    return errors


def main() -> int:
    errors = validate()
    for error in errors:
        print(f"validate_data: ERROR {error}", file=sys.stderr)
    if errors:
        print(f"validate_data: {len(errors)} error(s)", file=sys.stderr)
        return 1
    print("validate_data: all guards passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
