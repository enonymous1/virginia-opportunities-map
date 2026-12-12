"""Guards for build_site staging (allowlist contract)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import build_site  # noqa: E402


def test_build_stages_only_site_files(tmp_path):
    output = tmp_path / "_site"
    staged = build_site.build(ROOT, output)
    names = {path.as_posix() for path in staged}
    assert "index.html" in names
    assert "assets/js/app.js" in names
    assert "data/site_data.json" in names
    assert "data/epi_ratio.csv" in names
    assert "data/LICENSE" in names
    assert not (output / "tools").exists()
    assert not (output / "tests").exists()
    assert not (output / "README.md").exists()
    assert not (output / ".github").exists()


def test_check_links_collects_site_data_source_urls():
    # The checker must scan generated payloads/metadata, or a dead
    # source URL ships unscanned. Offline: extraction only.
    import check_links

    sources_path = ROOT / "data" / "site_data.json"
    assert sources_path in check_links.link_sources()
    found = check_links.extract_links(check_links.link_sources())
    assert found  # guard is meaningless on an empty extraction
    assert "virginia-opportunities-map" in check_links.USER_AGENT


def test_check_links_bare_host_allowlist_is_exact_url_only():
    import check_links

    def probe_403(url, method):
        return 403

    for url in (
        "https://api.bls.gov",
        "https://apps.bea.gov/regional/zip/",
    ):
        result = check_links.check_url(url, probe=probe_403)
        assert result["status"] == "blocked", url
        assert result["detail"]
    # A 403 on an actual file under the same hosts is broken,
    # not allowlisted by host.
    for url in (
        "https://api.bls.gov/publicAPI/v2/timeseries/data/LAUCN511770000000003",
        "https://apps.bea.gov/regional/zip/CAINC30.zip",
    ):
        assert check_links.check_url(url, probe=probe_403)["status"] == "broken", url


def test_build_metadata_recorded_conflict_fails_loud():
    import pytest

    import build_metadata

    baseline = {"upstream_bytes": 98183}
    with pytest.raises(SystemExit, match="conflict"):
        build_metadata.apply_recorded(baseline, {"upstream_bytes": 7969195}, "epi")
    # Absent or agreeing values apply cleanly.
    build_metadata.apply_recorded(baseline, {"upstream_bytes": 98183}, "epi")
    build_metadata.apply_recorded(baseline, {"upstream_sha256": "abc"}, "epi")
    assert baseline == {"upstream_bytes": 98183, "upstream_sha256": "abc"}


def test_oews_corrupt_previous_json_fails_loud(tmp_path):
    import pytest

    import oews_data

    corrupt = tmp_path / "oews_occupations.json"
    corrupt.write_text("{not json", encoding="utf-8")
    with pytest.raises(SystemExit, match="corrupt"):
        oews_data.load_preserved_projection_fields(corrupt)
    # Missing previous payload is the legitimate empty case.
    assert oews_data.load_preserved_projection_fields(tmp_path / "absent.json") == {}
