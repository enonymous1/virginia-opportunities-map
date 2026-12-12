"""Build data/site_data.json from the canonical CSVs in data/.

Derived fields (jobs per 100 resident workers, growth, both
pay-vs-make-it ratios, ranks) are computed here from canonical inputs
only -- never hand-typed.

Rank/MOE contract for the frontend: each locality's ``ranks`` maps
metric id -> {"rank": int|null, "total": int, "flagged": bool}.
Locality metrics rank among the 133 localities (total = localities
with a published value); area metrics rank among areas, never 133:
area_median_wage / proj_growth / openings_per_1000 carry the LWDA
rank (total 14), and area_median_wage additionally carries
"msa": {"rank", "total": 15, "flagged"} for the BLS metro/nonmetro
toggle. ``flagged`` is true when the metric's ACS margin of error
exceeds 25% of the estimate (relative MOE > 0.25, computed from
unrounded CSV values): suppress rank emphasis, keep the value.
ACS MOEs ship in ``residence`` as *_moe fields beside their
estimates (median_earnings, ftyr_male, ftyr_female, lfpr, ba_plus,
wfh_share, mean_commute_min, hh_income;
field name is estimate name + "_moe"). Areas carry the same
rank objects under areas.lwda[].ranks / areas.msa[].ranks.
EPI-derived fields (budget + ratios) are
CC BY-NC-SA 4.0; see data/LICENSE and data/NOTICE.
Run with --check in CI to fail when committed JSON drifts.

Usage (single line, PowerShell-safe):
    python tools/build_data.py
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# id: (label, perspective, unit, format, breaks, definition, basis,
#      vintage, diverging, midpoint)
METRIC_ROWS = {
    "weekly_wage": (
        "Average weekly pay per job located here (mean)",
        "workplace",
        "$/week",
        "currency_week",
        [750, 900, 1050, 1250, 1500],
        "Average (mean) pay per covered job located here: total "
        "covered payroll divided by covered jobs (federal job count "
        "-- Quarterly Census of Employment and Wages, QCEW; 2025 "
        "annual). Includes part-time jobs and bonuses, so it is not "
        "the typical job.",
        "Place of work",
        "federal job count (QCEW), 2025 annual",
        False,
        None,
    ),
    "jobs_per_100": (
        "Jobs here per 100 resident workers",
        "workplace",
        "jobs/100",
        "number1",
        [40, 60, 80, 100, 130],
        "Covered jobs here per 100 resident workers (residents "
        "working or actively looking). Reading: 48 = 48 jobs here "
        "per 100 resident workers; over 100 = more jobs than "
        "resident workers (net in-commuting); well below 100 = "
        "most residents work elsewhere. Jobs: federal job count "
        "(QCEW) 2025 average; resident workers: Local Area "
        "Unemployment Statistics (LAUS) 2025 yearly average (11 "
        "months). Excludes most self-employment and military jobs.",
        "Place of work vs residence",
        "federal jobs (QCEW) + resident workers (LAUS), 2025",
        False,
        None,
    ),
    "emp_growth_5yr": (
        "Job growth here, 2020-2025",
        "workplace",
        "%",
        "pct_signed",
        [-10, -5, 0, 5, 10],
        "Percent change in covered jobs located here, 2020 to 2025 "
        "annual averages (federal job count, QCEW). Reading: +5% "
        "means 5% more covered jobs here than in 2020, the pandemic "
        "trough; see the panel for 1- and 10-year growth.",
        "Place of work",
        "federal job count (QCEW), 2020-2025",
        True,
        0,
    ),
    "federal_share": (
        "Federal share of jobs here",
        "workplace",
        "%",
        "pct",
        [1, 3, 6, 10, 20],
        "Share of covered jobs located here whose employer is the "
        "federal government (federal job count, QCEW, 2025 annual). "
        "Reading: 10% means 1 in 10 covered jobs here is a federal "
        "job. Federal contractors count as private employers, not "
        "federal, and uniformed military jobs are generally not in "
        "this count. State, local, and private shares are in the "
        "panel.",
        "Place of work",
        "federal job count (QCEW), 2025 annual",
        False,
        None,
    ),
    "pay_ratio_qcew": (
        "Average local job pay vs one-adult budget",
        "workplace",
        "ratio",
        "ratio",
        [0.7, 0.85, 1.0, 1.15, 1.3],
        "Average pay per job located here divided by a basic "
        "one-adult budget for living here: mean annual pay per "
        "covered job (federal job count, QCEW, 2025, including "
        "part-time jobs and bonuses) divided by the Economic "
        "Policy Institute (EPI) budget (2025 dollars). Reading: "
        "1.00x means pay equals the budget; 0.79x means pay covers "
        "79% of it. A mean, not the typical job.",
        "Place of work vs residence budget",
        "federal job count (QCEW) 2025 / Economic Policy Institute (EPI) 2026 (2025 dollars)",
        True,
        1,
    ),
    "unemployment": (
        "Unemployment rate (residents, yearly average)",
        "residence",
        "%",
        "pct",
        [2.5, 3, 3.5, 4.5, 6],
        "Share of resident workers (working or actively looking) "
        "who are without a job and looking, counted where they live "
        "(resident unemployment program -- Local Area Unemployment "
        "Statistics, LAUS). 2025 yearly average over 11 months "
        "(October 2025 missing in the federal shutdown). Not "
        "seasonally adjusted (not corrected for seasonal swings); "
        "the panel shows the latest preliminary (early-estimate) "
        "month and the year-ago change.",
        "Place of residence",
        "resident unemployment (LAUS), 2025 yearly average (11 months)",
        False,
        None,
    ),
    "median_earnings": (
        "Median earnings, all workers (residents)",
        "residence",
        "$/year",
        "currency",
        [38000, 45000, 55000, 70000, 90000],
        "Typical (median) earnings of workers who live here, "
        "wherever their job is: the middle worker, half earning "
        "more and half less (resident survey -- American Community "
        "Survey, ACS, 2024 5-year; all workers including part-time). "
        "Margins of error (uncertainty ranges) are in the panel.",
        "Place of residence",
        "resident survey (ACS), 2024 5-year",
        False,
        None,
    ),
    "lfpr": (
        "Share of adults working or looking for work (residents)",
        "residence",
        "%",
        "pct",
        [45, 52, 58, 63, 68],
        "Share of residents age 16 and older who are working or "
        "actively looking for work (resident survey -- American "
        "Community Survey, ACS, 2024 5-year). The rest are mostly "
        "retired, in school, caregiving, or not looking, so low "
        "values often mean an older population, not necessarily a "
        "weak labor market.",
        "Place of residence",
        "resident survey (ACS), 2024 5-year",
        False,
        None,
    ),
    "ba_plus": (
        "Share with a bachelor's degree or higher (residents)",
        "residence",
        "%",
        "pct",
        [15, 22, 30, 40, 52],
        "Share of residents age 25 and older whose highest "
        "education is a bachelor's degree or higher (resident "
        "survey -- American Community Survey, ACS, 2024 5-year).",
        "Place of residence",
        "resident survey (ACS), 2024 5-year",
        False,
        None,
    ),
    "in_locality_share": (
        "Share of residents who work in their home locality",
        "residence",
        "%",
        "pct",
        [15, 25, 35, 45, 55],
        "Share of residents with covered jobs whose job is in "
        "their home locality (Census job flows -- Longitudinal "
        "Employer-Household Dynamics Origin-Destination Employment "
        "Statistics, LODES, 2024). Reading: 25% means a quarter of "
        "resident job-holders work in the home locality and the "
        "rest commute out. Jobs, not people; self-employment "
        "excluded.",
        "Residence to workplace flow",
        "Census job flows (LODES), 2024",
        False,
        None,
    ),
    "mean_commute": (
        "Average commute (residents)",
        "residence",
        "minutes",
        "minutes",
        [20, 24, 28, 32, 37],
        "Average (mean) one-way travel time to work for residents "
        "who travel to a workplace (resident survey -- American "
        "Community Survey, ACS, 2024 5-year). People who work from "
        "home are not in this average; their share is in the panel.",
        "Place of residence",
        "resident survey (ACS), 2024 5-year",
        False,
        None,
    ),
    "area_median_wage": (
        "Typical (median) yearly pay, all occupations (region)",
        "area",
        "$/year",
        "currency",
        [44000, 50000, 58000, 70000, 85000],
        "Typical (median) yearly pay across all occupations in "
        "the named wider region -- the middle worker, half earning "
        "more and half less (pay-by-occupation survey -- "
        "Occupational Employment and Wage Statistics, OEWS, May "
        "2025). A region figure, not a locality figure; "
        "workforce-region figures are modeled by Virginia Works.",
        "Region (named area)",
        "pay by occupation (OEWS), May 2025",
        False,
        None,
    ),
    "proj_growth": (
        "Projected job growth 2022-2032 (workforce region)",
        "area",
        "%",
        "pct_signed",
        [-2, 0, 2, 4, 6],
        "Projected percent change in jobs in the workforce "
        "region (Local Workforce Development Area, LWDA) from 2022 "
        "to 2032 (Virginia Works long-term projections). Reading: "
        "+5% means 5% more jobs in the region in 2032 than in "
        "2022, if the projection holds. Published by workforce "
        "region only, not by locality or metro area.",
        "Workforce region (LWDA)",
        "Virginia Works projections, 2022-2032",
        True,
        0,
    ),
    "openings_per_1000": (
        "Projected yearly openings per 1,000 jobs (workforce region)",
        "area",
        "openings/1,000",
        "number1",
        [90, 105, 115, 125, 140],
        "Projected job openings each year for every 1,000 jobs "
        "in the workforce region (Local Workforce Development "
        "Area, LWDA), 2022-2032, all occupations (Virginia Works "
        "projections). Reading: 120 means about 120 openings a "
        "year per 1,000 jobs. Most replace people who leave "
        "(retire or switch occupations); only some are new jobs "
        "from growth.",
        "Workforce region (LWDA)",
        "Virginia Works projections, 2022-2032",
        False,
        None,
    ),
}

METRICS = {
    metric_id: {
        "label": row[0],
        "perspective": row[1],
        "unit": row[2],
        "format": row[3],
        "breaks": row[4],
        "definition": row[5],
        "basis": row[6],
        "vintage": row[7],
        "diverging": row[8],
        "midpoint": row[9],
    }
    for metric_id, row in METRIC_ROWS.items()
}

INDUSTRY_LABELS = {
    "ind_agriculture_mining_share": "Agriculture & mining",
    "ind_construction_share": "Construction",
    "ind_manufacturing_share": "Manufacturing",
    "ind_wholesale_trade_share": "Wholesale trade",
    "ind_retail_trade_share": "Retail trade",
    "ind_transportation_utilities_share": "Transportation & utilities",
    "ind_information_share": "Information",
    "ind_finance_real_estate_share": "Finance & real estate",
    "ind_professional_admin_share": "Professional & admin",
    "ind_education_health_share": "Education & health",
    "ind_arts_food_share": "Arts, food & hospitality",
    "ind_other_services_share": "Other services",
    "ind_public_administration_share": "Public administration",
}


def read_csv(name: str) -> list[dict]:
    with (DATA / name).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def num(value, digits=None):
    if value is None or value == "":
        return None
    out = float(value)
    if digits is not None:
        out = round(out, digits)
    return int(out) if out == int(out) and digits is None else out


def by_fips(rows: list[dict]) -> dict:
    return {row["fips"]: row for row in rows}


def ranks(values: dict) -> dict:
    """Rank 1 = highest value; None stays None. Ties share the rank."""
    ordered = sorted(
        ((key, v) for key, v in values.items() if v is not None),
        key=lambda item: -item[1],
    )
    out = {key: None for key in values}
    last_value, last_rank = None, 0
    for index, (key, value) in enumerate(ordered, start=1):
        if value != last_value:
            last_rank, last_value = index, value
        out[key] = last_rank
    return out


# ACS-backed metrics and their canonical MOE columns. Relative
# MOE above this threshold flags the rank as noise (methodology).
MOE_COLUMNS = {
    "median_earnings": ("median_earnings", "median_earnings_moe"),
    "lfpr": ("lfpr", "lfpr_moe"),
    "ba_plus": ("ba_plus_share", "ba_plus_moe"),
    "mean_commute": ("mean_commute_min", "mean_commute_moe"),
}
RELATIVE_MOE_FLAG = 0.25

# Area metrics rank among areas (LWDA system; area_median_wage
# also carries the MSA-system rank for the toggle).
AREA_METRICS = ("area_median_wage", "proj_growth", "openings_per_1000")


def rank_flagged(acs_row: dict, metric: str) -> bool:
    columns = MOE_COLUMNS.get(metric)
    if not columns:
        return False
    value, moe = acs_row.get(columns[0]), acs_row.get(columns[1])
    if not value or not moe or float(value) == 0:
        return False
    return abs(float(moe) / float(value)) > RELATIVE_MOE_FLAG


def rank_entry(rank, total: int, flagged: bool = False) -> dict:
    return {"rank": rank, "total": total, "flagged": bool(flagged)}


def build() -> dict:
    localities = read_csv("localities.csv")
    lwda_x = by_fips(read_csv("crosswalk_lwda.csv"))
    msa_x = by_fips(read_csv("crosswalk_msa.csv"))
    bea_x = by_fips(read_csv("crosswalk_bea.csv"))
    qcew = by_fips(read_csv("qcew_locality.csv"))
    quarterly = by_fips(read_csv("qcew_quarterly.csv"))
    acs = by_fips(read_csv("acs_residents.csv"))
    commute = by_fips(read_csv("commute_locality.csv"))
    cbp = by_fips(read_csv("cbp_locality.csv"))
    epi = by_fips(read_csv("epi_ratio.csv"))

    history: dict[str, list] = {}
    state_history = {}
    for row in read_csv("qcew_history.csv"):
        entry = [int(row["year"]), num(row["employment"]), num(row["avg_weekly_wage"])]
        if row["fips"] == "51000":
            state_history[int(row["year"])] = row
        elif row["is_ghost"] != "1":
            history.setdefault(row["fips"], []).append(entry)
    for rows in history.values():
        rows.sort()

    sectors: dict[str, list] = {}
    for row in read_csv("qcew_sectors.csv"):
        sectors.setdefault(row["fips"], []).append(
            {
                "code": row["sector_code"],
                "name": row["sector_name"],
                "employment": num(row["employment"]),
                "weekly_wage": num(row["avg_weekly_wage"]),
                "suppressed": row["suppressed"] == "1",
            }
        )
    for rows in sectors.values():
        rows.sort(key=lambda s: -(s["employment"] or 0))

    destinations: dict[str, dict] = {}
    for row in read_csv("commute_destinations.csv"):
        bucket = destinations.setdefault(row["fips"], {"destinations": [], "origins": []})
        key = "destinations" if row["direction"] == "destination" else "origins"
        bucket[key].append(
            {
                "name": row["other_name"],
                "state": row["other_state"],
                "count": num(row["count"]),
                "share": num(row["share_pct"], 1),
            }
        )

    laus: dict[str, dict] = {}
    monthly: dict[str, list] = {}
    for row in read_csv("laus_monthly.csv"):
        if int(row["month"]) == 13:
            laus.setdefault(row["fips"], {})[int(row["year"])] = row
        else:
            monthly.setdefault(row["fips"], []).append(row)
    for rows in monthly.values():
        rows.sort(key=lambda r: (int(r["year"]), int(r["month"])))

    bea_areas = {row["bea_id"]: row for row in read_csv("bea_areas.csv")}
    oews_areas = read_csv("oews_areas.csv")
    lwda_areas = {r["area_id"]: r for r in oews_areas if r["area_system"] == "lwda"}
    msa_partition = {
        r["area_id"]: r for r in oews_areas if r["partition"] == "1" and r["area_system"] != "lwda"
    }

    def msa_record(fips: str) -> dict:
        cross = msa_x[fips]
        area_id = cross["msa_id"]
        if cross["va_part"] == "1":
            area_id = "S" + area_id[1:]
        return msa_partition[area_id]

    proj_total = {}
    for row in read_csv("projections_lwda.csv"):
        if row["occupation_code"] == "00-0000":
            proj_total[row["proj_lwda_id"]] = row
    openings_total = {}
    top_growth: dict[str, list] = {}
    for row in read_csv("projections_openings.csv"):
        if row["occupation_code"] == "00-0000":
            openings_total[row["proj_lwda_id"]] = row
        elif row["kind"] == "top_growth" and row["base_emp"] and row["proj_emp"]:
            top_growth.setdefault(row["proj_lwda_id"], []).append(
                {
                    "title": row["occupation_title"],
                    "change_pct": round(
                        (float(row["proj_emp"]) - float(row["base_emp"]))
                        / float(row["base_emp"])
                        * 100,
                        1,
                    ),
                    "annual_openings": num(row["annual_openings"], 0),
                }
            )
    for rows in top_growth.values():
        rows.sort(key=lambda r: -(r["change_pct"] or 0))

    def openings_per_1000(lwda_id: str):
        total = openings_total.get(lwda_id)
        if not total or not total["annual_openings"] or not total["base_emp"]:
            return None
        return round(float(total["annual_openings"]) / float(total["base_emp"]) * 1000, 1)

    def openings_record(row: dict | None) -> dict | None:
        """Decade openings split (2022-2032) exactly as published:
        replacements + growth_openings = total_openings, with
        negative growth preserved (never floored at zero). The
        chart divides by ten for an average year; shipping the
        decade integers keeps the split reconcilable to the CSV."""
        if not row or not row.get("replacements"):
            return None
        return {
            "base_emp": num(row["base_emp"]),
            "replacements": num(row["replacements"]),
            "growth_openings": num(row["growth_openings"]),
            "total_openings": num(row["total_openings"]),
            "annual_openings": num(row["annual_openings"], 1),
        }

    state_openings = next(
        (
            row
            for row in read_csv("projections_state.csv")
            if row["period_label"] == "LT 2022-2032" and row["occupation_code"] == "00-0000"
        ),
        None,
    )

    out_localities = []
    metric_values: dict[str, dict] = {metric: {} for metric in METRICS}
    for loc in localities:
        fips = loc["fips"]
        q, a, c = qcew[fips], acs[fips], commute[fips]
        annual = laus[fips][2025]
        jobs_per_100 = round(float(q["employment"]) / float(annual["labor_force"]) * 100, 1)
        hist = {year: emp for year, emp, _wage in history[fips]}

        def growth(years: int, hist=hist):
            base = hist.get(2025 - years)
            return round((hist[2025] - base) / base * 100, 1) if base else None

        months = monthly[fips]
        latest = months[-1]
        year_ago = next(
            (
                r
                for r in months
                if int(r["year"]) == int(latest["year"]) - 1
                and int(r["month"]) == int(latest["month"])
            ),
            None,
        )
        yoy = None
        if year_ago and year_ago["missing"] != "1" and latest["missing"] != "1":
            yoy = round(float(latest["rate"]) - float(year_ago["rate"]), 1)
        recent = [
            [
                f"{r['year']}-{int(r['month']):02d}",
                None if r["missing"] == "1" else num(r["rate"], 1),
            ]
            for r in months[-36:]
        ]
        lwda_id = lwda_x[fips]["lwda_id"]
        lwda_median = num(lwda_areas[lwda_id]["median_wage"])
        msa_rec = msa_record(fips)
        epi_budget = num(epi[fips]["epi_budget_1adult"])
        ratio_qcew = round(float(q["avg_annual_pay"]) / epi_budget, 2)
        ratio_oews = round(lwda_median / epi_budget, 2)
        proj = proj_total.get(lwda_id, {})
        bea_row = bea_areas[bea_x[fips]["bea_id"]]
        cbp_row = cbp[fips]

        metrics = {
            "weekly_wage": num(q["avg_weekly_wage"]),
            "jobs_per_100": jobs_per_100,
            "emp_growth_5yr": growth(5),
            "federal_share": num(q["federal_share"], 1),
            "pay_ratio_qcew": ratio_qcew,
            "unemployment": num(annual["rate"], 1),
            "median_earnings": num(a["median_earnings"]),
            "lfpr": num(a["lfpr"], 1),
            "ba_plus": num(a["ba_plus_share"], 1),
            "in_locality_share": num(c["in_locality_share"], 1),
            "mean_commute": num(a["mean_commute_min"], 1),
            "area_median_wage": lwda_median,
            "proj_growth": num(proj.get("change_pct"), 1),
            "openings_per_1000": openings_per_1000(lwda_id),
        }
        for metric, value in metrics.items():
            metric_values[metric][fips] = value

        out_localities.append(
            {
                "fips": fips,
                "slug": loc["slug"],
                "name": loc["locality"],
                "type": loc["locality_type"],
                "region": loc.get("region", ""),
                "lwda": {"id": lwda_id, "name": lwda_x[fips]["lwda_name"]},
                "msa": {
                    "id": msa_rec["area_id"],
                    "name": msa_rec["area_name"],
                    "va_part": msa_x[fips]["va_part"] == "1",
                },
                "metrics": metrics,
                "ranks": {},
                "workplace": {
                    "employment": num(q["employment"]),
                    "establishments": num(q["establishments"]),
                    "weekly_wage": num(q["avg_weekly_wage"]),
                    "annual_pay": num(q["avg_annual_pay"]),
                    "jobs_per_100": jobs_per_100,
                    "growth1": growth(1),
                    "growth5": growth(5),
                    "growth10": growth(10),
                    "shares": {
                        "federal": num(q["federal_share"], 1),
                        "state": num(q["state_share"], 1),
                        "local": num(q["local_share"], 1),
                        "private": num(q["private_share"], 1),
                    },
                    "sectors": sectors[fips][:8],
                    # Names only, never values: the sector chart
                    # shows withheld industries as hatched rows
                    # with no bar length, so a withheld industry
                    # is visible without implying a size.
                    "suppressed_sectors": sorted(
                        s["name"] for s in sectors[fips] if s["suppressed"]
                    ),
                    "suppressed_sector_count": sum(1 for s in sectors[fips] if s["suppressed"]),
                    "sector_count": len(sectors[fips]),
                    "quarterly": {
                        "label": quarterly[fips]["quarter_label"],
                        "employment": num(quarterly[fips]["employment"]),
                        "weekly_wage": num(quarterly[fips]["avg_weekly_wage"]),
                        "oty_emp_pct": num(quarterly[fips]["oty_emp_pct"], 1),
                        "oty_wage_pct": num(quarterly[fips]["oty_wage_pct"], 1),
                    },
                    "history": history[fips],
                    "cbp": {
                        "year": num(cbp_row["year"]),
                        "establishments": num(cbp_row["establishments"]),
                        "employment_500plus_share": num(cbp_row["employment_500plus_share"], 1),
                        "employment_500plus_share_min": num(
                            cbp_row["employment_500plus_share_min"], 1
                        ),
                        "employment_500plus_share_max": num(
                            cbp_row["employment_500plus_share_max"], 1
                        ),
                        "employment_500plus_share_state": cbp_row["employment_500plus_share_state"],
                        "establishments_500plus": num(cbp_row["establishments_500plus"]),
                    },
                },
                "residence": {
                    "labor_force": num(annual["labor_force"]),
                    "unemp_annual": num(annual["rate"], 1),
                    "unemp_annual_label": "2025 yearly average (11 months; Oct 2025 missing)",
                    "unemp_latest": {
                        "label": f"{latest['year']}-{int(latest['month']):02d}",
                        "rate": num(latest["rate"], 1),
                        "preliminary": latest["preliminary"] == "1",
                    },
                    "unemp_yoy_change": yoy,
                    "laus_recent": recent,
                    "median_earnings": num(a["median_earnings"]),
                    "median_earnings_moe": num(a["median_earnings_moe"]),
                    "ftyr_male": num(a["ftyr_male"]),
                    "ftyr_male_moe": num(a["ftyr_male_moe"]),
                    "ftyr_female": num(a["ftyr_female"]),
                    "ftyr_female_moe": num(a["ftyr_female_moe"]),
                    "lfpr": num(a["lfpr"], 1),
                    "lfpr_moe": num(a["lfpr_moe"], 1),
                    "ba_plus": num(a["ba_plus_share"], 1),
                    "ba_plus_moe": num(a["ba_plus_moe"], 1),
                    "wfh_share": num(a["wfh_share"], 1),
                    "wfh_share_moe": num(a["wfh_moe"], 1),
                    "mean_commute_min": num(a["mean_commute_min"], 1),
                    "mean_commute_min_moe": num(a["mean_commute_moe"], 1),
                    "hh_income": num(a["hh_income"]),
                    "hh_income_moe": num(a["hh_income_moe"]),
                    "acs_unemp_rate": num(a["acs_unemp_rate"], 1),
                    "industry_mix": sorted(
                        (
                            {"name": label, "share": num(a[column], 1)}
                            for column, label in INDUSTRY_LABELS.items()
                        ),
                        key=lambda item: -(item["share"] or 0),
                    ),
                },
                "commute": {
                    "resident_jobs": num(c["resident_jobs"]),
                    "workplace_jobs": num(c["workplace_jobs"]),
                    "in_locality_share": num(c["in_locality_share"], 1),
                    "in_state_share": num(c["in_state_share"], 1),
                    "wage_tier_gap_pp": num(c["wage_tier_gap_pp"], 1),
                    "resident_top_tier_share": num(c["resident_top_tier_share"], 1),
                    "workplace_top_tier_share": num(c["workplace_top_tier_share"], 1),
                    "destinations": destinations[fips]["destinations"][:5],
                    "origins": destinations[fips]["origins"][:5],
                },
                "area": {
                    "lwda_median_wage": lwda_median,
                    "msa_median_wage": num(msa_rec["median_wage"]),
                    "proj_growth_pct": num(proj.get("change_pct"), 1),
                    "openings_per_1000": openings_per_1000(lwda_id),
                    "top_growth": top_growth.get(lwda_id, [])[:5],
                },
                "pay_vs_make_it": {
                    "epi_budget": epi_budget,
                    "ratio_qcew_mean": ratio_qcew,
                    "ratio_oews_median": ratio_oews,
                    "oews_area_name": lwda_x[fips]["lwda_name"],
                },
                "bea": {
                    "id": bea_row["bea_id"],
                    "name": bea_row["bea_name"],
                    "member_count": num(bea_row["member_count"]),
                    "per_capita_pi": num(bea_row["per_capita_pi"]),
                    "transfer_share": num(bea_row["transfer_share"], 1),
                    "proprietors_share": num(bea_row["proprietors_share"], 1),
                    "residence_adjustment": num(bea_row["residence_adjustment"]),
                    "net_earnings_share": num(bea_row["net_earnings_share"], 1),
                },
            }
        )

    # Locality metrics rank among localities; area metrics rank
    # among the areas themselves (14 LWDA / 15 MSA partition),
    # so every member locality of an area shares its area rank.
    lwda_values = {
        "area_median_wage": {
            area_id: num(row["median_wage"]) for area_id, row in lwda_areas.items()
        },
        "proj_growth": {
            area_id: num(proj_total.get(area_id, {}).get("change_pct"), 1) for area_id in lwda_areas
        },
        "openings_per_1000": {area_id: openings_per_1000(area_id) for area_id in lwda_areas},
    }
    msa_median_values = {area_id: num(row["median_wage"]) for area_id, row in msa_partition.items()}
    lwda_ranks = {m: ranks(v) for m, v in lwda_values.items()}
    lwda_totals = {
        m: sum(1 for v in values.values() if v is not None) for m, values in lwda_values.items()
    }
    msa_median_ranks = ranks(msa_median_values)
    msa_total = sum(1 for v in msa_median_values.values() if v is not None)
    metric_ranks = {m: ranks(v) for m, v in metric_values.items() if m not in AREA_METRICS}
    metric_totals = {
        m: sum(1 for v in metric_values[m].values() if v is not None) for m in metric_ranks
    }
    for loc in out_localities:
        fips = loc["fips"]
        entries = {}
        for metric in METRICS:
            if metric in AREA_METRICS:
                area_id = loc["lwda"]["id"]
                entry = rank_entry(lwda_ranks[metric][area_id], lwda_totals[metric])
                if metric == "area_median_wage":
                    entry["msa"] = rank_entry(msa_median_ranks[loc["msa"]["id"]], msa_total)
                entries[metric] = entry
            else:
                entries[metric] = rank_entry(
                    metric_ranks[metric][fips],
                    metric_totals[metric],
                    rank_flagged(acs[fips], metric),
                )
        loc["ranks"] = entries

    lwda_members: dict[str, list] = {}
    msa_members: dict[str, list] = {}
    for loc in localities:
        lwda_members.setdefault(lwda_x[loc["fips"]]["lwda_id"], []).append(loc["slug"])
        msa_members.setdefault(msa_record(loc["fips"])["area_id"], []).append(loc["slug"])

    areas = {
        "lwda": [
            {
                "id": area_id,
                "name": row["area_name"],
                "member_slugs": sorted(lwda_members[area_id]),
                "median_wage": num(row["median_wage"]),
                "employment": num(row["employment"]),
                "proj_growth_pct": num(proj_total.get(area_id, {}).get("change_pct"), 1),
                "openings_per_1000": openings_per_1000(area_id),
                "openings": openings_record(openings_total.get(area_id)),
                "ranks": {
                    metric: rank_entry(lwda_ranks[metric][area_id], lwda_totals[metric])
                    for metric in AREA_METRICS
                },
            }
            for area_id, row in sorted(lwda_areas.items())
        ],
        "msa": [
            {
                "id": area_id,
                "name": row["area_name"],
                "va_part": row["va_part"] == "1",
                "member_slugs": sorted(msa_members[area_id]),
                "median_wage": num(row["median_wage"]),
                "employment": num(row["employment"]),
                "ranks": {"area_median_wage": rank_entry(msa_median_ranks[area_id], msa_total)},
            }
            for area_id, row in sorted(msa_partition.items())
        ],
    }
    ghost = [
        {
            "fips": row["fips"],
            "name": row["name"],
            "state": row["state"],
            "weekly_wage": num(row["qcew_avg_weekly_wage"]),
            "employment": num(row["qcew_employment"]),
            "unemp_annual": num(row["laus_annual_rate"], 1),
            "unemp_latest_rate": num(row["laus_latest_rate"], 1),
            "unemp_latest_label": row["laus_latest_label"],
        }
        for row in read_csv("ghost_counties.csv")
    ]

    state_row = state_history[2025]
    state_oews = next(r for r in oews_areas if r["area_system"] == "state")
    return {
        "meta": {
            "title": "Where Work Pays in Virginia",
            "generated": "2026-12-11",
            "vintages": {
                "qcew": "2025 yearly; latest quarter Apr-Jun 2026",
                "laus": "through Sep 2026, preliminary, will be revised; 2025 yearly average",
                "acs": "2024 5-year",
                "lodes": "2024",
                "oews": "May 2025",
                "projections": "2022-2032 long-term / 2025-2027 short-term",
                "bea": "2025",
                "cbp": "2023",
                "epi": "2026 edition, 2025 dollars (one-adult budget)",
            },
            "state": {
                "weekly_wage": num(state_row["avg_weekly_wage"]),
                "employment": num(state_row["employment"]),
                "annual_pay": num(state_row["avg_annual_pay"]),
                "median_wage_oews": num(state_oews["median_wage"]),
                "mean_wage_oews": num(state_oews["mean_wage"]),
                # Statewide projection as published; region
                # projections are modeled separately and do not
                # sum exactly to this figure.
                "openings": openings_record(state_openings),
            },
        },
        "metrics": METRICS,
        "localities": out_localities,
        "areas": areas,
        "ghost": ghost,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="fail if committed site_data.json drifts"
    )
    args = parser.parse_args(argv)
    payload = build()
    text = json.dumps(payload, separators=(",", ":")) + "\n"
    output = DATA / "site_data.json"
    if args.check:
        if not output.exists() or output.read_text(encoding="utf-8") != text:
            print("data/site_data.json is stale; run tools/build_data.py", file=sys.stderr)
            return 1
        print("data/site_data.json is in sync")
        return 0
    output.write_text(text, encoding="utf-8")
    print(
        f"Wrote {output.relative_to(ROOT)}: {output.stat().st_size:,} "
        f"bytes, {len(payload['localities'])} localities, "
        f"{len(payload['ghost'])} ghost counties"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
