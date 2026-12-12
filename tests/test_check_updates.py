"""Offline guards for tools/check_updates.py (no network).

The checker diffs live signals against baselines recorded in
data/source_metadata.json; these tests use recorded-baseline
fixtures (the companion-map pattern) so they pass before the
coordinator merges the real baselines and after every refresh.
They pin: a missing baseline fires instead of silently never
firing, status codes alone never read as publication (Census WAF
fake-206, soft-404 pages), the known-block routes stay designed
around (data.bls.gov / api.bls.gov, summary files, library
listing), and the drift thresholds that go into the tracking
issue.
"""

import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_updates  # noqa: E402
from check_updates import Finding, Response  # noqa: E402


def fake_fetcher(responses):
    """Fetcher stub: responses maps a URL substring to a Response
    or a (status, body) / (status, headers, body) tuple."""

    def fetch(url, timeout=60, headers=None, method="GET"):
        for needle, response in responses.items():
            if needle in url:
                return response
        raise AssertionError(f"unexpected fetch: {method} {url}")

    return fetch


def actionable(findings):
    return [finding.actionable for finding in findings]


# --- baselines, tolerance, identity ----------------------------------


def test_missing_baselines_fire_never_crash():
    # Empty metadata (coordinator has not merged fragments yet):
    # every probe that can run offline of its baseline must say so
    # actionably; none may raise KeyError or pass silently.
    for key, _label, probe in check_updates.PROBES:
        findings = []
        try:
            probe(
                {},
                findings,
                fetcher=fake_fetcher(
                    {
                        "package_show": (
                            200,
                            json.dumps(
                                {"result": {"metadata_modified": "2030-01-01", "resources": []}}
                            ).encode(),
                        ),
                        "api.bls.gov": (200, b"{}"),
                        "lmi-download-center-library": (
                            200,
                            b"IOWage-2030-00.csv "
                            b"https://virginiaworks.gov/wp-content/"
                            b"uploads/2030/06/iomatrix.zip",
                        ),
                        "version.txt": (
                            200,
                            b"LEHD Origin-Destination Employment Statistics (LODES)\n"
                            b"VA (Virginia)\n"
                            b"Data Vintage: 20300101\n"
                            b"Release Format Version 8.5\n",
                        ),
                        "apps.bea.gov": Response(200, {"last-modified": "Wed, 01 Jan 2030"}, b""),
                    }
                ),
            )
        except AssertionError:
            raise
        except Exception as exc:  # noqa: BLE001 - failure is the point
            raise AssertionError(f"{key} probe crashed: {exc}") from exc
        assert any(actionable(findings)), key
        assert any("source_metadata.json" in f.text for f in findings), key


def test_checker_identity_and_no_hardcoded_vintages():
    source = (ROOT / "tools" / "check_updates.py").read_text(encoding="utf-8")
    assert "virginia-opportunities-map" in source
    # Current vintages come from source_metadata.json; a hardcoded
    # launch vintage would rot after the first refresh.
    for literal in ("2025", "2026"):
        assert literal not in source
    # Known-block routes stay designed around.
    assert "data.bls.gov" in source
    assert "api.bls.gov" in source
    assert "download.bls.gov/pub" not in source


def test_offline_plan_lists_all_nine_probes(capsys):
    assert check_updates.main(["--offline"]) == 0
    plan = capsys.readouterr().out
    for label in (
        "LAUS",
        "QCEW",
        "OEWS",
        "Projections",
        "ACS",
        "LODES",
        "BEA",
        "County Business Patterns",
        "EPI",
    ):
        assert label in plan


def test_baseline_merges_checker_baseline_over_flat_fields():
    metadata = {"qcew": {"annual_year": 2030, "checker_baseline": {"annual_year": 2031}}}
    assert check_updates.baseline(metadata, "qcew")["annual_year"] == 2031
    assert check_updates.baseline({}, "qcew") == {}
    assert check_updates.baseline({"qcew": "nope"}, "qcew") == {}


# --- drift thresholds -------------------------------------------------


def test_drift_thresholds():
    drift = check_updates.drift_exceeded
    assert drift("wage", 100.0, 116.0)
    assert not drift("wage", 100.0, 115.0)
    assert drift("employment", 100.0, 89.0)
    assert not drift("employment", 100.0, 110.0)
    assert drift("unemployment", 3.0, 5.1)
    assert not drift("unemployment", 3.0, 5.0)
    assert drift("wage", 0.0, 10.0)  # undefined percent change flags
    report = check_updates.build_report([Finding("changed", actionable=True)], [])
    assert "+/-15%" in report
    assert "+/-10%" in report
    assert "+/-2 percentage points" in report
    assert "never auto-accept" in report


# --- LAUS -------------------------------------------------------------

LAUS_METADATA = {
    "laus": {
        "checker_baseline": {
            "metadata_modified": "2030-01-01T00:00:00",
            "resources": [{"id": "a", "name": "County CSV"}],
            "latest_period": "2030-09",
            "ckan_latest_period": "2030-09",
            "api_latest_period": "2030-09",
        }
    }
}


def laus_fetcher(modified, latest_year, latest_month):
    ckan = {
        "result": {"metadata_modified": modified, "resources": [{"id": "a", "name": "County CSV"}]}
    }
    api = {
        "Results": {
            "series": [
                {
                    "data": [
                        {"year": str(latest_year), "period": f"M{latest_month:02d}", "value": "3.6"}
                    ]
                }
            ]
        }
    }
    return fake_fetcher(
        {
            "package_show": (200, json.dumps(ckan).encode()),
            "api.bls.gov": (200, json.dumps(api).encode()),
        }
    )


def test_laus_unchanged_is_not_actionable():
    findings = []
    check_updates.probe_laus(
        LAUS_METADATA, findings, fetcher=laus_fetcher("2030-01-01T00:00:00", 2030, 9)
    )
    assert actionable(findings) == [False, False]


def test_laus_known_api_ahead_of_ckan_is_not_actionable():
    # Launch state: API one month ahead of the CKAN bulk file,
    # already recorded as api_latest_period. Known lag, no finding.
    metadata = {
        "laus": {
            "checker_baseline": {
                "metadata_modified": "2030-01-01T00:00:00",
                "resources": [{"id": "a", "name": "County CSV"}],
                "latest_period": "2030-09",
                "ckan_latest_period": "2030-09",
                "api_latest_period": "2030-10",
            }
        }
    }
    findings = []
    check_updates.probe_laus(
        metadata, findings, fetcher=laus_fetcher("2030-01-01T00:00:00", 2030, 10)
    )
    assert actionable(findings) == [False, False]
    assert "known CKAN lag" in findings[1].text
    # Missing the separate API baseline is actionable, not a pass.
    del metadata["laus"]["checker_baseline"]["api_latest_period"]
    findings = []
    check_updates.probe_laus(
        metadata, findings, fetcher=laus_fetcher("2030-01-01T00:00:00", 2030, 10)
    )
    assert actionable(findings) == [False, True]
    assert "api_latest_period" in findings[1].text


def test_laus_ckan_and_api_advance_are_actionable():
    findings = []
    check_updates.probe_laus(
        LAUS_METADATA, findings, fetcher=laus_fetcher("2030-02-01T00:00:00", 2030, 10)
    )
    assert actionable(findings) == [True, True]
    assert "overwrites revised history" in findings[0].text
    assert "2030-10" in findings[1].text


def test_parse_bls_latest_skips_annual_average():
    body = json.dumps(
        {
            "Results": {
                "series": [
                    {
                        "data": [
                            {"year": "2030", "period": "M13", "value": "3.5"},
                            {"year": "2030", "period": "M09", "value": "3.6"},
                        ]
                    }
                ]
            }
        }
    ).encode()
    assert check_updates.parse_bls_latest(body) == "2030-09"
    assert check_updates.parse_bls_latest(b"not json") is None


# --- QCEW -------------------------------------------------------------

QCEW_METADATA = {"qcew": {"checker_baseline": {"annual_year": 2030, "quarterly_label": "2031Q2"}}}


def test_qcew_next_periods_404_not_actionable():
    findings = []
    check_updates.probe_qcew(
        QCEW_METADATA, findings, fetcher=fake_fetcher({"data.bls.gov": (404, b"not found")})
    )
    assert actionable(findings) == [False, False]
    assert "2031 annual" in findings[0].text
    assert "2031 Q3" in findings[1].text


def test_qcew_published_period_requires_csv_header():
    findings = []
    check_updates.probe_qcew(
        QCEW_METADATA,
        findings,
        fetcher=fake_fetcher(
            {
                "/a/area/51000.csv": (206, b"area_fips,own_code\n51000,0\n"),
                "/3/area/51000.csv": (200, b"<html>soft 404</html>"),
            }
        ),
    )
    assert actionable(findings) == [True, True]
    assert "appears published" in findings[0].text
    assert "verify by" in findings[1].text  # headerless 200 is not proof


def test_next_quarter_rolls_year():
    assert check_updates.next_quarter(2030, 4) == (2031, 1)
    assert check_updates.parse_quarter_label("2030Q2") == (2030, 2)
    assert check_updates.parse_quarter_label("2030-2") is None


# --- OEWS / projections library listing -------------------------------

LIBRARY_PAGE = (
    b'<a href="https://virginiaworks.gov/wp-content/uploads/2031/06/'
    b'IOWage-2031-00.csv">wages</a>'
    b'<a href="https://virginiaworks.gov/wp-content/uploads/2031/07/'
    b'iomatrix.zip">matrix</a>'
)


def test_oews_new_iowage_is_actionable():
    metadata = {
        "oews": {"checker_baseline": {"iowage_file": "IOWage-2030-00.csv", "vintage_year": 2030}}
    }
    findings = []
    check_updates.probe_oews(
        metadata,
        findings,
        fetcher=fake_fetcher({"lmi-download-center-library": (200, LIBRARY_PAGE)}),
    )
    assert actionable(findings) == [True]
    assert "IOWage-2031-00.csv" in findings[0].text

    metadata["oews"]["checker_baseline"]["iowage_file"] = "IOWage-2031-00.csv"
    findings = []
    check_updates.probe_oews(
        metadata,
        findings,
        fetcher=fake_fetcher({"lmi-download-center-library": (200, LIBRARY_PAGE)}),
    )
    assert actionable(findings) == [False]


def test_projections_iomatrix_and_pdf_dates():
    metadata = {
        "projections": {
            "checker_baseline": {
                "iomatrix_url": "https://virginiaworks.gov/wp-content/uploads/2031/07/iomatrix.zip",
                "iomatrix_last_modified": "Thu, 02 Jul 2031 18:04:37 GMT",
                "iomatrix_bytes": 12345,
                "profile_pdfs": [
                    {
                        "name": "Bay LWDA",
                        "url": "https://example.test/bay.pdf",
                        "last_modified": "Mon, 01 Apr 2030",
                    }
                ],
            }
        }
    }
    findings = []
    check_updates.probe_projections(
        metadata,
        findings,
        fetcher=fake_fetcher(
            {
                "lmi-download-center-library": (200, LIBRARY_PAGE),
                "iomatrix.zip": Response(
                    200,
                    {
                        "last-modified": "Thu, 02 Jul 2031 18:04:37 GMT",
                        "content-length": "12345",
                    },
                    b"",
                ),
                "bay.pdf": Response(200, {"last-modified": "Mon, 01 Apr 2030"}, b""),
            }
        ),
    )
    assert actionable(findings) == [False, False]

    findings = []
    check_updates.probe_projections(
        metadata,
        findings,
        fetcher=fake_fetcher(
            {
                "lmi-download-center-library": (200, LIBRARY_PAGE),
                "iomatrix.zip": Response(
                    200,
                    {
                        "last-modified": "Thu, 02 Jul 2031 18:04:37 GMT",
                        "content-length": "12345",
                    },
                    b"",
                ),
                "bay.pdf": Response(200, {"last-modified": "Tue, 01 Apr 2031"}, b""),
            }
        ),
    )
    assert actionable(findings) == [False, True]
    assert "Bay LWDA" in findings[1].text


# --- ACS WAF guard -----------------------------------------------------

ACS_METADATA = {
    "acs": {
        "checker_baseline": {
            "vintage_year": 2030,
            "url": "https://example.test/acs/summary_file/2030/table-based-SF/"
            "data/5YRData/acsdt5y2030-b19013.dat",
        }
    }
}
REJECTED = b"<html><head><title>Request Rejected</title></head></html>"


def run_acs_probe(listing, file_response):
    findings = []
    check_updates.probe_acs(
        ACS_METADATA,
        findings,
        fetcher=fake_fetcher(
            {
                "/data/5YRData/": file_response,
                "/data/": listing,
            }
        ),
    )
    return findings


def test_acs_waf_rejection_is_not_publication():
    findings = run_acs_probe((200, b'<a href="1YRData/">1YRData/</a>'), (206, REJECTED))
    assert actionable(findings) == [False]
    assert "WAF rejection page" in findings[0].text


def test_acs_published_and_staged_are_actionable():
    findings = run_acs_probe((200, b"5YRData/"), (206, b"GEO_ID|B19013_E001\n"))
    assert actionable(findings) == [True]
    assert "acsdt5y2031-b19013.dat" in findings[0].text
    findings = run_acs_probe((200, b"5YRData/"), (401, b"unauthorized"))
    assert actionable(findings) == [True]
    assert "verify by hand" in findings[0].text
    classify = check_updates.classify_acs
    assert classify(b"", 200, b"GEO_ID|x") == "published"
    assert classify(b"1YRData/", 206, REJECTED) == "not_published"


# --- LODES -------------------------------------------------------------


def test_lodes_version_next_year_and_sha():
    metadata = {
        "lodes": {
            "checker_baseline": {
                "version": "20300101",
                "latest_year": 2030,
                "od_main_sha256": "a" * 64,
            }
        }
    }
    findings = []
    check_updates.probe_lodes(
        metadata,
        findings,
        fetcher=fake_fetcher(
            {
                "version.txt": (200, b"20300101\n"),
                "va_od_main_JT00_2031.csv.gz": (404, b"not found"),
                "va_od_main_JT00_2030.csv.sha256sum": (200, ("a" * 64 + "  f").encode()),
            }
        ),
    )
    assert actionable(findings) == [False, False, False]

    findings = []
    check_updates.probe_lodes(
        metadata,
        findings,
        fetcher=fake_fetcher(
            {
                "version.txt": (
                    200,
                    b"LEHD Origin-Destination Employment Statistics (LODES)\n"
                    b"VA (Virginia)\n"
                    b"Data Vintage: 20310101\n"
                    b"Release Format Version 8.5\n",
                ),
                "va_od_main_JT00_2031.csv.gz": (206, b"\x1f\x8b"),
                "va_od_main_JT00_2030.csv.sha256sum": (200, ("b" * 64 + "  f").encode()),
            }
        ),
    )
    assert actionable(findings) == [True, True, True]


# --- BEA ---------------------------------------------------------------


def bea_zip_bytes():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("CAINC30_VA_1969_2031.csv", "GeoFIPS,2031\n51000,1\nLast updated: 2031\n")
    return buffer.getvalue()


def test_bea_head_unchanged_and_changed_with_footer():
    metadata = {
        "bea": {"checker_baseline": {"tables": {"CAINC30": {"last_modified": "Wed, 01 Jan 2030"}}}}
    }
    findings = []
    check_updates.probe_bea(
        metadata,
        findings,
        fetcher=fake_fetcher(
            {
                "CAINC30.zip": Response(200, {"last-modified": "Wed, 01 Jan 2030"}, b""),
            }
        ),
    )
    assert actionable(findings) == [False]

    def fetch(url, timeout=60, headers=None, method="GET"):
        if method == "HEAD":
            return Response(200, {"last-modified": "Thu, 01 Jan 2031"}, b"")
        return Response(200, {}, bea_zip_bytes())

    findings = []
    check_updates.probe_bea(metadata, findings, fetcher=fetch)
    assert actionable(findings) == [True]
    assert "CAINC30_VA_1969_2031.csv" in findings[0].text
    footer = check_updates.parse_bea_zip_footer(bea_zip_bytes())
    assert footer["years"] == [1969, 2031]


# --- CBP ---------------------------------------------------------------


def test_cbp_next_vintage_requires_zip_magic():
    metadata = {"cbp": {"checker_baseline": {"vintage_year": 2030}}}
    findings = []
    check_updates.probe_cbp(
        metadata,
        findings,
        fetcher=fake_fetcher(
            {
                "cbp31co.zip": (206, REJECTED),
                "datasets/": (200, b'<a href="2030/">2030/</a>'),
            }
        ),
    )
    assert actionable(findings) == [False]

    findings = []
    check_updates.probe_cbp(
        metadata,
        findings,
        fetcher=fake_fetcher(
            {
                "cbp31co.zip": (206, b"PK\x03\x04"),
                "datasets/": (200, b'<a href="2031/">2031/</a>'),
            }
        ),
    )
    assert actionable(findings) == [True]
    assert "2031" in findings[0].text


# --- EPI (ratio denominator) -------------------------------------------


def test_epi_next_edition_probe_is_generic():
    workbook = b"PK\x03\x04 fake workbook"
    metadata = {
        "epi": {
            "checker_baseline": {
                "edition_year": 2030,
                "url": "https://example.test/uploads/fbc_data_2030.xlsx",
                "upstream_bytes": len(workbook),
                "upstream_sha256": hashlib.sha256(workbook).hexdigest(),
            }
        }
    }
    findings = []
    check_updates.probe_epi(
        metadata,
        findings,
        fetcher=fake_fetcher(
            {
                "fbc_data_2031": (404, b"not found"),
                "fbc_data_2030": (200, workbook),
            }
        ),
    )
    assert actionable(findings) == [False, False]

    findings = []
    check_updates.probe_epi(
        metadata,
        findings,
        fetcher=fake_fetcher(
            {
                "fbc_data_2031": (206, b"PK\x03\x04"),
                "fbc_data_2030": (200, workbook),
            }
        ),
    )
    assert actionable(findings) == [False, True]
    assert "ratio denominator" in findings[1].text


def test_next_vintage_url_replaces_every_year_occurrence():
    url = "https://example.test/2030/data/acsdt5y2030-b19013.dat"
    assert (
        check_updates.next_vintage_url(url, 2030)
        == "https://example.test/2031/data/acsdt5y2031-b19013.dat"
    )


# --- library pagination (targets deep in the listing) -----------------


def paged_library_fetcher(calls):
    """iomatrix on page 7, IOWage on page 8 (the live layout);
    every page carries pagination links."""

    def fetch(url, timeout=60, headers=None, method="GET"):
        calls.append(url)
        page = 1
        if "mla_paginate_current=" in url:
            page = int(url.rsplit("=", 1)[1])
        body = b'<a href="?mla_paginate_current=2">next</a>'
        if page == 7:
            body += (
                b'<a href="https://virginiaworks.gov/wp-content/'
                b'uploads/2031/07/iomatrix.zip">matrix</a>'
            )
        if page == 8:
            body += b'<a href="https://example.test/IOWage-2031-00.csv">wages</a>'
        return Response(200, {}, body)

    return fetch


def test_fetch_library_paginates_until_both_targets_found():
    calls = []
    body = check_updates.fetch_library(paged_library_fetcher(calls), check_updates.LIBRARY_URL)
    assert check_updates.extract_iomatrix_urls(body)
    assert check_updates.extract_iowage_files(body) == ["IOWage-2031-00.csv"]
    # Stopped as soon as both were seen: page 8, not the cap.
    assert len(calls) == 8
    assert "mla_paginate_current=8" in calls[-1]


def test_library_listing_shared_between_oews_and_projections():
    calls = []
    fetcher = paged_library_fetcher(calls)

    def fetch(url, timeout=60, headers=None, method="GET"):
        if "lmi-download-center-library" in url:
            return fetcher(url, timeout=timeout, headers=headers, method=method)
        if url.endswith("iomatrix.zip"):
            return Response(
                200,
                {"last-modified": "Thu, 02 Jul 2031", "content-length": "12345"},
                b"",
            )
        if url.endswith("bay.pdf"):
            return Response(200, {"last-modified": "Mon, 01 Apr 2030"}, b"")
        raise AssertionError(f"unexpected fetch: {method} {url}")

    cache = {}
    oews_findings, proj_findings = [], []
    check_updates.probe_oews(
        {"oews": {"checker_baseline": {"iowage_file": "IOWage-2031-00.csv"}}},
        oews_findings,
        fetcher=fetch,
        library_cache=cache,
    )
    check_updates.probe_projections(
        {
            "projections": {
                "checker_baseline": {
                    "iomatrix_url": "https://virginiaworks.gov/wp-content/"
                    "uploads/2031/07/iomatrix.zip",
                    "iomatrix_last_modified": "Thu, 02 Jul 2031",
                    "iomatrix_bytes": 12345,
                    "profile_pdfs": [
                        {
                            "name": "Bay LWDA",
                            "url": "https://example.test/bay.pdf",
                            "last_modified": "Mon, 01 Apr 2030",
                        }
                    ],
                }
            }
        },
        proj_findings,
        fetcher=fetch,
        library_cache=cache,
    )
    assert actionable(oews_findings) == [False]
    assert actionable(proj_findings) == [False, False]
    # One paginated walk served both arms.
    assert len(calls) == 8


def test_parse_lodes_version_real_body():
    body = (
        b"LEHD Origin-Destination Employment Statistics (LODES)\n"
        b"VA (Virginia)\n"
        b"Data Vintage: 20300101_0725\n"
        b"Release Format Version 8.5\n"
    )
    assert check_updates.parse_lodes_version(body) == "20300101_0725"
    assert check_updates.parse_lodes_version(b"20300101\n") == "20300101"
    assert check_updates.parse_lodes_version(b"no vintage here\n") is None


def test_missing_baselines_in_epi_lodes_projections_arms():
    # EPI: no workbook hash/size recorded.
    workbook = b"PK\x03\x04 fake workbook"
    findings = []
    check_updates.probe_epi(
        {
            "epi": {
                "checker_baseline": {
                    "edition_year": 2030,
                    "url": "https://example.test/uploads/fbc_data_2030.xlsx",
                }
            }
        },
        findings,
        fetcher=fake_fetcher(
            {"fbc_data_2031": (404, b"not found"), "fbc_data_2030": (200, workbook)}
        ),
    )
    assert actionable(findings) == [True, False]
    assert "upstream_sha256" in findings[0].text

    # LODES: no OD-main sha recorded.
    findings = []
    check_updates.probe_lodes(
        {"lodes": {"checker_baseline": {"version": "20300101", "latest_year": 2030}}},
        findings,
        fetcher=fake_fetcher(
            {
                "version.txt": (200, b"Data Vintage: 20300101\n"),
                "va_od_main_JT00_2031.csv.gz": (404, b"not found"),
            }
        ),
    )
    assert actionable(findings) == [False, False, True]
    assert "od_main_sha256" in findings[2].text

    # Projections: undated profile PDF + no iomatrix date/size.
    findings = []
    check_updates.probe_projections(
        {
            "projections": {
                "checker_baseline": {
                    "iomatrix_url": "https://virginiaworks.gov/wp-content/"
                    "uploads/2031/07/iomatrix.zip",
                    "profile_pdfs": [{"name": "Bay LWDA", "url": "https://example.test/bay.pdf"}],
                }
            }
        },
        findings,
        fetcher=fake_fetcher(
            {
                "lmi-download-center-library": (200, LIBRARY_PAGE),
                "bay.pdf": Response(200, {"last-modified": "Mon, 01 Apr 2030"}, b""),
            }
        ),
    )
    assert any(actionable(findings))
    assert any("iomatrix_last_modified" in f.text for f in findings)
    assert any("profile_pdfs last_modified" in f.text for f in findings)
