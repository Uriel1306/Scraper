"""Archetype presets for the downstream website generator (Next.js + Zod SiteConfigSchema).

Layers:
- ClusterFacts: exact, deterministic statistics computed in Python (0 tokens), written to facts.json. They include the
  OBSERVED traits (legacy bugs, non-responsive sites ...), which never reach blueprint.json.
- ClusterSynthesis: the only part the LLM writes (names, copy, color proposals), returned for ALL clusters of a vertical
  in one structured call.
- ClusterBlueprint: the SDUI archetype preset (blueprint.json). The theme, features, CTA and block structures use the exact
  field names and closed value sets of the generator's schema, so that it can be parsed without translation. Everything the
  business owner supplies during onboarding (phone, address, hours, real reviews) and everything React already enforces
  (responsive CSS, RTL, accessibility) is deliberately NOT part of it."""

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field, field_validator, model_validator

from visual_intelligence.blueprint_sanitizer import PLACEHOLDER_PATTERN, find_placeholder_names, has_unparameterized_pii
from visual_intelligence.domain_models import (
    ClickFriction,
    CtaButtonPlacement,
    ImageryAuthenticity,
    InteractiveWidgetType,
    LayoutPattern,
    PipelineErrorCode,
    PricingTransparency,
    SectionType,
    ValuePropositionFraming,
    VerticalCategory,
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
# Color helpers (WCAG contrast)
# ---------------------------------------------------------------------------

MIN_TEXT_CONTRAST_RATIO = 4.5  # WCAG AA for normal text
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


# ---------------------------------------------------------------------------
# Deterministic facts (Python, exact counts: each site counts once) -> facts.json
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


class ObservedClusterTraits(BaseModel):
    """What the cluster's sites ACTUALLY do (exact counts), including legacy problems. Lives in facts.json only."""

    member_count: int
    responsive_site_count: int
    non_responsive_site_count: int
    cluttered_site_count: int
    accessibility_overlap_site_count: int
    mean_mobile_readability_score: float
    observed_layout_bugs: list[str]


class ClusterFacts(BaseModel):
    cluster_index: int
    vertical_category: VerticalCategory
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
    observed_traits: ObservedClusterTraits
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
# LLM synthesis (language and color proposals only; no statistics)
# ---------------------------------------------------------------------------


def sanitize_archetype_slug(raw_slug: object) -> str:
    """snake_case identifier a generator can use as a key: [a-z][a-z0-9_]*."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(raw_slug).strip().lower()).strip("_")
    if not slug:
        return "archetype"
    return slug if slug[0].isalpha() else f"archetype_{slug}"


ArchetypeSlug = Annotated[str, BeforeValidator(sanitize_archetype_slug)]


class BlockType(str, Enum):
    """The closed set of React block types of the generator."""

    HERO = "hero"
    SERVICES = "services"
    PRICING = "pricing"
    TRUST_BAR = "trust_bar"
    GALLERY = "gallery"
    BEFORE_AFTER = "before_after"
    REVIEWS = "reviews"
    FAQ = "faq"
    STORY = "story"
    DYNAMIC_FORM = "dynamic_form"
    CONTACT = "contact"


BLOCK_VARIANTS: dict[BlockType, tuple[str, ...]] = {
    BlockType.HERO: ("split_dark", "split_light", "centered"),
    BlockType.SERVICES: ("cards_grid", "icon_list", "compact_cards"),
    BlockType.PRICING: ("clean_list", "cards"),
    BlockType.TRUST_BAR: ("horizontal_badges", "cards_strip"),
    BlockType.GALLERY: ("grid_3_cols", "masonry_full", "carousel"),
    BlockType.BEFORE_AFTER: ("slider_grid", "featured_slider"),
    BlockType.REVIEWS: ("cards_slider", "grid"),
    BlockType.FAQ: ("accordion", "two_columns"),
    BlockType.STORY: ("image_right", "image_left"),
    BlockType.DYNAMIC_FORM: ("whatsapp_wizard", "inline_quote"),
    BlockType.CONTACT: ("map_and_hours", "service_areas_only"),
}


class ThemeDraft(BaseModel):
    """The model's color proposal; lenient strings, validated and corrected in Python."""

    primary: str = Field(description="#RRGGBB brand/CTA color, derived from the cluster's palette descriptions")
    primary_text: str = Field(description="#RRGGBB text color on the primary color (contrast >= 4.5:1)")
    background: str = Field(description="#RRGGBB page background (dark for dark clusters, light for light clusters)")
    surface: str = Field(description="#RRGGBB card/section surface")
    text: str = Field(description="#RRGGBB body text on the background (contrast >= 4.5:1)")
    muted_text: str = Field(description="#RRGGBB secondary text")
    font_family: str = Field(description="exactly one of: heebo, assistant, rubik")
    border_radius: str = Field(description="exactly one of: 4px, 8px, 12px")


class BlockNote(BaseModel):
    block_type: BlockType
    default_heading_he: Optional[str] = Field(default=None, description="section heading in Hebrew, at most 60 characters; null for hero")
    copy_angle_he: str = Field(description="one Hebrew sentence: what the copy of this block should emphasize")


class ClusterSynthesis(BaseModel):
    cluster_index: int
    archetype_slug: ArchetypeSlug
    archetype_title_he: str
    theme: ThemeDraft
    block_notes: list[BlockNote]
    cta_label_templates_he: list[str] = Field(description="3-4 button labels, at most 25 characters each, no phone, e-mail, name or digits")
    badge_templates_he: list[str] = Field(description="1-4 hero badges, at most 40 characters, placeholders only {rating} {years} {city}")
    headline_templates_he: list[str] = Field(description="3-4 H1 templates, at most 80 characters, placeholders only {service} {city} {years}")
    subheadline_templates_he: list[str] = Field(description="2-3 subheadlines, at most 180 characters, placeholders only {service} {city} {years}")
    empirical_rationale_he: str = Field(description="2-3 Hebrew sentences: why this block order, theme and CTA action fit the cluster")


class VerticalSynthesisResponse(BaseModel):
    clusters: list[ClusterSynthesis]


# ---------------------------------------------------------------------------
# The SDUI archetype preset (blueprint.json). Field names of theme/features/CTA are the schema's own camelCase.
# ---------------------------------------------------------------------------

MAX_CTA_LABEL_CHARS = 25
MAX_HEADING_CHARS = 60
MAX_BADGE_CHARS = 40
MAX_HEADLINE_CHARS = 80
MAX_SUBHEADLINE_CHARS = 180
BADGE_PLACEHOLDERS = frozenset({"rating", "years", "city"})
HEADLINE_PLACEHOLDERS = frozenset({"service", "city", "years"})
SUBHEADLINE_PLACEHOLDERS = frozenset({"service", "city", "years"})


class ThemeColors(BaseModel):
    primary: str
    primaryText: str
    background: str
    surface: str
    text: str
    mutedText: str

    @field_validator("*")
    @classmethod
    def must_be_a_hex_color(cls, raw_color: str) -> str:
        normalized_color = normalize_hex_color(raw_color)
        if normalized_color is None:
            raise ValueError(f"'{raw_color}' is not a hex color")
        return normalized_color


class ThemePreset(BaseModel):
    mode: Literal["light", "dark"]
    colors: ThemeColors
    fontFamily: Literal["heebo", "assistant", "rubik"]
    borderRadius: Literal["4px", "8px", "12px"]

    @model_validator(mode="after")
    def text_colors_must_be_readable(self) -> "ThemePreset":
        for background_name, text_name in (("primary", "primaryText"), ("background", "text")):
            contrast_ratio = compute_contrast_ratio(getattr(self.colors, background_name), getattr(self.colors, text_name))
            if contrast_ratio < MIN_TEXT_CONTRAST_RATIO:
                raise ValueError(f"{text_name} on {background_name} has contrast {contrast_ratio}, below {MIN_TEXT_CONTRAST_RATIO}")
        return self


class FeaturesPreset(BaseModel):
    enableBooking: bool
    enableWhatsappLeadForm: bool
    showExactAddress: bool
    enableEmergencyBadge: bool
    showBottomStickyBar: bool
    enableAccessibilityWidget: bool


class CtaPreset(BaseModel):
    primaryAction: Literal["open_booking_modal", "open_lead_modal", "call_now"]
    primaryLabelTemplates: list[str]

    @field_validator("primaryLabelTemplates")
    @classmethod
    def labels_must_be_short_and_generic(cls, labels: list[str]) -> list[str]:
        if not 3 <= len(labels) <= 4:
            raise ValueError("3-4 label templates are required")
        for label in labels:
            if not label.strip() or len(label) > MAX_CTA_LABEL_CHARS:
                raise ValueError(f"label '{label}' must be 1-{MAX_CTA_LABEL_CHARS} characters")
            if re.search(r"[{}\d]", label) or has_unparameterized_pii(label):
                raise ValueError(f"label '{label}' must not contain placeholders, digits or contact details")
        return labels


class BlockItem(BaseModel):
    type: BlockType
    variant: str
    frequency_ratio: float
    default_heading_he: Optional[str] = None
    copy_angle_he: str = ""

    @model_validator(mode="after")
    def variant_and_heading_must_fit_the_closed_schema(self) -> "BlockItem":
        if self.variant not in BLOCK_VARIANTS[self.type]:
            raise ValueError(f"variant '{self.variant}' is not allowed for the block type '{self.type.value}'")
        if self.type == BlockType.HERO and self.default_heading_he is not None:
            raise ValueError("the hero block has no default heading")
        if self.default_heading_he is not None and len(self.default_heading_he) > MAX_HEADING_CHARS:
            raise ValueError(f"default_heading_he is longer than {MAX_HEADING_CHARS} characters")
        return self


def check_templates(templates: list[str], max_chars: int, allowed_placeholders: frozenset[str], minimum_count: int, maximum_count: int) -> list[str]:
    if not minimum_count <= len(templates) <= maximum_count:
        raise ValueError(f"{minimum_count}-{maximum_count} templates are required, got {len(templates)}")
    for template in templates:
        if not template.strip() or len(template) > max_chars:
            raise ValueError(f"template '{template}' must be 1-{max_chars} characters")
        if not find_placeholder_names(template) <= allowed_placeholders:
            raise ValueError(f"template '{template}' uses a placeholder outside {sorted(allowed_placeholders)}")
        if has_unparameterized_pii(template) or re.search(r"[{}]", PLACEHOLDER_PATTERN.sub("", template)):
            raise ValueError(f"template '{template}' holds contact details or a malformed placeholder")
        if re.search(r"\d", template):  # natural marketing wording is welcome; a raw number would be a fabricated fact
            raise ValueError(f"template '{template}' holds a raw number (use a placeholder)")
    return templates


class CopywritingTemplates(BaseModel):
    value_proposition_framing: ValuePropositionFraming
    badge_templates_he: list[str]
    headline_templates_he: list[str]
    subheadline_templates_he: list[str]
    domain_keywords_he: list[str]
    empirical_rationale_he: str

    @field_validator("badge_templates_he")
    @classmethod
    def check_badges(cls, templates: list[str]) -> list[str]:
        return check_templates(templates, MAX_BADGE_CHARS, BADGE_PLACEHOLDERS, 1, 4)

    @field_validator("headline_templates_he")
    @classmethod
    def check_headlines(cls, templates: list[str]) -> list[str]:
        return check_templates(templates, MAX_HEADLINE_CHARS, HEADLINE_PLACEHOLDERS, 3, 4)

    @field_validator("subheadline_templates_he")
    @classmethod
    def check_subheadlines(cls, templates: list[str]) -> list[str]:
        return check_templates(templates, MAX_SUBHEADLINE_CHARS, SUBHEADLINE_PLACEHOLDERS, 2, 3)


class ClusterBlueprint(BaseModel):
    cluster_index: int
    archetype_slug: str
    archetype_title_he: str
    member_domains: list[str]
    theme_preset: ThemePreset
    features_preset: FeaturesPreset
    cta_preset: CtaPreset
    block_sequence: list[BlockItem]
    copywriting_templates: CopywritingTemplates
    synthesis_warnings: list[str] = Field(default_factory=list, description="corrections Python applied to the model's proposal")

    @field_validator("block_sequence")
    @classmethod
    def sequence_starts_with_hero_and_ends_with_contact(cls, block_sequence: list[BlockItem]) -> list[BlockItem]:
        block_types = [block.type for block in block_sequence]
        if not block_types or block_types[0] != BlockType.HERO or block_types[-1] != BlockType.CONTACT:
            raise ValueError("block_sequence must start with the hero and end with the contact block")
        if len(set(block_types)) != len(block_types):
            raise ValueError("every block type may appear only once")
        return block_sequence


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
