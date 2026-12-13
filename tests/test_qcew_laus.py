"""Guards for crosswalks, QCEW, LAUS, and the ghost ring (child A data).

Baselines are the 2026-12-11 audit values; a refresh that moves them
must update these tests deliberately, with the metadata fragment.
"""

import csv
import json
from collections import Counter
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"


def rows(name):
    with (DATA / name).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


LOCALITIES = rows("localities.csv")
FIPS = [row["fips"] for row in LOCALITIES]


def test_localities_133_with_region():
    assert len(LOCALITIES) == 133
    assert Counter(row["locality_type"] for row in LOCALITIES) == {
        "county": 95,
        "city": 38,
    }
    assert all(row["region"] for row in LOCALITIES)
    assert len(set(FIPS)) == 133


def test_crosswalks_partition_133():
    lwda = rows("crosswalk_lwda.csv")
    msa = rows("crosswalk_msa.csv")
    assert [row["fips"] for row in lwda] == FIPS
    assert [row["fips"] for row in msa] == FIPS
    assert len({row["lwda_id"] for row in lwda}) == 14
    assert len({row["msa_id"] for row in msa}) == 15
    assert Counter(row["lwda_id"] for row in lwda)["000456"] == 15  # Hampton Roads
    assert Counter(row["msa_id"] for row in msa)["047900"] == 17  # Washington VA part
    by_fips = {row["fips"]: row for row in msa}
    # 2023 delineation: Fredericksburg area in Washington MSA;
    # Caroline/Buckingham/Danville nonmetropolitan.
    assert by_fips["51177"]["msa_id"] == "047900"
    assert by_fips["51179"]["msa_id"] == "047900"
    assert by_fips["51630"]["msa_id"] == "047900"
    assert by_fips["51033"]["msa_name"].startswith("Northeast Virginia")
    assert by_fips["51029"]["msa_name"].startswith("Southside Virginia")
    assert by_fips["51590"]["msa_name"].startswith("Southside Virginia")
    assert by_fips["51185"]["msa_name"].startswith("Southwest Virginia")
    va_part = {row["msa_id"] for row in msa if row["va_part"] == "1"}
    assert va_part == {"028700", "047260", "047900", "049020"}


def test_projections_crosswalk_merged_14():
    # Projections period 32 already uses the merged 14-LWDA scheme
    # (verified in iomatrix: no 000454); mapping is 1:1 padded ids.
    proj = rows("crosswalk_projections_lwda.csv")
    assert len(proj) == 14
    assert {row["proj_lwda_id"] for row in proj} == {row["lwda_id"] for row in proj}
    merged = [row for row in proj if row["lwda_id"] == "000456"]
    assert len(merged) == 1 and "merged" in merged[0]["note"]


def test_qcew_locality_samples_and_shares():
    locality = {row["fips"]: row for row in rows("qcew_locality.csv")}
    assert set(locality) == set(FIPS)
    samples = {  # audit 2025 annual: (employment, weekly wage)
        "51177": (38037, 1044),
        "51013": (180735, 2521),
        "51185": (13374, 896),
        "51590": (25188, 993),
    }
    for fips, (employment, wage) in samples.items():
        assert int(locality[fips]["employment"]) == employment
        assert int(locality[fips]["avg_weekly_wage"]) == wage
    for row in locality.values():
        shares = sum(float(row[f"{k}_share"]) for k in ("federal", "state", "local", "private"))
        # Integer rounding of ownership levels: +-1 job is 0.17pp in
        # Highland County (613 jobs), so shares can sum to 99.83-100.09.
        assert abs(shares - 100.0) <= 0.2
        parts = sum(int(row[f"{k}_emp"]) for k in ("federal", "state", "local", "private"))
        assert abs(parts - int(row["employment"])) <= 2


def test_qcew_sectors_suppression_explicit():
    sectors = rows("qcew_sectors.csv")
    assert len(sectors) == 2551
    suppressed = [row for row in sectors if row["suppressed"] == "1"]
    assert len(suppressed) == 986  # audit baseline 38.6%
    for row in sectors:
        if row["suppressed"] == "1":
            assert row["employment"] == "" and row["avg_weekly_wage"] == ""
        else:
            assert int(row["employment"]) >= 0 and row["avg_weekly_wage"] != ""
    spotsylvania = [
        row["sector_code"] for row in sectors if row["fips"] == "51177" and row["suppressed"] == "1"
    ]
    assert spotsylvania == ["11", "21", "22", "42"]


def test_qcew_history_and_quarterly():
    history = rows("qcew_history.csv")
    years = sorted({int(row["year"]) for row in history})
    assert years == list(range(2014, 2026))
    per_year = Counter(row["year"] for row in history)
    assert set(per_year.values()) == {133 + 1 + 45}  # localities + state + ghost
    state = [row for row in history if row["fips"] == "51000" and row["year"] == "2025"][0]
    assert int(state["employment"]) == 4149424
    assert int(state["avg_weekly_wage"]) == 1540
    quarterly = rows("qcew_quarterly.csv")
    assert len(quarterly) == 133
    assert {row["quarter_label"] for row in quarterly} == {"2026Q2"}
    assert all(row["employment"] and row["avg_weekly_wage"] for row in quarterly)


def test_laus_monthly_gaps_and_preliminary():
    laus = rows("laus_monthly.csv")
    assert len(laus) == 63441
    assert {row["fips"] for row in laus} == set(FIPS)
    missing = [row for row in laus if row["missing"] == "1"]
    assert len(missing) == 133
    assert {(row["year"], row["month"]) for row in missing} == {("2025", "10")}
    assert all(row["rate"] == "" and row["labor_force"] == "" for row in missing)
    preliminary = [row for row in laus if row["preliminary"] == "1"]
    assert len(preliminary) == 133
    assert {(row["year"], row["month"]) for row in preliminary} == {("2026", "9")}
    annual_2025 = [row for row in laus if row["year"] == "2025" and row["month"] == "13"]
    assert len(annual_2025) == 133  # 11-month averages, Oct excluded
    for row in laus:
        if row["missing"] == "0":
            assert 0.0 <= float(row["rate"]) <= 40.0
    spotsylvania = [row for row in preliminary if row["fips"] == "51177"][0]
    assert spotsylvania["rate"] == "3.7"


def test_ghost_ring_values_and_geometry():
    ghost = rows("ghost_counties.csv")
    assert len(ghost) == 45
    assert Counter(row["state"] for row in ghost) == {
        "DC": 1,
        "KY": 4,
        "MD": 7,
        "NC": 15,
        "TN": 5,
        "WV": 13,
    }
    for row in ghost:
        assert row["adjacency_basis"]
        assert int(row["qcew_employment"]) > 0
        assert int(row["qcew_avg_weekly_wage"]) > 0
        assert row["laus_annual_year"] == "2025"
        assert 0.0 < float(row["laus_annual_rate"]) < 15.0
        assert row["laus_latest_label"] == "Oct 2026"
    paths = json.loads((DATA / "ghost_paths.json").read_text(encoding="utf-8"))
    assert paths["view_box"] == [960, 510]
    assert paths["columns"] == ["fips", "name", "state", "d", "bbox"]
    assert [row[0] for row in paths["rows"]] == [row["fips"] for row in ghost]
    for _fips, _name, _state, path, bbox in paths["rows"]:
        assert path.startswith("M") and path.endswith("Z")
        assert bbox[0] < bbox[2] and bbox[1] < bbox[3]
    # Ghost geometry extends beyond the Virginia viewBox pad on the
    # west/north/south (neighbors), but DC sits inside the VA frame.
    dc = [row for row in paths["rows"] if row[0] == "11001"][0]
    assert 0 < dc[4][0] < 960 and 0 < dc[4][1] < 510


def test_metadata_fragment_baselines():
    fragment = json.loads(
        (DATA / "metadata_fragments" / "qcew_laus.json").read_text(encoding="utf-8")
    )
    sources = fragment["sources"]
    assert set(sources) == {"crosswalks", "qcew", "laus", "boundaries", "roads"}
    assert sources["qcew"]["checker_baseline"]["sector_suppressed"] == 986
    assert sources["qcew"]["checker_baseline"]["total_suppressed"] == 0
    assert sources["laus"]["checker_baseline"]["missing_rows"] == 133
    assert sources["boundaries"]["checker_baseline"]["va_bbox_max_error_px"] == 0.0
    # 25/29 after the drawn-geography clip (routes/shields
    # wholly outside Virginia + ghost ring drop out).
    assert sources["roads"]["checker_baseline"]["interstate_routes"] == 25
    assert sources["roads"]["checker_baseline"]["shields"] == 29
    for entry in sources.values():
        assert entry["url"] and entry["vintage"] and entry["license"]
