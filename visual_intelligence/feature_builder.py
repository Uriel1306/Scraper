"""Turns a HolisticAnalysisResponse into a normalized numeric feature vector, grouped into weighted feature blocks."""

from dataclasses import dataclass
from typing import Sequence

import numpy as np

from visual_intelligence.domain_models import (
    ClickFriction,
    CtaButtonPlacement,
    HolisticAnalysisResponse,
    ImageryAuthenticity,
    InteractiveWidgetType,
    PricingTransparency,
    SectionType,
    ValuePropositionFraming,
    WhitespaceDensity,
)

MAX_CTA_COUNT = 8
MAX_TRUST_SIGNAL_COUNT = 8
MAX_LAYOUT_BUG_COUNT = 5
MAX_SECTION_COUNT = 16


@dataclass(frozen=True)
class FeatureBlock:
    block_name: str
    feature_names: tuple[str, ...]
    block_weight: float = 1.0


def _one_hot_names(prefix: str, enum_members: Sequence) -> tuple[str, ...]:
    return tuple(f"{prefix}__{member.value}" for member in enum_members)


SECTION_TYPES_IN_FEATURES = tuple(section_type for section_type in SectionType if section_type != SectionType.OTHER)

FEATURE_BLOCKS: tuple[FeatureBlock, ...] = (
    FeatureBlock(
        "visual_design",
        (
            "aesthetics_score",
            "color_harmony_score",
            "typography_hierarchy_score",
            "is_dark_mode",
            *_one_hot_names("whitespace", list(WhitespaceDensity)),
            *_one_hot_names("imagery", list(ImageryAuthenticity)),
        ),
    ),
    FeatureBlock(
        "cta_conversion",
        (
            "max_cta_prominence_score",
            "mean_cta_prominence_score",
            "cta_count_share",
            "has_low_friction_cta",
            "has_accessibility_cta_overlap",
            *_one_hot_names("has_cta_placement", list(CtaButtonPlacement)),
        ),
    ),
    FeatureBlock(
        "messaging_tone",
        (
            "h1_clarity_score",
            "trust_signal_count_share",
            "has_visible_pricing",
            *_one_hot_names("framing", list(ValuePropositionFraming)),
            *_one_hot_names("pricing_transparency", list(PricingTransparency)),
        ),
    ),
    FeatureBlock(
        "user_experience",
        ("is_truly_responsive", "mobile_readability_score", "navigation_ergonomics_score", "layout_bug_count_share"),
    ),
    FeatureBlock(
        "page_structure",
        (
            "section_count_share",
            "has_booking_widget",
            *_one_hot_names("has_section", list(SECTION_TYPES_IN_FEATURES)),
            *_one_hot_names("has_widget", list(InteractiveWidgetType)),
        ),
    ),
)

FEATURE_NAMES: tuple[str, ...] = tuple(name for block in FEATURE_BLOCKS for name in block.feature_names)


def build_raw_feature_values(holistic_analysis: HolisticAnalysisResponse) -> dict[str, float]:
    """All features of one site, each already in [0, 1]."""
    visual_design = holistic_analysis.visual_design
    messaging = holistic_analysis.messaging
    user_experience = holistic_analysis.user_experience
    cta_buttons = holistic_analysis.cta_buttons
    prominence_scores = [button.contrast_prominence_score_1_to_10 for button in cta_buttons]
    present_placements = {button.placement for button in cta_buttons}
    present_sections = {item.section_type for item in holistic_analysis.section_flow_items}
    present_widgets = set(holistic_analysis.interactive_widgets)

    feature_values: dict[str, float] = {name: 0.0 for name in FEATURE_NAMES}
    feature_values.update(
        {
            "aesthetics_score": visual_design.aesthetics_score_1_to_10 / 10,
            "color_harmony_score": visual_design.color_harmony_score_1_to_10 / 10,
            "typography_hierarchy_score": visual_design.typography_hierarchy_score_1_to_10 / 10,
            "is_dark_mode": float(visual_design.is_dark_mode),
            "max_cta_prominence_score": (max(prominence_scores) / 10) if prominence_scores else 0.0,
            "mean_cta_prominence_score": (sum(prominence_scores) / len(prominence_scores) / 10) if prominence_scores else 0.0,
            "cta_count_share": min(len(cta_buttons), MAX_CTA_COUNT) / MAX_CTA_COUNT,
            "has_low_friction_cta": float(any(button.click_friction == ClickFriction.LOW for button in cta_buttons)),
            "has_accessibility_cta_overlap": float(holistic_analysis.has_accessibility_cta_overlap),
            "h1_clarity_score": messaging.h1_clarity_score_1_to_10 / 10,
            "trust_signal_count_share": min(len(messaging.trust_signals), MAX_TRUST_SIGNAL_COUNT) / MAX_TRUST_SIGNAL_COUNT,
            "has_visible_pricing": float(holistic_analysis.has_visible_pricing),
            "is_truly_responsive": float(user_experience.is_truly_responsive),
            "mobile_readability_score": user_experience.mobile_readability_score_1_to_10 / 10,
            "navigation_ergonomics_score": user_experience.navigation_ergonomics_score_1_to_10 / 10,
            "layout_bug_count_share": min(len(user_experience.layout_bugs), MAX_LAYOUT_BUG_COUNT) / MAX_LAYOUT_BUG_COUNT,
            "section_count_share": min(len(holistic_analysis.section_flow_items), MAX_SECTION_COUNT) / MAX_SECTION_COUNT,
            "has_booking_widget": float(holistic_analysis.has_booking_widget),
            f"whitespace__{visual_design.whitespace_density.value}": 1.0,
            f"imagery__{visual_design.imagery_authenticity.value}": 1.0,
            f"framing__{messaging.value_proposition_framing.value}": 1.0,
            f"pricing_transparency__{messaging.pricing_transparency.value}": 1.0,
        }
    )
    for placement in present_placements:
        feature_values[f"has_cta_placement__{placement.value}"] = 1.0
    for section_type in present_sections:
        if section_type != SectionType.OTHER:
            feature_values[f"has_section__{section_type.value}"] = 1.0
    for widget_type in present_widgets:
        feature_values[f"has_widget__{widget_type.value}"] = 1.0
    return feature_values


def build_structural_feature_matrix(holistic_analyses: Sequence[HolisticAnalysisResponse]) -> np.ndarray:
    """Rows = sites, columns = FEATURE_NAMES (raw values in [0, 1])."""
    return np.array(
        [[build_raw_feature_values(analysis)[name] for name in FEATURE_NAMES] for analysis in holistic_analyses],
        dtype=float,
    ).reshape(len(holistic_analyses), len(FEATURE_NAMES))


def normalize_feature_matrix(raw_feature_matrix: np.ndarray) -> np.ndarray:
    """Clip to [0, 1], then scale every block by block_weight / sqrt(block_width): each block then contributes at most
    block_weight to a row's norm, no matter how many one-hot columns it has (a wide block must not dominate)."""
    normalized_matrix = np.clip(np.nan_to_num(raw_feature_matrix.astype(float)), 0.0, 1.0)
    column_start = 0
    for feature_block in FEATURE_BLOCKS:
        block_width = len(feature_block.feature_names)
        normalized_matrix[:, column_start : column_start + block_width] *= feature_block.block_weight / np.sqrt(block_width)
        column_start += block_width
    return normalized_matrix
