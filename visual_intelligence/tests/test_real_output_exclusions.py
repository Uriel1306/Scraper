"""The exclusion rules against the REAL output/ folder: stores, portals and dead domains must not reach the clusters."""

import pytest

from visual_intelligence.config import DEFAULT_SCRAPER_OUTPUT_DIRECTORY, SCRAPER_CONFIG_FILE_PATH
from visual_intelligence.data_loader import discover_sites
from visual_intelligence.domain_models import VerticalCategory
from visual_intelligence.embedding_backend import HistogramImageEmbedder, create_image_embedder
from visual_intelligence.pipeline import PipelineOptions, run_visual_intelligence_pipeline
from visual_intelligence.site_filter import ExclusionReason, build_exclusion_rules, load_scraper_blacklist
from visual_intelligence.tests.fixtures_factory import MockVisionClient

REAL_OUTPUT_DIRECTORY = DEFAULT_SCRAPER_OUTPUT_DIRECTORY

pytestmark = [
    pytest.mark.real_output,
    pytest.mark.skipif(not REAL_OUTPUT_DIRECTORY.is_dir(), reason="the real scraper output folder does not exist"),
]


def list_real_site_keys() -> set[tuple[str, str]]:
    return {
        (vertical_category.value, site_directory.name)
        for vertical_category in VerticalCategory
        if (REAL_OUTPUT_DIRECTORY / vertical_category.value).is_dir()
        for site_directory in (REAL_OUTPUT_DIRECTORY / vertical_category.value).iterdir()
        if site_directory.is_dir() and not site_directory.name.startswith(".")
    }


def test_blacklisted_folders_of_the_real_output_are_excluded_and_the_rest_is_kept():
    exclusion_rules = build_exclusion_rules(REAL_OUTPUT_DIRECTORY)
    discovery_result = discover_sites(REAL_OUTPUT_DIRECTORY, exclusion_rules=exclusion_rules)
    blacklist = load_scraper_blacklist(SCRAPER_CONFIG_FILE_PATH)
    assert blacklist, "the scraper blacklist could not be read from src/config.ts"

    real_site_keys = list_real_site_keys()
    included_keys = {(bundle.business_target.vertical_category.value, bundle.business_target.normalized_domain) for bundle in discovery_result.site_input_bundles}
    excluded_keys = {(exclusion.vertical_category.value, exclusion.normalized_domain) for exclusion in discovery_result.site_exclusions}

    assert included_keys | excluded_keys == real_site_keys and not included_keys & excluded_keys  # nothing lost, nothing counted twice
    blacklisted_keys_on_disk = {key for key in real_site_keys if key[1] in blacklist}
    assert blacklisted_keys_on_disk <= excluded_keys
    assert not any(domain in blacklist for _, domain in included_keys)
    print(
        f"real output: {len(real_site_keys)} folders -> {len(included_keys)} included, {len(excluded_keys)} excluded "
        f"({sorted(domain for _, domain in excluded_keys)})"
    )


def test_every_known_store_or_dead_domain_that_still_has_a_folder_is_gone():
    stores_and_dead_domains = {"pro.co.il", "mizugi.co.il", "getmoving.co.il", "odemc.co.il", "sdcosmeticsonline.com", "lublinerltd.co.il", "etzd.co.il", "keren-kor.com", "azgerbi.com", "manicure-shop.co.il", "zurdiy.com", "nco.co.il", "kolhovala.com"}
    discovery_result = discover_sites(REAL_OUTPUT_DIRECTORY, exclusion_rules=build_exclusion_rules(REAL_OUTPUT_DIRECTORY))
    included_domains = {bundle.business_target.normalized_domain for bundle in discovery_result.site_input_bundles}
    assert not included_domains & stores_and_dead_domains


def test_the_excluded_sites_never_reach_the_clusters_or_the_board(tmp_path):
    results_directory = tmp_path / "results"
    vision_client = MockVisionClient()
    run_summary = run_visual_intelligence_pipeline(
        PipelineOptions(output_directory=REAL_OUTPUT_DIRECTORY, results_directory=results_directory, iso_date="2026-12-02", exclusion_rules=build_exclusion_rules(REAL_OUTPUT_DIRECTORY)),
        vision_client,
        HistogramImageEmbedder(),
    )
    excluded_domains = {exclusion.normalized_domain for exclusion in run_summary.site_exclusions}
    assert not excluded_domains & set(vision_client.analyzed_domains)
    clustered_domains = {record.business_target.normalized_domain for result in run_summary.category_results for record in result.site_records}
    assert not excluded_domains & clustered_domains


@pytest.mark.real_clip
def test_real_clip_clusters_the_real_output(tmp_path):
    try:
        clip_embedder = create_image_embedder("clip")
    except Exception as load_error:
        pytest.skip(f"CLIP cannot be loaded here: {type(load_error).__name__}")
    run_summary = run_visual_intelligence_pipeline(
        PipelineOptions(output_directory=REAL_OUTPUT_DIRECTORY, results_directory=tmp_path / "results", iso_date="2026-12-02", exclusion_rules=build_exclusion_rules(REAL_OUTPUT_DIRECTORY)),
        MockVisionClient(),
        clip_embedder,
    )
    assert run_summary.embedder_name == "sentence-transformers:clip-ViT-B-32"
    assert run_summary.category_results
    print(
        "real output with CLIP: "
        + ", ".join(
            f"{result.vertical_category.value}: {len(result.site_records)} sites -> {result.clustering_result.cluster_count} clusters "
            f"({result.clustering_result.algorithm_name} {result.clustering_result.parameter_description})"
            for result in run_summary.category_results
        )
    )
