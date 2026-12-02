"""Module-level configuration. Environment variables come from the ONE repository-level .env (shared with the
TypeScript scraper); every numeric constant carries its unit in its name."""

import os
from pathlib import Path
from typing import Optional

MODULE_DIRECTORY = Path(__file__).resolve().parent  # <repository>/visual_intelligence
REPOSITORY_ROOT_DIRECTORY = MODULE_DIRECTORY.parent  # <repository>: holds package.json, .env and output/
ENVIRONMENT_FILE_PATH = REPOSITORY_ROOT_DIRECTORY / ".env"


def load_environment_file(environment_file_path: Path) -> int:
    """Reads KEY=value lines (optional 'export ', optional quotes, '#' comments, UTF-8 with or without BOM) into
    os.environ. A variable that is already set in the real environment always wins. Returns how many were applied."""
    if not environment_file_path.is_file():
        return 0
    applied_variable_count = 0
    for raw_line in environment_file_path.read_text(encoding="utf-8-sig").splitlines():
        stripped_line = raw_line.strip()
        if not stripped_line or stripped_line.startswith("#") or "=" not in stripped_line:
            continue
        variable_name, _, variable_value = stripped_line.removeprefix("export ").partition("=")
        variable_name = variable_name.strip()
        variable_value = variable_value.strip().strip('"').strip("'")
        if variable_name and variable_name not in os.environ:
            os.environ[variable_name] = variable_value
            applied_variable_count += 1
    return applied_variable_count


def read_float_environment_variable(variable_name: str, default_value: float) -> float:
    raw_value: Optional[str] = os.environ.get(variable_name)
    try:
        return float(raw_value) if raw_value else default_value
    except ValueError:
        return default_value


load_environment_file(ENVIRONMENT_FILE_PATH)

# --- Locations (optional overrides live in the repository .env, see .env.example) ---
SCRAPER_OUTPUT_DIRECTORY_ENVIRONMENT_VARIABLE = "SCRAPER_OUTPUT_DIR"  # the very variable the TypeScript scraper honors
DEFAULT_SCRAPER_OUTPUT_DIRECTORY = (
    Path(os.environ[SCRAPER_OUTPUT_DIRECTORY_ENVIRONMENT_VARIABLE]).resolve()
    if os.environ.get(SCRAPER_OUTPUT_DIRECTORY_ENVIRONMENT_VARIABLE)
    else REPOSITORY_ROOT_DIRECTORY / "output"
)
DEFAULT_RESULTS_DIRECTORY = Path(os.environ.get("VISUAL_INTELLIGENCE_RESULTS_DIRECTORY") or MODULE_DIRECTORY / "results")
DEFAULT_EXCLUDED_DOMAINS_FILE_PATH = Path(
    os.environ.get("VISUAL_INTELLIGENCE_EXCLUDED_DOMAINS_FILE") or MODULE_DIRECTORY / "excluded_domains.txt"
)
# The scraper's own blacklist (stores, portals, dead domains) is reused so that there is a single list to maintain.
SCRAPER_CONFIG_FILE_PATH = REPOSITORY_ROOT_DIRECTORY / "src" / "config.ts"
VALID_EMBEDDER_PREFERENCES = ("auto", "clip", "histogram")
DEFAULT_EMBEDDER_PREFERENCE = (
    os.environ["VISUAL_INTELLIGENCE_EMBEDDER"] if os.environ.get("VISUAL_INTELLIGENCE_EMBEDDER") in VALID_EMBEDDER_PREFERENCES else "auto"
)

# --- Files produced by the scraper (output/<category>/<normalized-domain>/) ---
TARGETS_FILE_NAME = "targets.json"
ANALYSIS_FILE_NAME = "analysis.json"
MOBILE_FOLD_FILE_NAME = "mobile_fold.png"
MOBILE_FULL_FILE_NAME = "mobile_full.png"
DESKTOP_FOLD_FILE_NAME = "desktop_fold.png"

# --- Gemini (google-genai) ---
# Verified 2026-12-02 with a structured multimodal call on a free-tier key (`python -m visual_intelligence --check-model`):
# gemini-2.5-flash and -flash-lite answer 404 ("no longer available to new users"); the newest Flash models can be
# temporarily overloaded (503). Flash family only: Pro/Ultra models are never selected automatically.
# Fallback chain, tried in order for every site. All IDs were confirmed with models.list() on this key (2026-12-02) and are the
# free-tier multimodal models; paid-only models (gemini-4-carbon, gemini-4-argon, gemini-4-neon, any *-pro) are never in it.
# A model that answers 429 or 503 is skipped at once for that site; a model that is retired (404), has no free-tier quota
# (limit: 0) or used up its daily quota is skipped for the rest of the run. Only when every model failed does the batch stop.
# Note: gemini-2.5-flash-lite is listed but answered 404 ("no longer available to new users") for this key when it was
# tested; it costs one request at most before it is dropped from the run.
DEFAULT_GEMINI_MODEL_CHAIN = (
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-4-hydrogen",
)
DEFAULT_GEMINI_MODEL_NAME = DEFAULT_GEMINI_MODEL_CHAIN[0]


def build_model_chain() -> tuple[str, ...]:
    """GEMINI_MODEL_NAMES (comma separated) replaces the chain; GEMINI_MODEL_NAME (one model) is tried first, then the default chain."""
    explicit_chain = [name.strip().removeprefix("models/") for name in (os.environ.get("GEMINI_MODEL_NAMES") or "").split(",") if name.strip()]
    if explicit_chain:
        return tuple(dict.fromkeys(explicit_chain))
    preferred_model_name = (os.environ.get("GEMINI_MODEL_NAME") or "").strip().removeprefix("models/")
    return tuple(dict.fromkeys(([preferred_model_name] if preferred_model_name else []) + list(DEFAULT_GEMINI_MODEL_CHAIN)))


GEMINI_MODEL_CHAIN = build_model_chain()
GEMINI_MODEL_NAME = GEMINI_MODEL_CHAIN[0]
GEMINI_API_KEY_ENVIRONMENT_VARIABLE = "GEMINI_API_KEY"
DEFAULT_API_RATE_LIMIT_DELAY_SECONDS = 5.0  # free-tier safety: minimum gap between two Gemini calls
API_RATE_LIMIT_DELAY_SECONDS = read_float_environment_variable("VISUAL_INTELLIGENCE_RATE_LIMIT_DELAY_SECONDS", DEFAULT_API_RATE_LIMIT_DELAY_SECONDS)
API_MAX_RETRY_COUNT = 3  # attempts per site: the first call plus at most two short retries
API_HTTP_TIMEOUT_SECONDS = read_float_environment_variable("VISUAL_INTELLIGENCE_HTTP_TIMEOUT_SECONDS", 45.0)  # a hung socket fails cleanly
MAX_PROVIDER_SUGGESTED_RETRY_WAIT_SECONDS = 45.0  # a 429 that asks for a longer pause stops the run (with the exact message)
API_RETRY_BACKOFF_SECONDS = 10.0  # doubled after every retry: 10 s, then 20 s
MAX_CONSECUTIVE_REQUEST_FAILURES = 3  # circuit breaker: this many failed API calls in a row stop the run instead of grinding on
GEMINI_THINKING_LEVEL = (os.environ.get("VISUAL_INTELLIGENCE_THINKING_LEVEL") or "minimal").lower()  # minimal|low|medium|high|default
PROMPT_VERSION = "2026-12-02.v1"  # bump to invalidate every cached analysis
BLUEPRINT_PROMPT_VERSION = "2026-12-02.blueprint.v4"  # v4: the 11 closed SiteConfigSchema blocks, deterministic infrastructure flags; bump to invalidate every cached cluster blueprint
BLUEPRINT_HTTP_TIMEOUT_SECONDS = read_float_environment_variable("VISUAL_INTELLIGENCE_BLUEPRINT_TIMEOUT_SECONDS", 90.0)  # one text answer for a whole vertical
CLUSTERS_DIRECTORY_NAME = "clusters"  # results/<vertical>/clusters/cluster_<index>/

# --- Image preparation ---
SLICE_HEIGHT_PX = 1200
SLICE_OVERLAP_PX = 150
MAX_SLICE_COUNT = 4  # free-tier friendly: at most 4 overlapping slices of mobile_full.png per site
MAX_IMAGE_WIDTH_PX = 768  # images wider than this are scaled down (never up)
BLUR_RADIUS_PX = 6
WIREFRAME_CANVAS_WIDTH_PX = 224
WIREFRAME_CANVAS_HEIGHT_PX = 448
THUMBNAIL_MOBILE_WIDTH_PX = 200
THUMBNAIL_DESKTOP_WIDTH_PX = 320
THUMBNAIL_JPEG_QUALITY_1_TO_95 = 70

# --- Clustering ---
RANDOM_STATE_SEED = 42
MIN_SAMPLE_COUNT_FOR_MODEL_SELECTION = 4  # below this a single cluster is returned (gracefully, flagged as fallback)
MAX_CLUSTER_COUNT = 6
MIN_MEAN_CLUSTER_SIZE = 3  # an archetype needs repeated evidence: on average at least this many sites per cluster
VISUAL_PCA_COMPONENT_COUNT = 8
HDBSCAN_MIN_CLUSTER_SIZE_CANDIDATES = (2, 3, 4)
SILHOUETTE_WEIGHT = 0.5
CALINSKI_HARABASZ_WEIGHT = 0.3
CLUSTER_BALANCE_WEIGHT = 0.2
VISUAL_BLOCK_WEIGHT = 1.0
STRUCTURAL_BLOCK_WEIGHT = 1.0
MIN_CLUSTER_SIZE_FOR_FULL_BALANCE_CREDIT = 2

# --- Performance weighting (Google rating and review count) ---
MIN_PERFORMANCE_WEIGHT = 0.05
NEUTRAL_PERFORMANCE_WEIGHT = 0.5  # sites whose Google rating is unknown (not in targets.json nor in analysis.json)
UNKNOWN_RATING_PLACEHOLDER = 0.0
UNKNOWN_REVIEW_COUNT_PLACEHOLDER = 0
TOP_PERFORMING_MEMBER_COUNT = 3

# --- Reporting ---
TOP_ITEM_COUNT_IN_REPORT = 5
RESULTS_LOG_DIRECTORY_NAME = "logs"
