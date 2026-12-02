"""Reads the scraper output. The site folders output/<vertical_category>/<normalized_domain>/ are the source of truth
(every folder is analyzed, also stale ones that are no longer in targets.json); targets.json and each folder's
analysis.json only enrich them with the Google rating, the review count and the DOM hints."""

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from pydantic import ValidationError

from visual_intelligence.config import (
    ANALYSIS_FILE_NAME,
    DESKTOP_FOLD_FILE_NAME,
    MOBILE_FOLD_FILE_NAME,
    MOBILE_FULL_FILE_NAME,
    TARGETS_FILE_NAME,
    UNKNOWN_RATING_PLACEHOLDER,
    UNKNOWN_REVIEW_COUNT_PLACEHOLDER,
)
from visual_intelligence.domain_models import (
    BusinessTarget,
    ScrapedSiteContext,
    SiteAssets,
    SiteInputBundle,
    VerticalCategory,
)
from visual_intelligence.site_filter import ExclusionReason, ExclusionRules, SiteExclusion

logger = logging.getLogger(__name__)


def _existing_file_or_none(file_path: Path) -> Optional[Path]:
    return file_path if file_path.is_file() else None


def locate_site_assets(site_directory: Path) -> SiteAssets:
    return SiteAssets(
        site_directory=site_directory,
        mobile_fold_path=_existing_file_or_none(site_directory / MOBILE_FOLD_FILE_NAME),
        mobile_full_path=_existing_file_or_none(site_directory / MOBILE_FULL_FILE_NAME),
        desktop_fold_path=_existing_file_or_none(site_directory / DESKTOP_FOLD_FILE_NAME),
        analysis_json_path=_existing_file_or_none(site_directory / ANALYSIS_FILE_NAME),
    )


def load_targets_by_domain(output_directory: Path) -> dict[str, BusinessTarget]:
    """targets.json keyed by normalized domain. The file is optional and a malformed entry is skipped with a warning:
    enrichment must never stop the run."""
    targets_file_path = output_directory / TARGETS_FILE_NAME
    if not targets_file_path.is_file():
        logger.warning("%s does not exist: ratings will come from analysis.json or default to a neutral weight", targets_file_path)
        return {}
    try:
        raw_targets_file = json.loads(targets_file_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as read_error:
        logger.warning("%s cannot be read (%s): continuing without it", targets_file_path, read_error)
        return {}
    targets_by_domain: dict[str, BusinessTarget] = {}
    for raw_target in raw_targets_file.get("targets", []):
        try:
            business_target = BusinessTarget.model_validate(raw_target)
        except ValidationError:
            logger.warning("targets.json entry %s is invalid and is skipped", raw_target.get("normalizedDomain", "?"))
            continue
        targets_by_domain.setdefault(business_target.normalized_domain, business_target)
    return targets_by_domain


def read_analysis_json(analysis_json_path: Optional[Path]) -> Optional[dict[str, Any]]:
    if analysis_json_path is None:
        return None
    try:
        analysis_json = json.loads(analysis_json_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    return analysis_json if isinstance(analysis_json, dict) else None


def load_scraped_context(analysis_json: Optional[dict[str, Any]]) -> Optional[ScrapedSiteContext]:
    if analysis_json is None:
        return None
    try:
        return ScrapedSiteContext.from_analysis_json(analysis_json)
    except ValidationError:
        return None  # the DOM hints are optional; the screenshots are what matters


def resolve_business_target(
    vertical_category: VerticalCategory,
    normalized_domain: str,
    targets_by_domain: dict[str, BusinessTarget],
    analysis_json: Optional[dict[str, Any]],
) -> BusinessTarget:
    """Rating and review count come from targets.json first, then from the target block that the scraper stored inside
    analysis.json; a site found in neither keeps a placeholder and is flagged so that it gets a neutral weight."""
    category_override = {"vertical_category": vertical_category}  # the folder, not a stale record, decides the category
    if normalized_domain in targets_by_domain:
        return targets_by_domain[normalized_domain].model_copy(update=category_override)
    raw_target = (analysis_json or {}).get("target")
    if isinstance(raw_target, dict):
        try:
            return BusinessTarget.model_validate(raw_target).model_copy(update=category_override)
        except ValidationError:
            logger.warning("%s: the target block in analysis.json is invalid", normalized_domain)
    return BusinessTarget(
        business_name=normalized_domain,
        vertical_category=vertical_category,
        website_uri=f"https://{normalized_domain}/",
        normalized_domain=normalized_domain,
        rating=UNKNOWN_RATING_PLACEHOLDER,
        review_count=UNKNOWN_REVIEW_COUNT_PLACEHOLDER,
        has_known_google_rating=False,
    )


@dataclass
class SiteDiscoveryResult:
    site_input_bundles: list[SiteInputBundle] = field(default_factory=list)
    site_exclusions: list[SiteExclusion] = field(default_factory=list)


def discover_sites(
    output_directory: Path,
    vertical_category_filter: Optional[VerticalCategory] = None,
    limit_per_vertical_category: Optional[int] = None,
    exclusion_rules: Optional[ExclusionRules] = None,
    is_limited_to_targets: bool = False,
) -> SiteDiscoveryResult:
    """One bundle per site folder under output/<vertical_category>/<normalized_domain>/, sorted for reproducibility.
    Folders that the exclusion rules reject (stores, portals, dead domains) never become bundles; every exclusion is
    returned with its reason so that it can be reported. With is_limited_to_targets only the sites that targets.json
    still lists are kept. A folder with missing screenshots still becomes a bundle: the analyzer records it as
    MISSING_SCREENSHOT_ERROR in the log and the run continues. The limit counts the sites that remain."""
    targets_by_domain = load_targets_by_domain(output_directory)
    discovery_result = SiteDiscoveryResult()
    for vertical_category in VerticalCategory:
        if vertical_category_filter is not None and vertical_category != vertical_category_filter:
            continue
        category_directory = output_directory / vertical_category.value
        if not category_directory.is_dir():
            continue
        site_directories = sorted(
            (child for child in category_directory.iterdir() if child.is_dir() and not child.name.startswith(".")),
            key=lambda site_directory: site_directory.name,
        )
        included_site_count = 0
        for site_directory in site_directories:
            normalized_domain = site_directory.name

            def record_exclusion(exclusion_reason: ExclusionReason) -> None:
                discovery_result.site_exclusions.append(SiteExclusion(vertical_category, normalized_domain, exclusion_reason))

            domain_reason = exclusion_rules.find_domain_reason(normalized_domain) if exclusion_rules else None
            if domain_reason is not None:
                record_exclusion(domain_reason)
                continue
            if is_limited_to_targets and normalized_domain not in targets_by_domain:
                record_exclusion(ExclusionReason.NOT_IN_TARGETS)
                continue
            site_assets = locate_site_assets(site_directory)
            analysis_json = read_analysis_json(site_assets.analysis_json_path)
            scraped_context = load_scraped_context(analysis_json)
            if exclusion_rules is not None and exclusion_rules.find_reason(normalized_domain, scraped_context.page_title if scraped_context else None):
                record_exclusion(ExclusionReason.DEAD_DOMAIN)
                continue
            if limit_per_vertical_category is not None and included_site_count >= limit_per_vertical_category:
                continue
            included_site_count += 1
            discovery_result.site_input_bundles.append(
                SiteInputBundle(
                    business_target=resolve_business_target(vertical_category, normalized_domain, targets_by_domain, analysis_json),
                    site_assets=site_assets,
                    scraped_context=scraped_context,
                )
            )
    return discovery_result


def discover_site_input_bundles(
    output_directory: Path,
    vertical_category_filter: Optional[VerticalCategory] = None,
    limit_per_vertical_category: Optional[int] = None,
) -> list[SiteInputBundle]:
    """All site folders, without any exclusion (see discover_sites for the filtered variant)."""
    return discover_sites(output_directory, vertical_category_filter, limit_per_vertical_category).site_input_bundles
