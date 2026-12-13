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
        assert ranked[0]["ranks"][metric]["rank"] == 1, metric


def test_rank_contract_totals_and_area_ranks():
    payload = site()
    area_metrics = {"area_median_wage", "proj_growth", "openings_per_1000"}
    for loc in payload["localities"]:
        for metric, entry in loc["ranks"].items():
            assert set(entry) >= {"rank", "total", "flagged"}, (loc["slug"], metric)
            assert isinstance(entry["flagged"], bool)
            if metric in area_metrics:
                # Area metrics rank among the 14 LWDAs, never 133.
                assert entry["total"] == 14, (loc["slug"], metric)
                assert 1 <= entry["rank"] <= 14
            else:
                assert entry["total"] == 133, (loc["slug"], metric)
        # Median-wage layer also carries the MSA-system rank.
        msa_entry = loc["ranks"]["area_median_wage"]["msa"]
        assert msa_entry["total"] == 15
        assert 1 <= msa_entry["rank"] <= 15
    # Member localities share their area's rank; areas carry it too.
    for area in payload["areas"]["lwda"]:
        assert area["ranks"]["area_median_wage"]["total"] == 14
        for slug in area["member_slugs"]:
            loc = locality(slug)
            if loc["lwda"]["id"] == area["id"]:
                assert loc["ranks"]["proj_growth"] == area["ranks"]["proj_growth"]
    for area in payload["areas"]["msa"]:
        assert area["ranks"]["area_median_wage"]["total"] == 15


def test_rank_flags_and_moes_recomputed_from_acs():
    acs = {r["fips"]: r for r in read_csv("acs_residents.csv")}
    moe_columns = {
        "median_earnings": ("median_earnings", "median_earnings_moe"),
        "lfpr": ("lfpr", "lfpr_moe"),
        "ba_plus": ("ba_plus_share", "ba_plus_moe"),
        "mean_commute": ("mean_commute_min", "mean_commute_moe"),
    }
    for loc in site()["localities"]:
        row = acs[loc["fips"]]
        for metric, (value_col, moe_col) in moe_columns.items():
            expected = abs(float(row[moe_col]) / float(row[value_col])) > 0.25
            assert loc["ranks"][metric]["flagged"] == expected, (loc["slug"], metric)
        residence = loc["residence"]
        # Every ACS estimate ships its MOE beside it.
        assert residence["lfpr_moe"] == round(float(row["lfpr_moe"]), 1)
        assert residence["ba_plus_moe"] == round(float(row["ba_plus_moe"]), 1)
        assert residence["wfh_share_moe"] == round(float(row["wfh_moe"]), 1)
        assert residence["mean_commute_min_moe"] == round(float(row["mean_commute_moe"]), 1)
        assert residence["ftyr_male_moe"] == int(float(row["ftyr_male_moe"]))
        assert residence["ftyr_female_moe"] == int(float(row["ftyr_female_moe"]))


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


def test_checker_baselines_recorded():
    metadata = json.loads((DATA / "source_metadata.json").read_text(encoding="utf-8"))
    epi = metadata["epi"]["checker_baseline"]
    # Workbook itself, not the sibling extract CSV (98,183 bytes).
    assert epi["upstream_bytes"] == 7969195
    assert epi["upstream_sha256"].startswith("eda46303")
    assert metadata["epi"]["upstream_bytes"] == epi["upstream_bytes"]
    lodes = metadata["lodes"]["checker_baseline"]
    assert len(lodes["od_main_sha256"]) == 64
    assert lodes["version"] and lodes["latest_year"]
    pdfs = metadata["projections"]["checker_baseline"]["profile_pdfs"]
    assert len(pdfs) == 15
    assert all(pdf["last_modified"] for pdf in pdfs)
    laus = metadata["laus"]["checker_baseline"]
    assert laus["ckan_latest_period"] == laus["latest_period"]
    assert laus["api_latest_period"] >= laus["ckan_latest_period"]


def test_no_absolute_home_paths_in_tracked_text():
    patterns = ["/" + "home" + "/", "C:" + chr(92) + "Users" + chr(92)]
    for path in validate_data.tracked_text_files(ROOT):
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern in patterns:
            assert pattern not in text, path.relative_to(ROOT)


def test_readme_and_methodology_figures_recomputed():
    """Hand-typed figures in README/methodology must match the
    canonical CSVs, formatted as printed. A refresh that moves a
    figure fails here until the prose is updated."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    methodology = (ROOT / "docs" / "methodology.md").read_text(encoding="utf-8")
    qcew = {r["fips"]: r for r in read_csv("qcew_locality.csv")}
    epi = {r["fips"]: float(r["epi_budget_1adult"]) for r in read_csv("epi_ratio.csv")}
    acs = {r["fips"]: r for r in read_csv("acs_residents.csv")}
    commute = {r["fips"]: r for r in read_csv("commute_locality.csv")}
    laus_rows = read_csv("laus_monthly.csv")
    laus_annual = {r["fips"]: r for r in laus_rows if r["year"] == "2025" and r["month"] == "13"}
    laus_latest = max(
        (r for r in laus_rows if r["fips"] == "51177" and r["month"] != "13"),
        key=lambda r: (int(r["year"]), int(r["month"])),
    )
    bea_x = {r["fips"]: r for r in read_csv("crosswalk_bea.csv")}
    bea = {r["bea_id"]: r for r in read_csv("bea_areas.csv")}
    lwda_x = {r["fips"]: r for r in read_csv("crosswalk_lwda.csv")}
    oews = read_csv("oews_areas.csv")
    lwda_median = {
        r["area_id"]: float(r["median_wage"]) for r in oews if r["area_system"] == "lwda"
    }

    def money(value):
        return f"${value:,.0f}"

    spots = qcew["51177"]
    readme_figures = [
        f"{int(spots['employment']):,} covered jobs",
        f"mean {money(float(spots['avg_weekly_wage']))}/week",
        f"labor\nforce of {int(laus_latest['labor_force']):,} residents",
        f"{float(commute['51177']['in_locality_share']):.1f}% of resident job-holders",
        f"{float(acs['51177']['mean_commute_min']):.1f}-minute mean commute",
        f"+${float(bea[bea_x['51177']['bea_id']]['residence_adjustment']) / 1e9:.2f}B",
    ]
    # The paragraph wraps; compare with whitespace normalised.
    flat_readme = " ".join(readme.split())
    for figure in readme_figures:
        assert " ".join(figure.split()) in flat_readme, figure

    def jobs_per_100(fips):
        return round(
            float(qcew[fips]["employment"]) / float(laus_annual[fips]["labor_force"]) * 100, 1
        )

    def ratio_mean(fips):
        return round(float(qcew[fips]["avg_annual_pay"]) / epi[fips], 2)

    def ratio_lwda(fips):
        return round(lwda_median[lwda_x[fips]["lwda_id"]] / epi[fips], 2)

    methodology_figures = [
        f"Spotsylvania {jobs_per_100('51177'):.1f}, Danville\n  {jobs_per_100('51590'):.1f}",
        f"Spotsylvania {ratio_mean('51177'):.2f} on the mean",
        f"versus {ratio_lwda('51177'):.2f} on the LWDA-median ratio",
        f"median {money(lwda_median[lwda_x['51177']['lwda_id']])} \u00f7 one-adult budget "
        f"{money(epi['51177'])}",
        f"Arlington {ratio_mean('51013'):.2f}",
        f"versus {ratio_lwda('51013'):.2f}",
        f"median {money(lwda_median[lwda_x['51013']['lwda_id']])} \u00f7",
        f"budget {money(epi['51013'])}",
    ]
    flat_methodology = " ".join(methodology.split())
    for figure in methodology_figures:
        assert " ".join(figure.split()) in flat_methodology, figure

    # Bay LWDA replacements share quoted in the openings formula.
    openings = {
        r["proj_lwda_id"]: r
        for r in read_csv("projections_openings.csv")
        if r["occupation_code"] == "00-0000"
    }
    bay = openings[lwda_x["51177"]["lwda_id"]]
    share = float(bay["replacements"]) / float(bay["total_openings"]) * 100
    assert f"{share:.1f}% of total openings in the Bay" in flat_methodology


def test_road_paths_shape_and_provenance():
    """Orientation geometry: interstate/U.S. routes, tiered
    shields, 133 label anchors, provenance in source_metadata.
    State routes are intentionally absent (numbers repeat across
    bordering states; the primary-roads subset would read as a
    complete network)."""
    roads = json.loads((DATA / "road_paths.json").read_text(encoding="utf-8"))
    assert roads["view_box"] == [960, 510]
    interstate = {row[0] for row in roads["interstate"]}
    for route in ("64", "66", "74", "77", "81", "85", "95"):
        assert route in interstate, route
    for route in ("195", "264", "295", "395", "464", "495", "564", "581", "664"):
        assert route in interstate, route
    # Clipped to the drawn geography: routes that never enter
    # Virginia + ghost ring (I-71/73/79/83/97/795/895) drop out.
    assert len(interstate) == 25
    assert not ({"71", "73", "79", "83", "97", "795", "895"} & interstate)
    assert all(row[1].startswith("M") for row in roads["interstate"])
    us = {row[0] for row in roads["us"]}
    assert {"1", "13", "29", "58", "460"} <= us
    assert len(us) == 20
    shields = roads["shields"]
    # 29: anchors outside the drawn geography (I-68/73/79/83/695)
    # removed with the union clip; I-664 stays (on its line over
    # Hampton Roads water, ~2px from the nearest polygon).
    assert len(shields) == 29
    tiers = {tier: [s for s in shields if s[3] == tier] for tier in (1, 2, 3)}
    assert {s[0] for s in tiers[1]} == {"64", "66", "77", "81", "85", "95"}
    assert all(0 <= s[1] <= 960 and 0 <= s[2] <= 510 for s in shields)
    labels = roads["labels"]
    assert len(labels) == 133
    slugs = {row["slug"] for row in read_csv("localities.csv")}
    assert {row[0] for row in labels} == slugs
    assert all(0 <= row[1] <= 960 and 0 <= row[2] <= 510 for row in labels)
    metadata = json.loads((DATA / "source_metadata.json").read_text(encoding="utf-8"))
    entry = metadata["roads"]
    assert "tl_2025_us_primaryroads" in entry["url"]
    assert len(entry["upstream_sha256"]) == 64
    assert entry["extract_files"] == ["data/road_paths.json"]
    # Clip invariant: sampled road points lie inside the drawn
    # union (133 localities + 45 ghost), allowing 3 viewBox px
    # for 0.1px path rounding at the boundary and bridge stubs
    # over water notches between polygons (I-64 Hampton Roads).
    import build_roads

    union = build_roads.DrawnUnion()
    outside = 0
    sampled = 0
    for kind in ("interstate", "us"):
        for _route, d in roads[kind]:
            for line in build_roads.parse_drawn_path(d):
                for a, b in zip(line, line[1:], strict=False):
                    steps = max(1, int(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 // 4))
                    for i in range(steps + 1):
                        point = (a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps)
                        sampled += 1
                        if union.contains(point):
                            continue
                        near = any(
                            union.contains((point[0] + dx, point[1] + dy))
                            for dx, dy in (
                                (3, 0),
                                (-3, 0),
                                (0, 3),
                                (0, -3),
                                (2.1, 2.1),
                                (-2.1, 2.1),
                                (2.1, -2.1),
                                (-2.1, -2.1),
                            )
                        )
                        if not near:
                            outside += 1
    assert sampled > 1000
    assert outside == 0, f"{outside} sampled road points outside the drawn union"
    assert "public domain" in entry["license"]
    assert entry["checker_baseline"]["shields"] == 29
