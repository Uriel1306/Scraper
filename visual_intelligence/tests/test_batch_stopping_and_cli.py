"""A run must stop at the first sign that every further call would fail, and the CLI must say what to do."""

import json

import pytest

from visual_intelligence import __main__ as command_line
from visual_intelligence.data_loader import discover_site_input_bundles
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode
from visual_intelligence.holistic_analyzer import BATCH_STOPPING_ERROR_CODES, analyze_all_sites
from visual_intelligence.model_discovery import ModelCandidate, ModelProbeResponse, ModelSelection
from visual_intelligence.tests.fixtures_factory import MockVisionClient, build_synthetic_output_directory

ISO_DATE = "2026-12-02"


@pytest.fixture
def output_directory(tmp_path):
    scraper_output_directory = tmp_path / "output"
    build_synthetic_output_directory(scraper_output_directory)
    return scraper_output_directory


def first_analyzable_domain(site_input_bundles) -> str:
    return next(bundle.business_target.normalized_domain for bundle in site_input_bundles if not bundle.site_assets.missing_screenshot_names)


def test_the_stopping_error_codes_are_exactly_the_run_level_ones():
    assert BATCH_STOPPING_ERROR_CODES == {
        PipelineErrorCode.VLM_RATE_LIMIT_ERROR, PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR, PipelineErrorCode.VLM_AUTHENTICATION_ERROR,
    }


@pytest.mark.parametrize(
    "stopping_code",
    [PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR, PipelineErrorCode.VLM_AUTHENTICATION_ERROR, PipelineErrorCode.VLM_RATE_LIMIT_ERROR],
)
def test_a_run_level_error_stops_the_batch_after_one_call_and_resumes_later(output_directory, tmp_path, stopping_code):
    results_directory = tmp_path / "results"
    site_input_bundles = discover_site_input_bundles(output_directory)
    failing_domain = first_analyzable_domain(site_input_bundles)
    failing_client = MockVisionClient({failing_domain: PipelineError(stopping_code, "stop")})

    batch_result = analyze_all_sites(site_input_bundles, failing_client, results_directory, ISO_DATE)

    assert failing_client.call_count == 1  # the other sites are NOT tried: no request is wasted
    assert batch_result.stop_error_code == stopping_code and batch_result.was_stopped_early
    assert batch_result.was_stopped_by_rate_limit == (stopping_code == PipelineErrorCode.VLM_RATE_LIMIT_ERROR)
    assert batch_result.pending_domains

    healthy_client = MockVisionClient()
    resumed_batch = analyze_all_sites(site_input_bundles, healthy_client, results_directory, ISO_DATE)
    assert not resumed_batch.was_stopped_early
    assert healthy_client.call_count == len([bundle for bundle in site_input_bundles if not bundle.site_assets.missing_screenshot_names])


def test_a_site_specific_error_does_not_stop_the_batch(output_directory, tmp_path):
    site_input_bundles = discover_site_input_bundles(output_directory)
    failing_domain = first_analyzable_domain(site_input_bundles)
    client = MockVisionClient({failing_domain: PipelineError(PipelineErrorCode.SCHEMA_VALIDATION_ERROR, "odd answer")})
    batch_result = analyze_all_sites(site_input_bundles, client, tmp_path / "results", ISO_DATE)
    assert not batch_result.was_stopped_early
    assert client.call_count == len([bundle for bundle in site_input_bundles if not bundle.site_assets.missing_screenshot_names])


def run_main_with_client(monkeypatch, client, output_directory, results_directory) -> int:
    monkeypatch.setattr(command_line, "GeminiHolisticVisionClient", lambda api_key: client)
    return command_line.main(["--output-directory", str(output_directory), "--results-directory", str(results_directory), "--embedder", "histogram"])


def test_cli_stops_on_a_retired_model_explains_how_to_fix_it_and_exits_with_2(output_directory, tmp_path, monkeypatch, caplog):
    failing_domain = first_analyzable_domain(discover_site_input_bundles(output_directory))
    client = MockVisionClient({failing_domain: PipelineError(PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR, "404")})
    caplog.set_level("INFO")

    exit_code = run_main_with_client(monkeypatch, client, output_directory, tmp_path / "results")

    assert exit_code == 2 and client.call_count == 1
    assert "--check-model" in caplog.text and "GEMINI_MODEL_NAME" in caplog.text
    run_summary_json = json.loads((tmp_path / "results" / "run_summary.json").read_text(encoding="utf-8"))
    assert run_summary_json["stop_error_code"] == "VLM_MODEL_UNAVAILABLE_ERROR" and run_summary_json["pending_domains"]


def test_cli_stops_on_a_rejected_key(output_directory, tmp_path, monkeypatch, caplog):
    failing_domain = first_analyzable_domain(discover_site_input_bundles(output_directory))
    client = MockVisionClient({failing_domain: PipelineError(PipelineErrorCode.VLM_AUTHENTICATION_ERROR, "403")})
    caplog.set_level("INFO")
    assert run_main_with_client(monkeypatch, client, output_directory, tmp_path / "results") == 2
    assert "GEMINI_API_KEY" in caplog.text and client.call_count == 1


def test_cli_exit_code_is_zero_for_a_complete_run(output_directory, tmp_path, monkeypatch):
    assert run_main_with_client(monkeypatch, MockVisionClient(), output_directory, tmp_path / "results") == 0


def test_check_model_prints_the_verified_model_and_how_to_use_it(monkeypatch, caplog):
    selection = ModelSelection(
        selected_model_name="gemini-3.6-flash",
        probe_response=ModelProbeResponse(is_image_dark=True, dominant_color_name="dark blue"),
        ranked_candidates=[ModelCandidate("gemini-3.6-flash", None, 3.6, False, False, False)],
    )
    monkeypatch.setattr(command_line, "create_genai_client", lambda api_key: object())
    monkeypatch.setattr(command_line, "select_working_model", lambda genai_client, preferred_model_name=None: selection)
    caplog.set_level("INFO")

    assert command_line.main(["--check-model"]) == 0
    assert "GEMINI_MODEL_NAME=gemini-3.6-flash" in caplog.text


def test_check_model_reports_a_failure_with_exit_code_1(monkeypatch, caplog):
    def refuse(genai_client, preferred_model_name=None):
        raise PipelineError(PipelineErrorCode.VLM_AUTHENTICATION_ERROR, "the API key was rejected")

    monkeypatch.setattr(command_line, "create_genai_client", lambda api_key: object())
    monkeypatch.setattr(command_line, "select_working_model", refuse)
    assert command_line.main(["--check-model"]) == 1
    assert "VLM_AUTHENTICATION_ERROR" in caplog.text


def test_three_failed_requests_in_a_row_open_the_circuit_breaker_and_progress_is_logged(output_directory, tmp_path, caplog):
    bundles = [bundle for bundle in discover_site_input_bundles(output_directory) if not bundle.site_assets.missing_screenshot_names]
    assert len(bundles) > 4
    client = MockVisionClient({bundle.business_target.normalized_domain: PipelineError(PipelineErrorCode.VLM_TIMEOUT_ERROR, "no answer") for bundle in bundles})
    caplog.set_level("INFO")

    batch = analyze_all_sites(bundles, client, tmp_path / "results")

    assert client.call_count == 3 and batch.stop_error_code == PipelineErrorCode.VLM_TIMEOUT_ERROR
    assert len(batch.pending_domains) == len(bundles) - 3
    assert f"[1/{len(bundles)}]" in caplog.text and "calling Gemini" in caplog.text and "stopping the batch" in caplog.text
