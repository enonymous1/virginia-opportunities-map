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
