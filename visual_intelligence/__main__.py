"""Command line entry point, run from the repository root: python -m visual_intelligence [options]

Environment variables (GEMINI_API_KEY and the optional overrides) come from the single repository-level .env,
which visual_intelligence/config.py loads on import."""

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Optional

from visual_intelligence.config import (
    DEFAULT_EMBEDDER_PREFERENCE,
    DEFAULT_EXCLUDED_DOMAINS_FILE_PATH,
    DEFAULT_RESULTS_DIRECTORY,
    DEFAULT_SCRAPER_OUTPUT_DIRECTORY,
    GEMINI_API_KEY_ENVIRONMENT_VARIABLE,
    GEMINI_MODEL_NAME,
    VALID_EMBEDDER_PREFERENCES,
)
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode, VerticalCategory
from visual_intelligence.embedding_backend import create_image_embedder
from visual_intelligence.model_discovery import select_working_model
from visual_intelligence.pipeline import PipelineOptions, run_visual_intelligence_pipeline
from visual_intelligence.site_filter import build_exclusion_rules
from visual_intelligence.vlm_client import GeminiHolisticVisionClient, create_genai_client


def parse_arguments(argument_list: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m visual_intelligence",
        description="Visual and holistic website intelligence over the scraper output (output/).",
    )
    parser.add_argument("--output-directory", type=Path, default=DEFAULT_SCRAPER_OUTPUT_DIRECTORY, help="scraper output folder (default: output/)")
    parser.add_argument("--results-directory", type=Path, default=DEFAULT_RESULTS_DIRECTORY, help="where results and the cache are written (default: visual_intelligence/results/)")
    parser.add_argument("--vertical-category", choices=[category.value for category in VerticalCategory], help="analyze a single vertical category")
    parser.add_argument("--limit-per-vertical-category", type=int, help="analyze only the first N included site folders of each category (cheap trial run)")
    parser.add_argument("--skip-analysis", action="store_true", help="never call Gemini: cluster and report from cached analyses only")
    parser.add_argument("--embedder", choices=VALID_EMBEDDER_PREFERENCES, default=DEFAULT_EMBEDDER_PREFERENCE, help="visual embedding backend")
    parser.add_argument("--excluded-domains-file", type=Path, default=DEFAULT_EXCLUDED_DOMAINS_FILE_PATH, help="extra domains to exclude, one per line")
    parser.add_argument("--no-exclusions", action="store_true", help="analyze every folder, including stores, portals and dead domains")
    parser.add_argument("--targets-only", action="store_true", help="ignore folders that targets.json no longer lists")
    parser.add_argument("--no-blueprints", action="store_true", help="skip the per-vertical blueprint synthesis (clusters, facts and reports only)")
    parser.add_argument(
        "--check-model",
        action="store_true",
        help="list the free-tier Gemini models this key can use, verify one with a tiny structured multimodal call, and exit",
    )
    return parser.parse_args(argument_list)


STOP_EXPLANATIONS = {
    PipelineErrorCode.VLM_RATE_LIMIT_ERROR: "stopped by the Gemini quota: run the same command later to resume (finished sites are cached)",
    PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR: "stopped: the model is not available for this key; run with --check-model, then set GEMINI_MODEL_NAME in .env",
    PipelineErrorCode.VLM_AUTHENTICATION_ERROR: "stopped: the API key was rejected; check GEMINI_API_KEY in .env",
    PipelineErrorCode.VLM_TIMEOUT_ERROR: "stopped: Gemini kept timing out; try again later or raise VISUAL_INTELLIGENCE_HTTP_TIMEOUT_SECONDS",
    PipelineErrorCode.VLM_REQUEST_ERROR: "stopped: several Gemini requests failed in a row; see the messages above and re-run later (finished sites are cached)",
}


def run_model_check() -> int:
    """--check-model: spend at most MAX_VERIFICATION_ATTEMPTS tiny requests to find a model that works on the free tier."""
    try:
        genai_client = create_genai_client(os.environ.get(GEMINI_API_KEY_ENVIRONMENT_VARIABLE))
        model_selection = select_working_model(genai_client, preferred_model_name=GEMINI_MODEL_NAME)
    except PipelineError as pipeline_error:
        logging.error("%s", pipeline_error)
        return 1
    logging.info("free-tier candidates, best first: %s", ", ".join(candidate.model_name for candidate in model_selection.ranked_candidates))
    logging.info("verified with a structured multimodal call: %s (answer: %s)", model_selection.selected_model_name, model_selection.probe_response.model_dump())
    logging.info("to use it, set GEMINI_MODEL_NAME=%s in the repository .env (the current default is %s)", model_selection.selected_model_name, GEMINI_MODEL_NAME)
    return 0


def main(argument_list: Optional[list[str]] = None) -> int:
    # The stream handler flushes after every record, so each progress line reaches the terminal at once.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one INFO line per HTTP request is noise
    logging.getLogger("google_genai").setLevel(logging.WARNING)
    arguments = parse_arguments(argument_list)
    if arguments.check_model:
        return run_model_check()
    try:
        vision_client = (
            None if arguments.skip_analysis else GeminiHolisticVisionClient(os.environ.get(GEMINI_API_KEY_ENVIRONMENT_VARIABLE))
        )
        run_summary = run_visual_intelligence_pipeline(
            PipelineOptions(
                output_directory=arguments.output_directory,
                results_directory=arguments.results_directory,
                vertical_category_filter=VerticalCategory(arguments.vertical_category) if arguments.vertical_category else None,
                limit_per_vertical_category=arguments.limit_per_vertical_category,
                skip_analysis=arguments.skip_analysis,
                exclusion_rules=None if arguments.no_exclusions else build_exclusion_rules(arguments.output_directory, arguments.excluded_domains_file),
                is_limited_to_targets=arguments.targets_only,
                synthesize_blueprints=not arguments.no_blueprints,
            ),
            vision_client,
            create_image_embedder(arguments.embedder),
        )
    except PipelineError as pipeline_error:
        logging.error("%s", pipeline_error)
        return 1

    analysis_batch = run_summary.analysis_batch
    logging.info(
        "done: %d folders analyzed or cached, %d excluded, %d from cache, %d newly analyzed, %d failed, %d pending%s; embedder: %s",
        run_summary.discovered_site_count,
        len(run_summary.site_exclusions),
        analysis_batch.reused_from_cache_count,
        analysis_batch.newly_analyzed_count,
        analysis_batch.failed_count,
        len(analysis_batch.pending_domains),
        f" ({STOP_EXPLANATIONS[analysis_batch.stop_error_code]})" if analysis_batch.stop_error_code else "",
        run_summary.embedder_name,
    )
    for written_file_path in run_summary.written_file_paths:
        logging.info("wrote %s", written_file_path)
    return 2 if analysis_batch.was_stopped_early else 0  # 2 = incomplete run (see the explanation above)


if __name__ == "__main__":
    sys.exit(main())
