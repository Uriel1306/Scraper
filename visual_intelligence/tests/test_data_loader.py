import json

from visual_intelligence.tests.fixtures_factory import build_synthetic_output_directory, build_target_entry, write_synthetic_site
from visual_intelligence.data_loader import discover_site_input_bundles, load_targets_by_domain
from visual_intelligence.domain_models import VerticalCategory


def bundles_by_key(site_input_bundles):
    return {
        f"{bundle.business_target.vertical_category.value}/{bundle.business_target.normalized_domain}": bundle
        for bundle in site_input_bundles
    }


def test_every_site_folder_is_discovered_not_only_the_targets_json_entries(tmp_path):
    situations = build_synthetic_output_directory(tmp_path)
    discovered = bundles_by_key(discover_site_input_bundles(tmp_path))

    expected_keys = set(situations["in_targets"]) | set(situations["stale_with_analysis"]) | set(situations["no_rating_anywhere"]) | set(situations["missing_screenshots"])
    assert set(discovered) == expected_keys
    assert "emergency/domain-without-folder.co.il" not in discovered  # a target without a folder has nothing to analyze
    assert not any(key.endswith(".hidden-folder") or key.endswith("stray-file.txt") for key in discovered)


def test_rating_comes_from_targets_json_first(tmp_path):
    build_synthetic_output_directory(tmp_path)
    business_target = bundles_by_key(discover_site_input_bundles(tmp_path))["emergency/light-1.co.il"].business_target
    assert business_target.has_known_google_rating
    assert business_target.rating == 4.6 and business_target.review_count == 190


def test_a_site_missing_from_targets_json_gets_its_rating_from_its_own_analysis_json(tmp_path):
    build_synthetic_output_directory(tmp_path)
    business_target = bundles_by_key(discover_site_input_bundles(tmp_path))["emergency/light-stale.co.il"].business_target
    assert business_target.has_known_google_rating
    assert (business_target.rating, business_target.review_count) == (4.9, 900)


def test_a_site_known_nowhere_is_kept_and_flagged_for_a_neutral_weight(tmp_path):
    build_synthetic_output_directory(tmp_path)
    bundle = bundles_by_key(discover_site_input_bundles(tmp_path))["emergency/dark-no-rating.co.il"]
    assert bundle.business_target.has_known_google_rating is False
    assert bundle.business_target.business_name == "dark-no-rating.co.il"
    assert bundle.scraped_context is None  # no analysis.json: no DOM hints, but the screenshots are still analyzed
    assert bundle.site_assets.missing_screenshot_names == []


def test_missing_screenshots_are_listed_per_folder_without_raising(tmp_path):
    build_synthetic_output_directory(tmp_path)
    discovered = bundles_by_key(discover_site_input_bundles(tmp_path))
    assert discovered["emergency/broken-missing-images.co.il"].site_assets.missing_screenshot_names == ["mobile_full.png", "desktop_fold.png"]
    assert len(discovered["emergency/empty-folder.co.il"].site_assets.missing_screenshot_names) == 3


def test_the_folder_decides_the_category_even_if_targets_json_says_otherwise(tmp_path):
    write_synthetic_site(tmp_path, "portfolio", "mixed.co.il", False, include_target_block=False)
    (tmp_path / "targets.json").write_text(
        json.dumps({"targets": [build_target_entry("emergency", "mixed.co.il", 4.7, 80)]}), encoding="utf-8"
    )
    business_target = discover_site_input_bundles(tmp_path)[0].business_target
    assert business_target.vertical_category == VerticalCategory.PORTFOLIO
    assert business_target.rating == 4.7


def test_missing_targets_json_does_not_stop_the_run(tmp_path):
    write_synthetic_site(tmp_path, "emergency", "solo.co.il", False, include_target_block=True, rating=4.55, review_count=77)
    site_input_bundles = discover_site_input_bundles(tmp_path)
    assert len(site_input_bundles) == 1
    assert site_input_bundles[0].business_target.review_count == 77


def test_malformed_targets_json_entries_are_skipped_not_fatal(tmp_path):
    write_synthetic_site(tmp_path, "emergency", "ok.co.il", False, include_target_block=False)
    (tmp_path / "targets.json").write_text(
        json.dumps({"targets": [{"normalizedDomain": "broken.co.il"}, build_target_entry("emergency", "ok.co.il", 4.8, 60)]}),
        encoding="utf-8",
    )
    assert list(load_targets_by_domain(tmp_path)) == ["ok.co.il"]
    assert discover_site_input_bundles(tmp_path)[0].business_target.review_count == 60
    (tmp_path / "targets.json").write_text("{not json", encoding="utf-8")
    assert load_targets_by_domain(tmp_path) == {}


def test_corrupt_analysis_json_only_loses_the_dom_hints(tmp_path):
    site_directory = write_synthetic_site(tmp_path, "emergency", "corrupt.co.il", False, include_target_block=False)
    (site_directory / "analysis.json").write_text("{corrupt", encoding="utf-8")
    bundle = discover_site_input_bundles(tmp_path)[0]
    assert bundle.scraped_context is None
    assert bundle.business_target.has_known_google_rating is False


def test_category_filter_and_limit_are_applied_per_category(tmp_path):
    build_synthetic_output_directory(tmp_path)
    only_appointments = discover_site_input_bundles(tmp_path, vertical_category_filter=VerticalCategory.APPOINTMENTS)
    assert {bundle.business_target.vertical_category for bundle in only_appointments} == {VerticalCategory.APPOINTMENTS}
    limited = discover_site_input_bundles(tmp_path, limit_per_vertical_category=2)
    assert len(limited) == 4  # two categories x two folders


def test_discovery_order_is_reproducible(tmp_path):
    build_synthetic_output_directory(tmp_path)
    first_run = [bundle.business_target.normalized_domain for bundle in discover_site_input_bundles(tmp_path)]
    second_run = [bundle.business_target.normalized_domain for bundle in discover_site_input_bundles(tmp_path)]
    assert first_run == second_run
