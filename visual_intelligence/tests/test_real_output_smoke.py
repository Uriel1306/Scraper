"""Smoke tests against the REAL scraper output (../output): offline, with the mocked Gemini client.
They verify that the loader and the pipeline cope with the real folders, screenshots and analysis.json files."""

import json
from pathlib import Path

import pytest

from visual_intelligence.tests.fixtures_factory import MockVisionClient
from visual_intelligence.config import DEFAULT_SCRAPER_OUTPUT_DIRECTORY, MAX_SLICE_COUNT
from visual_intelligence.data_loader import discover_site_input_bundles
from visual_intelligence.domain_models import AnalysisStatus, VerticalCategory
from visual_intelligence.embedding_backend import HistogramImageEmbedder
from visual_intelligence.holistic_analyzer import prepare_request_payload
from visual_intelligence.pipeline import PipelineOptions, run_visual_intelligence_pipeline

REAL_OUTPUT_DIRECTORY = DEFAULT_SCRAPER_OUTPUT_DIRECTORY
MAX_REQUEST_BYTES = 19_000_000  # Gemini's inline request limit is 20 MB

pytestmark = [
    pytest.mark.real_output,
    pytest.mark.skipif(not REAL_OUTPUT_DIRECTORY.is_dir(), reason="the real scraper output folder does not exist"),
]


def list_real_site_directories() -> list[Path]:
    return sorted(
        site_directory
        for vertical_category in VerticalCategory
        if (REAL_OUTPUT_DIRECTORY / vertical_category.value).is_dir()
        for site_directory in (REAL_OUTPUT_DIRECTORY / vertical_category.value).iterdir()
        if site_directory.is_dir() and not site_directory.name.startswith(".")
    )


@pytest.fixture(scope="module")
def real_bundles():
    return discover_site_input_bundles(REAL_OUTPUT_DIRECTORY)


def test_every_real_site_folder_is_discovered_not_only_the_targets(real_bundles):
    real_site_directories = list_real_site_directories()
    assert len(real_site_directories) > 0
    assert len(real_bundles) == len(real_site_directories)
    assert {bundle.site_assets.site_directory for bundle in real_bundles} == set(real_site_directories)


def test_ratings_come_from_targets_json_or_the_sites_own_analysis_json(real_bundles):
    targets_file_path = REAL_OUTPUT_DIRECTORY / "targets.json"
    if targets_file_path.is_file():
        targets_by_domain = {target["normalizedDomain"]: target for target in json.loads(targets_file_path.read_text(encoding="utf-8"))["targets"]}
        for bundle in real_bundles:
            target_record = targets_by_domain.get(bundle.business_target.normalized_domain)
            if target_record is not None:
                assert bundle.business_target.rating == target_record["rating"]
                assert bundle.business_target.review_count == target_record["userRatingCount"]
    for bundle in real_bundles:
        if bundle.site_assets.analysis_json_path is not None and not bundle.business_target.has_known_google_rating:
            pytest.fail(f"{bundle.business_target.normalized_domain} has an analysis.json but no rating was resolved")


def test_request_payloads_of_all_complete_folders_respect_the_slice_and_size_limits(real_bundles):
    complete_bundles = [bundle for bundle in real_bundles if not bundle.site_assets.missing_screenshot_names]
    assert complete_bundles, "no real folder with all three screenshots"
    largest_request_bytes = 0
    for bundle in complete_bundles:
        request_payload = prepare_request_payload(bundle)
        slice_count = sum(1 for image_part in request_payload.image_parts if image_part.label.startswith("mobile_full_slice_"))
        total_request_bytes = sum(len(image_part.image_bytes) for image_part in request_payload.image_parts)
        largest_request_bytes = max(largest_request_bytes, total_request_bytes)
        assert 1 <= slice_count <= MAX_SLICE_COUNT, bundle.business_target.normalized_domain
        assert total_request_bytes < MAX_REQUEST_BYTES, f"{bundle.business_target.normalized_domain}: {total_request_bytes} bytes"
    print(f"largest real request: {largest_request_bytes / 1_000_000:.1f} MB over {len(complete_bundles)} sites")


def test_full_pipeline_on_the_real_output_with_a_mocked_gemini_client(real_bundles, tmp_path):
    results_directory = tmp_path / "results"
    vision_client = MockVisionClient()
    run_summary = run_visual_intelligence_pipeline(
        PipelineOptions(output_directory=REAL_OUTPUT_DIRECTORY, results_directory=results_directory, iso_date="2026-12-02"),
        vision_client,
        HistogramImageEmbedder(),
    )

    incomplete_domains = {bundle.business_target.normalized_domain for bundle in real_bundles if bundle.site_assets.missing_screenshot_names}
    analyzable_count = len(real_bundles) - len(incomplete_domains)
    assert run_summary.discovered_site_count == len(real_bundles)
    assert vision_client.call_count == analyzable_count  # folders without screenshots never reach the API
    failed_analyses = [record for record in run_summary.analysis_batch.site_analyses if record.analysis_status == AnalysisStatus.FAILED]
    assert {record.business_target.normalized_domain for record in failed_analyses} == incomplete_domains
    assert {record.error_code.value for record in failed_analyses} <= {"MISSING_SCREENSHOT_ERROR"}

    if incomplete_domains:
        log_text = (results_directory / "logs" / "errors_2026-12-02.log").read_text(encoding="utf-8")
        assert log_text.count("MISSING_SCREENSHOT_ERROR") == len(incomplete_domains)
    assert (results_directory / "visual_clusters.html").is_file()
    clustered_count = sum(len(category_result.site_records) for category_result in run_summary.category_results)
    assert clustered_count == analyzable_count
    for category_result in run_summary.category_results:
        assert (results_directory / f"INSIGHTS_{category_result.vertical_category.value}.md").is_file()
        assert category_result.clustering_result.cluster_count >= 1
    print(
        "real output: "
        + ", ".join(
            f"{result.vertical_category.value}: {len(result.site_records)} sites -> {result.clustering_result.cluster_count} clusters "
            f"({result.clustering_result.algorithm_name} {result.clustering_result.parameter_description})"
            for result in run_summary.category_results
        )
    )
