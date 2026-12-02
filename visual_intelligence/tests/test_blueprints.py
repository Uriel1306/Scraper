"""SDUI archetype presets: exact Python facts, one batched call per vertical, deterministic cache, graceful degradation,
code-safe templates and a schema that matches the generator's closed React block set."""

import json
import re

import pytest

from visual_intelligence.blueprint_aggregator import compute_cluster_facts, compute_rating_differences
from visual_intelligence.blueprint_builder import (
    DEFAULT_HEADLINES_HE,
    FALLBACK_THEME_COLORS,
    build_cluster_blueprints,
    derive_block_candidates,
    derive_features_preset,
    derive_primary_action,
)
from visual_intelligence.blueprint_models import (
    BLOCK_VARIANTS,
    BlockItem,
    BlockType,
    BlueprintStatus,
    BlueprintWhitespaceDensity,
    ClusterSynthesis,
    CopywritingTemplates,
    CtaPreset,
    ThemeColors,
    ThemeMode,
    ThemePreset,
    VerticalSynthesisResponse,
    compute_contrast_ratio,
    normalize_hex_color,
    sanitize_archetype_slug,
)
from visual_intelligence.blueprint_sanitizer import (
    UI_STOP_WORDS,
    collect_known_names,
    has_unparameterized_pii,
    is_generic_h1,
    parameterize_text,
    sanitize_template,
)
from visual_intelligence.blueprint_synthesizer import (
    build_blueprint_cache_key,
    build_synthesis_prompt,
    is_run_level_failure,
    synthesize_vertical_blueprints,
)
from visual_intelligence.config import BLUEPRINT_PROMPT_VERSION
from visual_intelligence.domain_models import (
    BusinessTarget,
    ClickFriction,
    CtaButtonPlacement,
    InteractiveWidgetType,
    LayoutPattern,
    PipelineError,
    PipelineErrorCode,
    SectionFlowItem,
    SectionType,
    ValuePropositionFraming,
    VerticalCategory,
    WhitespaceDensity,
)
from visual_intelligence.embedding_backend import HistogramImageEmbedder
from visual_intelligence.performance_analyzer import ClusterMember, normalize_hebrew_copy
from visual_intelligence.pipeline import PipelineOptions, run_visual_intelligence_pipeline
from visual_intelligence.tests.fixtures_factory import MockVisionClient, build_mock_holistic_response, build_synthetic_output_directory

ISO_DATE = "2026-12-02"
BLUEPRINT_KEYS = {
    "cluster_index", "archetype_slug", "archetype_title_he", "member_domains", "theme_preset", "features_preset",
    "cta_preset", "block_sequence", "copywriting_templates", "synthesis_warnings",
}
FEATURE_KEYS = {"enableBooking", "enableWhatsappLeadForm", "showExactAddress", "enableEmergencyBadge", "showBottomStickyBar", "enableAccessibilityWidget"}
COLOR_KEYS = {"primary", "primaryText", "background", "surface", "text", "mutedText"}


def make_member(domain: str, is_dark: bool, variation: int = 0, rating: float = 4.8, review_count: int = 100, vertical: str = "emergency") -> ClusterMember:
    target = BusinessTarget(
        business_name=domain, vertical_category=vertical, website_uri=f"https://{domain}/", normalized_domain=domain,
        rating=rating, review_count=review_count,
    )
    return ClusterMember(target, build_mock_holistic_response(is_dark, variation), 1.0)


@pytest.fixture
def dark_members():
    return [make_member(f"dark-{number}.co.il", True, number, rating=4.5 + number / 10, review_count=50 * (number + 1)) for number in range(4)]


@pytest.fixture
def light_members():
    return [make_member(f"light-{number}.co.il", False, number) for number in range(3)]


def make_synthesis(cluster_index: int = 0, slug: str = "dark_emergency", **overrides) -> ClusterSynthesis:
    payload = {
        "cluster_index": cluster_index,
        "archetype_slug": slug,
        "archetype_title_he": "כותרת",
        "theme": {
            "primary": "#1D4ED8", "primary_text": "#FFFFFF", "background": "#FFFFFF", "surface": "#F5F7FA",
            "text": "#111827", "muted_text": "#4B5563", "font_family": "heebo", "border_radius": "8px",
        },
        "block_notes": [{"block_type": "pricing", "default_heading_he": "מחירון שקוף", "copy_angle_he": "מחירים הוגנים"}],
        "cta_label_templates_he": ["לקבלת הצעת מחיר", "חייגו לייעוץ חינם", "דברו איתנו עכשיו"],
        "badge_templates_he": ["דירוג {rating} ★ בגוגל", "מעל {years} שנות ניסיון"],
        "headline_templates_he": ["{service} ב{city} - הגעה מהירה", "{service} מקצועי ב{city}", "הפתרון שלכם ל{service}"],
        "subheadline_templates_he": ["צוות מנוסה ואחריות מלאה.", "הצעת מחיר שקופה כבר בשיחה."],
        "empirical_rationale_he": "אתרים דומים במבנה.",
    }
    payload.update(overrides)
    return ClusterSynthesis.model_validate(payload)


def build_single_blueprint(members, synthesis=None, known_names=()):
    facts = compute_cluster_facts(0, members)
    return build_cluster_blueprints([facts], VerticalSynthesisResponse(clusters=[synthesis or make_synthesis(0)]), known_names)[0]


# --- exact, deterministic facts -------------------------------------------------------------------------------


def test_facts_are_exact_counts_not_model_guesses(dark_members):
    facts = compute_cluster_facts(0, dark_members)
    assert facts.member_count == 4 and facts.theme_mode == ThemeMode.DARK and facts.dark_mode_site_count == 4
    assert facts.vertical_category == VerticalCategory.EMERGENCY
    expected_copy_site_counts: dict[str, int] = {}
    for member in dark_members:
        for copy_text in {normalize_hebrew_copy(button.button_copy_hebrew) for button in member.holistic_analysis.cta_buttons}:
            expected_copy_site_counts[copy_text] = expected_copy_site_counts.get(copy_text, 0) + 1
    for counted in facts.canonical_cta_copies:
        assert counted.site_count == expected_copy_site_counts[counted.text] >= 2
    assert all(0 < section.frequency_ratio <= 1 for section in facts.section_facts)
    positions = [section.mean_relative_position for section in facts.section_facts]
    assert positions == sorted(positions)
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


def test_observed_legacy_traits_live_in_the_facts_only_never_in_the_blueprint():
    members = [make_member(f"legacy-{number}.co.il", False, number) for number in range(3)]
    for member in members:
        member.holistic_analysis.user_experience.is_truly_responsive = False
        member.holistic_analysis.user_experience.layout_bugs = ["כפתור נגישות מכסה את כפתור החיוג"]
        member.holistic_analysis.visual_design.whitespace_density = WhitespaceDensity.CLUTTERED
    facts = compute_cluster_facts(0, members)
    observed = facts.observed_traits
    assert (observed.non_responsive_site_count, observed.cluttered_site_count, observed.responsive_site_count) == (3, 3, 0)
    assert observed.observed_layout_bugs == ["כפתור נגישות מכסה את כפתור החיוג"]
    assert "observed_traits" in facts.model_dump(mode="json")
    blueprint_text = json.dumps(build_single_blueprint(members).model_dump(mode="json"), ensure_ascii=False)
    assert "observed_traits" not in blueprint_text and "כפתור נגישות" not in blueprint_text


# --- code safety: no PII, parameterized templates ------------------------------------------------------------------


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
        ("מעל 120 שנות ניסיון", "מעל {years} שנות ניסיון"),
        ("20+ שנות ניסיון", "{years} שנות ניסיון"),
        ("דירוג 4.9 בגוגל (320 ביקורות)", "דירוג {rating} בגוגל ({review_count} ביקורות)"),
        ("דירוג גוגל 5.0", "דירוג גוגל {rating}"),
        ("5.0 ★", "{rating} ★"),
        ("אחריות מלאה על העבודה", "אחריות מלאה על העבודה"),
    ],
)
def test_specific_values_become_placeholders(raw_text, expected):
    assert parameterize_text(raw_text) == expected
    assert not has_unparameterized_pii(parameterize_text(raw_text))


def test_ratings_are_recognized_before_punctuation_is_stripped():
    assert sanitize_template("דירוג 4.9 בגוגל", (), normalize_hebrew_copy) == "דירוג {rating} בגוגל"
    assert normalize_hebrew_copy("דירוג 4.9 בגוגל") == "דירוג 4 9 בגוגל"  # what a punctuation-first order would have produced


def test_emails_and_urls_are_stripped_before_business_names_are_replaced():
    names = collect_known_names("אמקורן מנעולים | שירות 24/7", "amkoron.co.il")
    assert sanitize_template("שלחו ל-info@amkoron.co.il", names) == "שלחו ל-{email}"
    assert sanitize_template("אמקורן מנעולים - הזמינו עכשיו", names) == "{business_name} - הזמינו עכשיו"
    assert sanitize_template("הכנסו ל-amkoron", names) == "הכנסו ל-{business_name}"
    assert sanitize_template("050-1234567", names) is None  # only a placeholder remains: not a template
    assert has_unparameterized_pii("התקשרו 0501234567") and has_unparameterized_pii("amkoron", names)


def test_non_hebrew_cta_copy_is_dropped_from_the_canonical_copies(dark_members):
    assert sanitize_template("Message us", (), None, require_hebrew=True) is None
    assert sanitize_template("Message us") == "Message us"  # only the CTA copy list demands Hebrew
    assert sanitize_template("הודעה ב-WhatsApp", (), None, require_hebrew=True) == "הודעה ב-WhatsApp"
    for member in dark_members[:2]:
        member.holistic_analysis.cta_buttons[0].button_copy_hebrew = "Message us"
    copies = [entry.text for entry in compute_cluster_facts(0, dark_members).canonical_cta_copies]
    assert copies == ["קביעת תור"] and all(re.search(r"[֐-׿]", copy) for copy in copies)


def test_a_trailing_first_name_after_a_phone_is_stripped_but_copy_words_stay():
    assert parameterize_text("050-1234567 -אנדריי") == "{phone}"
    assert parameterize_text("חייגו עכשיו 050-1234567 - אנדריי") == "חייגו עכשיו {phone}"
    assert parameterize_text("050-1234567 - עכשיו") == "{phone} - עכשיו"  # a UI word is copy, not a name
    assert parameterize_text("אנדריי 050-1234567 לשירותכם") == "אנדריי {phone} לשירותכם"  # only a name at the very end is stripped


def test_adjacent_duplicate_placeholders_collapse_to_one():
    assert parameterize_text("050-1111111 050-2222222 להזמנות חייגו עכשיו") == "{phone} להזמנות חייגו עכשיו"
    assert parameterize_text("חייגו 050-1111111 או 050-2222222") == "חייגו {phone} או {phone}"  # separated: both stay
    assert sanitize_template("050-1111111 050-2222222 להזמנות חייגו עכשיו") == "{phone} להזמנות חייגו עכשיו"


def test_natural_marketing_wording_is_allowed_but_raw_numbers_and_contact_details_are_not(light_members):
    allowed = ["{service} ב{city} ברמה הגבוהה ביותר", "{service} ללא פשרות ב{city}", "הפתרון שלכם ל{service} ב{city}"]
    blueprint = build_single_blueprint(
        light_members, make_synthesis(0, headline_templates_he=allowed + ["99% שביעות רצון ב{city}"], subheadline_templates_he=["שירות אישי ללא פשרות על האיכות.", "ברמה הגבוהה ביותר, בכל פרויקט."]),
    )
    templates = blueprint.copywriting_templates
    assert templates.headline_templates_he == allowed  # the fabricated number is dropped, the marketing phrases stay
    assert templates.subheadline_templates_he == ["שירות אישי ללא פשרות על האיכות.", "ברמה הגבוהה ביותר, בכל פרויקט."]
    assert any("99%" in warning and "raw number" in warning for warning in blueprint.synthesis_warnings)
    with pytest.raises(ValueError):  # the schema itself refuses a raw number
        CopywritingTemplates(
            value_proposition_framing=ValuePropositionFraming.OTHER, badge_templates_he=["מעל 20 שנות ניסיון"], headline_templates_he=["{service} א", "{service} ב", "{service} ג"],
            subheadline_templates_he=["א", "ב"], domain_keywords_he=[], empirical_rationale_he="",
        )
    prompt = build_synthesis_prompt(VerticalCategory.EMERGENCY, [compute_cluster_facts(0, light_members)], light_members)
    assert "ללא פשרות" in prompt and "welcome" in prompt  # the prompt invites natural Hebrew marketing wording


def test_new_ui_stopwords_are_registered():
    assert {"שליחה", "בוואטסאפ", "וואטסאפ", "קרא", "עוד", "אחד", "שלח", "קשר", "עכשיו", "מעל", "שנה", "שנים"} <= UI_STOP_WORDS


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
    serialized_facts = json.dumps(facts.model_dump(mode="json", exclude={"member_domains"}), ensure_ascii=False)
    for leaked_value in ("050-1111111", "052-2222222", "054-3333333", "site0", "site1"):
        assert leaked_value not in serialized_facts


def test_h1_examples_need_clarity_6_and_must_not_be_generic():
    facts = compute_cluster_facts(0, make_template_cluster())
    assert facts.h1_texts == ["מנעולן מקצועי בתל אביב - הגעה מהירה"]  # site1 clarity 4, site2 "הנה אנחנו"


def test_ui_stopwords_never_reach_shared_terms():
    members = make_template_cluster()
    for member in members:
        member.holistic_analysis.messaging.trust_signals += ["שלח קשר עכשיו", "מעל 10 שנים", "שנה אחת של שרות", "שליחה בוואטסאפ", "קרא עוד"]
    terms = {entry.text for entry in compute_cluster_facts(0, members).shared_hebrew_terms}
    assert not terms & {"שלח", "קשר", "עכשיו", "מעל", "שנה", "שנים", "שנות", "שליחה", "בוואטסאפ", "וואטסאפ", "קרא", "עוד", "אחד"}
    assert "ניסיון" in terms or "אחריות" in terms  # meaningful trust terms stay
    assert not any("phone" in term or "business" in term or term.isdigit() for term in terms)


# --- the SDUI schema: theme / features / CTA / blocks / copy ------------------------------------------------------


def test_blueprint_json_has_exactly_the_schema_fields_and_none_of_the_removed_ones(dark_members):
    dumped = build_single_blueprint(dark_members).model_dump(mode="json")
    assert set(dumped) == BLUEPRINT_KEYS
    assert set(dumped["theme_preset"]) == {"mode", "colors", "fontFamily", "borderRadius"}
    assert set(dumped["theme_preset"]["colors"]) == COLOR_KEYS
    assert set(dumped["features_preset"]) == FEATURE_KEYS
    assert set(dumped["cta_preset"]) == {"primaryAction", "primaryLabelTemplates"}
    assert set(dumped["copywriting_templates"]) == {
        "value_proposition_framing", "badge_templates_he", "headline_templates_he", "subheadline_templates_he", "domain_keywords_he", "empirical_rationale_he",
    }
    text = json.dumps(dumped, ensure_ascii=False)
    for removed_key in (
        "design_tokens_spec", "observed_traits", "required_widgets", "layout_rules", "mobile_ux_guardrails", "canonical_hebrew_cta_templates",
        "required_trust_signals", "max_container_width_px", "min_mobile_body_font_px", "canonical_section_blueprint", "cta_specification",
    ):
        assert f'"{removed_key}"' not in text
    for item in dumped["block_sequence"]:
        assert set(item) == {"type", "variant", "frequency_ratio", "default_heading_he", "copy_angle_he"}
        assert item["variant"] in BLOCK_VARIANTS[BlockType(item["type"])]
        assert item["default_heading_he"] is None or len(item["default_heading_he"]) <= 60


def test_block_sequence_maps_observed_sections_to_the_closed_block_set(dark_members, light_members):
    dark_blocks = [(c.block_type.value, c.variant, c.frequency_ratio) for c in derive_block_candidates(compute_cluster_facts(0, dark_members))]
    assert dark_blocks == [
        ("hero", "centered", 1.0), ("services", "cards_grid", 1.0), ("pricing", "clean_list", 1.0),
        ("gallery", "carousel", 1.0), ("reviews", "cards_slider", 1.0), ("contact", "service_areas_only", 0.0),  # contact: added, not observed
    ]
    light_blocks = [(c.block_type.value, c.variant) for c in derive_block_candidates(compute_cluster_facts(1, light_members))]
    assert light_blocks == [
        ("hero", "centered"), ("trust_bar", "cards_strip"), ("services", "cards_grid"), ("reviews", "cards_slider"),
        ("dynamic_form", "inline_quote"), ("contact", "service_areas_only"),  # contact stays last although it sits before the form on the page
    ]


def make_full_page_members() -> list[ClusterMember]:
    """Light sites with a section for every one of the 11 blocks (and layouts that select a specific variant)."""
    page = [
        (SectionType.HERO, LayoutPattern.SPLIT_IMAGE_TEXT), (SectionType.SERVICES, LayoutPattern.VERTICAL_LIST),
        (SectionType.TRUST_BAR, LayoutPattern.OTHER), (SectionType.PRICING, LayoutPattern.CARDS_GRID),
        (SectionType.GALLERY, LayoutPattern.CARDS_GRID), (SectionType.BEFORE_AFTER, LayoutPattern.CAROUSEL),
        (SectionType.REVIEWS, LayoutPattern.CARDS_GRID), (SectionType.FAQ, LayoutPattern.ACCORDION),
        (SectionType.ABOUT, LayoutPattern.SPLIT_IMAGE_TEXT), (SectionType.CONTACT_FORM, LayoutPattern.OTHER),
        (SectionType.MAP, LayoutPattern.OTHER), (SectionType.FOOTER, LayoutPattern.OTHER),
    ]
    members = [make_member(f"full-{number}.co.il", False, number) for number in range(3)]
    for member in members:
        member.holistic_analysis.section_flow_items = [SectionFlowItem(section_type=section, layout_pattern=layout) for section, layout in page]
        member.holistic_analysis.interactive_widgets = []
    return members


def test_all_11_blocks_and_their_variants_are_mapped_from_the_observed_sections():
    candidates = derive_block_candidates(compute_cluster_facts(0, make_full_page_members()))
    assert [(c.block_type.value, c.variant) for c in candidates] == [
        ("hero", "split_light"), ("services", "icon_list"), ("trust_bar", "horizontal_badges"), ("pricing", "cards"),
        ("gallery", "grid_3_cols"), ("before_after", "featured_slider"), ("reviews", "grid"), ("faq", "accordion"),
        ("story", "image_right"), ("dynamic_form", "inline_quote"), ("contact", "map_and_hours"),
    ]
    assert {BlockType(c.block_type) for c in candidates} == set(BlockType) and len(BlockType) == 11
    for candidate in candidates:
        assert candidate.variant in BLOCK_VARIANTS[candidate.block_type]


def test_remaining_variant_rules():
    members = make_full_page_members()
    for member in members:
        for item in member.holistic_analysis.section_flow_items:
            if item.section_type == SectionType.SERVICES:
                item.layout_pattern = LayoutPattern.CAROUSEL  # -> compact_cards
            if item.section_type == SectionType.FAQ:
                item.layout_pattern = LayoutPattern.CARDS_GRID  # -> two_columns
            if item.section_type == SectionType.BEFORE_AFTER:
                item.layout_pattern = LayoutPattern.CARDS_GRID  # -> slider_grid
            if item.section_type == SectionType.TRUST_BAR:
                item.layout_pattern = LayoutPattern.CARDS_GRID  # -> cards_strip
            if item.section_type == SectionType.ABOUT:
                item.layout_pattern = LayoutPattern.OTHER  # -> image_left
            if item.section_type == SectionType.GALLERY:
                item.layout_pattern = LayoutPattern.OTHER  # -> masonry_full
            if item.section_type == SectionType.MAP:
                item.section_type = SectionType.SERVICE_AREAS  # no map -> service_areas_only
        member.holistic_analysis.interactive_widgets = [InteractiveWidgetType.CHAT_WIDGET]  # -> a WhatsApp lead flow
    variants = {c.block_type.value: c.variant for c in derive_block_candidates(compute_cluster_facts(0, members))}
    assert variants["services"] == "compact_cards" and variants["faq"] == "two_columns" and variants["before_after"] == "slider_grid"
    assert variants["trust_bar"] == "cards_strip" and variants["story"] == "image_left" and variants["gallery"] == "masonry_full"
    assert variants["contact"] == "service_areas_only" and variants["dynamic_form"] == "whatsapp_wizard"


def test_services_sections_never_become_pricing_and_pricing_follows_its_two_conditions(dark_members, light_members):
    light_types = [c.block_type for c in derive_block_candidates(compute_cluster_facts(1, light_members))]
    assert BlockType.SERVICES in light_types and BlockType.PRICING not in light_types  # services present, prices hidden, no PRICING section

    for member in dark_members:  # prices are shown by the sites but there is no PRICING section: emitted, right after the services
        member.holistic_analysis.section_flow_items = [item for item in member.holistic_analysis.section_flow_items if item.section_type != SectionType.PRICING]
    by_transparency = [c.block_type for c in derive_block_candidates(compute_cluster_facts(0, dark_members))]
    assert by_transparency.index(BlockType.PRICING) == by_transparency.index(BlockType.SERVICES) + 1

    for member in light_members:  # a real PRICING section is emitted even when the quote stays hidden
        member.holistic_analysis.section_flow_items.insert(3, SectionFlowItem(section_type=SectionType.PRICING, layout_pattern=LayoutPattern.VERTICAL_LIST))
    section_pricing = {c.block_type.value: c.variant for c in derive_block_candidates(compute_cluster_facts(1, light_members))}
    assert section_pricing["pricing"] == "clean_list"


def test_contact_is_always_the_last_block_and_the_hero_the_first(dark_members, light_members):
    for members in (dark_members, light_members, make_full_page_members()):
        types = [c.block_type for c in derive_block_candidates(compute_cluster_facts(0, members))]
        assert types[0] == BlockType.HERO and types[-1] == BlockType.CONTACT and len(set(types)) == len(types)
    dark_blueprint = build_single_blueprint(dark_members)
    assert dark_blueprint.block_sequence[-1].type == BlockType.CONTACT and dark_blueprint.block_sequence[-1].frequency_ratio == 0.0
    assert any("contact block was added" in warning for warning in dark_blueprint.synthesis_warnings)


def test_hero_variant_follows_layout_and_theme_and_contact_follows_the_map(dark_members, light_members):
    for member in dark_members + light_members:
        member.holistic_analysis.section_flow_items[0].layout_pattern = LayoutPattern.SPLIT_IMAGE_TEXT
    for member in light_members:
        member.holistic_analysis.section_flow_items.append(SectionFlowItem(section_type=SectionType.MAP, layout_pattern=LayoutPattern.OTHER))
    dark_hero = derive_block_candidates(compute_cluster_facts(0, dark_members))[0]
    light_candidates = derive_block_candidates(compute_cluster_facts(1, light_members))
    assert (dark_hero.block_type, dark_hero.variant) == (BlockType.HERO, "split_dark")
    assert light_candidates[0].variant == "split_light"
    assert next(c for c in light_candidates if c.block_type == BlockType.CONTACT).variant == "map_and_hours"


def test_a_missing_hero_is_added_first_with_a_warning(dark_members):
    for member in dark_members:
        member.holistic_analysis.section_flow_items = [item for item in member.holistic_analysis.section_flow_items if item.section_type != SectionType.HERO]
    candidates = derive_block_candidates(compute_cluster_facts(0, dark_members))
    assert candidates[0].block_type == BlockType.HERO and candidates[0].frequency_ratio == 0.0
    blueprint = build_single_blueprint(dark_members)
    assert blueprint.block_sequence[0].type == BlockType.HERO and blueprint.block_sequence[0].default_heading_he is None
    assert any("no hero" in warning for warning in blueprint.synthesis_warnings)


def test_primary_action_follows_booking_friction_and_placement(dark_members, light_members):
    assert derive_primary_action(compute_cluster_facts(0, dark_members)) == "open_booking_modal"  # booking calendar + booking section
    assert derive_primary_action(compute_cluster_facts(1, light_members)) == "call_now"  # LOW friction on a sticky bottom bar
    for member in light_members:
        button = member.holistic_analysis.cta_buttons[0]
        button.placement, button.click_friction = CtaButtonPlacement.HERO_CENTER, ClickFriction.MEDIUM
        member.holistic_analysis.interactive_widgets = []
    assert derive_primary_action(compute_cluster_facts(1, light_members)) == "open_lead_modal"
    appointments = [make_member(f"beauty-{number}.co.il", True, number, vertical="appointments") for number in range(3)]
    assert derive_primary_action(compute_cluster_facts(2, appointments)) == "open_booking_modal"


def test_features_are_derived_from_the_vertical_and_the_cluster_signals(dark_members, light_members):
    dark_facts, light_facts = compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)
    dark_features = derive_features_preset(dark_facts, derive_primary_action(dark_facts)).model_dump()
    light_features = derive_features_preset(light_facts, derive_primary_action(light_facts)).model_dump()
    assert dark_features == {
        "enableBooking": True, "enableWhatsappLeadForm": False, "showExactAddress": True,
        "enableEmergencyBadge": True, "showBottomStickyBar": True, "enableAccessibilityWidget": True,
    }
    assert light_features == {
        "enableBooking": False, "enableWhatsappLeadForm": True, "showExactAddress": True,
        "enableEmergencyBadge": True, "showBottomStickyBar": True, "enableAccessibilityWidget": True,
    }
    appointments = [make_member(f"beauty-{number}.co.il", True, number, vertical="appointments") for number in range(3)]
    for member in appointments:
        member.holistic_analysis.section_flow_items.append(SectionFlowItem(section_type=SectionType.MAP, layout_pattern=LayoutPattern.OTHER))
    facts = compute_cluster_facts(2, appointments)
    features = derive_features_preset(facts, derive_primary_action(facts))
    assert features.enableBooking and features.showExactAddress and not features.enableEmergencyBadge


def test_infrastructure_flags_are_deterministic_whatever_the_cluster_looks_like(dark_members, light_members):
    """showBottomStickyBar / enableAccessibilityWidget / showExactAddress never depend on the cluster or on the model."""
    for member in dark_members:  # no sticky bar anywhere, a hero-center CTA, a map-less emergency cluster
        member.holistic_analysis.cta_buttons[0].placement = CtaButtonPlacement.HERO_CENTER
    assert compute_cluster_facts(0, dark_members).primary_cta_placement == CtaButtonPlacement.HERO_CENTER
    appointments = [make_member(f"beauty-{number}.co.il", True, number, vertical="appointments") for number in range(3)]
    for members in (dark_members, light_members, appointments):
        blueprint = build_single_blueprint(members)
        features = blueprint.features_preset
        assert (features.showBottomStickyBar, features.enableAccessibilityWidget, features.showExactAddress) == (True, True, True)


def test_theme_follows_the_cluster_mode_and_replaces_an_inconsistent_palette(dark_members, light_members):
    light_theme = build_single_blueprint(light_members).theme_preset
    assert light_theme.mode == "light" and light_theme.colors.primary == "#1D4ED8" and light_theme.fontFamily == "heebo"
    dark_blueprint = build_single_blueprint(dark_members)  # the mock proposes LIGHT colors for a DARK cluster
    assert dark_blueprint.theme_preset.mode == "dark"
    assert dark_blueprint.theme_preset.colors.background == FALLBACK_THEME_COLORS["dark"]["background"]
    assert any("does not fit the dark mode" in warning for warning in dark_blueprint.synthesis_warnings)


def test_theme_colors_are_validated_hex_values_with_wcag_contrast(light_members):
    assert normalize_hex_color("fc0") == "#FFCC00" and normalize_hex_color("#1a2b3c") == "#1A2B3C" and normalize_hex_color("yellow") is None
    assert compute_contrast_ratio("#000000", "#FFFFFF") == 21.0
    theme = {**make_synthesis(0).theme.model_dump(), "primary": "#FFCC00", "primary_text": "#FFFFFF", "text": "#EEEEEE"}
    colors = build_single_blueprint(light_members, make_synthesis(0, theme=theme)).theme_preset.colors
    assert compute_contrast_ratio(colors.primary, colors.primaryText) >= 4.5 and compute_contrast_ratio(colors.background, colors.text) >= 4.5
    assert colors.primaryText == "#000000" and colors.text == "#000000"


def test_invalid_theme_proposals_are_replaced_and_reported(light_members):
    theme = {**make_synthesis(0).theme.model_dump(), "primary": "yellow", "font_family": "Comic Sans", "border_radius": "10 px"}
    blueprint = build_single_blueprint(light_members, make_synthesis(0, theme=theme))
    assert blueprint.theme_preset.colors.primary == FALLBACK_THEME_COLORS["light"]["primary"]
    assert (blueprint.theme_preset.fontFamily, blueprint.theme_preset.borderRadius) == ("heebo", "8px")
    assert len([warning for warning in blueprint.synthesis_warnings if warning.startswith("theme_preset")]) == 3
    accepted = {**make_synthesis(0).theme.model_dump(), "font_family": "RUBIK", "border_radius": "12 px"}
    accepted_theme = build_single_blueprint(light_members, make_synthesis(0, theme=accepted)).theme_preset
    assert (accepted_theme.fontFamily, accepted_theme.borderRadius) == ("rubik", "12px")


def test_cta_labels_are_short_generic_and_free_of_contact_details(light_members):
    labels = ["חייגו 050-1234567", "לקבלת הצעת מחיר", "שם ארוך מאוד שעובר את עשרים וחמישה תווים", "קביעת תור אונליין"]
    blueprint = build_single_blueprint(light_members, make_synthesis(0, cta_label_templates_he=labels))
    cta = blueprint.cta_preset
    assert cta.primaryAction == "call_now"
    assert 3 <= len(cta.primaryLabelTemplates) <= 4 and "לקבלת הצעת מחיר" in cta.primaryLabelTemplates
    assert all(len(label) <= 25 and not re.search(r"[{}\d]", label) for label in cta.primaryLabelTemplates)
    assert any("dropped" in warning for warning in blueprint.synthesis_warnings)


def test_copy_templates_obey_the_character_limits_and_placeholder_sets(light_members):
    long_headline = "ש" * 100
    blueprint = build_single_blueprint(
        light_members,
        make_synthesis(
            0,
            headline_templates_he=["{service} ב{city} 050-1234567", long_headline, "{rating} {service}"],  # phone, too long, {rating} not allowed
            badge_templates_he=["{service} בלבד", "דירוג {rating} ★ בגוגל"],  # {service} not allowed in a badge
            subheadline_templates_he=["צוות מנוסה ואחריות מלאה."],
        ),
    )
    templates = blueprint.copywriting_templates
    assert templates.headline_templates_he == list(DEFAULT_HEADLINES_HE[:3])  # every proposal was invalid: defaults, reported below
    assert templates.badge_templates_he == ["דירוג {rating} ★ בגוגל"]
    assert 2 <= len(templates.subheadline_templates_he) <= 3
    assert all(len(text) <= 80 for text in templates.headline_templates_he) and all(len(text) <= 40 for text in templates.badge_templates_he)
    assert all(len(text) <= 180 for text in templates.subheadline_templates_he)
    assert any("headline_templates_he" in warning and "default" in warning for warning in blueprint.synthesis_warnings)


def test_block_headings_are_limited_to_60_characters_and_stay_free_of_contact_details(dark_members):
    notes = [
        {"block_type": "pricing", "default_heading_he": "ש" * 61, "copy_angle_he": "מחירים הוגנים"},
        {"block_type": "gallery", "default_heading_he": "התקשרו 050-1234567", "copy_angle_he": "עבודות"},
        {"block_type": "hero", "default_heading_he": "כותרת שאסור להציג", "copy_angle_he": "פתיחה"},
    ]
    blueprint = build_single_blueprint(dark_members, make_synthesis(0, block_notes=notes))
    by_type = {block.type: block for block in blueprint.block_sequence}
    assert by_type[BlockType.PRICING].default_heading_he == "מחירון שקוף"  # too long -> the default heading
    assert by_type[BlockType.GALLERY].default_heading_he == "העבודות שלנו"  # a phone number -> the default heading
    assert by_type[BlockType.HERO].default_heading_he is None  # never a heading for the hero
    assert all(block.default_heading_he is None or len(block.default_heading_he) <= 60 for block in blueprint.block_sequence)


def test_domain_keywords_are_hebrew_words_without_ui_vocabulary(light_members):
    keywords = build_single_blueprint(light_members).copywriting_templates.domain_keywords_he
    assert keywords and all(re.fullmatch(r"[֐-׿]{3,}", keyword) for keyword in keywords)
    assert not set(keywords) & UI_STOP_WORDS and "אחריות" in keywords


def test_model_text_with_contact_details_is_parameterized_or_dropped(dark_members):
    synthesis = make_synthesis(0, archetype_title_he="פורץ 050-1234567", empirical_rationale_he="התקשרו 050-1234567 לייעוץ.")
    blueprint = build_single_blueprint(dark_members, synthesis, {"dark-0.co.il"})
    dumped = json.dumps(blueprint.model_dump(mode="json"), ensure_ascii=False)
    assert "050-1234567" not in dumped and "dark-0" not in dumped.replace("dark-0.co.il", "", 1)


def test_schema_models_reject_values_outside_the_closed_sets():
    colors = {"primary": "#1D4ED8", "primaryText": "#FFFFFF", "background": "#FFFFFF", "surface": "#F5F7FA", "text": "#111827", "mutedText": "#4B5563"}
    ThemePreset(mode="light", colors=ThemeColors(**colors), fontFamily="rubik", borderRadius="12px")  # valid
    with pytest.raises(ValueError):
        ThemePreset(mode="light", colors=ThemeColors(**colors), fontFamily="arial", borderRadius="8px")
    with pytest.raises(ValueError):
        ThemePreset(mode="light", colors=ThemeColors(**colors), fontFamily="heebo", borderRadius="9px")
    with pytest.raises(ValueError):
        ThemeColors(**{**colors, "surface": "pink"})
    with pytest.raises(ValueError):  # unreadable text on the background
        ThemePreset(mode="light", colors=ThemeColors(**{**colors, "text": "#EEEEEE"}), fontFamily="heebo", borderRadius="8px")
    with pytest.raises(ValueError):
        BlockItem(type=BlockType.HERO, variant="masonry_full", frequency_ratio=1.0)
    with pytest.raises(ValueError):
        BlockItem(type=BlockType.HERO, variant="centered", frequency_ratio=1.0, default_heading_he="לא מותר")
    with pytest.raises(ValueError):
        CtaPreset(primaryAction="call_now", primaryLabelTemplates=["חייגו עכשיו", "התקשרו אלינו"])  # fewer than 3
    with pytest.raises(ValueError):
        CtaPreset(primaryAction="call_now", primaryLabelTemplates=["חייגו עכשיו", "התקשרו אלינו", "חייגו 0501234567"])
    with pytest.raises(ValueError):
        CopywritingTemplates(
            value_proposition_framing=ValuePropositionFraming.OTHER, badge_templates_he=["{service}"], headline_templates_he=["א {service}"] * 3,
            subheadline_templates_he=["ב", "ג"], domain_keywords_he=[], empirical_rationale_he="",
        )


@pytest.mark.parametrize("raw_slug, expected", [("Dark Emergency!", "dark_emergency"), ("  --a--b-- ", "a_b"), ("123 go", "archetype_123_go"), ("שלום", "archetype"), ("", "archetype")])
def test_archetype_slugs_are_machine_readable_snake_case(raw_slug, expected):
    assert sanitize_archetype_slug(raw_slug) == expected
    assert make_synthesis(0, raw_slug).archetype_slug == expected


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


def test_one_call_covers_every_cluster_and_the_prompt_states_the_closed_schema(tmp_path, dark_members, light_members):
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    client = MockVisionClient()
    outcome = synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, client, tmp_path / "clusters")
    assert outcome.status == BlueprintStatus.COMPLETE and client.synthesis_call_count == 1 and outcome.api_call_count == 1
    assert len(outcome.blueprints) == 2 and not outcome.was_cache_hit
    prompt = client.synthesis_prompts[0]
    assert prompt.count('"cluster_index"') == 2 and "member_domains" not in prompt  # domains are not needed to word a preset
    assert "dark-0.co.il" not in prompt and len(prompt) < 20000
    for required_text in ("closed set of React blocks", "NEVER write a phone number", "#RRGGBB", "heebo | assistant | rubik", "4px | 8px | 12px", "Do NOT describe CSS"):
        assert required_text in prompt
    assert '"blocks":[{"type":"hero"' in prompt and '"cta_primary_action":"open_booking_modal"' in prompt
    assert build_synthesis_prompt(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members) == prompt  # deterministic


def test_unchanged_clusters_make_zero_calls_even_when_the_cluster_numbers_change(tmp_path, dark_members, light_members):
    clusters_directory = tmp_path / "clusters"
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, MockVisionClient(), clusters_directory)

    second_client = MockVisionClient()
    renumbered = [compute_cluster_facts(5, light_members), compute_cluster_facts(2, dark_members)]
    outcome = synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, renumbered, dark_members + light_members, second_client, clusters_directory)

    assert second_client.synthesis_call_count == 0 and outcome.was_cache_hit and outcome.api_call_count == 0
    by_index = {blueprint.cluster_index: blueprint for blueprint in outcome.blueprints}
    assert set(by_index) == {5, 2}  # re-attached to the CURRENT numbers by member set
    assert set(by_index[2].member_domains) == {member.business_target.normalized_domain for member in dark_members}


def test_changed_membership_calls_the_model_again(tmp_path, dark_members, light_members):
    clusters_directory = tmp_path / "clusters"
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, MockVisionClient(), clusters_directory)
    moved = [compute_cluster_facts(0, dark_members[:3]), compute_cluster_facts(1, dark_members[3:] + light_members)]
    client = MockVisionClient()
    synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, moved, dark_members + light_members, client, clusters_directory)
    assert client.synthesis_call_count == 1


def test_the_bumped_prompt_version_invalidates_older_cached_blueprints(tmp_path, dark_members, light_members):
    assert BLUEPRINT_PROMPT_VERSION.endswith("blueprint.v4")
    clusters_directory = tmp_path / "clusters"
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, MockVisionClient(), clusters_directory)
    state_file = clusters_directory / "synthesis_state.json"
    old_state = json.loads(state_file.read_text(encoding="utf-8"))
    old_state["cache_key"] = build_blueprint_cache_key(VerticalCategory.EMERGENCY, facts_list, "2026-12-02.blueprint.v3")  # what v3 wrote
    state_file.write_text(json.dumps(old_state), encoding="utf-8")
    client = MockVisionClient()
    synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, client, clusters_directory)
    assert client.synthesis_call_count == 1  # regenerated from the facts; no image analysis involved


def test_a_quota_failure_degrades_gracefully_and_is_retried_next_time(tmp_path, dark_members, light_members):
    clusters_directory = tmp_path / "clusters"
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    failing_client = MockVisionClient()
    failing_client.synthesis_error = PipelineError(PipelineErrorCode.VLM_RATE_LIMIT_ERROR, "all 6 model(s) rate limited")

    outcome = synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, failing_client, clusters_directory)

    assert outcome.status == BlueprintStatus.UNAVAILABLE and outcome.blueprints == [] and is_run_level_failure(outcome)
    assert "rate limited" in outcome.error_message and not (clusters_directory / "synthesis_state.json").exists()
    healthy_client = MockVisionClient()
    retry = synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, healthy_client, clusters_directory)
    assert retry.status == BlueprintStatus.COMPLETE and healthy_client.synthesis_call_count == 1


def test_a_preset_the_schema_rejects_never_crashes_the_run(tmp_path, dark_members, light_members, monkeypatch):
    def exploding_builder(*arguments, **keyword_arguments):
        raise ValueError("preset rejected by the schema")

    monkeypatch.setattr("visual_intelligence.blueprint_synthesizer.build_cluster_blueprints", exploding_builder)
    facts_list = [compute_cluster_facts(0, dark_members), compute_cluster_facts(1, light_members)]
    outcome = synthesize_vertical_blueprints(VerticalCategory.EMERGENCY, facts_list, dark_members + light_members, MockVisionClient(), tmp_path / "clusters")
    assert outcome.status == BlueprintStatus.UNAVAILABLE and outcome.error_code == PipelineErrorCode.SCHEMA_VALIDATION_ERROR
    assert not (tmp_path / "clusters" / "synthesis_state.json").exists()  # nothing cached: the next run retries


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
            assert set(blueprint) == BLUEPRINT_KEYS and "observed_traits" not in blueprint and "observed_traits" in facts
            assert blueprint["member_domains"] == facts["member_domains"] == [m["normalized_domain"] for m in members["members"]]
            assert all(member["holistic_analysis"] and member["business_target"]["rating"] is not None for member in members["members"])
            assert blueprint["archetype_slug"].startswith("mock_archetype")
            assert set(blueprint["features_preset"]) == FEATURE_KEYS
            assert blueprint["block_sequence"][0]["type"] == "hero" and blueprint["block_sequence"][-1]["type"] == "contact"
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


def test_no_blueprints_flag_never_calls_the_model(output_directory, tmp_path):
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
