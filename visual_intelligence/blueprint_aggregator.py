"""Deterministic, zero-token pre-aggregation: exact per-cluster statistics (every site counts once) that the blueprint is
built from. The LLM later only words and structures what is already verified here."""

import re
from collections import Counter, defaultdict
from statistics import fmean
from typing import Callable, Collection, Hashable, Optional, Sequence

from visual_intelligence.blueprint_models import (
    BlueprintWhitespaceDensity,
    ClusterFacts,
    CountedText,
    ObservedClusterTraits,
    SectionFact,
    ThemeMode,
    TraitRatingDifference,
)
from visual_intelligence.blueprint_sanitizer import (
    PLACEHOLDER_PATTERN,
    UI_STOP_WORDS,
    collect_known_names,
    is_generic_h1,
    parameterize_text,
    sanitize_template,
)
from visual_intelligence.domain_models import (
    ClickFriction,
    CtaButtonPlacement,
    InteractiveWidgetType,
    LayoutPattern,
    SectionType,
    WhitespaceDensity,
)
from visual_intelligence.performance_analyzer import ClusterMember, normalize_hebrew_copy

MIN_SECTION_FREQUENCY_RATIO = 0.3  # a block that fewer sites have is not part of the canonical page
MIN_SECTION_COUNT_WHEN_NONE_QUALIFIES = 6
MIN_SECONDARY_PLACEMENT_RATIO = 0.3
MIN_REQUIRED_WIDGET_RATIO = 0.5
MIN_SITES_FOR_A_SHARED_ITEM = 2
SMALL_CLUSTER_SITE_COUNT = 2  # in a cluster this small a single site's signal is kept (there is nothing to share)
MIN_H1_CLARITY_SCORE_1_TO_10 = 6  # an H1 example must be clearly worded to be worth copying
MAX_TEXT_LENGTH_CHARS = 90
MAX_H1_COUNT = 10
MAX_COUNTED_TEXT_COUNT = 8
MAX_SHARED_TERM_COUNT = 15
MAX_PALETTE_COUNT = 6
MAX_BUG_COUNT = 5
MIN_TOKEN_LENGTH_CHARS = 3
HEBREW_AND_LATIN_TOKEN_PATTERN = re.compile(r"[֐-׿A-Za-z0-9]+")
HEBREW_STOP_WORDS = frozenset(
    "של את עם על או גם כל לא הוא היא זה זו אנו אנחנו אתה את שלך שלנו שלכם בכל מכל כדי אל אם הם הן כאן שם לכם לנו לך שלי ללא עד בין לפי מן מי מה איך".split()
    # UI words that appear on every service site and say nothing about the domain:
) | UI_STOP_WORDS  # the UI vocabulary (buttons, forms, widgets) lives in blueprint_sanitizer
FRICTION_ORDER = (ClickFriction.LOW, ClickFriction.MEDIUM, ClickFriction.HIGH)  # on a tie the lower friction wins
WHITESPACE_MAPPING = {
    WhitespaceDensity.CLUTTERED: BlueprintWhitespaceDensity.COMPACT,
    WhitespaceDensity.BALANCED: BlueprintWhitespaceDensity.BALANCED,
    WhitespaceDensity.SPACIOUS: BlueprintWhitespaceDensity.SPACIOUS,
}


def most_common_key(counter: Counter, default: Hashable):
    """The most frequent key; ties are broken by the key's text, so the result is deterministic."""
    if not counter:
        return default
    return sorted(counter.items(), key=lambda pair: (-pair[1], str(getattr(pair[0], "value", pair[0]))))[0][0]


def shorten_text(text: str, max_length_chars: int = MAX_TEXT_LENGTH_CHARS) -> str:
    stripped_text = " ".join(text.split())
    return stripped_text if len(stripped_text) <= max_length_chars else stripped_text[:max_length_chars].rstrip() + "…"


def count_texts_by_site(
    texts_per_site: Sequence[Sequence[str]], known_names: Collection[str] = (), require_hebrew: bool = False
) -> list[CountedText]:
    """Distinct TEMPLATES with the number of SITES that use them (a site repeating a text counts once). Specific values
    (phone, address, owner/business name, years, rating ...) are parameterized BEFORE counting, so that '050-1234567' and
    '052-7654321' become the same recurring '{phone}' template; texts that keep PII or have nothing left are dropped."""
    site_count_by_text: Counter = Counter()
    for site_texts in texts_per_site:
        # parameterize FIRST, normalize punctuation afterwards: otherwise '4.9' loses its dot before it is recognized as a rating
        templates = {sanitize_template(text, known_names, normalize_hebrew_copy, require_hebrew) for text in site_texts}
        site_count_by_text.update(template for template in templates if template)
    ordered_items = sorted(site_count_by_text.items(), key=lambda pair: (-pair[1], pair[0]))
    return [CountedText(text=shorten_text(text), site_count=site_count) for text, site_count in ordered_items]


def keep_shared_texts(counted_texts: list[CountedText], member_count: int, limit: int = MAX_COUNTED_TEXT_COUNT) -> list[CountedText]:
    """Texts that at least two sites share; for a tiny cluster (or when nothing is shared) the strongest few single ones."""
    minimum_site_count = 1 if member_count <= SMALL_CLUSTER_SITE_COUNT else MIN_SITES_FOR_A_SHARED_ITEM
    shared_texts = [entry for entry in counted_texts if entry.site_count >= minimum_site_count]
    return (shared_texts or counted_texts[:3])[:limit]


def extract_terms(text: str) -> set[str]:
    return {
        token
        for token in HEBREW_AND_LATIN_TOKEN_PATTERN.findall(text.lower())
        if len(token) >= MIN_TOKEN_LENGTH_CHARS and token not in HEBREW_STOP_WORDS and not token.isdigit()
    }


def compute_section_facts(members: Sequence[ClusterMember]) -> list[SectionFact]:
    member_count = len(members)
    site_count_by_section: Counter = Counter()
    position_sum_by_section: dict[SectionType, float] = defaultdict(float)
    layout_counter_by_section: dict[SectionType, Counter] = defaultdict(Counter)
    for member in members:
        flow_items = member.holistic_analysis.section_flow_items
        seen_sections: set[SectionType] = set()
        for position_index, flow_item in enumerate(flow_items):
            if flow_item.section_type in seen_sections:
                continue
            seen_sections.add(flow_item.section_type)
            site_count_by_section[flow_item.section_type] += 1
            position_sum_by_section[flow_item.section_type] += position_index / max(1, len(flow_items) - 1)
            layout_counter_by_section[flow_item.section_type][flow_item.layout_pattern] += 1
    section_facts = [
        SectionFact(
            section_type=section_type,
            dominant_layout_pattern=most_common_key(layout_counter_by_section[section_type], LayoutPattern.OTHER),
            frequency_ratio=round(site_count / member_count, 3),
            mean_relative_position=round(position_sum_by_section[section_type] / site_count, 3),
        )
        for section_type, site_count in site_count_by_section.items()
    ]
    qualifying_facts = [fact for fact in section_facts if fact.frequency_ratio >= MIN_SECTION_FREQUENCY_RATIO]
    if not qualifying_facts:
        qualifying_facts = sorted(section_facts, key=lambda fact: (-fact.frequency_ratio, fact.section_type.value))[:MIN_SECTION_COUNT_WHEN_NONE_QUALIFIES]
    return sorted(qualifying_facts, key=lambda fact: (fact.mean_relative_position, -fact.frequency_ratio, fact.section_type.value))


def _mean_or_none(values: list[float]) -> Optional[float]:
    return round(fmean(values), 2) if values else None


def compute_rating_differences(members: Sequence[ClusterMember]) -> list[TraitRatingDifference]:
    """Mean Google rating / review count of the sites with a trait versus the sites without it (known ratings only).
    A description of this sample, not proof of causation."""
    trait_checks: dict[str, Callable[[ClusterMember], bool]] = {
        "dark_mode": lambda member: member.holistic_analysis.visual_design.is_dark_mode,
        "booking_widget": lambda member: member.holistic_analysis.has_booking_widget,
        "visible_pricing": lambda member: member.holistic_analysis.has_visible_pricing,
        "truly_responsive": lambda member: member.holistic_analysis.user_experience.is_truly_responsive,
        "low_friction_cta": lambda member: any(button.click_friction == ClickFriction.LOW for button in member.holistic_analysis.cta_buttons),
        "sticky_bottom_cta_bar": lambda member: any(
            button.placement == CtaButtonPlacement.STICKY_BOTTOM_BAR for button in member.holistic_analysis.cta_buttons
        ),
    }
    rated_members = [member for member in members if member.business_target.has_known_google_rating]
    differences: list[TraitRatingDifference] = []
    for trait_name, has_trait in trait_checks.items():
        with_trait = [member for member in rated_members if has_trait(member)]
        without_trait = [member for member in rated_members if not has_trait(member)]
        if not with_trait:
            continue
        differences.append(
            TraitRatingDifference(
                trait=trait_name,
                sites_with_trait=len(with_trait),
                mean_rating_with=_mean_or_none([member.business_target.rating for member in with_trait]),
                mean_rating_without=_mean_or_none([member.business_target.rating for member in without_trait]),
                mean_review_count_with=_mean_or_none([float(member.business_target.review_count) for member in with_trait]),
                mean_review_count_without=_mean_or_none([float(member.business_target.review_count) for member in without_trait]),
            )
        )
    return differences


def compute_cluster_facts(cluster_index: int, members: Sequence[ClusterMember]) -> ClusterFacts:
    """Exact statistics of one cluster. Raises ValueError for an empty cluster (the caller never builds one)."""
    if not members:
        raise ValueError("a cluster needs at least one member")
    members = sorted(members, key=lambda member: (-member.performance_weight, member.business_target.normalized_domain))
    member_count = len(members)
    analyses = [member.holistic_analysis for member in members]
    known_names: set[str] = set()
    for member in members:
        known_names |= collect_known_names(member.business_target.business_name, member.business_target.normalized_domain)

    dark_site_count = sum(1 for analysis in analyses if analysis.visual_design.is_dark_mode)
    whitespace_counter = Counter(WHITESPACE_MAPPING[analysis.visual_design.whitespace_density] for analysis in analyses)
    imagery_counter = Counter(analysis.visual_design.imagery_authenticity for analysis in analyses)

    primary_buttons = [max(analysis.cta_buttons, key=lambda button: button.contrast_prominence_score_1_to_10) for analysis in analyses if analysis.cta_buttons]
    primary_placement_counter = Counter(button.placement for button in primary_buttons)
    primary_cta_placement = most_common_key(primary_placement_counter, CtaButtonPlacement.HERO_CENTER)
    site_count_by_placement: Counter = Counter()
    for analysis in analyses:
        site_count_by_placement.update({button.placement for button in analysis.cta_buttons})
    secondary_placements = [
        placement
        for placement, site_count in sorted(site_count_by_placement.items(), key=lambda pair: (-pair[1], pair[0].value))
        if placement != primary_cta_placement and site_count / member_count >= MIN_SECONDARY_PLACEMENT_RATIO
    ]
    friction_counter = Counter(button.click_friction for button in primary_buttons)
    click_friction = next(
        (friction for friction in FRICTION_ORDER if friction_counter and friction_counter[friction] == max(friction_counter.values())), ClickFriction.MEDIUM
    )

    canonical_copies = keep_shared_texts(
        # button copy must be Hebrew: an English label ('Message us') is not a template for a Hebrew site
        count_texts_by_site([[button.button_copy_hebrew for button in analysis.cta_buttons] for analysis in analyses], known_names, require_hebrew=True),
        member_count,
    )
    framing_counter = Counter(analysis.messaging.value_proposition_framing for analysis in analyses)
    pricing_counter = Counter(analysis.messaging.pricing_transparency for analysis in analyses)
    widget_counter: Counter = Counter()
    for analysis in analyses:
        widget_counter.update(set(analysis.interactive_widgets))
    required_widgets = [
        widget
        for widget, site_count in sorted(widget_counter.items(), key=lambda pair: (-pair[1], pair[0].value))
        if site_count / member_count >= MIN_REQUIRED_WIDGET_RATIO
    ]

    h1_texts: list[str] = []
    for analysis in analyses:  # best-performing sites first; only clear, non-generic H1s are examples worth copying
        messaging = analysis.messaging
        if messaging.h1_clarity_score_1_to_10 < MIN_H1_CLARITY_SCORE_1_TO_10 or is_generic_h1(messaging.h1_text):
            continue
        h1_template = sanitize_template(shorten_text(messaging.h1_text), known_names)
        if h1_template and h1_template not in h1_texts:
            h1_texts.append(h1_template)
    site_count_by_term: Counter = Counter()
    for analysis in analyses:
        site_text = " ".join(
            [analysis.messaging.h1_text, *analysis.messaging.trust_signals, *(button.button_copy_hebrew for button in analysis.cta_buttons)]
        )
        site_count_by_term.update(extract_terms(PLACEHOLDER_PATTERN.sub(" ", parameterize_text(site_text, known_names))))  # no names, phones or numbers
    minimum_term_site_count = 1 if member_count <= SMALL_CLUSTER_SITE_COUNT else MIN_SITES_FOR_A_SHARED_ITEM
    shared_terms = [
        CountedText(text=term, site_count=site_count)
        for term, site_count in sorted(site_count_by_term.items(), key=lambda pair: (-pair[1], pair[0]))
        if site_count >= minimum_term_site_count
    ][:MAX_SHARED_TERM_COUNT]
    trust_signals = keep_shared_texts(count_texts_by_site([analysis.messaging.trust_signals for analysis in analyses], known_names), member_count)

    palettes: list[str] = []
    for analysis in analyses:
        palette_text = shorten_text(analysis.visual_design.color_palette_description, 100)
        if palette_text and palette_text not in palettes:
            palettes.append(palette_text)

    rated_targets = [member.business_target for member in members if member.business_target.has_known_google_rating]
    layout_bug_texts = count_texts_by_site([analysis.user_experience.layout_bugs for analysis in analyses], known_names)[:MAX_BUG_COUNT]
    responsive_site_count = sum(1 for analysis in analyses if analysis.user_experience.is_truly_responsive)
    cluttered_site_count = sum(1 for analysis in analyses if analysis.visual_design.whitespace_density == WhitespaceDensity.CLUTTERED)
    accessibility_overlap_site_count = sum(1 for analysis in analyses if analysis.has_accessibility_cta_overlap)
    mean_mobile_readability_score = round(fmean(analysis.user_experience.mobile_readability_score_1_to_10 for analysis in analyses), 2)
    return ClusterFacts(
        cluster_index=cluster_index,
        vertical_category=members[0].business_target.vertical_category,
        observed_traits=ObservedClusterTraits(
            member_count=member_count,
            responsive_site_count=responsive_site_count,
            non_responsive_site_count=member_count - responsive_site_count,
            cluttered_site_count=cluttered_site_count,
            accessibility_overlap_site_count=accessibility_overlap_site_count,
            mean_mobile_readability_score=mean_mobile_readability_score,
            observed_layout_bugs=[entry.text for entry in layout_bug_texts],
        ),
        member_domains=[member.business_target.normalized_domain for member in members],
        member_count=member_count,
        mean_google_rating=_mean_or_none([target.rating for target in rated_targets]),
        mean_review_count=_mean_or_none([float(target.review_count) for target in rated_targets]),
        theme_mode=ThemeMode.DARK if dark_site_count * 2 > member_count else ThemeMode.LIGHT,
        dark_mode_site_count=dark_site_count,
        whitespace_density=most_common_key(whitespace_counter, BlueprintWhitespaceDensity.BALANCED),
        imagery_style=most_common_key(imagery_counter, next(iter(imagery_counter), None)),
        mean_aesthetics_score=round(fmean(analysis.visual_design.aesthetics_score_1_to_10 for analysis in analyses), 2),
        mean_mobile_readability_score=mean_mobile_readability_score,
        responsive_site_count=responsive_site_count,
        cluttered_site_count=cluttered_site_count,
        accessibility_overlap_site_count=accessibility_overlap_site_count,
        section_facts=compute_section_facts(members),
        primary_cta_placement=primary_cta_placement,
        primary_cta_placement_counts={placement.value: count for placement, count in sorted(primary_placement_counter.items(), key=lambda pair: -pair[1])},
        secondary_cta_placements=secondary_placements,
        click_friction=click_friction,
        click_friction_counts={friction.value: friction_counter[friction] for friction in FRICTION_ORDER if friction_counter[friction]},
        canonical_cta_copies=canonical_copies,
        value_proposition_framing=most_common_key(framing_counter, next(iter(framing_counter))),
        framing_counts={framing.value: count for framing, count in sorted(framing_counter.items(), key=lambda pair: -pair[1])},
        pricing_transparency=most_common_key(pricing_counter, next(iter(pricing_counter))),
        pricing_counts={pricing.value: count for pricing, count in sorted(pricing_counter.items(), key=lambda pair: -pair[1])},
        widget_counts={widget.value: count for widget, count in sorted(widget_counter.items(), key=lambda pair: (-pair[1], pair[0].value))},
        required_widgets=required_widgets,
        h1_texts=h1_texts[:MAX_H1_COUNT],
        shared_hebrew_terms=shared_terms,
        trust_signals=trust_signals,
        color_palette_descriptions=palettes[:MAX_PALETTE_COUNT],
        layout_bug_texts=layout_bug_texts,
        rating_differences=compute_rating_differences(members),
    )


def compute_all_cluster_facts(members_by_cluster_index: dict[int, Sequence[ClusterMember]]) -> list[ClusterFacts]:
    return [compute_cluster_facts(cluster_index, members_by_cluster_index[cluster_index]) for cluster_index in sorted(members_by_cluster_index)]
