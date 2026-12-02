"""Holistic per-site analysis: build the multi-image request, call the vision client, persist and cache the result."""

import datetime
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from pydantic import ValidationError

from visual_intelligence.config import (
    API_HTTP_TIMEOUT_SECONDS,
    MAX_CONSECUTIVE_REQUEST_FAILURES,
    PROMPT_VERSION,
    RESULTS_LOG_DIRECTORY_NAME,
)
from visual_intelligence.domain_models import (
    AnalysisStatus,
    BusinessTarget,
    CachedSiteAnalysis,
    HolisticAnalysisRequestPayload,
    HolisticAnalysisResponse,
    ImagePart,
    PipelineError,
    PipelineErrorCode,
    SiteInputBundle,
)
from visual_intelligence.image_processor import (
    build_blurred_layout_wireframe,
    encode_image_as_jpeg_bytes,
    encode_image_as_png_bytes,
    limit_image_width,
    load_screenshot_image,
    prepare_image_slices,
)
from visual_intelligence.vlm_client import HolisticVisionClient

logger = logging.getLogger(__name__)

ANALYSIS_INSTRUCTIONS = """You are a senior product designer and UX analyst reviewing a website of a LOCAL ISRAELI SERVICE BUSINESS.
The site is in Hebrew (right-to-left). Judge only what is visible in the screenshots; the scraped hints below can be wrong
(their section detection and CTA detection are heuristics) and must never override what you see.

Images you receive, in this order:
1. mobile_fold: the first mobile screen (390x844).
2. desktop_fold: the first desktop screen (1440x900).
3. mobile_full_slice_N_of_M: overlapping vertical slices of the full mobile page, top to bottom.
4. blurred_layout_wireframe: a blurred, vertically compressed grayscale map of the whole mobile page (block rhythm only).

Answer strictly as JSON matching the response schema, covering:
- visual_design: palette, dark vs light mode, typography hierarchy, whitespace density, imagery authenticity
  (REAL_FIELD_WORK = photos of the actual work, OWNER_PORTRAIT = the owner/team, GENERIC_STOCK, PRODUCT_SHOTS), aesthetics score.
- cta_buttons: every conversion button you can see (call, WhatsApp, booking, quote). Copy the EXACT Hebrew text. Placement is one of
  HERO_CENTER, STICKY_BOTTOM_BAR, FLOATING_CORNER, HEADER, IN_SECTION. click_friction: LOW = one tap, MEDIUM = short form, HIGH = long/ambiguous.
- has_accessibility_cta_overlap: true when an accessibility or chat button visually collides with a phone/WhatsApp/booking button on mobile.
- messaging: the H1 text, its clarity, the value-proposition framing (urgency/speed, luxury/craftsmanship, personal trust, price/value,
  expertise/certification), pricing transparency (TRANSPARENT_PRICES, STARTING_FROM_PRICES, HIDDEN_QUOTE_ONLY) and trust signals
  (for example 24/7, warranty, Google rating badge, years of experience, "יצאת צדיק").
- user_experience: is_truly_responsive, mobile readability, navigation ergonomics, visible layout bugs, desktop-to-mobile delta.
- section_flow_items: the exact top-to-bottom order of page blocks with each block's layout pattern.
- interactive_widgets, has_booking_widget, has_visible_pricing.
Scores are integers from 1 (poor) to 10 (excellent)."""


def build_analysis_prompt(site_input_bundle: SiteInputBundle) -> str:
    business_target = site_input_bundle.business_target
    prompt_lines = [
        ANALYSIS_INSTRUCTIONS,
        "",
        f"Business: {business_target.business_name}",
        f"Vertical category: {business_target.vertical_category.value}; sub-niche: {business_target.sub_niche or 'unknown'}",
        f"Google rating: {business_target.rating} from {business_target.review_count} reviews",
    ]
    scraped_context = site_input_bundle.scraped_context
    if scraped_context is not None:
        prompt_lines.append("")
        prompt_lines.append("Scraped hints (heuristics, may be wrong):")
        prompt_lines.append(f"- page title: {scraped_context.page_title}")
        prompt_lines.append(f"- H1: {scraped_context.h1_text}")
        prompt_lines.append(f"- H2 headings: {' | '.join(scraped_context.h2_texts)}")
        prompt_lines.append(
            "- detected buttons: "
            + " | ".join(
                f"{button.button_text} [{button.cta_kind}{', above the fold' if button.is_above_the_fold else ''}]"
                for button in scraped_context.scraped_cta_buttons
            )
        )
        prompt_lines.append(f"- floating elements: {' | '.join(scraped_context.floating_element_descriptions)}")
        prompt_lines.append(f"- detected section order: {' > '.join(scraped_context.scraped_section_types)}")
        prompt_lines.append(
            f"- CMS: {scraped_context.cms_platform}; accessibility widgets: {', '.join(scraped_context.accessibility_widgets) or 'none'}; "
            f"booking systems: {', '.join(scraped_context.booking_systems) or 'none'}"
        )
        prompt_lines.append(
            f"- DOM heuristics: visible pricing={scraped_context.has_visible_pricing_heuristic}, FAQ={scraped_context.has_faq_heuristic}"
        )
        prompt_lines.append(f"- form field placeholders: {' | '.join(scraped_context.form_field_placeholders)}")
    return "\n".join(prompt_lines)


def prepare_request_payload(site_input_bundle: SiteInputBundle) -> HolisticAnalysisRequestPayload:
    """Load the three screenshots and turn them into the labeled image parts of one request.
    A missing screenshot raises MISSING_SCREENSHOT_ERROR (the site is then recorded as FAILED, not skipped silently)."""
    site_assets = site_input_bundle.site_assets
    missing_screenshot_names = site_assets.missing_screenshot_names
    if missing_screenshot_names:
        raise PipelineError(
            PipelineErrorCode.MISSING_SCREENSHOT_ERROR, f"missing screenshots: {', '.join(missing_screenshot_names)}"
        )
    mobile_fold_image = load_screenshot_image(site_assets.mobile_fold_path, "mobile_fold.png")
    desktop_fold_image = load_screenshot_image(site_assets.desktop_fold_path, "desktop_fold.png")
    mobile_full_image = load_screenshot_image(site_assets.mobile_full_path, "mobile_full.png")

    image_parts = [
        ImagePart(label="mobile_fold", mime_type="image/jpeg", image_bytes=encode_image_as_jpeg_bytes(limit_image_width(mobile_fold_image))),
        ImagePart(label="desktop_fold", mime_type="image/jpeg", image_bytes=encode_image_as_jpeg_bytes(limit_image_width(desktop_fold_image))),
    ]
    image_slices = prepare_image_slices(mobile_full_image)
    for slice_number, image_slice in enumerate(image_slices, start=1):
        image_parts.append(
            ImagePart(
                label=f"mobile_full_slice_{slice_number}_of_{len(image_slices)} (page rows {image_slice.top_px}-{image_slice.bottom_px} px)",
                mime_type="image/jpeg",
                image_bytes=encode_image_as_jpeg_bytes(image_slice.slice_image),
            )
        )
    image_parts.append(
        ImagePart(
            label="blurred_layout_wireframe",
            mime_type="image/png",
            image_bytes=encode_image_as_png_bytes(build_blurred_layout_wireframe(mobile_full_image)),
        )
    )
    return HolisticAnalysisRequestPayload(
        business_target=site_input_bundle.business_target,
        prompt_text=build_analysis_prompt(site_input_bundle),
        image_parts=image_parts,
    )


def extract_holistic_analysis(site_input_bundle: SiteInputBundle, vision_client: HolisticVisionClient) -> HolisticAnalysisResponse:
    return vision_client.analyze(prepare_request_payload(site_input_bundle))


# ---------------------------------------------------------------------------
# Caching, status tracking and error log
# ---------------------------------------------------------------------------


def build_cache_file_path(results_directory: Path, business_target: BusinessTarget) -> Path:
    return results_directory / business_target.vertical_category.value / f"{business_target.normalized_domain}.analysis.json"


ANALYZED_ON_FIELD_NAME = "analyzed_on_iso_date"
MISSPELLED_ANALYZED_ON_FIELD_PATTERN = re.compile(r"^analyzed_on_.*date$")


def migrate_cached_analysis_fields(raw_cached_fields: dict) -> bool:
    """Repairs a cache written with a garbled date field name (for example 'analyzed_on_isשo_date', a stray character
    inside the key). Returns True when the dictionary was changed, so that the file can be rewritten cleanly."""
    if ANALYZED_ON_FIELD_NAME in raw_cached_fields:
        return False
    for field_name in list(raw_cached_fields):
        if MISSPELLED_ANALYZED_ON_FIELD_PATTERN.match(field_name):
            raw_cached_fields[ANALYZED_ON_FIELD_NAME] = raw_cached_fields.pop(field_name)
            return True
    return False


def load_cached_analysis(cache_file_path: Path) -> Optional[CachedSiteAnalysis]:
    """None when the cache file is absent or corrupt (a corrupt cache is simply recomputed). A garbled field name is
    migrated and the file is rewritten, so finished sites are never re-analyzed because of a typo."""
    if not cache_file_path.is_file():
        return None
    try:
        raw_cached_fields = json.loads(cache_file_path.read_text(encoding="utf-8"))
        was_migrated = isinstance(raw_cached_fields, dict) and migrate_cached_analysis_fields(raw_cached_fields)
        cached_analysis = CachedSiteAnalysis.model_validate(raw_cached_fields)
    except (ValidationError, OSError, ValueError):
        return None
    if was_migrated:
        save_cached_analysis(cache_file_path, cached_analysis)
    return cached_analysis


def is_cached_analysis_reusable(cached_analysis: Optional[CachedSiteAnalysis]) -> bool:
    return (
        cached_analysis is not None
        and cached_analysis.analysis_status == AnalysisStatus.COMPLETED
        and cached_analysis.holistic_analysis is not None
        and cached_analysis.prompt_version == PROMPT_VERSION
    )


def save_cached_analysis(cache_file_path: Path, cached_analysis: CachedSiteAnalysis) -> None:
    cache_file_path.parent.mkdir(parents=True, exist_ok=True)
    cache_file_path.write_text(cached_analysis.model_dump_json(indent=2), encoding="utf-8")


def append_error_log(results_directory: Path, iso_date: str, business_target: BusinessTarget, pipeline_error: PipelineError) -> Path:
    log_file_path = results_directory / RESULTS_LOG_DIRECTORY_NAME / f"errors_{iso_date}.log"
    log_file_path.parent.mkdir(parents=True, exist_ok=True)
    log_line = (
        f"{iso_date} | {business_target.vertical_category.value}/{business_target.normalized_domain} | "
        f"{pipeline_error.error_code.value} | {pipeline_error.message}\n"
    )
    with log_file_path.open("a", encoding="utf-8") as log_file:
        log_file.write(log_line)
    return log_file_path


def analyze_site_with_cache(
    site_input_bundle: SiteInputBundle,
    vision_client: HolisticVisionClient,
    results_directory: Path,
    iso_date: Optional[str] = None,
) -> CachedSiteAnalysis:
    """Resume-friendly: a completed, current-prompt analysis on disk is returned without any API call."""
    iso_date = iso_date or datetime.date.today().isoformat()
    business_target = site_input_bundle.business_target
    cache_file_path = build_cache_file_path(results_directory, business_target)

    cached_analysis = load_cached_analysis(cache_file_path)
    if is_cached_analysis_reusable(cached_analysis):
        assert cached_analysis is not None
        return cached_analysis

    def build_record(status: AnalysisStatus, **extra_fields) -> CachedSiteAnalysis:
        return CachedSiteAnalysis(
            business_target=business_target,
            analysis_status=status,
            analyzed_on_iso_date=iso_date,
            prompt_version=PROMPT_VERSION,
            model_name=vision_client.model_name,
            **extra_fields,
        )

    save_cached_analysis(cache_file_path, build_record(AnalysisStatus.PROCESSING))
    try:
        holistic_analysis = extract_holistic_analysis(site_input_bundle, vision_client)
    except PipelineError as pipeline_error:
        failed_record = build_record(
            AnalysisStatus.FAILED, error_code=pipeline_error.error_code, error_message=pipeline_error.message
        )
        save_cached_analysis(cache_file_path, failed_record)
        append_error_log(results_directory, iso_date, business_target, pipeline_error)
        return failed_record

    completed_record = build_record(AnalysisStatus.COMPLETED, holistic_analysis=holistic_analysis)
    save_cached_analysis(cache_file_path, completed_record)
    return completed_record


# Errors that say nothing about one site but about the run itself: continuing would only waste requests.
BATCH_STOPPING_ERROR_CODES = frozenset(
    {
        PipelineErrorCode.VLM_RATE_LIMIT_ERROR,
        PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR,
        PipelineErrorCode.VLM_AUTHENTICATION_ERROR,
    }
)
# Failed API calls that, repeated back to back (circuit breaker), also stop the batch.
REQUEST_FAILURE_ERROR_CODES = frozenset({PipelineErrorCode.VLM_TIMEOUT_ERROR, PipelineErrorCode.VLM_REQUEST_ERROR})


@dataclass
class AnalysisBatchResult:
    site_analyses: list[CachedSiteAnalysis] = field(default_factory=list)
    reused_from_cache_count: int = 0
    newly_analyzed_count: int = 0
    failed_count: int = 0
    stop_error_code: Optional[PipelineErrorCode] = None  # set when the batch stopped early
    pending_domains: list[str] = field(default_factory=list)

    @property
    def was_stopped_early(self) -> bool:
        return self.stop_error_code is not None

    @property
    def was_stopped_by_rate_limit(self) -> bool:
        return self.stop_error_code == PipelineErrorCode.VLM_RATE_LIMIT_ERROR


def analyze_all_sites(
    site_input_bundles: list[SiteInputBundle],
    vision_client: HolisticVisionClient,
    results_directory: Path,
    iso_date: Optional[str] = None,
) -> AnalysisBatchResult:
    """Analyze every site. After a rate limit, a retired model (404 / no free-tier quota) or a rejected API key the batch
    stops at once (no point in hammering the API); the remaining sites stay PENDING and a re-run resumes with them,
    because everything finished so far is cached."""
    batch_result = AnalysisBatchResult()
    total_site_count = len(site_input_bundles)
    consecutive_request_failure_count = 0
    for site_position, site_input_bundle in enumerate(site_input_bundles):
        business_target = site_input_bundle.business_target
        site_label = f"[{site_position + 1}/{total_site_count}] {business_target.vertical_category.value}/{business_target.normalized_domain}"
        cache_file_path = build_cache_file_path(results_directory, business_target)
        was_cached = is_cached_analysis_reusable(load_cached_analysis(cache_file_path))
        if was_cached:
            logger.info("%s: cached analysis found, no API call", site_label)
        else:
            logger.info(
                "%s: slicing images -> calling Gemini (%s, timeout %.0f s)...",
                site_label, vision_client.model_name, API_HTTP_TIMEOUT_SECONDS,
            )
        started_at_seconds = time.monotonic()
        site_analysis = analyze_site_with_cache(site_input_bundle, vision_client, results_directory, iso_date)
        batch_result.site_analyses.append(site_analysis)
        if was_cached:
            batch_result.reused_from_cache_count += 1
            continue
        elapsed_seconds = time.monotonic() - started_at_seconds
        if site_analysis.analysis_status == AnalysisStatus.COMPLETED:
            batch_result.newly_analyzed_count += 1
            consecutive_request_failure_count = 0
            logger.info("%s: done in %.1f s", site_label, elapsed_seconds)
            continue
        batch_result.failed_count += 1
        logger.error(
            "%s: FAILED after %.1f s: %s: %s",
            site_label, elapsed_seconds,
            site_analysis.error_code.value if site_analysis.error_code else "UNKNOWN", site_analysis.error_message,
        )
        if site_analysis.error_code in REQUEST_FAILURE_ERROR_CODES:
            consecutive_request_failure_count += 1
        else:
            consecutive_request_failure_count = 0
        is_circuit_open = consecutive_request_failure_count >= MAX_CONSECUTIVE_REQUEST_FAILURES
        if site_analysis.error_code in BATCH_STOPPING_ERROR_CODES or is_circuit_open:
            batch_result.stop_error_code = site_analysis.error_code
            batch_result.pending_domains = [
                remaining_bundle.business_target.normalized_domain for remaining_bundle in site_input_bundles[site_position + 1 :]
            ]
            logger.error(
                "stopping the batch (%s): %d site(s) left pending; finished sites stay cached, a re-run resumes",
                site_analysis.error_code.value if site_analysis.error_code else "UNKNOWN", len(batch_result.pending_domains),
            )
            break
    return batch_result
