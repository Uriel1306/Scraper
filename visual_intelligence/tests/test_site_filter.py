import json

import pytest

from visual_intelligence.config import SCRAPER_CONFIG_FILE_PATH
from visual_intelligence.data_loader import discover_sites
from visual_intelligence.domain_models import VerticalCategory
from visual_intelligence.site_filter import (
    ExclusionReason,
    ExclusionRules,
    build_exclusion_rules,
    load_excluded_domains_file,
    load_scraper_blacklist,
    load_scraper_store_exclusions,
    looks_like_dead_domain,
    normalize_domain_text,
    parse_domain_list,
)
from visual_intelligence.tests.fixtures_factory import build_synthetic_output_directory, write_synthetic_site


def test_domain_normalization_matches_the_scrapers():
    assert normalize_domain_text("https://WWW.Example.co.il/path?x=1") == "example.co.il"
    assert normalize_domain_text("  www.shop.co.il  ") == "shop.co.il"
    assert normalize_domain_text("example.co.il:8080/page") == "example.co.il"


def test_domain_list_ignores_comments_and_blank_lines():
    parsed_domains = parse_domain_list("# header\n\nstore.co.il   # an online shop\nhttps://www.portal.co.il/home\n   \n#commented.co.il\n")
    assert parsed_domains == {"store.co.il", "portal.co.il"}


def test_excluded_domains_file_is_optional(tmp_path):
    assert load_excluded_domains_file(tmp_path / "missing.txt") == set()
    domains_file_path = tmp_path / "excluded_domains.txt"
    domains_file_path.write_text("a.co.il\nb.co.il # note\n", encoding="utf-8")
    assert load_excluded_domains_file(domains_file_path) == {"a.co.il", "b.co.il"}


def test_scraper_blacklist_is_read_from_the_typescript_config():
    blacklist = load_scraper_blacklist(SCRAPER_CONFIG_FILE_PATH)
    assert {"pro.co.il", "mizugi.co.il", "getmoving.co.il", "odemc.co.il", "lublinerltd.co.il", "etzd.co.il", "keren-kor.com"} <= blacklist
    assert "facebook.com" in blacklist  # the generic directory/social hosts are part of the same list
    assert not any(" " in domain or domain.startswith("//") for domain in blacklist)  # comments never leak in


def test_scraper_blacklist_parsing_handles_comments_quotes_and_missing_files(tmp_path):
    typescript_config_path = tmp_path / "config.ts"
    typescript_config_path.write_text(
        "export const OTHER = ['not-this.com'];\n"
        "export const EXCLUDED_DOMAINS: readonly string[] = [\n  'one.co.il',\n  // it's a comment with an apostrophe 'fake.com'\n  'www.two.co.il',\n];\n",
        encoding="utf-8",
    )
    assert load_scraper_blacklist(typescript_config_path) == {"one.co.il", "two.co.il"}
    assert load_scraper_blacklist(tmp_path / "missing.ts") == set()
    typescript_config_path.write_text("export const NOTHING = 1;", encoding="utf-8")
    assert load_scraper_blacklist(typescript_config_path) == set()


def test_stores_already_filtered_by_the_scraper_are_excluded_too(tmp_path):
    assert load_scraper_store_exclusions(tmp_path) == set()
    (tmp_path / "summary.json").write_text(json.dumps({"excludedEcommerceSites": ["appointments/shop.co.il", "portfolio/other.co.il"]}), encoding="utf-8")
    assert load_scraper_store_exclusions(tmp_path) == {"shop.co.il", "other.co.il"}
    (tmp_path / "summary.json").write_text("{broken", encoding="utf-8")
    assert load_scraper_store_exclusions(tmp_path) == set()


@pytest.mark.parametrize("page_title", ["Your domain is expired", "Domain is expired", "This domain is for sale", "Account Suspended", "דומיין פג תוקף"])
def test_dead_domain_titles_are_recognized(page_title):
    assert looks_like_dead_domain(page_title)


@pytest.mark.parametrize("page_title", ["מנעולן בתל אביב | פריצת דלתות", "Barbershop", "", None, "Expired coupons are our specialty"])
def test_living_sites_are_not_mistaken_for_dead_ones(page_title):
    assert not looks_like_dead_domain(page_title)


def test_subdomains_of_an_excluded_domain_are_excluded_but_lookalikes_are_not():
    exclusion_rules = ExclusionRules({"pro.co.il": ExclusionReason.DOMAIN_EXCLUDED_BY_SCRAPER_BLACKLIST})
    assert exclusion_rules.find_domain_reason("pro.co.il") == ExclusionReason.DOMAIN_EXCLUDED_BY_SCRAPER_BLACKLIST
    assert exclusion_rules.find_domain_reason("shop.pro.co.il") == ExclusionReason.DOMAIN_EXCLUDED_BY_SCRAPER_BLACKLIST
    assert exclusion_rules.find_domain_reason("www.pro.co.il") is not None
    assert exclusion_rules.find_domain_reason("notpro.co.il") is None
    assert exclusion_rules.find_domain_reason("pro.co.il.evil.com") is None


def test_rules_combine_all_sources_and_the_most_specific_reason_wins(tmp_path):
    output_directory = tmp_path / "output"
    output_directory.mkdir()
    (output_directory / "summary.json").write_text(json.dumps({"excludedEcommerceSites": ["appointments/both.co.il", "portfolio/store.co.il"]}), encoding="utf-8")
    typescript_config_path = tmp_path / "config.ts"
    typescript_config_path.write_text("export const EXCLUDED_DOMAINS = ['both.co.il', 'blacklisted.co.il'];", encoding="utf-8")
    domains_file_path = tmp_path / "excluded_domains.txt"
    domains_file_path.write_text("both.co.il\nfromfile.co.il\n", encoding="utf-8")

    exclusion_rules = build_exclusion_rules(output_directory, domains_file_path, typescript_config_path, extra_excluded_domains=["extra.co.il"])

    assert exclusion_rules.find_domain_reason("blacklisted.co.il") == ExclusionReason.DOMAIN_EXCLUDED_BY_SCRAPER_BLACKLIST
    assert exclusion_rules.find_domain_reason("store.co.il") == ExclusionReason.DOMAIN_EXCLUDED_BY_SCRAPER_STORE_FILTER
    assert exclusion_rules.find_domain_reason("both.co.il") == ExclusionReason.DOMAIN_EXCLUDED_BY_FILE
    assert exclusion_rules.find_domain_reason("fromfile.co.il") == ExclusionReason.DOMAIN_EXCLUDED_BY_FILE
    assert exclusion_rules.find_domain_reason("extra.co.il") == ExclusionReason.DOMAIN_EXCLUDED_BY_FILE
    assert exclusion_rules.find_domain_reason("fine.co.il") is None


def test_discovery_drops_excluded_sites_and_reports_each_reason(tmp_path):
    build_synthetic_output_directory(tmp_path)
    exclusion_rules = ExclusionRules({"light-stale.co.il": ExclusionReason.DOMAIN_EXCLUDED_BY_SCRAPER_BLACKLIST, "dark-1.co.il": ExclusionReason.DOMAIN_EXCLUDED_BY_FILE})

    discovery_result = discover_sites(tmp_path, exclusion_rules=exclusion_rules)

    included_keys = {(bundle.business_target.vertical_category.value, bundle.business_target.normalized_domain) for bundle in discovery_result.site_input_bundles}
    assert ("emergency", "light-stale.co.il") not in included_keys
    assert ("emergency", "dark-1.co.il") not in included_keys and ("appointments", "dark-1.co.il") not in included_keys
    excluded_keys = {(exclusion.vertical_category.value, exclusion.normalized_domain): exclusion.exclusion_reason for exclusion in discovery_result.site_exclusions}
    assert excluded_keys[("emergency", "light-stale.co.il")] == ExclusionReason.DOMAIN_EXCLUDED_BY_SCRAPER_BLACKLIST
    assert excluded_keys[("appointments", "dark-1.co.il")] == ExclusionReason.DOMAIN_EXCLUDED_BY_FILE
    assert len(discovery_result.site_exclusions) == 3  # stale, and dark-1 in both categories
    assert len(discovery_result.site_input_bundles) + len(discovery_result.site_exclusions) == 20  # nothing silently disappears


def test_a_dead_domain_is_excluded_from_its_stored_page_title(tmp_path):
    site_directory = write_synthetic_site(tmp_path, "emergency", "parked.co.il", False, include_target_block=False)
    analysis_json = json.loads((site_directory / "analysis.json").read_text(encoding="utf-8"))
    analysis_json["seo"]["title"] = "Your domain is expired"
    (site_directory / "analysis.json").write_text(json.dumps(analysis_json), encoding="utf-8")
    write_synthetic_site(tmp_path, "emergency", "alive.co.il", False, include_target_block=False)

    discovery_result = discover_sites(tmp_path, exclusion_rules=ExclusionRules())

    assert [bundle.business_target.normalized_domain for bundle in discovery_result.site_input_bundles] == ["alive.co.il"]
    assert discovery_result.site_exclusions[0].exclusion_reason == ExclusionReason.DEAD_DOMAIN
    assert len(discover_sites(tmp_path).site_input_bundles) == 2  # without rules nothing is excluded


def test_dead_domain_check_can_be_switched_off(tmp_path):
    site_directory = write_synthetic_site(tmp_path, "emergency", "parked.co.il", False, include_target_block=False)
    analysis_json = json.loads((site_directory / "analysis.json").read_text(encoding="utf-8"))
    analysis_json["seo"]["title"] = "Your domain is expired"
    (site_directory / "analysis.json").write_text(json.dumps(analysis_json), encoding="utf-8")
    assert len(discover_sites(tmp_path, exclusion_rules=ExclusionRules(is_dead_domain_check_enabled=False)).site_input_bundles) == 1


def test_the_limit_counts_only_sites_that_remain_after_exclusion(tmp_path):
    for domain in ("a-excluded.co.il", "b-first.co.il", "c-second.co.il", "d-third.co.il"):
        write_synthetic_site(tmp_path, "emergency", domain, False, include_target_block=False)
    exclusion_rules = ExclusionRules({"a-excluded.co.il": ExclusionReason.DOMAIN_EXCLUDED_BY_FILE})
    discovery_result = discover_sites(tmp_path, limit_per_vertical_category=2, exclusion_rules=exclusion_rules)
    assert [bundle.business_target.normalized_domain for bundle in discovery_result.site_input_bundles] == ["b-first.co.il", "c-second.co.il"]


def test_targets_only_mode_ignores_folders_that_targets_json_no_longer_lists(tmp_path):
    build_synthetic_output_directory(tmp_path)
    discovery_result = discover_sites(tmp_path, is_limited_to_targets=True)
    excluded_domains = {exclusion.normalized_domain for exclusion in discovery_result.site_exclusions}
    assert {"light-stale.co.il", "dark-no-rating.co.il", "broken-missing-images.co.il", "empty-folder.co.il"} == excluded_domains
    assert {exclusion.exclusion_reason for exclusion in discovery_result.site_exclusions} == {ExclusionReason.NOT_IN_TARGETS}
    assert len(discovery_result.site_input_bundles) == 16


def test_category_filter_still_applies_to_exclusions(tmp_path):
    build_synthetic_output_directory(tmp_path)
    exclusion_rules = ExclusionRules({"dark-1.co.il": ExclusionReason.DOMAIN_EXCLUDED_BY_FILE})
    discovery_result = discover_sites(tmp_path, VerticalCategory.APPOINTMENTS, exclusion_rules=exclusion_rules)
    assert {exclusion.vertical_category for exclusion in discovery_result.site_exclusions} == {VerticalCategory.APPOINTMENTS}
