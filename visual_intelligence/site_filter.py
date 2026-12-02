"""Which site folders must not pollute the clusters: stores, portals and dead domains.

Four independent sources are combined, so there is no second list to keep in sync by hand:
1. the scraper's own blacklist (EXCLUDED_DOMAINS in ../src/config.ts),
2. an optional plain-text list (excluded_domains.txt, one domain per line),
3. the stores that the scraper's aggregator already filtered out (excludedEcommerceSites in output/summary.json),
4. a dead-domain check on the page title that the scraper stored (expired / parked domains).
"""

import json
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Collection, Optional
from urllib.parse import urlparse

from visual_intelligence.config import (
    DEFAULT_EXCLUDED_DOMAINS_FILE_PATH,
    SCRAPER_CONFIG_FILE_PATH,
)
from visual_intelligence.domain_models import VerticalCategory

SUMMARY_FILE_NAME = "summary.json"
DEAD_DOMAIN_TITLE_PATTERN = re.compile(
    r"domain (?:is )?(?:expired|for sale|parked|suspended)|this domain (?:is|has)|expired domain|parked (?:domain|free)|"
    r"account suspended|הדומיין (?:פג|נמצא למכירה)|דומיין פג תוקף|האתר (?:הושעה|אינו זמין)",
    re.IGNORECASE,
)


class ExclusionReason(str, Enum):
    DOMAIN_EXCLUDED_BY_FILE = "DOMAIN_EXCLUDED_BY_FILE"
    DOMAIN_EXCLUDED_BY_SCRAPER_BLACKLIST = "DOMAIN_EXCLUDED_BY_SCRAPER_BLACKLIST"
    DOMAIN_EXCLUDED_BY_SCRAPER_STORE_FILTER = "DOMAIN_EXCLUDED_BY_SCRAPER_STORE_FILTER"
    DEAD_DOMAIN = "DEAD_DOMAIN"
    NOT_IN_TARGETS = "NOT_IN_TARGETS"


@dataclass(frozen=True)
class SiteExclusion:
    vertical_category: VerticalCategory
    normalized_domain: str
    exclusion_reason: ExclusionReason


def normalize_domain_text(raw_domain: str) -> str:
    """'https://WWW.Example.co.il/path' -> 'example.co.il' (same normalization as the scraper)."""
    cleaned_domain = raw_domain.strip().lower()
    if "://" in cleaned_domain:
        cleaned_domain = urlparse(cleaned_domain).hostname or cleaned_domain
    cleaned_domain = cleaned_domain.split("/")[0].split(":")[0]
    return cleaned_domain.removeprefix("www.")


def parse_domain_list(list_text: str) -> set[str]:
    """One domain per line; '#' starts a comment (also after a domain); blank lines are ignored."""
    domains: set[str] = set()
    for raw_line in list_text.splitlines():
        domain_text = raw_line.split("#", 1)[0].strip()
        if domain_text:
            domains.add(normalize_domain_text(domain_text))
    return domains


def load_excluded_domains_file(excluded_domains_file_path: Path) -> set[str]:
    if not excluded_domains_file_path.is_file():
        return set()
    return parse_domain_list(excluded_domains_file_path.read_text(encoding="utf-8-sig"))


def load_scraper_blacklist(scraper_config_file_path: Path = SCRAPER_CONFIG_FILE_PATH) -> set[str]:
    """The quoted domains of `export const EXCLUDED_DOMAINS ... = [ ... ];` in the scraper's TypeScript config.
    Missing file or unexpected format: an empty set (the other sources still apply)."""
    if not scraper_config_file_path.is_file():
        return set()
    config_source = scraper_config_file_path.read_text(encoding="utf-8-sig")
    blacklist_block = re.search(r"EXCLUDED_DOMAINS\b[^=]*=\s*\[(.*?)\];", config_source, re.DOTALL)
    if blacklist_block is None:
        return set()
    block_without_comments = re.sub(r"//[^\n]*", "", blacklist_block.group(1))
    return {normalize_domain_text(domain) for domain in re.findall(r"'([^']+)'", block_without_comments)}


def load_scraper_store_exclusions(output_directory: Path) -> set[str]:
    """summary.json -> excludedEcommerceSites: ['<category>/<domain>', ...] -> {'<domain>', ...}"""
    summary_file_path = output_directory / SUMMARY_FILE_NAME
    if not summary_file_path.is_file():
        return set()
    try:
        summary_json = json.loads(summary_file_path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError):
        return set()
    return {
        normalize_domain_text(str(site_key).split("/")[-1])
        for site_key in summary_json.get("excludedEcommerceSites", [])
        if isinstance(site_key, str)
    }


def looks_like_dead_domain(page_title: Optional[str]) -> bool:
    return bool(page_title) and DEAD_DOMAIN_TITLE_PATTERN.search(page_title) is not None


@dataclass
class ExclusionRules:
    """Domain -> why it is excluded, plus the dead-domain check. Subdomains of an excluded domain are excluded too."""

    reason_by_domain: dict[str, ExclusionReason] = field(default_factory=dict)
    is_dead_domain_check_enabled: bool = True

    def find_domain_reason(self, normalized_domain: str) -> Optional[ExclusionReason]:
        domain = normalize_domain_text(normalized_domain)
        if domain in self.reason_by_domain:
            return self.reason_by_domain[domain]
        for excluded_domain, exclusion_reason in self.reason_by_domain.items():
            if domain.endswith(f".{excluded_domain}"):
                return exclusion_reason
        return None

    def find_reason(self, normalized_domain: str, page_title: Optional[str] = None) -> Optional[ExclusionReason]:
        domain_reason = self.find_domain_reason(normalized_domain)
        if domain_reason is not None:
            return domain_reason
        if self.is_dead_domain_check_enabled and looks_like_dead_domain(page_title):
            return ExclusionReason.DEAD_DOMAIN
        return None


def build_exclusion_rules(
    output_directory: Path,
    excluded_domains_file_path: Path = DEFAULT_EXCLUDED_DOMAINS_FILE_PATH,
    scraper_config_file_path: Path = SCRAPER_CONFIG_FILE_PATH,
    extra_excluded_domains: Collection[str] = (),
) -> ExclusionRules:
    """Weakest source first, so that a more specific reason overwrites a more general one for the same domain."""
    reason_by_domain: dict[str, ExclusionReason] = {}
    for domain in load_scraper_blacklist(scraper_config_file_path):
        reason_by_domain[domain] = ExclusionReason.DOMAIN_EXCLUDED_BY_SCRAPER_BLACKLIST
    for domain in load_scraper_store_exclusions(output_directory):
        reason_by_domain[domain] = ExclusionReason.DOMAIN_EXCLUDED_BY_SCRAPER_STORE_FILTER
    for domain in load_excluded_domains_file(excluded_domains_file_path):
        reason_by_domain[domain] = ExclusionReason.DOMAIN_EXCLUDED_BY_FILE
    for domain in extra_excluded_domains:
        reason_by_domain[normalize_domain_text(domain)] = ExclusionReason.DOMAIN_EXCLUDED_BY_FILE
    return ExclusionRules(reason_by_domain=reason_by_domain)
