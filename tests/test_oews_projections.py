"""Guards for OEWS + projections extracts (audit sections 3, 4, 9)."""

import csv
import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DATA = REPO / "data"


def load_csv(name):
    with (DATA / name).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def load_occupations():
    return json.loads((DATA / "oews_occupations.json").read_text(encoding="utf-8"))


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_oews_areas_shape_and_samples():
    rows = load_csv("oews_areas.csv")
    assert len(rows) == 34  # state + 14 LWDA + 11 MSA + 4 VA-Part + 4 nonmetro
    by_key = {(r["area_system"], r["area_id"]): r for r in rows}
    state = by_key[("state", "000000")]
    assert int(state["employment"]) == 4109320
    assert int(state["median_wage"]) == 55690
    assert int(state["mean_wage"]) == 74040
    bay = by_key[("lwda", "000453")]
    assert int(bay["median_wage"]) == 49590
    wash_va = by_key[("msa_va_part", "S47900")]
    assert int(wash_va["median_wage"]) == 65550
    assert wash_va["partition"] == "1"
    wash_full = by_key[("msa", "047900")]
    assert int(wash_full["median_wage"]) == 71060
    assert wash_full["partition"] == "0"
    partition = [r for r in rows if r["partition"] == "1"]
    assert len(partition) == 15
    assert sum(1 for r in rows if r["area_system"] == "lwda") == 14


def test_oews_occupations_samples_and_states():
    payload = load_occupations()
    assert len(payload["areas"]["lwda"]) == 14
    assert sum(1 for a in payload["areas"]["msa"] if a["partition"]) == 15
    occupations = payload["occupations"]
    assert len(occupations) == 789
    assert sum(1 for o in occupations if o["level"] == "major") == 22
    by_code = {o["code"]: o for o in occupations}
    dev = by_code["15-1252"]
    assert dev["state"]["emp"] == 88280
    assert dev["state"]["median"] == 136460
    assert dev["state"]["entry"] is not None
    assert dev["state"]["experienced"] is not None
    assert dev["lwda"]["000453"]["emp"] == 1950
    assert dev["lwda"]["000453"]["median"] == 128480
    assert dev["msa"]["S47900"]["emp"] == 54240
    assert dev["msa"]["S47900"]["median"] == 157770
    assert dev["high_demand"] is True
    # Share recomputed from area employment.
    bay_emp = 175230
    assert abs(dev["lwda"]["000453"]["share_pct"] - 100 * 1950 / bay_emp) < 0.01
    # Suppression is explicit, never zero-filled.
    for occ in occupations:
        for cell in list(occ["lwda"].values()) + list(occ["msa"].values()):
            assert cell["status"] in ("ok", "suppressed")
            assert cell["emp"] != 0
            if cell["status"] == "suppressed":
                assert cell["emp"] is None or cell["median"] is None
    assert (DATA / "oews_occupations.json").stat().st_size < 4_000_000


def test_high_demand_flags():
    payload = load_occupations()
    flagged = [o for o in payload["occupations"] if o["high_demand"]]
    # 361 codes on the 2024 list; 5 use SOC codes absent from OEWS.
    assert len(flagged) == 356
    assert all(o["level"] == "detailed" for o in flagged)


def test_projections_lwda_and_state():
    lwda = load_csv("projections_lwda.csv")
    assert len({r["proj_lwda_id"] for r in lwda}) == 14
    assert "000454" not in {r["proj_lwda_id"] for r in lwda}  # Peninsula merged
    bay_total = next(
        r for r in lwda if r["proj_lwda_id"] == "000453" and r["occupation_code"] == "00-0000"
    )
    assert (int(bay_total["base_emp"]), int(bay_total["proj_emp"])) == (187370, 198338)
    hampton_total = next(
        r for r in lwda if r["proj_lwda_id"] == "000456" and r["occupation_code"] == "00-0000"
    )
    assert int(hampton_total["base_emp"]) == 808490
    for row in lwda:
        if row["suppressed"] == "1":
            assert row["base_emp"] == "" and row["proj_emp"] == ""
        else:
            base, proj = int(row["base_emp"]), int(row["proj_emp"])
            assert int(row["change"]) == proj - base
            if base:
                assert abs(float(row["change_pct"]) - 100 * (proj - base) / base) < 0.01

    state = load_csv("projections_state.csv")
    assert {r["period_label"] for r in state} == {"LT 2022-2032", "ST 2025-2027"}
    lt_dev = next(
        r
        for r in state
        if r["period_label"] == "LT 2022-2032" and r["occupation_code"] == "15-1252"
    )
    assert (int(lt_dev["base_emp"]), int(lt_dev["proj_emp"])) == (86614, 105116)
    assert abs(float(lt_dev["change_pct"]) - 21.36) < 0.01
    st_total = next(
        r
        for r in state
        if r["period_label"] == "ST 2025-2027" and r["occupation_code"] == "00-0000"
    )
    assert int(st_total["replacements"]) == 920875
    assert int(st_total["growth_openings"]) == 62565
    assert int(st_total["total_openings"]) == 983440


def test_openings_identity_and_reconciliation():
    openings = load_csv("projections_openings.csv")
    assert len(openings) == 14 * (23 + 20 + 20)
    lwda = {(r["proj_lwda_id"], r["occupation_code"]): r for r in load_csv("projections_lwda.csv")}
    for row in openings:
        if row["suppressed"] == "1":
            assert row["total_openings"] == ""
            continue
        assert int(row["replacements"]) + int(row["growth_openings"]) == int(row["total_openings"])
        assert abs(float(row["annual_openings"]) - int(row["total_openings"]) / 10) < 0.05
        # Every openings row reconciles with iomatrix employment.
        matrix = lwda[(row["proj_lwda_id"], row["occupation_code"])]
        assert int(matrix["base_emp"]) == int(row["base_emp"])
        assert int(matrix["proj_emp"]) == int(row["proj_emp"])
    bay = next(
        r for r in openings if r["proj_lwda_id"] == "000453" and r["occupation_code"] == "00-0000"
    )
    assert int(bay["replacements"]) == 213434
    assert int(bay["total_openings"]) == 224402


def test_occupation_projection_enrichment():
    by_code = {o["code"]: o for o in load_occupations()["occupations"]}
    dev = by_code["15-1252"]
    assert abs(dev["proj_state_pct"] - 21.36) < 0.01
    assert abs(dev["proj_lwda_pct"]["000453"] - 19.13) < 0.01
    assert dev["openings_note"] is None  # not major, not top-20 anywhere
    major = by_code["15-0000"]
    assert major["openings_note"] and "major-group" in major["openings_note"]
    nurse = by_code["29-1171"]
    assert nurse["openings_note"] and "Bay Consortium" in nurse["openings_note"]


def test_pdf_parser_wrapped_titles_and_suppression():
    tool = load_tool("projections_data")
    text = "\n".join(
        [
            "                              Occupation Employment and Projections",
            "                                                   Long Term (Period=         32)",
            "Total, All Occupations                              187,370"
            "         198,338         5.85%    213,434      10,968       224,402",
            "Business and Financial Operations                       13,096"
            "          14,251         8.82%     10,879       1,155        12,034",
            "Occupations",
            "Community and Social Service Occupations                  ***"
            "           ***            ***      ***         ***            ***",
            "",
            "Note: Asterisks (***) indicate non-disclosable data..",
        ]
    )
    sections = tool.parse_profile(text)
    rows = sections["lt_major"]
    assert [r["title"] for r in rows] == [
        "Total, All Occupations",
        "Business and Financial Operations Occupations",
        "Community and Social Service Occupations",
    ]
    assert rows[2]["suppressed"] is True
    assert rows[0]["total_openings"] == 224402


def test_metadata_fragment():
    fragment = json.loads(
        (DATA / "metadata_fragments" / "oews_projections.json").read_text(encoding="utf-8")
    )
    assert fragment["oews"]["checker_baseline"]["state_median_wage"] == 55690
    assert fragment["high_demand"]["codes"] == 361
    assert fragment["high_demand"]["matched_occupations"] == 356
    reconciliation = fragment["projections"]["reconciliation"]
    assert len(reconciliation) == 15  # 14 LWDAs + state
    assert all(v["exact_matches"] == 23 and not v["mismatches"] for v in reconciliation.values())
    assert "Greater-Peninsula" in fragment["projections"]["notes"]
