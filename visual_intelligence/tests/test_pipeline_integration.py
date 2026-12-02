"""Exclusions inside the pipeline, and the command line entry point (python -m visual_intelligence)."""

import json

import pytest

from visual_intelligence.__main__ import main, parse_arguments
from visual_intelligence.config import DEFAULT_EMBEDDER_PREFERENCE
from visual_intelligence.embedding_backend import HistogramImageEmbedder
from visual_intelligence.pipeline import PipelineOptions, run_visual_intelligence_pipeline
from visual_intelligence.site_filter import ExclusionReason, ExclusionRules
from visual_intelligence.tests.fixtures_factory import MockVisionClient, build_synthetic_output_directory

ISO_DATE = "2026-12-02"


@pytest.fixture
def output_directory(tmp_path):
    scraper_output_directory = tmp_path / "output"
    build_synthetic_output_directory(scraper_output_directory)
    return scraper_output_directory


def test_excluded_sites_are_never_analyzed_clustered_or_charged_to_the_api(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    exclusion_rules = ExclusionRules({
        "light-stale.co.il": ExclusionReason.DOMAIN_EXCLUDED_BY_SCRAPER_BLACKLIST,
        "dark-no-rating.co.il": ExclusionReason.DOMAIN_EXCLUDED_BY_FILE,
    })
    vision_client = MockVisionClient()
    run_summary = run_visual_intelligence_pipeline(
        PipelineOptions(output_directory=output_directory, results_directory=results_directory, iso_date=ISO_DATE, exclusion_rules=exclusion_rules),
        vision_client,
        HistogramImageEmbedder(),
    )

    assert run_summary.discovered_site_count == 18  # 20 folders minus 2 exclusions
    assert vision_client.call_count == 16  # and minus the two folders without screenshots
    assert "light-stale.co.il" not in vision_client.analyzed_domains and "dark-no-rating.co.il" not in vision_client.analyzed_domains
    assert not (results_directory / "emergency" / "light-stale.co.il.analysis.json").exists()

    run_summary_json = json.loads((results_directory / "run_summary.json").read_text(encoding="utf-8"))
    assert run_summary_json["excluded_site_count"] == 2
    assert {(site["normalized_domain"], site["exclusion_reason"]) for site in run_summary_json["excluded_sites"]} == {
        ("light-stale.co.il", "DOMAIN_EXCLUDED_BY_SCRAPER_BLACKLIST"),
        ("dark-no-rating.co.il", "DOMAIN_EXCLUDED_BY_FILE"),
    }
    assignments = {entry["normalized_domain"] for entry in json.loads((results_directory / "emergency" / "cluster_assignments.json").read_text(encoding="utf-8"))["assignments"]}
    assert not {"light-stale.co.il", "dark-no-rating.co.il"} & assignments
    assert "light-stale.co.il" not in (results_directory / "visual_clusters.html").read_text(encoding="utf-8")


def test_without_exclusion_rules_every_folder_is_analyzed(output_directory, tmp_path):
    run_summary = run_visual_intelligence_pipeline(
        PipelineOptions(output_directory=output_directory, results_directory=tmp_path / "results", iso_date=ISO_DATE),
        MockVisionClient(),
        HistogramImageEmbedder(),
    )
    assert run_summary.discovered_site_count == 20 and run_summary.site_exclusions == []


def test_targets_only_option_restricts_the_whole_run(output_directory, tmp_path):
    vision_client = MockVisionClient()
    run_summary = run_visual_intelligence_pipeline(
        PipelineOptions(output_directory=output_directory, results_directory=tmp_path / "results", iso_date=ISO_DATE, is_limited_to_targets=True),
        vision_client,
        HistogramImageEmbedder(),
    )
    assert run_summary.discovered_site_count == 16 and vision_client.call_count == 16
    assert {exclusion.exclusion_reason for exclusion in run_summary.site_exclusions} == {ExclusionReason.NOT_IN_TARGETS}


def test_command_line_defaults_and_flags():
    default_arguments = parse_arguments([])
    assert default_arguments.output_directory.name == "output" or default_arguments.output_directory.is_absolute()
    assert default_arguments.embedder == DEFAULT_EMBEDDER_PREFERENCE
    assert default_arguments.limit_per_vertical_category is None and not default_arguments.no_exclusions and not default_arguments.targets_only
    assert default_arguments.excluded_domains_file.name == "excluded_domains.txt" or default_arguments.excluded_domains_file.is_absolute()

    custom_arguments = parse_arguments(["--limit-per-vertical-category", "3", "--vertical-category", "portfolio", "--skip-analysis", "--embedder", "histogram", "--no-exclusions", "--targets-only"])
    assert custom_arguments.limit_per_vertical_category == 3 and custom_arguments.vertical_category == "portfolio"
    assert custom_arguments.skip_analysis and custom_arguments.embedder == "histogram" and custom_arguments.no_exclusions and custom_arguments.targets_only


def test_command_line_without_an_api_key_fails_with_the_semantic_code(output_directory, tmp_path, monkeypatch, caplog):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    exit_code = main(["--output-directory", str(output_directory), "--results-directory", str(tmp_path / "results"), "--embedder", "histogram"])
    assert exit_code == 1
    assert "MISSING_API_KEY_ERROR" in caplog.text


def test_command_line_skip_analysis_runs_from_the_cache_with_exclusions(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    domains_file_path = tmp_path / "excluded_domains.txt"
    domains_file_path.write_text("light-stale.co.il  # test\n", encoding="utf-8")
    run_visual_intelligence_pipeline(
        PipelineOptions(output_directory=output_directory, results_directory=results_directory, iso_date=ISO_DATE),
        MockVisionClient(),
        HistogramImageEmbedder(),
    )  # fill the cache

    exit_code = main([
        "--output-directory", str(output_directory), "--results-directory", str(results_directory),
        "--skip-analysis", "--embedder", "histogram", "--excluded-domains-file", str(domains_file_path),
    ])

    assert exit_code == 0
    run_summary_json = json.loads((results_directory / "run_summary.json").read_text(encoding="utf-8"))
    assert "light-stale.co.il" in {site["normalized_domain"] for site in run_summary_json["excluded_sites"]}
    assert "light-stale.co.il" not in (results_directory / "visual_clusters.html").read_text(encoding="utf-8")
