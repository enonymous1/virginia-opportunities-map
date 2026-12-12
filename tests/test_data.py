"""Data guards and derived-field recomputation from canonical CSVs."""

import csv
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "tools"))

import validate_data  # noqa: E402


def read_csv(name):
    with (DATA / name).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def site():
    return json.loads((DATA / "site_data.json").read_text(encoding="utf-8"))


def locality(slug):
    return next(loc for loc in site()["localities"] if loc["slug"] == slug)


def test_validate_data_guards_pass():
    assert validate_data.validate(ROOT) == []


def test_site_data_in_sync_with_csvs():
    result = subprocess.run(
        [sys.executable, "tools/build_data.py", "--check"], cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


def test_metadata_in_sync_with_fragments():
    before = (DATA / "source_metadata.json").read_text(encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "tools/build_metadata.py"], cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert (DATA / "source_metadata.json").read_text(encoding="utf-8") == before


def test_spotsylvania_thesis_values():
    loc = locality("spotsylvania-county")
    assert loc["workplace"]["employment"] == 38037
    assert loc["metrics"]["weekly_wage"] == 1044
    assert loc["metrics"]["jobs_per_100"] == 48.4
    assert loc["pay_vs_make_it"]["epi_budget"] == 68678
    assert loc["pay_vs_make_it"]["ratio_qcew_mean"] == 0.79
    assert loc["area"]["lwda_median_wage"] == 49590
    assert loc["area"]["msa_median_wage"] == 65550
    assert loc["commute"]["destinations"][1]["name"] == "Fairfax County"


def test_derived_fields_recomputed():
    qcew = {r["fips"]: r for r in read_csv("qcew_locality.csv")}
    epi = {r["fips"]: r for r in read_csv("epi_ratio.csv")}
    laus_annual = {
        r["fips"]: r
        for r in read_csv("laus_monthly.csv")
        if r["year"] == "2025" and r["month"] == "13"
    }
    for loc in site()["localities"]:
        fips = loc["fips"]
        expected_jobs = round(
            float(qcew[fips]["employment"]) / float(laus_annual[fips]["labor_force"]) * 100, 1
        )
        assert loc["metrics"]["jobs_per_100"] == expected_jobs, fips
        expected_ratio = round(
            float(qcew[fips]["avg_annual_pay"]) / float(epi[fips]["epi_budget_1adult"]), 2
        )
        assert loc["pay_vs_make_it"]["ratio_qcew_mean"] == expected_ratio, fips


def test_ranks_are_consistent():
    payload = site()
    for metric in payload["metrics"]:
        ranked = sorted(payload["localities"], key=lambda loc: -(loc["metrics"][metric] or -1e18))
        assert ranked[0]["ranks"][metric] == 1, metric


def test_area_membership_partitions_localities():
    payload = site()
    for system, count in (("lwda", 14), ("msa", 15)):
        areas = payload["areas"][system]
        assert len(areas) == count
        members = [slug for area in areas for slug in area["member_slugs"]]
        assert len(members) == 133 and len(set(members)) == 133


def test_ghost_ring_shape():
    payload = site()
    assert len(payload["ghost"]) == 45
    assert {g["state"] for g in payload["ghost"]} <= {"DC", "MD", "WV", "NC", "TN", "KY"}
    paths = json.loads((DATA / "ghost_paths.json").read_text(encoding="utf-8"))
    assert len(paths["rows"]) == 45


def test_license_split_files():
    license_text = (DATA / "LICENSE").read_text(encoding="utf-8")
    notice = (DATA / "NOTICE").read_text(encoding="utf-8")
    assert "CC BY-NC-SA" in license_text
    assert "Economic Policy Institute. 2026. Family Budget Calculator" in notice
    assert "MIT" in (ROOT / "LICENSE").read_text(encoding="utf-8")
