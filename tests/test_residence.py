"""Guards for the residence slice: ACS, LODES, BEA, CBP, EPI denominator.

Sample values are the 2026-12-11 data-audit figures, recomputed from
the canonical CSVs (never hand-typed into the data itself).
"""

import csv
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data"
SAMPLES = ("51177", "51013", "51185", "51590")  # Spotsylvania, Arlington, Tazewell, Danville


def read_csv(name):
    with open(DATA / name, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def by_fips(rows):
    return {r["fips"]: r for r in rows}


def localities():
    return read_csv("localities.csv")


def test_locality_universe():
    rows = localities()
    assert len(rows) == 133
    assert len({r["fips"] for r in rows}) == 133
    assert all(len(r["fips"]) == 5 for r in rows)


def test_acs_rows_and_samples():
    rows = by_fips(read_csv("acs_residents.csv"))
    assert set(rows) == {r["fips"] for r in localities()}
    spots = rows["51177"]
    assert int(spots["median_earnings"]) == 52856
    assert int(spots["ftyr_male"]) == 78515
    assert int(spots["ftyr_female"]) == 60145
    assert abs(float(spots["lfpr"]) - 67.8) < 0.05
    assert abs(float(spots["ba_plus_share"]) - 34.9) < 0.05
    assert abs(float(spots["wfh_share"]) - 16.3) < 0.05
    assert abs(float(spots["mean_commute_min"]) - 37.7) < 0.05
    assert int(spots["hh_income"]) == 112738
    arlington = rows["51013"]
    assert int(arlington["median_earnings"]) == 91259
    assert abs(float(arlington["lfpr"]) - 77.3) < 0.05
    assert abs(float(arlington["ba_plus_share"]) - 77.1) < 0.05
    assert abs(float(arlington["wfh_share"]) - 35.3) < 0.05
    assert int(rows["51185"]["median_earnings"]) == 39214
    assert int(rows["51590"]["median_earnings"]) == 34557


def test_acs_moes_and_no_sentinels():
    rows = read_csv("acs_residents.csv")
    moe_cols = [c for c in rows[0] if c.endswith("_moe")]
    assert len(moe_cols) >= 8
    for row in rows:
        for col, value in row.items():
            if col == "fips":
                continue
            assert value != "", f"{row['fips']} {col} empty"
            assert float(value) >= 0, f"{row['fips']} {col} sentinel/negative"
        for col in moe_cols:
            assert float(row[col]) > 0, f"{row['fips']} {col} MOE not positive"
        assert 0 <= float(row["lfpr"]) <= 100
        assert 0 <= float(row["acs_unemp_rate"]) <= 100


def test_acs_industry_shares_sum_to_100():
    rows = read_csv("acs_residents.csv")
    ind_cols = [c for c in rows[0] if c.startswith("ind_") and c.endswith("_share")]
    assert len(ind_cols) == 13
    for row in rows:
        total = sum(float(row[c]) for c in ind_cols)
        assert abs(total - 100.0) < 0.05, f"{row['fips']} industry sum {total}"


def test_lodes_reconciliation_and_samples():
    rows = by_fips(read_csv("commute_locality.csv"))
    assert set(rows) == {r["fips"] for r in localities()}
    # Statewide totals from the audit: WAC = OD main+aux, RAC total.
    assert sum(int(r["workplace_jobs"]) for r in rows.values()) == 3957886
    assert sum(int(r["resident_jobs"]) for r in rows.values()) == 3983748
    spots = rows["51177"]
    assert int(spots["resident_jobs"]) == 63925
    assert int(spots["workplace_jobs"]) == 41272
    assert int(spots["in_locality_count"]) == 16409
    # Share uses the RAC denominator: 16409/63925 = 25.7%. The audit's
    # 26.0% used the OD-covered denominator; count and totals are exact.
    assert abs(float(spots["in_locality_share"]) - 25.669) < 0.001
    assert abs(float(spots["resident_top_tier_share"]) - 58.6) < 0.05
    assert abs(float(spots["workplace_top_tier_share"]) - 49.0) < 0.05
    for row in rows.values():
        assert int(row["od_destination_total"]) + int(row["rac_gap_count"]) == int(
            row["resident_jobs"]
        )
        assert 0 <= float(row["in_locality_share"]) <= float(row["in_state_share"]) <= 100
        gap = float(row["resident_top_tier_share"]) - float(row["workplace_top_tier_share"])
        assert abs(float(row["wage_tier_gap_pp"]) - gap) < 0.01


def test_lodes_destinations_top8():
    flows = read_csv("commute_destinations.csv")
    assert len(flows) == 133 * 2 * 8
    spots_dest = [r for r in flows if r["fips"] == "51177" and r["direction"] == "destination"]
    assert [(r["other_fips"], int(r["count"])) for r in spots_dest] == [
        ("51177", 16409),
        ("51059", 8356),
        ("51630", 6794),
        ("51179", 6681),
        ("51153", 4421),
        ("51107", 1763),
        ("11001", 1681),
        ("51013", 1191),
    ]
    dc = spots_dest[6]
    assert dc["other_state"] == "DC"
    assert dc["other_name"] == "District of Columbia"
    spots_origin = [r for r in flows if r["fips"] == "51177" and r["direction"] == "origin"]
    assert [(r["other_fips"], int(r["count"])) for r in spots_origin[:4]] == [
        ("51177", 16409),
        ("51179", 4367),
        ("51033", 1876),
        ("51630", 1705),
    ]
    # Ranks are 1..8, counts non-increasing, shares of the right denominator.
    locality = by_fips(read_csv("commute_locality.csv"))
    for fips in SAMPLES:
        for direction, denom_col in (
            ("destination", "resident_jobs"),
            ("origin", "workplace_jobs"),
        ):
            group = [r for r in flows if r["fips"] == fips and r["direction"] == direction]
            assert [int(r["rank"]) for r in group] == list(range(1, 9))
            counts = [int(r["count"]) for r in group]
            assert counts == sorted(counts, reverse=True)
            denom = int(locality[fips][denom_col])
            for r in group:
                assert abs(float(r["share_pct"]) - 100.0 * int(r["count"]) / denom) < 0.01
            assert sum(float(r["share_pct"]) for r in group) <= 100.0


def test_bea_areas_partition_and_samples():
    areas = read_csv("bea_areas.csv")
    # 82 standalone + 23 combined = 105 areas (audit's 106 counted the
    # Virginia state row; see fragment deviation note).
    assert len(areas) == 105
    assert sum(int(r["member_count"]) for r in areas) == 133
    members = [f for r in areas for f in r["member_fips"].split(";")]
    assert sorted(members) == sorted(r["fips"] for r in localities())
    by_id = {r["bea_id"]: r for r in areas}
    combined = by_id["51951"]
    assert combined["bea_name"] == "Spotsylvania + Fredericksburg City"
    assert combined["member_fips"] == "51177;51630"
    assert int(combined["per_capita_pi"]) == 70201
    assert abs(float(combined["transfer_share"]) - 18.9) < 0.05
    assert int(combined["residence_adjustment"]) == 3252983000
    assert int(combined["earnings_inflow"]) == 4956202000
    assert int(combined["earnings_outflow"]) == 1703219000
    arlington = by_id["51013"]
    assert int(arlington["per_capita_pi"]) == 138563
    assert int(arlington["residence_adjustment"]) == -9292205000
    assert int(by_id["51185"]["per_capita_pi"]) == 52930
    assert int(by_id["51939"]["per_capita_pi"]) == 54379
    for row in areas:
        assert int(row["year"]) == 2025
        inflow = int(row["earnings_inflow"])
        outflow = int(row["earnings_outflow"])
        assert int(row["residence_adjustment"]) == inflow - outflow
        for col in ("transfer_share", "net_earnings_share"):
            assert 0 <= float(row[col]) <= 100
        # Proprietors' income can be negative (Norfolk City 2025: -4.086%).
        assert -10 <= float(row["proprietors_share"]) <= 100


def test_bea_crosswalk():
    crosswalk = read_csv("crosswalk_bea.csv")
    assert len(crosswalk) == 133
    assert {r["fips"] for r in crosswalk} == {r["fips"] for r in localities()}
    areas = {r["bea_id"]: r for r in read_csv("bea_areas.csv")}
    for row in crosswalk:
        assert row["bea_id"] in areas
        assert row["bea_name"] == areas[row["bea_id"]]["bea_name"]
        assert row["fips"] in areas[row["bea_id"]]["member_fips"].split(";")


def test_cbp_rows_states_and_samples():
    rows = by_fips(read_csv("cbp_locality.csv"))
    assert set(rows) == {r["fips"] for r in localities()}
    spots = rows["51177"]
    assert int(spots["establishments"]) == 2811
    assert int(spots["employment"]) == 34160
    assert int(spots["establishments_500plus"]) == 1
    assert spots["establishments_500plus_state"] == "residual_exact"
    arlington = rows["51013"]
    assert int(arlington["establishments_500plus"]) == 35
    assert arlington["establishments_500plus_state"] == "published"
    tazewell = rows["51185"]
    assert int(tazewell["establishments_500plus"]) == 0
    assert float(tazewell["employment_500plus_share"]) == 0.0
    assert tazewell["employment_500plus_share_state"] == "exact_zero"
    for row in rows.values():
        assert int(row["year"]) == 2023
        assert row["employment_noise_flag"] in ("G", "H", "J")
        low = int(row["establishments_500plus_min"])
        high = int(row["establishments_500plus_max"])
        assert 0 <= low <= high
        if row["establishments_500plus"]:
            assert low == high == int(row["establishments_500plus"])
        else:
            assert row["establishments_500plus_state"] == "bounded_withheld"
            assert low < high
        share_low = float(row["employment_500plus_share_min"])
        share_high = float(row["employment_500plus_share_max"])
        assert 0 <= share_low <= share_high <= 100
        if row["employment_500plus_share_state"] == "not_published_bounds_only":
            # Employment by size class is not published; no point estimate.
            assert row["employment_500plus_share"] == ""


def test_epi_denominator_samples():
    rows = by_fips(read_csv("epi_ratio.csv"))
    assert set(rows) == {r["fips"] for r in localities()}
    assert int(rows["51177"]["epi_budget_1adult"]) == 68678
    assert int(rows["51013"]["epi_budget_1adult"]) == 77517
    assert int(rows["51185"]["epi_budget_1adult"]) == 40799
    assert int(rows["51590"]["epi_budget_1adult"]) == 36221
    assert all(int(r["epi_budget_1adult"]) > 0 for r in rows.values())


def test_metadata_fragment():
    fragment = json.loads((DATA / "metadata_fragments/residence.json").read_text(encoding="utf-8"))
    assert set(fragment) == {"acs", "lodes", "bea", "cbp", "epi"}
    for source in fragment.values():
        for key in (
            "name",
            "url",
            "vintage",
            "retrieved_at",
            "license",
            "extract_files",
            "extract_rows",
            "checker_baseline",
        ):
            assert key in source, key
    assert fragment["acs"]["checker_baseline"]["sentinel_count"] == 22
    assert fragment["lodes"]["checker_baseline"]["sha256_all_verified"] is True
    assert fragment["lodes"]["checker_baseline"]["wac_total"] == 3957886
    assert fragment["lodes"]["checker_baseline"]["rac_total"] == 3983748
    assert fragment["bea"]["checker_baseline"]["areas"] == 105
    assert fragment["bea"]["checker_baseline"]["suppressed_cells"] == 0
    assert "CC BY-NC-SA" in fragment["epi"]["license"]
