import json

import pytest

from visual_intelligence.tests.fixtures_factory import MockVisionClient, build_synthetic_output_directory, write_synthetic_site
from visual_intelligence import holistic_analyzer
from visual_intelligence.config import MAX_SLICE_COUNT
from visual_intelligence.data_loader import discover_site_input_bundles
from visual_intelligence.domain_models import AnalysisStatus, PipelineError, PipelineErrorCode
from visual_intelligence.holistic_analyzer import (
    analyze_all_sites,
    analyze_site_with_cache,
    build_analysis_prompt,
    build_cache_file_path,
    load_cached_analysis,
    prepare_request_payload,
)

ISO_DATE = "2026-12-02"


def find_bundle(site_input_bundles, vertical_category, domain):
    return next(
        bundle
        for bundle in site_input_bundles
        if bundle.business_target.vertical_category.value == vertical_category and bundle.business_target.normalized_domain == domain
    )


@pytest.fixture
def synthetic_bundles(tmp_path):
    output_directory = tmp_path / "output"
    build_synthetic_output_directory(output_directory)
    return discover_site_input_bundles(output_directory)


def test_request_payload_contains_folds_at_most_four_slices_and_the_wireframe(synthetic_bundles):
    tall_site_bundle = find_bundle(synthetic_bundles, "emergency", "light-5.co.il")  # 6000 px tall full page
    request_payload = prepare_request_payload(tall_site_bundle)
    labels = [image_part.label for image_part in request_payload.image_parts]

    assert labels[0] == "mobile_fold" and labels[1] == "desktop_fold" and labels[-1] == "blurred_layout_wireframe"
    slice_labels = [label for label in labels if label.startswith("mobile_full_slice_")]
    assert 1 <= len(slice_labels) <= MAX_SLICE_COUNT
    assert all(image_part.image_bytes for image_part in request_payload.image_parts)


def test_prompt_contains_business_facts_and_marks_scraped_hints_as_unreliable(synthetic_bundles):
    prompt_text = build_analysis_prompt(find_bundle(synthetic_bundles, "emergency", "light-1.co.il"))
    assert "light-1.co.il" in prompt_text or "עסק light-1.co.il" in prompt_text
    assert "Google rating: 4.6 from 190 reviews" in prompt_text
    assert "may be wrong" in prompt_text and "כותרת ראשית" in prompt_text


def test_prompt_works_without_scraped_hints(synthetic_bundles):
    prompt_text = build_analysis_prompt(find_bundle(synthetic_bundles, "emergency", "dark-no-rating.co.il"))
    assert "Scraped hints" not in prompt_text


def test_missing_screenshots_raise_missing_screenshot_error(synthetic_bundles):
    with pytest.raises(PipelineError) as raised:
        prepare_request_payload(find_bundle(synthetic_bundles, "emergency", "broken-missing-images.co.il"))
    assert raised.value.error_code == PipelineErrorCode.MISSING_SCREENSHOT_ERROR
    assert "mobile_full.png" in raised.value.message


def test_completed_analysis_is_cached_and_not_recomputed(synthetic_bundles, tmp_path):
    results_directory = tmp_path / "results"
    bundle = find_bundle(synthetic_bundles, "emergency", "light-1.co.il")
    vision_client = MockVisionClient()

    first_record = analyze_site_with_cache(bundle, vision_client, results_directory, ISO_DATE)
    second_record = analyze_site_with_cache(bundle, vision_client, results_directory, ISO_DATE)

    assert vision_client.call_count == 1
    assert first_record.analysis_status == AnalysisStatus.COMPLETED
    assert second_record == first_record
    cache_file_path = build_cache_file_path(results_directory, bundle.business_target)
    assert cache_file_path == results_directory / "emergency" / "light-1.co.il.analysis.json"
    assert json.loads(cache_file_path.read_text(encoding="utf-8"))["analyzed_on_iso_date"] == ISO_DATE


def test_failure_is_persisted_with_its_code_and_written_to_the_dated_error_log(synthetic_bundles, tmp_path):
    results_directory = tmp_path / "results"
    bundle = find_bundle(synthetic_bundles, "emergency", "broken-missing-images.co.il")
    failed_record = analyze_site_with_cache(bundle, MockVisionClient(), results_directory, ISO_DATE)

    assert failed_record.analysis_status == AnalysisStatus.FAILED
    assert failed_record.error_code == PipelineErrorCode.MISSING_SCREENSHOT_ERROR
    log_text = (results_directory / "logs" / f"errors_{ISO_DATE}.log").read_text(encoding="utf-8")
    assert "emergency/broken-missing-images.co.il" in log_text and "MISSING_SCREENSHOT_ERROR" in log_text and ISO_DATE in log_text


def test_a_failed_site_is_retried_on_the_next_run(synthetic_bundles, tmp_path):
    results_directory = tmp_path / "results"
    bundle = find_bundle(synthetic_bundles, "emergency", "light-1.co.il")
    failing_client = MockVisionClient({"light-1.co.il": PipelineError(PipelineErrorCode.VLM_REQUEST_ERROR, "temporary")})
    assert analyze_site_with_cache(bundle, failing_client, results_directory, ISO_DATE).analysis_status == AnalysisStatus.FAILED
    healthy_client = MockVisionClient()
    assert analyze_site_with_cache(bundle, healthy_client, results_directory, ISO_DATE).analysis_status == AnalysisStatus.COMPLETED
    assert healthy_client.call_count == 1


def test_changing_the_prompt_version_invalidates_the_cache(synthetic_bundles, tmp_path, monkeypatch):
    results_directory = tmp_path / "results"
    bundle = find_bundle(synthetic_bundles, "emergency", "light-1.co.il")
    vision_client = MockVisionClient()
    analyze_site_with_cache(bundle, vision_client, results_directory, ISO_DATE)
    monkeypatch.setattr(holistic_analyzer, "PROMPT_VERSION", "a-newer-prompt")
    analyze_site_with_cache(bundle, vision_client, results_directory, ISO_DATE)
    assert vision_client.call_count == 2


def test_a_corrupt_cache_file_is_recomputed(synthetic_bundles, tmp_path):
    results_directory = tmp_path / "results"
    bundle = find_bundle(synthetic_bundles, "emergency", "light-1.co.il")
    cache_file_path = build_cache_file_path(results_directory, bundle.business_target)
    cache_file_path.parent.mkdir(parents=True)
    cache_file_path.write_text("{corrupt", encoding="utf-8")
    assert load_cached_analysis(cache_file_path) is None
    vision_client = MockVisionClient()
    assert analyze_site_with_cache(bundle, vision_client, results_directory, ISO_DATE).analysis_status == AnalysisStatus.COMPLETED
    assert vision_client.call_count == 1


def test_batch_continues_after_a_missing_screenshot_error(synthetic_bundles, tmp_path):
    vision_client = MockVisionClient()
    batch_result = analyze_all_sites(synthetic_bundles, vision_client, tmp_path / "results", ISO_DATE)
    failed_domains = {record.business_target.normalized_domain for record in batch_result.site_analyses if record.analysis_status == AnalysisStatus.FAILED}

    assert failed_domains == {"broken-missing-images.co.il", "empty-folder.co.il"}
    assert batch_result.failed_count == 2
    assert batch_result.newly_analyzed_count == len(synthetic_bundles) - 2
    assert vision_client.call_count == len(synthetic_bundles) - 2  # sites without screenshots never reach the API
    assert not batch_result.was_stopped_by_rate_limit


def test_batch_stops_at_a_rate_limit_and_leaves_the_rest_pending(synthetic_bundles, tmp_path):
    first_analyzable_position = next(
        position for position, bundle in enumerate(synthetic_bundles) if not bundle.site_assets.missing_screenshot_names
    )
    first_domain = synthetic_bundles[first_analyzable_position].business_target.normalized_domain
    vision_client = MockVisionClient({first_domain: PipelineError(PipelineErrorCode.VLM_RATE_LIMIT_ERROR, "quota exhausted")})
    batch_result = analyze_all_sites(synthetic_bundles, vision_client, tmp_path / "results", ISO_DATE)

    assert batch_result.was_stopped_by_rate_limit
    assert vision_client.call_count == 1
    assert len(batch_result.pending_domains) == len(synthetic_bundles) - first_analyzable_position - 1


def test_rerun_after_a_complete_batch_makes_no_api_calls(synthetic_bundles, tmp_path):
    results_directory = tmp_path / "results"
    analyze_all_sites(synthetic_bundles, MockVisionClient(), results_directory, ISO_DATE)
    second_client = MockVisionClient()
    second_batch = analyze_all_sites(synthetic_bundles, second_client, results_directory, ISO_DATE)
    assert second_client.call_count == 0
    assert second_batch.reused_from_cache_count == len(synthetic_bundles) - 2


def test_screenshot_set_without_analysis_json_is_still_analyzable(tmp_path):
    output_directory = tmp_path / "output"
    write_synthetic_site(output_directory, "portfolio", "bare.co.il", True, include_analysis=False)
    bundle = discover_site_input_bundles(output_directory)[0]
    record = analyze_site_with_cache(bundle, MockVisionClient(), tmp_path / "results", ISO_DATE)
    assert record.analysis_status == AnalysisStatus.COMPLETED
    assert record.business_target.has_known_google_rating is False


def test_a_cache_with_a_garbled_date_field_name_is_migrated_and_reused_without_an_api_call(synthetic_bundles, tmp_path):
    results_directory = tmp_path / "results"
    bundle = find_bundle(synthetic_bundles, "emergency", "light-1.co.il")
    analyze_site_with_cache(bundle, MockVisionClient(), results_directory, ISO_DATE)
    cache_file_path = build_cache_file_path(results_directory, bundle.business_target)
    garbled_text = cache_file_path.read_text(encoding="utf-8").replace('"analyzed_on_iso_date"', '"analyzed_on_is\u05e9o_date"')
    assert "analyzed_on_is\u05e9o_date" in garbled_text
    cache_file_path.write_text(garbled_text, encoding="utf-8")

    vision_client = MockVisionClient()
    record = analyze_site_with_cache(bundle, vision_client, results_directory, ISO_DATE)

    assert vision_client.call_count == 0 and record.analysis_status == AnalysisStatus.COMPLETED
    repaired_fields = json.loads(cache_file_path.read_text(encoding="utf-8"))
    assert repaired_fields["analyzed_on_iso_date"] == ISO_DATE and "analyzed_on_is\u05e9o_date" not in repaired_fields


@pytest.mark.parametrize("incomplete_status", [AnalysisStatus.PROCESSING, AnalysisStatus.FAILED])
def test_only_completed_sites_stay_cached_incomplete_ones_are_run_again(synthetic_bundles, tmp_path, incomplete_status):
    results_directory = tmp_path / "results"
    bundle = find_bundle(synthetic_bundles, "emergency", "light-1.co.il")
    analyze_site_with_cache(bundle, MockVisionClient(), results_directory, ISO_DATE)
    cache_file_path = build_cache_file_path(results_directory, bundle.business_target)
    cached_fields = json.loads(cache_file_path.read_text(encoding="utf-8"))
    cached_fields.update(analysis_status=incomplete_status.value, holistic_analysis=None)
    cache_file_path.write_text(json.dumps(cached_fields), encoding="utf-8")

    vision_client = MockVisionClient()
    record = analyze_site_with_cache(bundle, vision_client, results_directory, ISO_DATE)

    assert vision_client.call_count == 1 and record.analysis_status == AnalysisStatus.COMPLETED
    analyze_site_with_cache(bundle, vision_client, results_directory, ISO_DATE)
    assert vision_client.call_count == 1  # COMPLETED now: cached
