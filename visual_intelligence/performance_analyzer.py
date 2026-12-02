"""Weights every site by its real-world performance (Google rating and review count) and aggregates what the
better-performing sites do: CTA copy and placement, messaging framing, trust signals, block order and UX bugs."""

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Hashable, Iterable, Sequence

from visual_intelligence.config import (
    MIN_PERFORMANCE_WEIGHT,
    NEUTRAL_PERFORMANCE_WEIGHT,
    TOP_ITEM_COUNT_IN_REPORT,
    TOP_PERFORMING_MEMBER_COUNT,
)
from visual_intelligence.domain_models import (
    BusinessTarget,
    CtaButtonPlacement,
    HolisticAnalysisResponse,
    ImageryAuthenticity,
    InteractiveWidgetType,
    PricingTransparency,
    SectionType,
    ValuePropositionFraming,
    WhitespaceDensity,
)

MIN_WEIGHTED_SHARE_FOR_SECTION_CONSENSUS = 0.3


@dataclass
class ClusterMember:
    business_target: BusinessTarget
    holistic_analysis: HolisticAnalysisResponse
    performance_weight: float


def compute_quality_score(rating: float, review_count: int) -> float:
    """Same idea as the scraper's ranking: a high rating backed by many reviews beats a perfect rating from a few."""
    return max(0.0, rating) * math.log10(max(0, review_count) + 1)


def compute_performance_weights(business_targets: Sequence[BusinessTarget]) -> dict[str, float]:
    """normalized_domain -> weight in [MIN_PERFORMANCE_WEIGHT, 1.0], relative to the best site of the sample.
    A site whose Google rating is unknown gets the neutral weight (it is never dropped and never dominates)."""
    known_targets = [target for target in business_targets if target.has_known_google_rating]
    quality_scores = {target.normalized_domain: compute_quality_score(target.rating, target.review_count) for target in known_targets}
    highest_quality_score = max(quality_scores.values(), default=0.0)
    performance_weights: dict[str, float] = {}
    for target in business_targets:
        if not target.has_known_google_rating:
            performance_weights[target.normalized_domain] = NEUTRAL_PERFORMANCE_WEIGHT
        elif highest_quality_score <= 0:
            performance_weights[target.normalized_domain] = 1.0
        else:
            performance_weights[target.normalized_domain] = max(
                MIN_PERFORMANCE_WEIGHT, quality_scores[target.normalized_domain] / highest_quality_score
            )
    return performance_weights


def rank_top_performing_members(members: Sequence[ClusterMember], top_member_count: int = TOP_PERFORMING_MEMBER_COUNT) -> list[ClusterMember]:
    return sorted(members, key=lambda member: (-member.performance_weight, member.business_target.normalized_domain))[:top_member_count]


def compute_weighted_distribution(items_with_weights: Iterable[tuple[Hashable, float]]) -> dict[Hashable, float]:
    """Shares that sum to 1, each item counting with its weight."""
    weight_per_item: dict[Hashable, float] = defaultdict(float)
    for item, weight in items_with_weights:
        weight_per_item[item] += weight
    total_weight = sum(weight_per_item.values())
    if total_weight <= 0:
        return {}
    return {item: weight / total_weight for item, weight in sorted(weight_per_item.items(), key=lambda pair: (-pair[1], str(pair[0])))}


def compute_weighted_share(flags_with_weights: Iterable[tuple[bool, float]]) -> float:
    flags_and_weights = list(flags_with_weights)
    total_weight = sum(weight for _, weight in flags_and_weights)
    if total_weight <= 0:
        return 0.0
    return sum(weight for flag, weight in flags_and_weights if flag) / total_weight


def normalize_hebrew_copy(button_copy: str) -> str:
    """Group the same button text written with different spacing, arrows or punctuation."""
    cleaned_copy = re.sub(r"[←→«»‹›>!.‏‎]+", " ", button_copy)
    return re.sub(r"\s+", " ", cleaned_copy).strip()


def compute_section_consensus_order(members: Sequence[ClusterMember]) -> list[tuple[SectionType, float]]:
    """(section, weighted share of sites that have it) sorted by the weighted mean top-to-bottom position; sections that
    fewer than MIN_WEIGHTED_SHARE_FOR_SECTION_CONSENSUS of the (weighted) sites have are left out."""
    total_weight = sum(member.performance_weight for member in members)
    if total_weight <= 0:
        return []
    weight_by_section: dict[SectionType, float] = defaultdict(float)
    position_weight_by_section: dict[SectionType, float] = defaultdict(float)
    for member in members:
        flow_items = member.holistic_analysis.section_flow_items
        seen_sections: set[SectionType] = set()
        for position_index, flow_item in enumerate(flow_items):
            if flow_item.section_type in seen_sections:
                continue
            seen_sections.add(flow_item.section_type)
            relative_position = position_index / max(1, len(flow_items) - 1)
            weight_by_section[flow_item.section_type] += member.performance_weight
            position_weight_by_section[flow_item.section_type] += member.performance_weight * relative_position
    consensus: list[tuple[SectionType, float, float]] = []
    for section_type, section_weight in weight_by_section.items():
        weighted_share = section_weight / total_weight
        if weighted_share >= MIN_WEIGHTED_SHARE_FOR_SECTION_CONSENSUS:
            consensus.append((section_type, weighted_share, position_weight_by_section[section_type] / section_weight))
    consensus.sort(key=lambda entry: (entry[2], -entry[1], entry[0].value))
    return [(section_type, weighted_share) for section_type, weighted_share, _ in consensus]


@dataclass
class ClusterInsights:
    member_count: int
    weighted_aesthetics_score_1_to_10: float
    weighted_mobile_readability_score_1_to_10: float
    share_dark_mode: float
    share_truly_responsive: float
    share_with_accessibility_cta_overlap: float
    share_with_booking_widget: float
    share_with_visible_pricing: float
    framing_distribution: dict[ValuePropositionFraming, float]
    pricing_distribution: dict[PricingTransparency, float]
    placement_distribution: dict[CtaButtonPlacement, float]
    primary_cta_placement_distribution: dict[CtaButtonPlacement, float]
    imagery_distribution: dict[ImageryAuthenticity, float]
    whitespace_distribution: dict[WhitespaceDensity, float]
    widget_distribution: dict[InteractiveWidgetType, float]
    top_cta_copies: list[tuple[str, float]] = field(default_factory=list)
    top_trust_signals: list[tuple[str, float]] = field(default_factory=list)
    common_layout_bugs: list[tuple[str, float]] = field(default_factory=list)
    section_consensus_order: list[tuple[SectionType, float]] = field(default_factory=list)


def _weighted_mean(values_with_weights: Iterable[tuple[float, float]]) -> float:
    values_and_weights = list(values_with_weights)
    total_weight = sum(weight for _, weight in values_and_weights)
    return sum(value * weight for value, weight in values_and_weights) / total_weight if total_weight > 0 else 0.0


def _top_weighted_texts(text_weight_pairs: Iterable[tuple[str, float]], top_item_count: int) -> list[tuple[str, float]]:
    distribution = compute_weighted_distribution((text, weight) for text, weight in text_weight_pairs if text)
    return [(str(text), share) for text, share in list(distribution.items())[:top_item_count]]


def aggregate_cluster_insights(members: Sequence[ClusterMember], top_item_count: int = TOP_ITEM_COUNT_IN_REPORT) -> ClusterInsights:
    """What the members of a group have in common, with better-performing sites counting more."""
    analyses_with_weights = [(member.holistic_analysis, member.performance_weight) for member in members]

    cta_copy_pairs: list[tuple[str, float]] = []
    primary_placement_pairs: list[tuple[CtaButtonPlacement, float]] = []
    all_placement_pairs: list[tuple[CtaButtonPlacement, float]] = []
    trust_signal_pairs: list[tuple[str, float]] = []
    layout_bug_pairs: list[tuple[str, float]] = []
    for analysis, weight in analyses_with_weights:
        for button in analysis.cta_buttons:
            prominence_factor = button.contrast_prominence_score_1_to_10 / 10
            cta_copy_pairs.append((normalize_hebrew_copy(button.button_copy_hebrew), weight * prominence_factor))
            all_placement_pairs.append((button.placement, weight * prominence_factor))
        if analysis.cta_buttons:
            most_prominent_button = max(analysis.cta_buttons, key=lambda button: button.contrast_prominence_score_1_to_10)
            primary_placement_pairs.append((most_prominent_button.placement, weight))
        trust_signal_pairs.extend((normalize_hebrew_copy(signal), weight) for signal in analysis.messaging.trust_signals)
        layout_bug_pairs.extend((normalize_hebrew_copy(bug), weight) for bug in analysis.user_experience.layout_bugs)

    return ClusterInsights(
        member_count=len(members),
        weighted_aesthetics_score_1_to_10=_weighted_mean((a.visual_design.aesthetics_score_1_to_10, w) for a, w in analyses_with_weights),
        weighted_mobile_readability_score_1_to_10=_weighted_mean(
            (a.user_experience.mobile_readability_score_1_to_10, w) for a, w in analyses_with_weights
        ),
        share_dark_mode=compute_weighted_share((a.visual_design.is_dark_mode, w) for a, w in analyses_with_weights),
        share_truly_responsive=compute_weighted_share((a.user_experience.is_truly_responsive, w) for a, w in analyses_with_weights),
        share_with_accessibility_cta_overlap=compute_weighted_share(
            (a.has_accessibility_cta_overlap, w) for a, w in analyses_with_weights
        ),
        share_with_booking_widget=compute_weighted_share((a.has_booking_widget, w) for a, w in analyses_with_weights),
        share_with_visible_pricing=compute_weighted_share((a.has_visible_pricing, w) for a, w in analyses_with_weights),
        framing_distribution=compute_weighted_distribution((a.messaging.value_proposition_framing, w) for a, w in analyses_with_weights),
        pricing_distribution=compute_weighted_distribution((a.messaging.pricing_transparency, w) for a, w in analyses_with_weights),
        placement_distribution=compute_weighted_distribution(all_placement_pairs),
        primary_cta_placement_distribution=compute_weighted_distribution(primary_placement_pairs),
        imagery_distribution=compute_weighted_distribution((a.visual_design.imagery_authenticity, w) for a, w in analyses_with_weights),
        whitespace_distribution=compute_weighted_distribution((a.visual_design.whitespace_density, w) for a, w in analyses_with_weights),
        widget_distribution=compute_weighted_distribution(
            (widget, w) for a, w in analyses_with_weights for widget in set(a.interactive_widgets)
        ),
        top_cta_copies=_top_weighted_texts(cta_copy_pairs, top_item_count),
        top_trust_signals=_top_weighted_texts(trust_signal_pairs, top_item_count),
        common_layout_bugs=_top_weighted_texts(layout_bug_pairs, top_item_count),
        section_consensus_order=compute_section_consensus_order(members),
    )
