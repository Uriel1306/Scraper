"""Code-ready archetype blueprints: what a downstream website generator consumes.

Two layers:
- ClusterFacts: exact, deterministic statistics computed in Python (0 tokens). Every number and enum of the final
  blueprint comes from here.
- ClusterSynthesis: the only part the LLM writes (names, Hebrew prose, concrete style directives), returned for ALL
  clusters of a vertical in one structured call. build_cluster_blueprints() merges both into ClusterBlueprint."""

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field
from typing import Annotated

from visual_intelligence.blueprint_sanitizer import has_unparameterized_pii, parameterize_text, sanitize_template
from visual_intelligence.domain_models import (
    ClickFriction,
    PipelineErrorCode,
    CtaButtonPlacement,
    ImageryAuthenticity,
    InteractiveWidgetType,
    LayoutPattern,
    PricingTransparency,
    SectionType,
    ValuePropositionFraming,
)


class ThemeMode(str, Enum):
    LIGHT = "LIGHT"
    DARK = "DARK"


class BlueprintWhitespaceDensity(str, Enum):
    COMPACT = "COMPACT"
    BALANCED = "BALANCED"
    SPACIOUS = "SPACIOUS"


class BlueprintStatus(str, Enum):
    COMPLETE = "COMPLETE"  # every cluster has a blueprint (cacheable)
    PARTIAL = "PARTIAL"  # the model answered for some clusters only
    UNAVAILABLE = "UNAVAILABLE"  # no answer (quota, overload, no client): facts are kept, blueprints are empty


# ---------------------------------------------------------------------------
# Deterministic facts (Python, exact counts: each site counts once)
# ---------------------------------------------------------------------------


class CountedText(BaseModel):
    text: str
    site_count: int


class SectionFact(BaseModel):
    section_type: SectionType
    dominant_layout_pattern: LayoutPattern
    frequency_ratio: float = Field(description="share of the cluster's sites that have this block")
    mean_relative_position: float = Field(description="0 = top of the page, 1 = bottom")


class TraitRatingDifference(BaseModel):
    trait: str
    sites_with_trait: int
    mean_rating_with: Optional[float] = None
    mean_rating_without: Optional[float] = None
    mean_review_count_with: Optional[float] = None
    mean_review_count_without: Optional[float] = None


class ClusterFacts(BaseModel):
    cluster_index: int
    member_domains: list[str]
    member_count: int
    mean_google_rating: Optional[float] = None
    mean_review_count: Optional[float] = None
    theme_mode: ThemeMode
    dark_mode_site_count: int
    whitespace_density: BlueprintWhitespaceDensity
    imagery_style: ImageryAuthenticity
    mean_aesthetics_score: float
    mean_mobile_readability_score: float
    responsive_site_count: int
    cluttered_site_count: int
    accessibility_overlap_site_count: int
    section_facts: list[SectionFact]
    primary_cta_placement: CtaButtonPlacement
    primary_cta_placement_counts: dict[str, int]
    secondary_cta_placements: list[CtaButtonPlacement]
    click_friction: ClickFriction
    click_friction_counts: dict[str, int]
    canonical_cta_copies: list[CountedText]
    value_proposition_framing: ValuePropositionFraming
    framing_counts: dict[str, int]
    pricing_transparency: PricingTransparency
    pricing_counts: dict[str, int]
    widget_counts: dict[str, int]
    required_widgets: list[InteractiveWidgetType]
    h1_texts: list[str]
    shared_hebrew_terms: list[CountedText]
    trust_signals: list[CountedText]
    color_palette_descriptions: list[str]
    layout_bug_texts: list[CountedText]
    rating_differences: list[TraitRatingDifference]


# ---------------------------------------------------------------------------
# LLM synthesis (language only; no statistics)
# ---------------------------------------------------------------------------


def sanitize_archetype_slug(raw_slug: object) -> str:
    """snake_case identifier a generator can use as a key: [a-z][a-z0-9_]*."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(raw_slug).strip().lower()).strip("_")
    if not slug:
        return "archetype"
    return slug if slug[0].isalpha() else f"archetype_{slug}"


ArchetypeSlug = Annotated[str, BeforeValidator(sanitize_archetype_slug)]


MIN_TEXT_CONTRAST_RATIO = 4.5  # WCAG AA for normal text
MIN_CONTAINER_WIDTH_PX, MAX_CONTAINER_WIDTH_PX, DEFAULT_CONTAINER_WIDTH_PX = 960, 1440, 1200
MIN_MOBILE_BODY_FONT_PX = 16
FALLBACK_H1_FORMULA_HE = "{service} ב{city} - {value_proposition}"
HEX_COLOR_PATTERN = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def normalize_hex_color(raw_color: object) -> Optional[str]:
    """'#abc' / 'ABCDEF' -> '#AABBCC' / '#ABCDEF'; None when it is not a hex color."""
    match = HEX_COLOR_PATTERN.match(str(raw_color).strip())
    if match is None:
        return None
    digits = match.group(1).upper()
    if len(digits) == 3:
        digits = "".join(character * 2 for character in digits)
    return f"#{digits}"


def compute_relative_luminance(hex_color: str) -> float:
    channels = [int(hex_color[position:position + 2], 16) / 255 for position in (1, 3, 5)]
    linear_channels = [channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4 for channel in channels]
    return 0.2126 * linear_channels[0] + 0.7152 * linear_channels[1] + 0.0722 * linear_channels[2]


def compute_contrast_ratio(first_hex_color: str, second_hex_color: str) -> float:
    luminances = sorted((compute_relative_luminance(first_hex_color), compute_relative_luminance(second_hex_color)), reverse=True)
    return round((luminances[0] + 0.05) / (luminances[1] + 0.05), 2)


class ColorRoleDraft(BaseModel):
    """What the model proposes; lenient on purpose (an invalid hex drops THIS role instead of failing the whole answer)."""

    role: str = Field(description="machine-readable role: background, surface, text, primary, accent, cta ...")
    color_description_he: str
    hex: str = Field(description="concrete CSS hex color of the role, e.g. #1A2B3C, derived from the cluster's palette descriptions")
    contrast_text_hex: str = Field(description="hex color of text/icons placed ON this color; must reach contrast 4.5:1")
    contrast_note: str = Field(description="how this color keeps text/buttons readable, e.g. 'dark text on light surface'")


class ColorRole(BaseModel):
    role: str
    color_description_he: str
    hex: str
    contrast_text_hex: str
    contrast_ratio: float
    was_contrast_adjusted: bool = False  # True when Python replaced the proposed text color to reach WCAG AA
    contrast_note: str


def build_color_role(draft: ColorRoleDraft) -> Optional[ColorRole]:
    """Validated concrete tokens. The text color is corrected to black/white when the proposed one is below WCAG AA."""
    background_hex = normalize_hex_color(draft.hex)
    text_hex = normalize_hex_color(draft.contrast_text_hex)
    if background_hex is None:
        return None
    was_adjusted = False
    if text_hex is None or compute_contrast_ratio(background_hex, text_hex) < MIN_TEXT_CONTRAST_RATIO:
        text_hex = max(("#FFFFFF", "#000000"), key=lambda candidate: compute_contrast_ratio(background_hex, candidate))
        was_adjusted = True
    return ColorRole(
        role=sanitize_archetype_slug(draft.role), color_description_he=draft.color_description_he, hex=background_hex,
        contrast_text_hex=text_hex, contrast_ratio=compute_contrast_ratio(background_hex, text_hex),
        was_contrast_adjusted=was_adjusted, contrast_note=draft.contrast_note,
    )


def clamp_container_width(raw_width: object) -> int:
    try:
        return int(min(MAX_CONTAINER_WIDTH_PX, max(MIN_CONTAINER_WIDTH_PX, round(float(raw_width)))))
    except (TypeError, ValueError):
        return DEFAULT_CONTAINER_WIDTH_PX


ContainerWidthPx = Annotated[int, BeforeValidator(clamp_container_width)]


class SectionNote(BaseModel):
    section_type: SectionType
    purpose_he: str
    required_elements: list[str] = Field(description="concrete UI elements the block must contain")


class ClusterSynthesis(BaseModel):
    cluster_index: int
    archetype_slug: ArchetypeSlug
    archetype_title_he: str
    color_roles: list[ColorRoleDraft]
    max_container_width_px: ContainerWidthPx = Field(default=DEFAULT_CONTAINER_WIDTH_PX, description="page container max width, 960-1440")
    layout_rules: list[str] = Field(description="modernized CSS / responsive directives: the cluster's winning structure, with its observed bugs fixed")
    mobile_ux_guardrails: list[str] = Field(description="mobile rules that FIX the observed layout bugs (fluid scaling, >=16px body font, no floating-icon overlap)")
    section_notes: list[SectionNote]
    button_style_rules: list[str]
    h1_formula_he: str = Field(description="structural H1 pattern in Hebrew with a placeholder per slot")
    empirical_intersection_summary_he: str


class VerticalSynthesisResponse(BaseModel):
    clusters: list[ClusterSynthesis]


# ---------------------------------------------------------------------------
# The final, code-ready blueprint
# ---------------------------------------------------------------------------


MANDATORY_MOBILE_UX_GUARDRAILS = (
    "Fluid responsive scaling: containers use max-width with %, rem and clamp(); no fixed-pixel page widths and no horizontal scroll at 320 px.",
    f"Mobile body text is at least {MIN_MOBILE_BODY_FONT_PX}px with line-height >= 1.5; tap targets are at least 44x44 px.",
    "Zero overlap between floating icons (accessibility, chat, WhatsApp) and the primary CTA: reserve safe-area offsets and keep floating widgets clear of CTA bars.",
)


class DesignTokensSpec(BaseModel):
    """Modernized GENERATION rules: the cluster's winning conversion structure, minus its observed legacy problems."""

    direction: Literal["rtl"] = "rtl"
    theme_mode: ThemeMode
    color_roles: list[ColorRole]
    max_container_width_px: int = DEFAULT_CONTAINER_WIDTH_PX
    min_mobile_body_font_px: int = MIN_MOBILE_BODY_FONT_PX
    whitespace_density: BlueprintWhitespaceDensity
    imagery_style: ImageryAuthenticity
    layout_rules: list[str]
    mobile_ux_guardrails: list[str]


class ObservedClusterTraits(BaseModel):
    """What the cluster's sites ACTUALLY do (exact counts). Legacy problems listed here must NOT be copied."""

    member_count: int
    responsive_site_count: int
    non_responsive_site_count: int
    cluttered_site_count: int
    accessibility_overlap_site_count: int
    mean_mobile_readability_score: float
    observed_layout_bugs: list[str]


class SectionBlueprintItem(BaseModel):
    section_type: SectionType
    layout_pattern: LayoutPattern
    frequency_ratio: float
    purpose_he: str
    required_elements: list[str]


class CtaSpecification(BaseModel):
    primary_placement: CtaButtonPlacement
    secondary_placements: list[CtaButtonPlacement]
    click_friction: ClickFriction
    button_style_rules: list[str]
    canonical_hebrew_cta_templates: list[str]


class MessagingAndTrustSpec(BaseModel):
    value_proposition_framing: ValuePropositionFraming
    pricing_transparency: PricingTransparency
    h1_formula_he: str
    h1_examples_he: list[str]
    shared_hebrew_terms: list[str]
    required_trust_signals: list[str]


class ClusterBlueprint(BaseModel):
    cluster_index: int
    archetype_slug: str
    archetype_title_he: str
    member_domains: list[str]
    observed_traits: ObservedClusterTraits
    design_tokens_spec: DesignTokensSpec
    canonical_section_blueprint: list[SectionBlueprintItem]
    cta_specification: CtaSpecification
    messaging_and_trust_spec: MessagingAndTrustSpec
    required_widgets: list[InteractiveWidgetType]
    empirical_intersection_summary_he: str


MAX_H1_EXAMPLES = 4
MAX_CTA_TEMPLATES = 5
MAX_SHARED_TERMS = 10
MAX_TRUST_SIGNALS = 8


def clean_text(raw_text: str, known_names: Collection[str]) -> Optional[str]:
    """Free text written by the model, made code-safe: specifics become placeholders; text that still holds PII is dropped."""
    parameterized_text = parameterize_text(raw_text, known_names)
    if not parameterized_text or has_unparameterized_pii(parameterized_text, known_names):
        return None
    return parameterized_text


def clean_text_list(raw_texts: list[str], known_names: Collection[str], mandatory_texts: tuple[str, ...] = ()) -> list[str]:
    cleaned_texts = list(mandatory_texts)
    for raw_text in raw_texts:
        cleaned_text = clean_text(raw_text, known_names)
        if cleaned_text and cleaned_text not in cleaned_texts:
            cleaned_texts.append(cleaned_text)
    return cleaned_texts


def build_observed_traits(facts: ClusterFacts) -> ObservedClusterTraits:
    return ObservedClusterTraits(
        member_count=facts.member_count,
        responsive_site_count=facts.responsive_site_count,
        non_responsive_site_count=facts.member_count - facts.responsive_site_count,
        cluttered_site_count=facts.cluttered_site_count,
        accessibility_overlap_site_count=facts.accessibility_overlap_site_count,
        mean_mobile_readability_score=facts.mean_mobile_readability_score,
        observed_layout_bugs=[entry.text for entry in facts.layout_bug_texts],
    )


def build_cluster_blueprints(
    cluster_facts_list: list[ClusterFacts], synthesis: VerticalSynthesisResponse, known_names: Collection[str] = ()
) -> list[ClusterBlueprint]:
    """Facts (verified) + synthesis (language), made code-safe: every template is parameterized, hex tokens are validated
    (text contrast corrected to WCAG AA), the mandatory mobile guardrails are always present. A cluster the model skipped
    gets no blueprint (partial result); duplicated slugs are made unique so that a generator can use them as keys."""
    synthesis_by_cluster_index = {item.cluster_index: item for item in synthesis.clusters}
    blueprints: list[ClusterBlueprint] = []
    used_slugs: set[str] = set()
    for facts in cluster_facts_list:
        cluster_synthesis = synthesis_by_cluster_index.get(facts.cluster_index)
        if cluster_synthesis is None:
            continue
        slug = cluster_synthesis.archetype_slug
        unique_slug, suffix_number = slug, 2
        while unique_slug in used_slugs:
            unique_slug, suffix_number = f"{slug}_{suffix_number}", suffix_number + 1
        used_slugs.add(unique_slug)
        notes_by_section = {note.section_type: note for note in cluster_synthesis.section_notes}
        color_roles = [role for role in (build_color_role(draft) for draft in cluster_synthesis.color_roles) if role is not None]
        h1_formula = sanitize_template(cluster_synthesis.h1_formula_he, known_names) or FALLBACK_H1_FORMULA_HE
        section_items = []
        for section_fact in facts.section_facts:
            note = notes_by_section.get(section_fact.section_type)
            section_items.append(
                SectionBlueprintItem(
                    section_type=section_fact.section_type,
                    layout_pattern=section_fact.dominant_layout_pattern,
                    frequency_ratio=section_fact.frequency_ratio,
                    purpose_he=(clean_text(note.purpose_he, known_names) or "") if note else "",
                    required_elements=clean_text_list(note.required_elements, known_names) if note else [],
                )
            )
        blueprints.append(
            ClusterBlueprint(
                cluster_index=facts.cluster_index,
                archetype_slug=unique_slug,
                archetype_title_he=clean_text(cluster_synthesis.archetype_title_he, known_names) or unique_slug,
                member_domains=facts.member_domains,
                observed_traits=build_observed_traits(facts),
                design_tokens_spec=DesignTokensSpec(
                    theme_mode=facts.theme_mode,
                    color_roles=color_roles,
                    max_container_width_px=cluster_synthesis.max_container_width_px,
                    whitespace_density=facts.whitespace_density,
                    imagery_style=facts.imagery_style,
                    layout_rules=clean_text_list(cluster_synthesis.layout_rules, known_names),
                    mobile_ux_guardrails=clean_text_list(cluster_synthesis.mobile_ux_guardrails, known_names, MANDATORY_MOBILE_UX_GUARDRAILS),
                ),
                canonical_section_blueprint=section_items,
                cta_specification=CtaSpecification(
                    primary_placement=facts.primary_cta_placement,
                    secondary_placements=facts.secondary_cta_placements,
                    click_friction=facts.click_friction,
                    button_style_rules=clean_text_list(cluster_synthesis.button_style_rules, known_names),
                    canonical_hebrew_cta_templates=[entry.text for entry in facts.canonical_cta_copies[:MAX_CTA_TEMPLATES]],
                ),
                messaging_and_trust_spec=MessagingAndTrustSpec(
                    value_proposition_framing=facts.value_proposition_framing,
                    pricing_transparency=facts.pricing_transparency,
                    h1_formula_he=h1_formula,
                    h1_examples_he=facts.h1_texts[:MAX_H1_EXAMPLES],
                    shared_hebrew_terms=[entry.text for entry in facts.shared_hebrew_terms[:MAX_SHARED_TERMS]],
                    required_trust_signals=[entry.text for entry in facts.trust_signals[:MAX_TRUST_SIGNALS]],
                ),
                required_widgets=facts.required_widgets,
                empirical_intersection_summary_he=clean_text(cluster_synthesis.empirical_intersection_summary_he, known_names) or "",
            )
        )
    return blueprints


@dataclass
class BlueprintOutcome:
    """What the synthesis step produced for one vertical (never raises: a failure is described here)."""

    status: BlueprintStatus
    blueprints: list[ClusterBlueprint] = field(default_factory=list)
    cache_key: str = ""
    was_cache_hit: bool = False
    api_call_count: int = 0
    model_name: Optional[str] = None
    error_code: Optional[PipelineErrorCode] = None
    error_message: Optional[str] = None
