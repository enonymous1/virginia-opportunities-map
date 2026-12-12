#!/usr/bin/env python3
"""EPI 1-adult budget denominator -> data/epi_ratio.csv.

Reuses the make-it sibling's Virginia extract of the EPI Family Budget
Calculator (family_type 1p0c = 1 adult, 0 children). Only the budget
denominator is stored here; the two pay-vs-make-it ratios are computed
in build_data and never blended (audit section 8 labels).

LICENSING: EPI budgets are CC BY-NC-SA 4.0. This file, and any ratio
derived from it, carry that license with attribution; the site stays
non-commercial. Code remains MIT. See data/LICENSE + data/NOTICE.
"""

import argparse
import csv
import datetime
import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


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


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--offline",
        action="store_true",
        help="accepted for pipeline uniformity; no download exists",
    )
    ap.add_argument(
        "--cache-dir",
        type=Path,
        default=REPO / ".cache/raw/epi",
        help="accepted for pipeline uniformity; unused",
    )
    ap.add_argument(
        "--epi-csv",
        type=Path,
        default=REPO.parent / "virginia-make-it-map/data/epi_budgets.csv",
        help="make-it sibling EPI extract",
    )
    args = ap.parse_args(argv)

    if not args.epi_csv.exists():
        raise SystemExit(
            f"EPI extract not found at {args.epi_csv}; the denominator is "
            "reused from the make-it sibling (pass --epi-csv). No download "
            "fallback: the upstream workbook needs a spreadsheet parser "
            "this stdlib-only pipeline deliberately does not carry."
        )
    with open(REPO / "data/localities.csv", newline="", encoding="utf-8") as fh:
        localities = list(csv.DictReader(fh))
    wanted = {r["fips"] for r in localities}

    budgets = {}
    with open(args.epi_csv, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["family_type"] == "1p0c":
                budgets[row["fips"]] = int(row["total"])
    if set(budgets) != wanted:
        raise SystemExit(
            f"EPI 1p0c joined {len(budgets)}/133; "
            f"missing {sorted(wanted - set(budgets))} extra {sorted(set(budgets) - wanted)}"
        )

    out_rows = [{"fips": fips, "epi_budget_1adult": budgets[fips]} for fips in sorted(wanted)]
    out_path = REPO / "data/epi_ratio.csv"
    with open(out_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(out_rows[0]))
        writer.writeheader()
        writer.writerows(out_rows)
    print(f"wrote {out_path} ({len(out_rows)} rows)")

    # Cite the sibling's upstream workbook provenance when available.
    sibling_meta = {}
    meta_path = args.epi_csv.parent / "source_metadata.json"
    if meta_path.exists():
        epi_meta = json.loads(meta_path.read_text(encoding="utf-8")).get("epi", {})
        sibling_meta = {
            k: epi_meta.get(k)
            for k in ("name", "url", "vintage", "upstream_bytes", "upstream_sha256")
        }
    samples = {
        r["fips"]: r["epi_budget_1adult"]
        for r in out_rows
        if r["fips"] in ("51177", "51013", "51185", "51590")
    }
    fragment = {
        "name": "EPI Family Budget Calculator, 1-adult (1p0c) budget per locality",
        "url": sibling_meta.get("url", "https://www.epi.org/resources/budget/"),
        "vintage": sibling_meta.get("vintage", "see make-it source_metadata.json"),
        "retrieved_at": datetime.date.today().isoformat(),
        "upstream_files": [
            {
                "file": relative_label(args.epi_csv),
                "origin": "make-it sibling extract (reused)",
                "bytes": args.epi_csv.stat().st_size,
                "sha256": sha256_of(args.epi_csv),
                "sibling_upstream": sibling_meta,
            }
        ],
        # Workbook bytes/hash, from the sibling provenance; the
        # extract CSV size/hash live under upstream_files. Absent
        # sibling provenance leaves these out, and the checker
        # then reports the missing baseline actionably.
        **(
            {
                "upstream_bytes": sibling_meta["upstream_bytes"],
                "upstream_sha256": sibling_meta["upstream_sha256"],
            }
            if sibling_meta.get("upstream_bytes") and sibling_meta.get("upstream_sha256")
            else {}
        ),
        "extract_files": ["data/epi_ratio.csv"],
        "extract_rows": len(out_rows),
        "license": (
            "CC BY-NC-SA 4.0 (https://creativecommons.org/licenses/by-nc-sa/4.0/); "
            "attribution: Economic Policy Institute, Family Budget Calculator. "
            "Non-commercial use only; this file and ratios derived from it "
            "must not be relicensed under MIT."
        ),
        "notes": (
            "Denominator only; ratios computed in build_data with the "
            "two audit-section-8 labels, never blended. 1-adult budget "
            "is a household-cost denominator, not a wage standard. "
            "upstream_bytes/upstream_sha256 describe the EPI workbook "
            "itself; the sibling extract CSV size/hash are under "
            "upstream_files."
        ),
        "checker_baseline": {
            "rows": len(out_rows),
            "samples": samples,
            **(
                {
                    "upstream_bytes": sibling_meta["upstream_bytes"],
                    "upstream_sha256": sibling_meta["upstream_sha256"],
                }
                if sibling_meta.get("upstream_bytes") and sibling_meta.get("upstream_sha256")
                else {}
            ),
        },
    }
    frag_path = REPO / "data/metadata_fragments/residence.json"
    frag_path.parent.mkdir(parents=True, exist_ok=True)
    merged = {}
    if frag_path.exists():
        merged = json.loads(frag_path.read_text(encoding="utf-8"))
    merged["epi"] = fragment
    frag_path.write_text(json.dumps(merged, indent=1) + "\n", encoding="utf-8")
    print("samples:", json.dumps(samples))
    return 0


if __name__ == "__main__":
    sys.exit(main())
