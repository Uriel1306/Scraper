"""CLI: python -m visual_intelligence.cluster_insights [--dry-run] [--vertical emergency] ...

--dry-run runs only stage 0 (code) and prints how many API calls would be made, given what is already in the cache."""

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Optional

from visual_intelligence.cluster_insights.config import (
    AGENT_HTTP_TIMEOUT_SECONDS,
    AGENT_RETRY_JITTER_RATIO,
    DEFAULT_CACHE_DIRECTORY,
    DEFAULT_INSIGHTS_DIRECTORY,
    DEFAULT_RAW_OUTPUT_DIRECTORY,
    DEFAULT_RESULTS_DIRECTORY_PATH,
    read_model_names_override,
)
from visual_intelligence.cluster_insights.pipeline import InsightsOptions, InsightsRunSummary, run_cluster_insights
from visual_intelligence.config import GEMINI_API_KEY_ENVIRONMENT_VARIABLE
from visual_intelligence.domain_models import PipelineError
from visual_intelligence.vlm_client import GeminiHolisticVisionClient

logger = logging.getLogger("cluster_insights")


def parse_arguments(argument_list: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m visual_intelligence.cluster_insights", description="Hebrew first-principles insights on the website clusters.")
    parser.add_argument("--results-directory", type=Path, default=DEFAULT_RESULTS_DIRECTORY_PATH, help="where results/<vertical>/clusters/ live")
    parser.add_argument("--raw-output-directory", type=Path, default=DEFAULT_RAW_OUTPUT_DIRECTORY, help="the scraper output/ folder (analysis.json per site)")
    parser.add_argument("--insights-directory", type=Path, default=DEFAULT_INSIGHTS_DIRECTORY, help="where the Hebrew documents are written (cluster_insights_he/)")
    parser.add_argument("--cache-directory", type=Path, default=DEFAULT_CACHE_DIRECTORY, help="agent answer cache (.cache/agent_runs/)")
    parser.add_argument("--vertical", help="only this vertical (emergency | appointments | portfolio)")
    parser.add_argument("--dry-run", action="store_true", help="stage 0 only: show how many API calls would be made; nothing is sent or written")
    parser.add_argument("--no-cache", action="store_true", help="ignore cached answers (they are still written)")
    return parser.parse_args(argument_list)


def print_dry_run_report(summary: InsightsRunSummary) -> None:
    print(f"קלאסטרים: {summary.cluster_count} ({len(summary.regular_cluster_keys)} רגילים, {len(summary.outlier_cluster_keys)} חריגים)")
    print(f"תשובות שכבר ב-cache: {summary.cache_hit_count}")
    print(f"קריאות API שיבוצעו: {summary.estimated_api_call_count}")
    for planned_call in summary.planned_calls:
        print(f"  - {planned_call.label}" + (" (תלוי בשלב קודם)" if planned_call.is_dependent else ""))


def main(argument_list: Optional[list[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Hebrew in a Windows console
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("google_genai").setLevel(logging.WARNING)
    arguments = parse_arguments(argument_list)
    client = None
    if not arguments.dry_run:
        try:
            client = GeminiHolisticVisionClient(
                os.environ.get(GEMINI_API_KEY_ENVIRONMENT_VARIABLE),
                model_names=read_model_names_override(),
                http_timeout_seconds=AGENT_HTTP_TIMEOUT_SECONDS,
                retry_jitter_ratio=AGENT_RETRY_JITTER_RATIO,
            )
        except PipelineError as pipeline_error:
            logger.error("%s", pipeline_error)
            return 1
    summary = run_cluster_insights(
        InsightsOptions(
            results_directory=arguments.results_directory,
            raw_output_directory=arguments.raw_output_directory,
            insights_directory=arguments.insights_directory,
            cache_directory=arguments.cache_directory,
            vertical_filter=arguments.vertical,
            is_dry_run=arguments.dry_run,
            use_cache=not arguments.no_cache,
        ),
        client,
    )
    if arguments.dry_run:
        print_dry_run_report(summary)
        return 0
    logger.info(
        "סיום: %d קבצים נכתבו ל-%s | קריאות API: %d | מה-cache: %d | כשלונות: %d%s",
        len(summary.written_files), arguments.insights_directory, summary.api_call_count, summary.cache_hit_count, summary.failure_count,
        f" | נעצר: {summary.blocked_reason}" if summary.blocked_reason else "",
    )
    return 2 if summary.failure_count else 0


if __name__ == "__main__":
    sys.exit(main())
