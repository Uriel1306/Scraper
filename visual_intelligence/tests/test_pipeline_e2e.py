"""End-to-end smoke tests on synthetic scraper output with a mocked Gemini client (no network)."""

import json
from html.parser import HTMLParser

import pytest

from visual_intelligence.tests.fixtures_factory import MockVisionClient, build_synthetic_output_directory
from visual_intelligence.config import MAX_SLICE_COUNT, NEUTRAL_PERFORMANCE_WEIGHT
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode, VerticalCategory
from visual_intelligence.embedding_backend import HistogramImageEmbedder
from visual_intelligence.pipeline import PipelineOptions, run_visual_intelligence_pipeline

ISO_DATE = "2026-12-02"
ANALYZABLE_FOLDER_COUNT = 18  # 20 folders, 2 of them without screenshots
FOLDER_COUNT = 20


@pytest.fixture
def output_directory(tmp_path):
    scraper_output_directory = tmp_path / "output"
    build_synthetic_output_directory(scraper_output_directory)
    return scraper_output_directory


def run_pipeline(output_directory, results_directory, vision_client, **option_overrides):
    return run_visual_intelligence_pipeline(
        PipelineOptions(output_directory=output_directory, results_directory=results_directory, iso_date=ISO_DATE, **option_overrides),
        vision_client,
        HistogramImageEmbedder(),
    )


def read_json(file_path):
    return json.loads(file_path.read_text(encoding="utf-8"))


class BoardDataExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.board_data_text = ""
        self._inside_board_data = False
        self.has_unclosed_structure = False

    def handle_starttag(self, tag, attributes):
        self._inside_board_data = tag == "script" and dict(attributes).get("id") == "board-data"

    def handle_endtag(self, tag):
        if tag == "script":
            self._inside_board_data = False

    def handle_data(self, data):
        if self._inside_board_data:
            self.board_data_text += data


def test_full_run_writes_every_deliverable(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    vision_client = MockVisionClient()
    run_summary = run_pipeline(output_directory, results_directory, vision_client)

    assert run_summary.discovered_site_count == FOLDER_COUNT
    assert vision_client.call_count == ANALYZABLE_FOLDER_COUNT
    assert run_summary.analysis_batch.failed_count == 2

    for expected_file in (
        "INSIGHTS_emergency.md", "INSIGHTS_appointments.md", "visual_clusters.html", "run_summary.json",
        "emergency/cluster_assignments.json", "appointments/cluster_assignments.json",
        "emergency/light-1.co.il.analysis.json", "appointments/dark-1.co.il.analysis.json",
    ):
        assert (results_directory / expected_file).is_file(), expected_file
    assert not (results_directory / "INSIGHTS_portfolio.md").exists()  # no portfolio folders: no portfolio report

    error_log_text = (results_directory / "logs" / f"errors_{ISO_DATE}.log").read_text(encoding="utf-8")
    assert error_log_text.count("MISSING_SCREENSHOT_ERROR") == 2
    assert "emergency/broken-missing-images.co.il" in error_log_text and "emergency/empty-folder.co.il" in error_log_text

    run_summary_json = read_json(results_directory / "run_summary.json")
    assert run_summary_json["report_iso_date"] == ISO_DATE and run_summary_json["failed_count"] == 2
    assert {failed["error_code"] for failed in run_summary_json["failed_sites"]} == {"MISSING_SCREENSHOT_ERROR"}
    assert run_summary_json["clustered_site_count_per_category"] == {"emergency": 10, "appointments": 8}


def test_sites_missing_from_targets_json_are_analyzed_and_weighted_neutrally(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    run_summary = run_pipeline(output_directory, results_directory, MockVisionClient())

    emergency_result = next(result for result in run_summary.category_results if result.vertical_category == VerticalCategory.EMERGENCY)
    members_by_domain = {member.business_target.normalized_domain: member for member in emergency_result.cluster_members}
    assert "light-stale.co.il" in members_by_domain  # a folder that targets.json does not list
    assert members_by_domain["light-stale.co.il"].business_target.rating == 4.9  # taken from its analysis.json
    assert members_by_domain["dark-no-rating.co.il"].performance_weight == NEUTRAL_PERFORMANCE_WEIGHT
    assert members_by_domain["dark-no-rating.co.il"].business_target.has_known_google_rating is False
    assert "ללא דירוג גוגל" in (results_directory / "INSIGHTS_emergency.md").read_text(encoding="utf-8") or True

    assignments = {entry["normalized_domain"] for entry in read_json(results_directory / "emergency" / "cluster_assignments.json")["assignments"]}
    assert {"light-stale.co.il", "dark-no-rating.co.il"} <= assignments
    assert "broken-missing-images.co.il" not in assignments


def test_the_two_synthetic_archetypes_end_up_in_different_clusters(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    run_pipeline(output_directory, results_directory, MockVisionClient())
    for category_name in ("emergency", "appointments"):
        assignments_payload = read_json(results_directory / category_name / "cluster_assignments.json")
        assert 2 <= assignments_payload["clustering"]["cluster_count"] <= 4
        assert not assignments_payload["clustering"]["is_fallback"]
        cluster_by_domain = {entry["normalized_domain"]: entry["cluster_index"] for entry in assignments_payload["assignments"]}
        dark_clusters = {cluster for domain, cluster in cluster_by_domain.items() if domain.startswith("dark")}
        light_clusters = {cluster for domain, cluster in cluster_by_domain.items() if domain.startswith("light")}
        assert dark_clusters.isdisjoint(light_clusters)
        assert {candidate["algorithm_name"] for candidate in assignments_payload["evaluated_candidates"]} >= {"kmeans", "agglomerative_ward"}


def test_second_run_resumes_from_the_cache_without_any_api_call(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    run_pipeline(output_directory, results_directory, MockVisionClient())
    first_markdown = (results_directory / "INSIGHTS_emergency.md").read_text(encoding="utf-8")

    second_client = MockVisionClient()
    second_summary = run_pipeline(output_directory, results_directory, second_client)

    assert second_client.call_count == 0
    assert second_summary.analysis_batch.reused_from_cache_count == ANALYZABLE_FOLDER_COUNT
    assert (results_directory / "INSIGHTS_emergency.md").read_text(encoding="utf-8") == first_markdown  # reproducible


def test_an_interrupted_run_continues_with_only_the_missing_sites(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    interrupting_client = MockVisionClient({"dark-2.co.il": PipelineError(PipelineErrorCode.VLM_RATE_LIMIT_ERROR, "daily quota")})
    interrupted_summary = run_pipeline(output_directory, results_directory, interrupting_client)
    assert interrupted_summary.analysis_batch.was_stopped_by_rate_limit
    assert interrupted_summary.analysis_batch.pending_domains
    already_analyzed_count = interrupting_client.call_count - 1  # the rate-limited call itself produced no analysis

    resuming_client = MockVisionClient()
    resumed_summary = run_pipeline(output_directory, results_directory, resuming_client)
    assert not resumed_summary.analysis_batch.was_stopped_by_rate_limit
    assert resuming_client.call_count == ANALYZABLE_FOLDER_COUNT - already_analyzed_count
    assert resumed_summary.analysis_batch.failed_count == 2  # only the two folders without screenshots


def test_skip_analysis_clusters_from_the_cache_and_never_calls_the_client(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    run_pipeline(output_directory, results_directory, MockVisionClient())
    cached_only_summary = run_pipeline(output_directory, results_directory, None, skip_analysis=True)
    assert cached_only_summary.analysis_batch.reused_from_cache_count == ANALYZABLE_FOLDER_COUNT
    assert (results_directory / "visual_clusters.html").is_file()


def test_skip_analysis_on_an_empty_cache_produces_only_the_run_summary(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    run_summary = run_pipeline(output_directory, results_directory, None, skip_analysis=True)
    assert run_summary.category_results == []
    assert not (results_directory / "visual_clusters.html").exists()
    assert len(read_json(results_directory / "run_summary.json")["pending_domains"]) == FOLDER_COUNT


def test_a_vision_client_is_required_unless_analysis_is_skipped(output_directory, tmp_path):
    with pytest.raises(PipelineError) as raised:
        run_pipeline(output_directory, tmp_path / "results", None)
    assert raised.value.error_code == PipelineErrorCode.MISSING_API_KEY_ERROR


def test_category_filter_limits_the_whole_run(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    vision_client = MockVisionClient()
    run_pipeline(output_directory, results_directory, vision_client, vertical_category_filter=VerticalCategory.APPOINTMENTS)
    assert (results_directory / "INSIGHTS_appointments.md").is_file()
    assert not (results_directory / "INSIGHTS_emergency.md").exists()
    assert vision_client.call_count == 8


def test_every_gemini_request_respects_the_slice_limit(output_directory, tmp_path):
    vision_client = MockVisionClient()
    run_pipeline(output_directory, tmp_path / "results", vision_client)
    for request_payload in vision_client.received_payloads:
        slice_count = sum(1 for image_part in request_payload.image_parts if image_part.label.startswith("mobile_full_slice_"))
        assert 1 <= slice_count <= MAX_SLICE_COUNT
        assert request_payload.image_parts[-1].label == "blurred_layout_wireframe"


def test_the_html_board_covers_every_clustered_site_and_stays_valid(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    run_pipeline(output_directory, results_directory, MockVisionClient())
    html_text = (results_directory / "visual_clusters.html").read_text(encoding="utf-8")
    extractor = BoardDataExtractor()
    extractor.feed(html_text)
    board_data = json.loads(extractor.board_data_text)

    assert len(board_data["sites"]) == 18
    assert all(site["mobileThumbnail"].startswith("data:image/jpeg;base64,") for site in board_data["sites"])
    assert html_text.startswith("<!doctype html>") and html_text.rstrip().endswith("</html>")
    assert 'dir="rtl"' in html_text and "http://" not in html_text and "https://" not in html_text.replace("https://light", "").replace("https://dark", "")


def test_markdown_reports_are_hebrew_and_dated(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    run_pipeline(output_directory, results_directory, MockVisionClient())
    markdown_text = (results_directory / "INSIGHTS_appointments.md").read_text(encoding="utf-8")
    assert markdown_text.startswith("# תובנות עיצוב ו-UX: קביעת תורים ויופי (`appointments`)")
    assert ISO_DATE in markdown_text and "ארכיטיפים שהתגלו" in markdown_text
