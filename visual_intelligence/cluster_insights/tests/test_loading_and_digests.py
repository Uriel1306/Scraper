"""Stage 0: loading, cleaning, merging and the exact statistics (no LLM involved)."""

import json

import pytest

from visual_intelligence.cluster_insights.loaders.cluster_loader import load_clusters, read_json_object
from visual_intelligence.cluster_insights.loaders.digest_builder import (
    NOT_IN_DATA_HE,
    build_cluster_digest,
    build_vertical_digest,
    merge_cluster_sites,
)
from visual_intelligence.cluster_insights.loaders.raw_site_loader import classify_sitemap_slugs, clean_menu_texts, load_raw_site, slim_raw_analysis
from visual_intelligence.cluster_insights.tests.support import (
    CLUSTER_SIZES,
    EXPECTED_OUTLIER_KEYS,
    EXPECTED_REGULAR_KEYS,
    SITE_WITHOUT_RAW_DATA,
    build_raw_analysis,
    build_results_tree,
)


@pytest.fixture
def tree(tmp_path):
    build_results_tree(tmp_path / "results", tmp_path / "output")
    return tmp_path


def stat_value(digest, label_start: str) -> str:
    return next(stat.value_he for stat in digest.stats if stat.label_he.startswith(label_start))


def load_digest(tree, cluster_key: str):
    clusters, _ = load_clusters(tree / "results")
    cluster = next(item for item in clusters if item.cluster_key == cluster_key)
    issues: list = []
    sites = merge_cluster_sites(cluster, tree / "output", issues)
    return build_cluster_digest(cluster, sites), sites, issues


def test_clusters_are_loaded_and_clusters_below_three_sites_are_outliers(tree):
    clusters, issues = load_clusters(tree / "results")
    assert not issues and len(clusters) == sum(len(sizes) for sizes in CLUSTER_SIZES.values())
    assert {cluster.cluster_key for cluster in clusters if not cluster.is_outlier} == set(EXPECTED_REGULAR_KEYS)
    assert {cluster.cluster_key for cluster in clusters if cluster.is_outlier} == set(EXPECTED_OUTLIER_KEYS)
    three_site_cluster = next(cluster for cluster in clusters if cluster.cluster_key == "emergency/1")
    assert three_site_cluster.member_count == 3 and not three_site_cluster.is_outlier  # the threshold is "fewer than 3"


def test_vertical_filter_loads_only_that_vertical(tree):
    clusters, _ = load_clusters(tree / "results", "portfolio")
    assert [cluster.cluster_key for cluster in clusters] == ["portfolio/0"]


def test_empty_corrupt_and_missing_files_become_issues_and_never_stop_the_load(tree):
    clusters_directory = tree / "results" / "emergency" / "clusters"
    (clusters_directory / "cluster_1" / "facts.json").write_text("", encoding="utf-8")  # empty
    (tree / "results" / "portfolio" / "clusters" / "cluster_0" / "members.json").write_text("{not json", encoding="utf-8")  # corrupt
    (clusters_directory / "cluster_0" / "blueprint.json").write_text("[]", encoding="utf-8")  # not an object: ignored, cluster stays
    (tree / "results" / "appointments" / "clusters" / "cluster_0" / "facts.json").unlink()  # missing
    clusters, issues = load_clusters(tree / "results")
    keys = {cluster.cluster_key for cluster in clusters}
    assert "emergency/1" not in keys and "portfolio/0" not in keys and "appointments/0" not in keys and "emergency/0" in keys
    assert next(cluster for cluster in clusters if cluster.cluster_key == "emergency/0").blueprint is None
    messages = " | ".join(issue.message for issue in issues)
    assert "empty" in messages and "corrupt JSON" in messages and "file is missing" in messages


def test_a_member_without_holistic_analysis_is_skipped_with_an_issue(tree):
    members_path = tree / "results" / "emergency" / "clusters" / "cluster_0" / "members.json"
    data = json.loads(members_path.read_text(encoding="utf-8"))
    del data["members"][0]["holistic_analysis"]
    members_path.write_text(json.dumps(data), encoding="utf-8")
    clusters, issues = load_clusters(tree / "results", "emergency")
    assert next(cluster for cluster in clusters if cluster.cluster_key == "emergency/0").member_count == 3
    assert any("skipped" in issue.message for issue in issues)


def test_read_json_object_reports_why_a_file_is_unusable(tmp_path):
    assert read_json_object(tmp_path / "missing.json") == (None, "file is missing")
    (tmp_path / "list.json").write_text("[1]", encoding="utf-8")
    assert read_json_object(tmp_path / "list.json")[1] == "the JSON root is not an object"


def test_raw_analysis_is_slimmed_to_what_the_analysis_needs():
    slim = slim_raw_analysis(build_raw_analysis("x.co.il"))
    text = json.dumps(slim, ensure_ascii=False)
    assert "http" not in text and "tel:" not in text and "schemaTypes" not in text and "Organization" not in text  # no URLs, no schema noise
    assert slim["menu_items"] == ["ראשי", "מחירון"]  # CSS fragments and counters are dropped
    assert slim["sitemap"]["page_count"] == 12 and slim["sitemap"]["class_counts"] == {"content": 1, "ecommerce": 1, "legal": 1, "junk": 1, "other": 1}
    assert slim["sitemap"]["content_slug_examples"] == ["/blog/tips"] and slim["above_fold"]["has_click_to_call"] is True
    assert slim["sections"][1] == {"type": "Reviews", "relative_position": 0.5}


def test_slimming_tolerates_an_empty_or_partial_analysis():
    slim = slim_raw_analysis({})
    assert slim["sections"] == [] and slim["menu_items"] == [] and slim["sitemap"]["page_count"] is None and slim["features"]["has_faq"] is False
    assert clean_menu_texts(["", "0", "a;b", "x" * 50, "מחירון", "מחירון"]) == ["מחירון"]
    assert classify_sitemap_slugs(["/", "/Blog/Post", "/shop/x"])["class_counts"] == {"content": 1, "ecommerce": 1}


def test_a_missing_or_corrupt_scraper_file_means_not_in_the_data(tree):
    assert load_raw_site(tree / "output", "emergency", SITE_WITHOUT_RAW_DATA) == (None, "file is missing")
    broken = tree / "output" / "emergency" / "eme0-0.co.il" / "analysis.json"
    broken.write_text("{oops", encoding="utf-8")
    digest, sites, issues = load_digest(tree, "emergency/0")
    assert any("scraper data ignored" in issue.message for issue in issues)
    assert stat_value(digest, "אתרים שיש עליהם נתוני סקרייפר") == "2/4 אתרים"  # one file missing, one corrupt


def test_statistics_are_exact_counts_with_stable_ids(tree):
    digest, sites, issues = load_digest(tree, "emergency/0")
    assert not issues and digest.member_count == 4 and not digest.is_outlier
    ids = [stat.stat_id for stat in digest.stats]
    assert len(ids) == len(set(ids)) and all(stat_id.startswith("E0.S") for stat_id in ids) and ids[0] == "E0.S1"
    assert stat_value(digest, "אתרים שיש עליהם נתוני סקרייפר") == "3/4 אתרים"
    assert stat_value(digest, "חיוג בלחיצה במסך הראשון") == "3/3 אתרים" and stat_value(digest, "וואטסאפ במסך הראשון") == "0/3 אתרים"
    assert stat_value(digest, "מספר עמודים ב-sitemap").startswith("חציון 12, טווח 12-12")
    assert stat_value(digest, "כפתורים מסוג ClickToCall") == "3/3 אתרים (מעל הקפל: 3/3)"
    assert stat_value(digest, "אתרים עם עמודי תוכן") == "3/3 אתרים"
    assert stat_value(digest, "וואטסאפ צף") == "3/3 אתרים"
    assert "חייגו עכשיו (3/3)" in stat_value(digest, "טקסטי כפתורים נפוצים") and "050" not in stat_value(digest, "טקסטי כפתורים נפוצים")
    assert stat_value(digest, "בלוק HERO").startswith("4/4 אתרים")
    assert stat_value(digest, "עיצוב כהה") == "4/4 אתרים"  # cluster 0 is the dark archetype
    assert "קביעת תור (4/4)" in stat_value(digest, "תבניות טקסט לכפתורים")


def test_a_value_that_does_not_exist_says_so_instead_of_being_guessed(tree):
    clusters, _ = load_clusters(tree / "results")
    cluster = next(item for item in clusters if item.cluster_key == "emergency/0")
    for member in cluster.members:  # no scraper data at all for this cluster
        member.normalized_domain = "unknown-" + member.normalized_domain
    sites = merge_cluster_sites(cluster, tree / "output", [])
    digest = build_cluster_digest(cluster, sites)
    assert stat_value(digest, "מספר עמודים ב-sitemap") == NOT_IN_DATA_HE
    assert stat_value(digest, "פריטי תפריט נפוצים") == NOT_IN_DATA_HE


def test_vertical_digest_aggregates_the_regular_clusters_with_its_own_ids(tree):
    digests_sites = []
    for key in ("emergency/0", "emergency/1"):
        digests_sites += load_digest(tree, key)[1]
    vertical_digest = build_vertical_digest("emergency", digests_sites)
    assert vertical_digest.site_count == 7 and vertical_digest.prefix == "E"
    assert all(stat.stat_id.startswith("E.S") for stat in vertical_digest.stats)
    assert stat_value(vertical_digest, "אתרים שיש עליהם נתוני סקרייפר") == "6/7 אתרים"


def test_prompt_payload_carries_only_what_is_needed_and_no_contact_details(tree):
    digest, _, _ = load_digest(tree, "emergency/0")
    full_payload = digest.to_prompt_payload()
    key_payload = digest.to_prompt_payload(key_stats_only=True)
    assert len(key_payload["stats"]) < len(full_payload["stats"]) and "representative_sites" not in key_payload
    text = json.dumps(full_payload, ensure_ascii=False)
    assert "0501234567" not in text and "https://" not in text and len(full_payload["representative_sites"]) <= 4
    assert full_payload["blueprint_hint"]["archetype"] == "emergency_0"
