"""Blueprint synthesis: exact Python facts, one batched call per vertical, deterministic cache, graceful degradation."""

import json

import pytest

from visual_intelligence.blueprint_aggregator import compute_cluster_facts, compute_rating_differences
from visual_intelligence.blueprint_models import (
    BlueprintStatus,
    BlueprintWhitespaceDensity,
    ClusterSynthesis,
    ThemeMode,
    VerticalSynthesisResponse,
    build_cluster_blueprints,
    sanitize_archetype_slug,
)
from visual_intelligence.blueprint_synthesizer import (
    build_blueprint_cache_key,
    build_synthesis_prompt,
    is_run_level_failure,
    synthesize_vertical_blueprints,
)
from visual_intelligence.domain_models import BusinessTarget, PipelineError, PipelineErrorCode, VerticalCategory, WhitespaceDensity
from visual_intelligence.embedding_backend import HistogramImageEmbedder
from visual_intelligence.performance_analyzer import ClusterMember
from visual_intelligence.pipeline import PipelineOptions, run_visual_intelligence_pipeline
from visual_intelligence.tests.fixtures_factory import MockVisionClient, build_mock_holistic_response, build_synthetic_output_directory

ISO_DATE = "2026-12-02"


def make_member(domain: str, is_dark: bool, variation: int = 0, rating: float = 4.8, review_count: int = 100, weight: float = 1.0) -> ClusterMember:
    target = BusinessTarget(
        business_name=domain, vertical_category="emergency", website_uri=f"https://{domain}/", normalized_domain=domain,
        rating=rating, review_count=review_count,
    )
    return ClusterMember(target, build_mock_holistic_response(is_dark, variation), weight)


@pytest.fixture
def dark_members():
    return [make_member(f"dark-{number}.co.il", True, number, rating=4.5 + number / 10, review_count=50 * (number + 1)) for number in range(4)]


@pytest.fixture
def light_members():
    return [make_member(f"light-{number}.co.il", False, number) for number in range(3)]


# --- exact, deterministic facts -------------------------------------------------------------------------------


def test_facts_are_exact_counts_not_model_guesses(dark_members):
    facts = compute_cluster_facts(0, dark_members)
    assert facts.member_count == 4 and facts.theme_mode == ThemeMode.DARK and facts.dark_mode_site_count == 4
    expected_copy_site_counts: dict[str, int] = {}
    for member in dark_members:
        for copy_text in {button.button_copy_hebrew for button in member.holistic_analysis.cta_buttons}:
            expected_copy_site_counts[copy_text] = expected_copy_site_counts.get(copy_text, 0) + 1
    for counted in facts.canonical_cta_copies:
        assert counted.site_count == expected_copy_site_counts[counted.text] >= 2
    assert all(0 < section.frequency_ratio <= 1 for section in facts.section_facts)
    positions = [section.mean_relative_position for section in facts.section_facts]
    assert positions == sorted(positions)  # canonical order = top to bottom
    assert facts.mean_google_rating == pytest.approx(sum(m.business_target.rating for m in dark_members) / 4, abs=0.01)


def test_facts_are_deterministic_and_member_order_independent(dark_members):
    assert compute_cluster_facts(0, dark_members) == compute_cluster_facts(0, list(reversed(dark_members)))


def test_cluster_facts_distinguish_siblings_and_map_clutter_to_compact(dark_members, light_members):
    dark_facts, light_facts = compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)
    assert (dark_facts.theme_mode, light_facts.theme_mode) == (ThemeMode.DARK, ThemeMode.LIGHT)
    cluttered_member = make_member("busy.co.il", False)
    cluttered_member.holistic_analysis.visual_design.whitespace_density = WhitespaceDensity.CLUTTERED
    assert compute_cluster_facts(2, [cluttered_member]).whitespace_density == BlueprintWhitespaceDensity.COMPACT


def test_an_empty_cluster_is_rejected():
    with pytest.raises(ValueError):
        compute_cluster_facts(0, [])


def test_rating_differences_compare_sites_with_and_without_a_trait(dark_members, light_members):
    differences = {difference.trait: difference for difference in compute_rating_differences(dark_members + light_members)}
    dark_difference = differences["dark_mode"]
    assert dark_difference.sites_with_trait == 4
    assert (dark_difference.mean_rating_with, dark_difference.mean_rating_without) == (4.65, 4.8)  # (4.5+4.6+4.7+4.8)/4 vs three 4.8
    assert (dark_difference.mean_review_count_with, dark_difference.mean_review_count_without) == (125.0, 100.0)


# --- schema and merge ------------------------------------------------------------------------------------------


def make_synthesis(cluster_index: int, slug: str = "dark_emergency") -> ClusterSynthesis:
    return ClusterSynthesis.model_validate(
        {
            "cluster_index": cluster_index, "archetype_slug": slug, "archetype_title_he": "כותרת",
            "color_roles": [{"role": "cta", "color_description_he": "צהוב", "hex": "#fc0", "contrast_text_hex": "#000", "contrast_note": "טקסט שחור"}],
            "max_container_width_px": 1200, "mobile_ux_guardrails": ["no overlap"],
            "layout_rules": ["gap: 16px"], "section_notes": [{"section_type": "HERO", "purpose_he": "פתיחה", "required_elements": ["h1"]}],
            "button_style_rules": ["bold"], "h1_formula_he": "{שירות} עכשיו", "empirical_intersection_summary_he": "סיכום",
        }
    )


@pytest.mark.parametrize("raw_slug, expected", [("Dark Emergency!", "dark_emergency"), ("  --a--b-- ", "a_b"), ("123 go", "archetype_123_go"), ("שלום", "archetype"), ("", "archetype")])
def test_archetype_slugs_are_machine_readable_snake_case(raw_slug, expected):
    assert sanitize_archetype_slug(raw_slug) == expected
    assert make_synthesis(0, raw_slug).archetype_slug == expected


def test_blueprint_takes_every_number_and_enum_from_the_facts_never_from_the_model(dark_members, light_members):
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    blueprints = build_cluster_blueprints(facts_list, VerticalSynthesisResponse(clusters=[make_synthesis(0), make_synthesis(1)]))
    dark_blueprint = blueprints[0]
    assert dark_blueprint.design_tokens_spec.theme_mode == ThemeMode.DARK and blueprints[1].design_tokens_spec.theme_mode == ThemeMode.LIGHT
    assert [item.frequency_ratio for item in dark_blueprint.canonical_section_blueprint] == [fact.frequency_ratio for fact in facts_list[0].section_facts]
    assert dark_blueprint.cta_specification.primary_placement == facts_list[0].primary_cta_placement
    assert dark_blueprint.cta_specification.canonical_hebrew_cta_templates == [entry.text for entry in facts_list[0].canonical_cta_copies[:5]]
    assert dark_blueprint.member_domains == facts_list[0].member_domains
    hero = next(item for item in dark_blueprint.canonical_section_blueprint if item.section_type.value == "HERO")
    assert hero.purpose_he == "פתיחה" and hero.required_elements == ["h1"]
    assert dark_blueprint.messaging_and_trust_spec.h1_examples_he and dark_blueprint.model_dump(mode="json")["cluster_index"] == 0


def test_duplicate_slugs_are_made_unique_and_skipped_clusters_give_a_partial_result(dark_members, light_members):
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    both = build_cluster_blueprints(facts_list, VerticalSynthesisResponse(clusters=[make_synthesis(0, "same"), make_synthesis(1, "same")]))
    assert [item.archetype_slug for item in both] == ["same", "same_2"]
    partial = build_cluster_blueprints(facts_list, VerticalSynthesisResponse(clusters=[make_synthesis(1)]))
    assert [item.cluster_index for item in partial] == [1]


# --- cache key and the batched synthesis -----------------------------------------------------------------------


def test_cache_key_ignores_cluster_numbers_but_not_membership_or_prompt_version(dark_members, light_members):
    original = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    renumbered = [compute_cluster_facts(7, light_members), compute_cluster_facts(3, dark_members)]
    key = build_blueprint_cache_key(VerticalCategory.EMERGENCY, original)
    assert key == build_blueprint_cache_key(VerticalCategory.EMERGENCY, renumbered)
    assert key != build_blueprint_cache_key(VerticalCategory.PORTFOLIO, original)
    assert key != build_blueprint_cache_key(VerticalCategory.EMERGENCY, original, prompt_version="another-version")
    moved = [compute_cluster_facts(0, dark_members + light_members[:1]), compute_cluster_facts(1, light_members[1:])]
    assert key != build_blueprint_cache_key(VerticalCategory.EMERGENCY, moved)


def test_one_call_covers_every_cluster_and_the_prompt_is_compact(tmp_path, dark_members, light_members):
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    client = MockVisionClient()
    outcome = synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, client, tmp_path / "clusters")
    assert outcome.status == BlueprintStatus.COMPLETE and client.synthesis_call_count == 1 and outcome.api_call_count == 1
    assert len(outcome.blueprints) == 2 and not outcome.was_cache_hit
    prompt = client.synthesis_prompts[0]
    assert prompt.count('"cluster_index"') == 2 and "member_domains" not in prompt  # domains are not needed to word a blueprint
    assert "screenshot" not in prompt.lower() and len(prompt) < 20000  # text only, aggregated: a few thousand tokens at most
    assert build_synthesis_prompt(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members) == prompt  # deterministic


def test_unchanged_clusters_make_zero_calls_even_when_the_cluster_numbers_change(tmp_path, dark_members, light_members):
    clusters_directory = tmp_path / "clusters"
    first_client = MockVisionClient()
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, first_client, clusters_directory)

    second_client = MockVisionClient()
    renumbered = [compute_cluster_facts(5, light_members), compute_cluster_facts(2, dark_members)]
    outcome = synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, renumbered, dark_members + light_members, second_client, clusters_directory)

    assert second_client.synthesis_call_count == 0 and outcome.was_cache_hit and outcome.api_call_count == 0
    by_index = {blueprint.cluster_index: blueprint for blueprint in outcome.blueprints}
    assert set(by_index) == {5, 2}  # re-attached to the CURRENT numbers by member set
    assert by_index[2].member_domains == [member.business_target.normalized_domain for member in sorted(dark_members, key=lambda m: m.business_target.normalized_domain)] or set(by_index[2].member_domains) == {m.business_target.normalized_domain for m in dark_members}


def test_changed_membership_calls_the_model_again(tmp_path, dark_members, light_members):
    clusters_directory = tmp_path / "clusters"
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, MockVisionClient(), clusters_directory)
    moved = [compute_cluster_facts(0, dark_members[:3]), compute_cluster_facts(1, dark_members[3:] + light_members)]
    client = MockVisionClient()
    synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, moved, dark_members + light_members, client, clusters_directory)
    assert client.synthesis_call_count == 1


def test_a_quota_failure_degrades_gracefully_and_is_retried_next_time(tmp_path, dark_members, light_members):
    clusters_directory = tmp_path / "clusters"
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    failing_client = MockVisionClient()
    failing_client.synthesis_error = PipelineError(PipelineErrorCode.VLM_RATE_LIMIT_ERROR, "all 6 model(s) rate limited")

    outcome = synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, failing_client, clusters_directory)  # must not raise

    assert outcome.status == BlueprintStatus.UNAVAILABLE and outcome.blueprints == [] and is_run_level_failure(outcome)
    assert "rate limited" in outcome.error_message and not (clusters_directory / "synthesis_state.json").exists()  # nothing cached
    healthy_client = MockVisionClient()
    retry = synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, healthy_client, clusters_directory)
    assert retry.status == BlueprintStatus.COMPLETE and healthy_client.synthesis_call_count == 1


def test_a_partial_answer_is_kept_but_not_cached(tmp_path, dark_members, light_members):
    clusters_directory = tmp_path / "clusters"
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    partial_client = MockVisionClient()
    partial_client.skipped_cluster_indexes = (1,)
    outcome = synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, partial_client, clusters_directory)
    assert outcome.status == BlueprintStatus.PARTIAL and [item.cluster_index for item in outcome.blueprints] == [0]
    retry_client = MockVisionClient()
    complete = synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, retry_client, clusters_directory)
    assert retry_client.synthesis_call_count == 1 and complete.status == BlueprintStatus.COMPLETE  # PARTIAL never counts as a cache hit


def test_without_a_client_the_cache_is_used_and_otherwise_the_outcome_is_unavailable(tmp_path, dark_members, light_members):
    clusters_directory = tmp_path / "clusters"
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    members = dark_members + light_members
    assert synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, members, None, clusters_directory).status == BlueprintStatus.UNAVAILABLE
    synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, members, MockVisionClient(), clusters_directory)
    assert synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, members, None, clusters_directory).was_cache_hit


# --- pipeline: files, folders, reports -------------------------------------------------------------------------


@pytest.fixture
def output_directory(tmp_path):
    scraper_output_directory = tmp_path / "output"
    build_synthetic_output_directory(scraper_output_directory)
    return scraper_output_directory


def run_pipeline(output_directory, results_directory, vision_client, **option_overrides):
    return run_visual_intelligence_pipeline(
        PipelineOptions(output_directory=output_directory, results_directory=results_directory, iso_date=ISO_DATE, **option_overrides),
        vision_client, HistogramImageEmbedder(),
    )


def test_pipeline_writes_self_contained_cluster_folders_and_leaves_cluster_assignments_untouched(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    client = MockVisionClient()
    run_summary = run_pipeline(output_directory, results_directory, client)

    vertical_count = len(run_summary.category_results)
    assert client.synthesis_call_count == vertical_count <= 3  # ONE call per vertical, never per cluster
    for category_result in run_summary.category_results:
        vertical = category_result.vertical_category.value
        assignments = json.loads((results_directory / vertical / "cluster_assignments.json").read_text(encoding="utf-8"))
        assert set(assignments) == {"report_iso_date", "vertical_category", "embedder_name", "clustering", "evaluated_candidates", "assignments"}
        clusters_directory = results_directory / vertical / "clusters"
        index = json.loads((clusters_directory / "index.json").read_text(encoding="utf-8"))
        assert index["blueprint_status"] == "COMPLETE" and len(index["clusters"]) == category_result.clustering_result.cluster_count
        for cluster_entry in index["clusters"]:
            cluster_directory = clusters_directory / cluster_entry["directory"]
            blueprint = json.loads((cluster_directory / "blueprint.json").read_text(encoding="utf-8"))
            members = json.loads((cluster_directory / "members.json").read_text(encoding="utf-8"))
            facts = json.loads((cluster_directory / "facts.json").read_text(encoding="utf-8"))
            assert blueprint["member_domains"] == facts["member_domains"] == [m["normalized_domain"] for m in members["members"]]
            assert all(member["holistic_analysis"] and member["business_target"]["rating"] is not None for member in members["members"])
            assert blueprint["archetype_slug"].startswith("mock_archetype")
        assigned_domains = {item["normalized_domain"] for item in assignments["assignments"]}
        folder_domains = {domain for entry in index["clusters"] for domain in entry["member_domains"]}
        assert assigned_domains == folder_domains

    markdown = (results_directory / "INSIGHTS_emergency.md").read_text(encoding="utf-8")
    assert "בלופרינט לבנייה אוטומטית" in markdown and "mock_archetype" in markdown
    html_text = (results_directory / "visual_clusters.html").read_text(encoding="utf-8")
    assert "renderBlueprint" in html_text and "mock_archetype" in html_text
    summary = json.loads((results_directory / "run_summary.json").read_text(encoding="utf-8"))
    assert all(entry["status"] == "COMPLETE" and entry["api_call_count"] == 1 for entry in summary["blueprints"].values())


def test_a_second_run_with_unchanged_clusters_makes_no_synthesis_call(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    run_pipeline(output_directory, results_directory, MockVisionClient())
    second_client = MockVisionClient()
    run_summary = run_pipeline(output_directory, results_directory, second_client)
    assert second_client.call_count == 0 and second_client.synthesis_call_count == 0  # no analysis call, no synthesis call
    assert all(result.blueprint_outcome.was_cache_hit for result in run_summary.category_results)


def test_quota_exhaustion_keeps_clusters_and_facts_and_stops_further_synthesis_calls(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    client = MockVisionClient()
    client.synthesis_error = PipelineError(PipelineErrorCode.VLM_RATE_LIMIT_ERROR, "every model is out of quota")
    run_summary = run_pipeline(output_directory, results_directory, client)  # the run itself must not fail

    assert len(run_summary.category_results) >= 2 and client.synthesis_call_count == 1  # the first failure blocks the other verticals
    for category_result in run_summary.category_results:
        vertical = category_result.vertical_category.value
        assert (results_directory / vertical / "cluster_assignments.json").is_file()
        clusters_directory = results_directory / vertical / "clusters"
        assert list(clusters_directory.glob("cluster_*/facts.json")) and list(clusters_directory.glob("cluster_*/members.json"))
        assert not list(clusters_directory.glob("cluster_*/blueprint.json"))
    markdown = (results_directory / "INSIGHTS_emergency.md").read_text(encoding="utf-8")
    assert "אינם זמינים" in markdown and "facts.json" in markdown


def test_no_blueprints_flag_and_skip_analysis_never_call_the_model(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    client = MockVisionClient()
    run_pipeline(output_directory, results_directory, client, synthesize_blueprints=False)
    assert client.synthesis_call_count == 0 and not list(results_directory.glob("*/clusters/cluster_*/blueprint.json"))
    assert list(results_directory.glob("*/clusters/cluster_*/facts.json"))


def test_stale_cluster_folders_of_an_earlier_clustering_are_removed(output_directory, tmp_path):
    results_directory = tmp_path / "results"
    stale_directory = results_directory / "emergency" / "clusters" / "cluster_99"
    stale_directory.mkdir(parents=True)
    (stale_directory / "blueprint.json").write_text("{}", encoding="utf-8")
    keep_directory = results_directory / "emergency" / "clusters" / "notes"
    keep_directory.mkdir()
    run_pipeline(output_directory, results_directory, MockVisionClient())
    assert not stale_directory.exists() and keep_directory.exists()  # only cluster_<n> folders are managed


# --- code safety: no PII, parameterized templates, concrete tokens, modernized rules ----------------------------

from visual_intelligence.blueprint_models import (  # noqa: E402
    MANDATORY_MOBILE_UX_GUARDRAILS,
    ColorRoleDraft,
    build_color_role,
    compute_contrast_ratio,
    normalize_hex_color,
)
from visual_intelligence.blueprint_sanitizer import collect_known_names, has_unparameterized_pii, is_generic_h1, parameterize_text, sanitize_template  # noqa: E402
from visual_intelligence.config import BLUEPRINT_PROMPT_VERSION  # noqa: E402


@pytest.mark.parametrize(
    "raw_text, expected",
    [
        ("חייגו עכשיו 050-1234567", "חייגו עכשיו {phone}"),
        ("התקשרו: 03-5551234 או *2020", "התקשרו: {phone} או {phone}"),
        ("שלחו מייל ל-info@amkoron.co.il", "שלחו מייל ל-{email}"),
        ("בקרו ב-www.amkoron.co.il", "בקרו ב-{website}"),
        ("הגיעו אלינו לרחוב הרצל 12", "הגיעו אלינו ל{address}"),
        ("לקביעת ייעוץ עם ד\"ר כהן", "לקביעת ייעוץ עם {owner_name}"),
        ("מעל 20 שנות ניסיון", "מעל {years} שנות ניסיון"),
        ("דירוג 4.9 בגוגל (320 ביקורות)", "דירוג {rating} בגוגל ({review_count} ביקורות)"),
        ("אחריות מלאה על העבודה", "אחריות מלאה על העבודה"),
    ],
)
def test_specific_values_become_placeholders(raw_text, expected):
    assert parameterize_text(raw_text) == expected
    assert not has_unparameterized_pii(parameterize_text(raw_text))


def test_business_names_become_a_placeholder_and_a_text_with_nothing_left_is_dropped():
    names = collect_known_names("אמקורן מנעולים | שירות 24/7", "amkoron.co.il")
    assert sanitize_template("אמקורן מנעולים - הזמינו עכשיו", names) == "{business_name} - הזמינו עכשיו"
    assert sanitize_template("הכנסו ל-amkoron", names) == "הכנסו ל-{business_name}"
    assert sanitize_template("050-1234567", names) is None  # only a placeholder remains: not a template
    assert has_unparameterized_pii("התקשרו 0501234567") and has_unparameterized_pii("amkoron", names)


@pytest.mark.parametrize("h1_text", ["הנה אנחנו", "דף הבית-מבצעים", "דף הבית", "ברוכים הבאים", "Home", "קצר"])
def test_generic_h1_placeholders_are_recognized(h1_text):
    assert is_generic_h1(h1_text)
    assert not is_generic_h1("פורץ דלתות ב{city} - הגעה תוך 20 דקות")


def make_template_cluster() -> list[ClusterMember]:
    """Three sites that share template-like texts differing only in their specific values."""
    members = []
    for number, (phone, years) in enumerate([("050-1111111", "10"), ("052-2222222", "15"), ("054-3333333", "20")]):
        member = make_member(f"site{number}.co.il", True, number)
        analysis = member.holistic_analysis
        analysis.cta_buttons[0].button_copy_hebrew = f"חייגו עכשיו {phone}"
        analysis.messaging.trust_signals = [f"מעל {years} שנות ניסיון", "אחריות מלאה על העבודה", f"טלפון {phone}"]
        analysis.messaging.h1_text = "מנעולן מקצועי בתל אביב - הגעה מהירה" if number < 2 else "הנה אנחנו"
        analysis.messaging.h1_clarity_score_1_to_10 = 8 if number != 1 else 4  # site1: clear text but a low clarity score
        members.append(member)
    return members


def test_recurring_texts_are_templates_never_values_of_one_site():
    facts = compute_cluster_facts(0, make_template_cluster())
    cta_templates = {entry.text: entry.site_count for entry in facts.canonical_cta_copies}
    assert cta_templates["חייגו עכשיו {phone}"] == 3  # three different numbers = ONE recurring template
    trust_templates = {entry.text: entry.site_count for entry in facts.trust_signals}
    assert trust_templates["מעל {years} שנות ניסיון"] == 3 and trust_templates["אחריות מלאה על העבודה"] == 3
    serialized_facts = json.dumps(facts.model_dump(mode="json", exclude={"member_domains"}), ensure_ascii=False)  # domains identify members, templates must not
    for leaked_value in ("050-1111111", "052-2222222", "054-3333333", "site0", "site1"):
        assert leaked_value not in serialized_facts


def test_h1_examples_need_clarity_6_and_must_not_be_generic():
    facts = compute_cluster_facts(0, make_template_cluster())
    assert facts.h1_texts == ["מנעולן מקצועי בתל אביב - הגעה מהירה"]  # site1 clarity 4, site2 "הנה אנחנו"


def test_ui_stopwords_never_reach_shared_terms():
    members = make_template_cluster()
    for member in members:
        member.holistic_analysis.messaging.trust_signals += ["שלח קשר עכשיו", "מעל 10 שנים", "שנה אחת של שרות"]
    terms = {entry.text for entry in compute_cluster_facts(0, members).shared_hebrew_terms}
    assert not terms & {"שלח", "קשר", "עכשיו", "מעל", "שנה", "שנים", "שנות"}
    assert "ניסיון" in terms or "אחריות" in terms  # meaningful trust terms stay
    assert not any("phone" in term or "business" in term or term.isdigit() for term in terms)  # no placeholder names or numbers


def test_model_text_with_pii_is_parameterized_or_dropped_in_the_blueprint(dark_members):
    facts_list = [compute_cluster_facts(0, dark_members)]
    synthesis = make_synthesis(0).model_copy(
        update={
            "h1_formula_he": "מנעולן ב{city} 050-1234567",
            "layout_rules": ["הצג כתובת: רחוב הרצל 12", "gap: 16px"],
            "button_style_rules": ["כפתור 'חייגו {phone}' בצהוב"],
        }
    )
    blueprint = build_cluster_blueprints(facts_list, VerticalSynthesisResponse(clusters=[synthesis]), {"dark-0.co.il"})[0]
    dumped = json.dumps(blueprint.model_dump(mode="json"), ensure_ascii=False)
    assert "050-1234567" not in dumped and "הרצל 12" not in dumped
    assert "מנעולן ב{city} {phone}" == blueprint.messaging_and_trust_spec.h1_formula_he
    assert "gap: 16px" in blueprint.design_tokens_spec.layout_rules


def test_color_roles_carry_validated_hex_values_and_accessible_text_colors():
    assert normalize_hex_color("fc0") == "#FFCC00" and normalize_hex_color("#1a2b3c") == "#1A2B3C" and normalize_hex_color("yellow") is None
    assert compute_contrast_ratio("#000000", "#FFFFFF") == 21.0
    good = build_color_role(ColorRoleDraft(role="CTA Button", color_description_he="צהוב", hex="#fc0", contrast_text_hex="#000", contrast_note="x"))
    assert (good.role, good.hex, good.contrast_text_hex, good.was_contrast_adjusted) == ("cta_button", "#FFCC00", "#000000", False)
    poor = build_color_role(ColorRoleDraft(role="cta", color_description_he="צהוב", hex="#FFCC00", contrast_text_hex="#FFFFFF", contrast_note="x"))
    assert poor.was_contrast_adjusted and poor.contrast_text_hex == "#000000" and poor.contrast_ratio >= 4.5  # fixed to WCAG AA
    assert build_color_role(ColorRoleDraft(role="cta", color_description_he="x", hex="not-a-color", contrast_text_hex="#000", contrast_note="x")) is None


def test_blueprint_has_rtl_container_token_and_always_the_mandatory_mobile_guardrails(dark_members):
    facts_list = [compute_cluster_facts(0, dark_members)]
    draft_roles = make_synthesis(0).color_roles + [ColorRoleDraft(role="bad", color_description_he="x", hex="oops", contrast_text_hex="#000", contrast_note="x")]
    synthesis = make_synthesis(0).model_copy(update={"color_roles": draft_roles, "max_container_width_px": 99999, "mobile_ux_guardrails": []})
    tokens = build_cluster_blueprints(facts_list, VerticalSynthesisResponse(clusters=[synthesis]))[0].design_tokens_spec
    assert tokens.direction == "rtl" and tokens.min_mobile_body_font_px == 16
    assert [role.role for role in tokens.color_roles] == ["cta"]  # the role with an invalid hex is dropped, not the answer
    assert tokens.mobile_ux_guardrails[: len(MANDATORY_MOBILE_UX_GUARDRAILS)] == list(MANDATORY_MOBILE_UX_GUARDRAILS)
    assert any("16px" in rule for rule in tokens.mobile_ux_guardrails) and any("overlap" in rule.lower() for rule in tokens.mobile_ux_guardrails)
    assert ClusterSynthesis.model_validate({**synthesis.model_dump(mode="json"), "max_container_width_px": 99999}).max_container_width_px == 1440


def test_observed_legacy_traits_are_kept_apart_from_the_generation_rules():
    members = [make_member(f"legacy-{number}.co.il", False, number) for number in range(3)]
    for member in members:
        member.holistic_analysis.user_experience.is_truly_responsive = False
        member.holistic_analysis.user_experience.layout_bugs = ["כפתור נגישות מכסה את כפתור החיוג"]
        member.holistic_analysis.visual_design.whitespace_density = WhitespaceDensity.CLUTTERED
    facts = compute_cluster_facts(0, members)
    blueprint = build_cluster_blueprints([facts], VerticalSynthesisResponse(clusters=[make_synthesis(0)]))[0]
    observed = blueprint.observed_traits
    assert (observed.non_responsive_site_count, observed.cluttered_site_count, observed.responsive_site_count) == (3, 3, 0)
    assert observed.observed_layout_bugs == ["כפתור נגישות מכסה את כפתור החיוג"]
    assert blueprint.design_tokens_spec.whitespace_density == BlueprintWhitespaceDensity.COMPACT  # observed...
    assert any("overlap" in rule.lower() for rule in blueprint.design_tokens_spec.mobile_ux_guardrails)  # ...but the rules fix it
    prompt = build_synthesis_prompt(VerticalCategory.EMERGENCY, [facts], members)
    assert "WINNING CONVERSION STRUCTURE" in prompt and "{phone}" in prompt and "#RRGGBB" in prompt and "NEVER write a phone number" in prompt


def test_the_bumped_prompt_version_invalidates_older_cached_blueprints(tmp_path, dark_members, light_members):
    assert BLUEPRINT_PROMPT_VERSION.endswith("blueprint.v2")
    clusters_directory = tmp_path / "clusters"
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, MockVisionClient(), clusters_directory)
    state_file = clusters_directory / "synthesis_state.json"
    old_state = json.loads(state_file.read_text(encoding="utf-8"))
    old_state["cache_key"] = build_blueprint_cache_key(VerticalCategory.EMERGENCY, facts_list, "2026-12-02.blueprint.v1")  # what v1 wrote
    state_file.write_text(json.dumps(old_state), encoding="utf-8")
    client = MockVisionClient()
    synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, client, clusters_directory)
    assert client.synthesis_call_count == 1  # regenerated from the facts; no image analysis involved
