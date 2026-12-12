"""Build Virginia Works projections extracts (iomatrix + profile PDFs).

Employment change comes from iomatrix.zip (Virginia Works LMI
Download Center): the inner tab file is ~500 MB, so it is
stream-filtered to occupation totals (matincode=000000) for
Period 32 (LT 2022-2032, state + LWDAs) and Period 47
(ST 2025-2027, state only). Raw files are never committed.
Period 34 (LT 2024-2034, state only so far) is present upstream
but not used: the LWDA/PDF long-term vintage is 2022-2032.

Openings (replacements/growth/total) exist only in the Community
Profile PDFs: major-group table plus top-20 growth and top-20
declining detailed occupations, LT 2022-2032 period totals.
Annual openings here are period total / 10, labelled as such.
The state profile also gives ST 2025-2027 major-group openings
(period total / 2 per year) and LT state top-20 openings.

Geography: the projections scheme has the same 14 area ids as
OEWS (000441-000457). Roman numerals and names differ for three
areas (Crater XV vs OEWS V, Hampton Roads XVI vs XIV, West
Piedmont XVII vs X) but ids match 1:1. Hampton Roads is already
the merged Peninsula+Hampton Roads geography in both iomatrix
and its profile PDF (total 808,490 base). The separate Greater
Peninsula (LWDA XIV) profile PDF in the library is stale
(Period 30, LT 2020-2030) and is excluded, with the exclusion
recorded in the metadata fragment; do not re-add it without a
Period-32 edition. Sum of the 14 LWDA bases is 8,053 below the
state base (unallocated remainder upstream; recorded, not
adjusted).

Guards (fail loud): every PDF major-group base/projected figure
reconciles exactly with iomatrix for that area; openings =
replacements + growth on every parsed row; top-20 titles resolve
to an occupation code whose iomatrix base/projected match the
PDF row exactly. PDF text comes from `pdftotext -layout` when
available; otherwise a stdlib fallback inflates PDF content
streams and concatenates Tj/TJ strings (no layout columns, so
the same row regexes run on reconstructed lines and the guards
above decide whether the result is trustworthy).

Outputs:
    data/projections_lwda.csv     LT 2022-2032 by LWDA
    data/projections_openings.csv major + top-20 openings by LWDA
    data/projections_state.csv    LT + ST state, openings where PDF gives
    data/oews_occupations.json    proj_*/openings_note filled in place
    data/metadata_fragments/oews_projections.json (projections key)

Suppressed iomatrix cells (suppress=1, employment zeroed
upstream) are written with empty base/proj/change and
suppressed=1, never as zeros. Minor occupation groups are
excluded; total (00-0000), major groups and detailed occupations
are kept.

Cache: --cache-dir is the raw-cache root (default
<repo>/.cache/raw); files live under <cache-dir>/projections/.
Lookup order: cache, then audit scratch, then download (unless
--offline, which fails loud on anything missing).

Usage:
    python3 tools/projections_data.py [--offline] [--cache-dir DIR]
"""

from __future__ import annotations

import argparse
import csv
import difflib
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import urllib.request
import zipfile
import zlib
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
AUDIT_SCRATCH = Path.home() / "workspace" / ".scratch" / "va-opp-audit" / "oews-proj"
IOMATRIX_NAME = "iomatrix.zip"
IOMATRIX_URL = "https://virginiaworks.gov/wp-content/uploads/2026/07/iomatrix.zip"
PROFILE_BASE = "https://virginiaworks.gov/wp-content/uploads/2026/04/"
# proj_lwda_id -> profile PDF filename in the Virginia Works library.
# 000000 is the state profile. Greater Peninsula is deliberately absent
# (stale Period-30 edition; Hampton Roads profile is the merged area).
PROFILES = {
    "000000": "Virginia.pdf",
    "000441": "Southwestern-Virginia-LWDA-I.pdf",
    "000442": "New-RiverMt-Rogers-LWDA-II.pdf",
    "000443": "Greater-Roanoke-Region-LWDA-III.pdf",
    "000444": "Shenandoah-Valley-LWDA-IV.pdf",
    "000446": "Piedmont-Region-LWDA-VI.pdf",
    "000447": "Central-Region-LWDA-VII.pdf",
    "000448": "South-Central-Region-LWDA-VIII.pdf",
    "000449": "Capital-Region-LWDA-IX.pdf",
    "000451": "Northern-Virginia-LWDA-XI.pdf",
    "000452": "AlexandriaArlington-Region-LWDA-XII.pdf",
    "000453": "Bay-Consortium-Region-LWDA-XIII.pdf",
    "000455": "Crater-Area-LWDA-XV.pdf",
    "000456": "Hampton-Roads-LWDA-XVI.pdf",
    "000457": "West-Piedmont-LWDA-XVII.pdf",
}
STALE_PROFILE = "Greater-Peninsula-LWDA-XIV.pdf"
# PDF major-group titles -> SOC. PDF wording differs from OEWS for
# 25-0000 (Education, Training, and Library).
MAJOR_TITLES = {
    "total all occupations": "00-0000",
    "management occupations": "11-0000",
    "business and financial operations occupations": "13-0000",
    "computer and mathematical occupations": "15-0000",
    "architecture and engineering occupations": "17-0000",
    "life physical and social science occupations": "19-0000",
    "community and social service occupations": "21-0000",
    "legal occupations": "23-0000",
    "education training and library occupations": "25-0000",
    "arts design entertainment sports and media occupations": "27-0000",
    "healthcare practitioners and technical occupations": "29-0000",
    "healthcare support occupations": "31-0000",
    "protective service occupations": "33-0000",
    "food preparation and serving related occupations": "35-0000",
    "building and grounds cleaning and maintenance occupations": "37-0000",
    "personal care and service occupations": "39-0000",
    "sales and related occupations": "41-0000",
    "office and administrative support occupations": "43-0000",
    "farming fishing and forestry occupations": "45-0000",
    "construction and extraction occupations": "47-0000",
    "installation maintenance and repair occupations": "49-0000",
    "production occupations": "51-0000",
    "transportation and material moving occupations": "53-0000",
}
NUM = r"-?[\d,]+"
PCT = r"-?\.?\d+(?:\.\d+)?%"
SUPPRESSED_ROW_RE = re.compile(r"^(?P<title>.+?)\s{2,}(?:\*\*\*\s*){6}$")
ROW_RE = re.compile(
    rf"^(?P<title>.+?)\s{{2,}}(?P<base>{NUM})\s+(?P<proj>{NUM})\s+"
    rf"(?P<pct>{PCT})\s+(?P<repl>{NUM})\s+(?P<growth>{NUM})\s+(?P<total>{NUM})"
    rf"(?:\s+(?:\$(?P<salary>[\d,]+)?|N/A))?\s*$"  # lone "$"/N/A = no salary
)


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


def head_last_modified(url: str) -> str:
    """Last-Modified of a profile PDF, HEADed at build time so
    the checker baseline is recorded from the live file, never
    left null. Fails loud: a baseline the watcher cannot diff
    is worse than a stopped build."""
    cafile = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
    context = ssl.create_default_context(
        cafile=cafile if cafile and Path(cafile).exists() else None
    )
    request = urllib.request.Request(
        url, method="HEAD", headers={"User-Agent": "virginia-opportunities-map"}
    )
    with urllib.request.urlopen(request, context=context, timeout=60) as response:
        modified = response.headers.get("Last-Modified")
    if not modified:
        raise SystemExit(f"HEAD {url} returned no Last-Modified; cannot record baseline")
    return modified


def locate(cache_dir: Path, name: str, url: str, offline: bool) -> Path:
    cached = cache_dir / "projections" / name
    if cached.exists() and cached.stat().st_size > 0:
        return cached
    scratch = AUDIT_SCRATCH / name
    if scratch.exists() and scratch.stat().st_size > 0:
        # Seed the cache so later offline runs do not depend on scratch.
        cached.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(scratch, cached)
        return cached
    if offline:
        raise SystemExit(f"{name} not in cache ({cached}) or audit scratch and --offline given.")
    download(url, cached)
    return cached


def soc(code6: str) -> str:
    return f"{code6[:2]}-{code6[2:]}"


def is_minor(code6: str) -> bool:
    return code6 != "000000" and code6[2:] != "0000" and code6[3:] == "000"


def clean(field: bytes) -> str:
    return field.decode(errors="replace").strip().strip('"').strip()


def load_iomatrix(path: Path) -> dict[tuple[str, str, str], dict]:
    """Stream-filter occupation totals for periods 32 (LT) and 47 (ST).

    Keyed by (period, area_id, soc_code). Byte-level pre-filter keeps
    the 500 MB inner file tractable without loading it.
    """
    records: dict[tuple[str, str, str], dict] = {}
    with zipfile.ZipFile(path) as archive:
        inner = [n for n in archive.namelist() if n.endswith(".txt")]
        if len(inner) != 1:
            raise SystemExit(f"iomatrix inner files unexpected: {archive.namelist()}")
        with archive.open(inner[0]) as handle:
            header = [clean(f) for f in handle.readline().rstrip(b"\r\n").split(b"\t")]
            expected = ["stfips", "statename", "areatype", "areatyname", "area"]
            if header[:5] != expected or "matincode" not in header:
                raise SystemExit(f"iomatrix header unexpected: {header}")
            for raw in handle:
                if b'"000000' not in raw:
                    continue
                parts = raw.rstrip(b"\r\n").split(b"\t")
                if len(parts) != 21 or clean(parts[8]) != "000000":
                    continue
                period = clean(parts[6])
                if period not in ("32", "47"):
                    continue
                area_id = clean(parts[4])
                code6 = clean(parts[10])
                if period == "47" and area_id != "000000":
                    continue
                if is_minor(code6):
                    continue
                suppressed = clean(parts[20]) == "1"
                records[(period, area_id, soc(code6))] = {
                    "area_name": clean(parts[5]),
                    "title": clean(parts[11]),
                    "base": None if suppressed else int(parts[12]),
                    "proj": None if suppressed else int(parts[13]),
                    "suppressed": suppressed,
                }
    return records


def pdf_text(path: Path) -> str:
    if shutil.which("pdftotext"):
        result = subprocess.run(
            ["pdftotext", "-layout", str(path), "-"],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout
    return pdf_text_fallback(path)


def pdf_text_fallback(path: Path) -> str:
    """Stdlib fallback: inflate content streams, join Tj/TJ strings.

    No layout columns are recovered; lines are split on text-position
    operators only approximately. The reconciliation guards in
    build() are the arbiter of whether this text is usable.
    """
    data = path.read_bytes()
    chunks: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.DOTALL):
        try:
            content = zlib.decompress(match.group(1))
        except zlib.error:
            continue
        for string in re.finditer(rb"\((?:\\.|[^\\()])*\)\s*(?:Tj|TJ|'|\")", content):
            text = string.group(0)
            inner = text[1 : text.rindex(b")")]
            inner = inner.replace(b"\\(", b"(").replace(b"\\)", b")")
            inner = inner.replace(b"\\\\", b"\\")
            chunks.append(inner.decode("latin-1"))
        chunks.append("\n")
    return "\n".join(chunks)


def parse_int(value: str) -> int:
    return int(value.replace(",", ""))


def parse_section(lines: list[str], start: int) -> list[dict]:
    """Parse one openings table starting after its heading line.

    Row titles wrap onto following numberless lines (first line
    carries the figures), so continuation lines append to the
    previous row's title. Parsing stops at the Note/Source block.
    """
    rows: list[dict] = []
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if stripped.startswith(("Note:", "Source:")):
            break
        suppressed_match = SUPPRESSED_ROW_RE.match(line.rstrip())
        if suppressed_match:
            rows.append(
                {
                    "title": suppressed_match.group("title").strip(),
                    "base": None,
                    "proj": None,
                    "replacements": None,
                    "growth_openings": None,
                    "total_openings": None,
                    "avg_annual_salary": None,
                    "suppressed": True,
                }
            )
            continue
        match = ROW_RE.match(line.rstrip())
        if match:
            rows.append(
                {
                    "title": match.group("title").strip(),
                    "base": parse_int(match.group("base")),
                    "proj": parse_int(match.group("proj")),
                    "replacements": parse_int(match.group("repl")),
                    "growth_openings": parse_int(match.group("growth")),
                    "total_openings": parse_int(match.group("total")),
                    "avg_annual_salary": (
                        parse_int(match.group("salary")) if match.group("salary") else None
                    ),
                }
            )
        elif rows and stripped and not any(ch.isdigit() for ch in stripped):
            if stripped in ("Occupations",) or not stripped[0].isupper():
                rows[-1]["title"] += " " + stripped
            elif len(stripped.split()) <= 6:
                rows[-1]["title"] += " " + stripped
    for row in rows:
        row["title"] = re.sub(r"\s+", " ", row["title"]).strip()
        if row.get("suppressed"):
            continue
        if row["replacements"] + row["growth_openings"] != row["total_openings"]:
            raise SystemExit(f"openings identity failed: {row}")
    return rows


def parse_profile(text: str) -> dict[str, list[dict]]:
    """Extract LT major, ST major, top-growth, top-declining tables."""
    lines = text.splitlines()
    sections: dict[str, list[dict]] = {}
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped == "Occupation Employment and Projections":
            # Period line follows within a few lines.
            window = "\n".join(lines[index : index + 4])
            period = re.search(r"Long Term \(Period=\s*(\d+)\)", window)
            short = re.search(r"Short Term \(Period=\s*(\d+)\)", window)
            if period:
                sections.setdefault("lt_period", []).append({"period": int(period.group(1))})
                if "lt_major" not in sections:
                    sections["lt_major"] = parse_section(lines, index)
            elif short and "st_major" not in sections:
                sections["st_major"] = parse_section(lines, index)
        elif stripped == "Growth Occupations" and "top_growth" not in sections:
            sections["top_growth"] = parse_section(lines, index)
        elif stripped == "Declining Occupations" and "top_declining" not in sections:
            sections["top_declining"] = parse_section(lines, index)
    return sections


def normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def resolve_code(row: dict, area_records: dict[str, dict], title_index: dict[str, str]) -> str:
    """Resolve a PDF top-20 title to a SOC code, verified by figures."""
    normalized = normalize_title(row["title"])
    candidates = [
        code
        for code, record in area_records.items()
        if record["base"] == row["base"] and record["proj"] == row["proj"]
    ]
    if normalized in title_index and title_index[normalized] in candidates:
        return title_index[normalized]
    scored = sorted(
        (
            (
                difflib.SequenceMatcher(
                    None, normalized, normalize_title(area_records[c]["title"])
                ).ratio(),
                c,
            )
            for c in candidates
        ),
        reverse=True,
    )
    # Exact base+proj match is strong evidence: a unique candidate is
    # accepted even when the PDF uses a shorter/older title (e.g.
    # "Legal Secretaries" for 43-6012). Multiple candidates need a
    # clear title winner.
    if len(scored) == 1:
        return scored[0][1]
    if scored and scored[0][0] >= 0.6 and scored[0][0] > scored[1][0]:
        return scored[0][1]
    raise SystemExit(
        f"cannot resolve PDF occupation {row['title']!r} "
        f"(base {row['base']}, proj {row['proj']}); candidates {scored[:3]}"
    )


def change_pct(base: int | None, proj: int | None) -> float | None:
    if base is None or proj is None or base == 0:
        return None
    return round(100.0 * (proj - base) / base, 2)


def build(cache_dir: Path, offline: bool) -> dict:
    iomatrix_path = locate(cache_dir, IOMATRIX_NAME, IOMATRIX_URL, offline)
    records = load_iomatrix(iomatrix_path)

    lwda_ids = sorted({area for (p, area, _c) in records if p == "32" and area != "000000"})
    if lwda_ids != sorted(k for k in PROFILES if k != "000000"):
        raise SystemExit(f"iomatrix LT LWDA ids {lwda_ids} != profile ids")
    area_names = {area: records[("32", area, "00-0000")]["area_name"] for area in lwda_ids}
    title_index = {
        normalize_title(r["title"]): code
        for (p, area, code), r in records.items()
        if p == "32" and area == "000000"
    }

    # Parse profile PDFs and reconcile against iomatrix.
    openings_rows: list[dict] = []
    state_openings: dict[tuple[str, str], dict] = {}  # (period_label, code)
    reconciliation: dict[str, dict] = {}
    pdf_provenance: list[dict] = []
    top20_by_code: dict[str, list[str]] = {}
    # Offline builds preserve the previously recorded PDF dates
    # (they are baselines, not build outputs); online builds
    # HEAD each PDF fresh.
    previous_pdf_dates: dict[str, str] = {}
    fragment_path = REPO / "data" / "metadata_fragments" / "oews_projections.json"
    if fragment_path.exists():
        try:
            previous_fragment = json.loads(fragment_path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise SystemExit(
                f"metadata fragment {fragment_path} is corrupt ({exc}); "
                "refusing to overwrite the OEWS provenance in it"
            ) from exc
        for pdf in previous_fragment.get("projections", {}).get("profile_pdfs", []):
            if isinstance(pdf, dict) and pdf.get("file") and pdf.get("last_modified"):
                previous_pdf_dates[pdf["file"]] = pdf["last_modified"]
    for area_id, filename in sorted(PROFILES.items()):
        path = locate(cache_dir, filename, PROFILE_BASE + filename, offline)
        pdf_provenance.append(
            {
                "file": filename,
                "url": PROFILE_BASE + filename,
                "bytes": path.stat().st_size,
                "sha256": sha256_of(path),
                "last_modified": (
                    previous_pdf_dates.get(filename)
                    if offline
                    else head_last_modified(PROFILE_BASE + filename)
                ),
            }
        )
        sections = parse_profile(pdf_text(path))
        lt_period = sections.get("lt_period", [{}])[0].get("period")
        if lt_period != 32:
            raise SystemExit(f"{filename}: LT period {lt_period}, expected 32")
        for key in ("lt_major", "st_major", "top_growth", "top_declining"):
            if key not in sections:
                raise SystemExit(f"{filename}: missing {key} table")
        if len(sections["lt_major"]) != 23 or len(sections["st_major"]) != 23:
            raise SystemExit(
                f"{filename}: major rows LT {len(sections['lt_major'])} "
                f"ST {len(sections['st_major'])}, expected 23 each"
            )
        if len(sections["top_growth"]) != 20 or len(sections["top_declining"]) != 20:
            raise SystemExit(
                f"{filename}: top rows growth {len(sections['top_growth'])} "
                f"declining {len(sections['top_declining'])}, expected 20 each"
            )

        area_records = {
            code: r for (p, a, code), r in records.items() if p == "32" and a == area_id
        }
        mismatches = []
        for row in sections["lt_major"]:
            code = MAJOR_TITLES.get(normalize_title(row["title"]))
            if code is None:
                raise SystemExit(f"{filename}: unknown major title {row['title']!r}")
            record = area_records.get(code)
            if row.get("suppressed"):
                if record is None or not record["suppressed"]:
                    mismatches.append(
                        {
                            "code": code,
                            "pdf": "suppressed",
                            "iomatrix": None
                            if record is None
                            else [record["base"], record["proj"]],
                        }
                    )
            elif record is None or record["base"] != row["base"] or record["proj"] != row["proj"]:
                mismatches.append(
                    {
                        "code": code,
                        "pdf": [row["base"], row["proj"]],
                        "iomatrix": None if record is None else [record["base"], record["proj"]],
                    }
                )
            if area_id == "000000":
                state_openings[("LT 2022-2032", code)] = row
            else:
                openings_rows.append(
                    {
                        "proj_lwda_id": area_id,
                        "occupation_code": code,
                        "occupation_title": area_records[code]["title"],
                        "kind": "major",
                        "suppressed": row.get("suppressed", False),
                        **{
                            k: row[k]
                            for k in (
                                "base",
                                "proj",
                                "replacements",
                                "growth_openings",
                                "total_openings",
                                "avg_annual_salary",
                            )
                        },
                    }
                )
        reconciliation[area_id] = {
            "major_rows": len(sections["lt_major"]),
            "exact_matches": len(sections["lt_major"]) - len(mismatches),
            "mismatches": mismatches,
        }
        if mismatches:
            raise SystemExit(f"{filename}: major reconciliation failed {mismatches}")

        # ST major table is statewide in every profile; verify once.
        if area_id == "000000":
            st_records = {
                code: r for (p, a, code), r in records.items() if p == "47" and a == "000000"
            }
            for row in sections["st_major"]:
                code = MAJOR_TITLES[normalize_title(row["title"])]
                record = st_records[code]
                if record["base"] != row["base"] or record["proj"] != row["proj"]:
                    raise SystemExit(f"ST major mismatch {code}: {row} vs {record}")
                state_openings[("ST 2025-2027", code)] = row

        for kind in ("top_growth", "top_declining"):
            for row in sections[kind]:
                code = resolve_code(row, area_records, title_index)
                if area_id == "000000":
                    state_openings.setdefault(("LT 2022-2032", code), row)
                    top20_by_code.setdefault(code, []).append(
                        f"Virginia statewide top-20 {kind[4:]}: "
                        f"{row['total_openings'] / 10:,.1f} openings/yr "
                        f"(LT 2022-2032 period total {row['total_openings']:,})"
                    )
                else:
                    openings_rows.append(
                        {
                            "proj_lwda_id": area_id,
                            "occupation_code": code,
                            "occupation_title": area_records[code]["title"],
                            "kind": kind,
                            "suppressed": row.get("suppressed", False),
                            **{
                                k: row[k]
                                for k in (
                                    "base",
                                    "proj",
                                    "replacements",
                                    "growth_openings",
                                    "total_openings",
                                    "avg_annual_salary",
                                )
                            },
                        }
                    )
                    top20_by_code.setdefault(code, []).append(
                        f"{area_names[area_id]} top-20 {kind[4:]}: "
                        f"{row['total_openings'] / 10:,.1f} openings/yr "
                        f"(LT 2022-2032 period total {row['total_openings']:,})"
                    )

    data_dir = REPO / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    lwda_rows = []
    for area_id in lwda_ids:
        codes = sorted(c for (p, a, c) in records if p == "32" and a == area_id)
        for code in codes:
            record = records[("32", area_id, code)]
            lwda_rows.append(
                {
                    "proj_lwda_id": area_id,
                    "proj_lwda_name": area_names[area_id],
                    "occupation_code": code,
                    "occupation_title": record["title"],
                    "base_emp": record["base"],
                    "proj_emp": record["proj"],
                    "change": (None if record["base"] is None else record["proj"] - record["base"]),
                    "change_pct": change_pct(record["base"], record["proj"]),
                    "suppressed": 1 if record["suppressed"] else 0,
                }
            )
    with (data_dir / "projections_lwda.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(lwda_rows[0]))
        writer.writeheader()
        writer.writerows(lwda_rows)

    openings_out = [
        {
            "proj_lwda_id": r["proj_lwda_id"],
            "occupation_code": r["occupation_code"],
            "occupation_title": r["occupation_title"],
            "kind": r["kind"],
            "base_emp": r["base"],
            "proj_emp": r["proj"],
            "replacements": r["replacements"],
            "growth_openings": r["growth_openings"],
            "total_openings": r["total_openings"],
            "annual_openings": (
                None if r["total_openings"] is None else round(r["total_openings"] / 10, 1)
            ),
            "avg_annual_salary": r["avg_annual_salary"],
            "suppressed": 1 if r.get("suppressed") else 0,
        }
        for r in sorted(
            openings_rows,
            key=lambda r: (r["proj_lwda_id"], r["kind"], r["occupation_code"]),
        )
    ]
    with (data_dir / "projections_openings.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(openings_out[0]))
        writer.writeheader()
        writer.writerows(openings_out)

    state_rows = []
    for period, label, years in (("32", "LT 2022-2032", 10), ("47", "ST 2025-2027", 2)):
        codes = sorted(c for (p, a, c) in records if p == period and a == "000000")
        for code in codes:
            record = records[(period, "000000", code)]
            opening = state_openings.get((label, code))
            state_rows.append(
                {
                    "period_label": label,
                    "occupation_code": code,
                    "occupation_title": record["title"],
                    "base_emp": record["base"],
                    "proj_emp": record["proj"],
                    "change": (None if record["base"] is None else record["proj"] - record["base"]),
                    "change_pct": change_pct(record["base"], record["proj"]),
                    "replacements": opening["replacements"] if opening else None,
                    "growth_openings": opening["growth_openings"] if opening else None,
                    "total_openings": opening["total_openings"] if opening else None,
                    "annual_openings": (
                        round(opening["total_openings"] / years, 1) if opening else None
                    ),
                    "avg_annual_salary": (opening["avg_annual_salary"] if opening else None),
                    "suppressed": 1 if record["suppressed"] else 0,
                }
            )
    with (data_dir / "projections_state.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(state_rows[0]))
        writer.writeheader()
        writer.writerows(state_rows)

    # Fill proj_*/openings_note in the OEWS explorer payload.
    json_path = data_dir / "oews_occupations.json"
    enriched = 0
    if json_path.exists():
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        for occ in payload["occupations"]:
            code = occ["code"]
            state_record = records.get(("32", "000000", code))
            occ["proj_state_pct"] = (
                change_pct(state_record["base"], state_record["proj"]) if state_record else None
            )
            occ["proj_lwda_pct"] = {}
            for area_id in lwda_ids:
                record = records.get(("32", area_id, code))
                pct = change_pct(record["base"], record["proj"]) if record else None
                if pct is not None:
                    occ["proj_lwda_pct"][area_id] = pct
            notes = []
            if occ["level"] == "major":
                notes.append(
                    "Openings published in the major-group table for the "
                    "state and all 14 LWDAs (LT 2022-2032; see "
                    "projections_openings.csv / projections_state.csv)."
                )
            notes.extend(top20_by_code.get(code, []))
            occ["openings_note"] = " ".join(notes) if notes else None
            enriched += 1
        text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        json_path.write_text(text + "\n", encoding="utf-8")
        json_bytes = len(text.encode("utf-8")) + 1
    else:
        json_bytes = None
        print("warning: oews_occupations.json missing; run oews_data.py first", file=sys.stderr)

    state_base = records[("32", "000000", "00-0000")]["base"]
    lwda_base_sum = sum(records[("32", a, "00-0000")]["base"] for a in lwda_ids)
    fragment_path = data_dir / "metadata_fragments" / "oews_projections.json"
    fragment_path.parent.mkdir(parents=True, exist_ok=True)
    fragment = {}
    if fragment_path.exists():
        try:
            fragment = json.loads(fragment_path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise SystemExit(
                f"metadata fragment {fragment_path} is corrupt ({exc}); "
                "refusing to overwrite the OEWS provenance in it"
            ) from exc
    fragment["projections"] = {
        "name": "Virginia Works industry-occupation projections + Community Profiles",
        "url": IOMATRIX_URL,
        "vintage": "LT 2022-2032 (Period 32) + ST 2025-2027 (Period 47)",
        "retrieved_at": date.today().isoformat(),
        "upstream_bytes": iomatrix_path.stat().st_size,
        "upstream_sha256": sha256_of(iomatrix_path),
        "profile_pdfs": pdf_provenance,
        "extract_files": [
            "data/projections_lwda.csv",
            "data/projections_openings.csv",
            "data/projections_state.csv",
        ],
        "extract_rows": {
            "projections_lwda.csv": len(lwda_rows),
            "projections_openings.csv": len(openings_out),
            "projections_state.csv": len(state_rows),
            "oews_occupations_enriched": enriched,
            "oews_occupations.json_bytes": json_bytes,
        },
        "license": ("Virginia Works public LMI; license not specified - attribution + source link"),
        "notes": (
            "Openings are LT 2022-2032 period totals from profile PDFs; "
            "annual_openings = total/10 (ST state total/2). Detailed-"
            "occupation openings exist only for top-20 growth/declining "
            "per area. Hampton Roads (000456) is the merged Peninsula + "
            f"Hampton Roads geography; the separate {STALE_PROFILE} in "
            "the library is a stale Period-30 (LT 2020-2030) edition and "
            "is excluded. Projections area ids match OEWS LWDA ids 1:1; "
            "roman numerals differ for Crater (XV vs V), Hampton Roads "
            "(XVI vs XIV), West Piedmont (XVII vs X). Sum of LWDA bases "
            f"{lwda_base_sum:,} is {state_base - lwda_base_sum:,} below "
            "the state base (unallocated upstream remainder, unadjusted). "
            "Period 34 (LT 2024-2034 state) present upstream, not used. "
            "Titles truncated at 60 chars upstream."
        ),
        "reconciliation": reconciliation,
        "checker_baseline": {
            "iomatrix_file": IOMATRIX_NAME,
            "lt_period": 32,
            "st_period": 47,
            "lwda_count": len(lwda_ids),
            "state_base_emp": state_base,
            "state_proj_emp": records[("32", "000000", "00-0000")]["proj"],
            "profile_pdf_count": len(pdf_provenance),
            "stale_profile_excluded": STALE_PROFILE,
        },
    }
    fragment_path.write_text(json.dumps(fragment, indent=2) + "\n", encoding="utf-8")

    return {
        "lwda_rows": len(lwda_rows),
        "openings_rows": len(openings_out),
        "state_rows": len(state_rows),
        "enriched": enriched,
        "json_bytes": json_bytes,
        "reconciliation": reconciliation,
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
    exact = sum(v["exact_matches"] for v in result["reconciliation"].values())
    total = sum(v["major_rows"] for v in result["reconciliation"].values())
    print(
        "projections: {lwda_rows} LWDA rows, {openings_rows} openings rows, "
        "{state_rows} state rows, {enriched} occupations enriched, "
        "json {json_bytes} bytes, major reconciliation {exact}/{total}".format(
            exact=exact, total=total, **result
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
