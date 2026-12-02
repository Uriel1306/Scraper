"""Configuration of the cluster-insights stage. The model chain, the timeout defaults and the API key come from the existing
visual_intelligence configuration (one .env); nothing model-specific is hard-coded here."""

import os
from pathlib import Path
from typing import Optional

from visual_intelligence.config import (
    DEFAULT_RESULTS_DIRECTORY,
    DEFAULT_SCRAPER_OUTPUT_DIRECTORY,
    REPOSITORY_ROOT_DIRECTORY,
)

DEFAULT_INSIGHTS_DIRECTORY = REPOSITORY_ROOT_DIRECTORY / "cluster_insights_he"
DEFAULT_CACHE_DIRECTORY = REPOSITORY_ROOT_DIRECTORY / ".cache" / "agent_runs"
DEFAULT_RESULTS_DIRECTORY_PATH = DEFAULT_RESULTS_DIRECTORY
DEFAULT_RAW_OUTPUT_DIRECTORY = DEFAULT_SCRAPER_OUTPUT_DIRECTORY
ERRORS_LOG_FILE_NAME = "errors.log"

MIN_CLUSTER_SIZE = 3  # smaller clusters are outliers: documented separately, never part of a comparison
AGENT_HTTP_TIMEOUT_SECONDS = 60.0  # hard timeout of every call
AGENT_RETRY_JITTER_RATIO = 0.25  # backoff jitter: up to 25 % extra wait
INSIGHTS_PROMPT_VERSION = "2026-12-03.insights.v1"  # bump to invalidate every cached agent answer

MAX_REPRESENTATIVE_SITES = 4
MAX_TOP_ITEMS = 8
MAX_EXAMPLE_HEADINGS = 6
SINGLE_PAGE_MAX_SITEMAP_PAGES = 3  # a site whose sitemap lists at most this many pages is treated as (nearly) single-page
MUST_HAVE_MIN_SHARE = 0.8  # a block present in at least this share of a group's sites is a "must have"

VERTICAL_CODES = {"emergency": "E", "appointments": "A", "portfolio": "P"}


def read_model_names_override() -> Optional[tuple[str, ...]]:
    """CLUSTER_INSIGHTS_MODEL_NAMES (comma separated) replaces the chain for this stage only; unset = the shared chain."""
    names = [name.strip() for name in (os.environ.get("CLUSTER_INSIGHTS_MODEL_NAMES") or "").split(",") if name.strip()]
    return tuple(names) if names else None


def vertical_code(vertical_category: str) -> str:
    return VERTICAL_CODES.get(vertical_category, vertical_category[:1].upper() or "X")


def resolve_directory(path: Optional[Path], default_path: Path) -> Path:
    return Path(path) if path is not None else default_path
