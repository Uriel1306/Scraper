"""Builds the SDUI archetype presets: deterministic structure from the Python facts (block sequence, variants, features, CTA
action, theme mode), the model's language and color proposals validated and corrected on top.

Rule of thumb: Python decides every enum, number and structural choice; the model only words the copy and proposes colors.
Whatever the model proposes and violates (a PII value, an over-long template, an unreadable color, a wrong placeholder) is
replaced or dropped, and each correction is listed in `synthesis_warnings` of the blueprint."""

import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Optional

from visual_intelligence.blueprint_models import (
    BADGE_PLACEHOLDERS,
    HEADLINE_PLACEHOLDERS,
    MAX_BADGE_CHARS,
    MAX_CTA_LABEL_CHARS,
    MAX_HEADING_CHARS,
    MAX_HEADLINE_CHARS,
    MAX_SUBHEADLINE_CHARS,
    MIN_TEXT_CONTRAST_RATIO,
    SUBHEADLINE_PLACEHOLDERS,
    BlockItem,
    BlockNote,
    BlockType,
    ClusterBlueprint,
    ClusterFacts,
    ClusterSynthesis,
    CopywritingTemplates,
    CtaPreset,
    FeaturesPreset,
    ThemeColors,
    ThemeDraft,
    ThemeMode,
    ThemePreset,
    VerticalSynthesisResponse,
    compute_contrast_ratio,
    compute_relative_luminance,
    normalize_hex_color,
)
from visual_intelligence.blueprint_sanitizer import (
    PLACEHOLDER_PATTERN,
    UI_STOP_WORDS,
    find_placeholder_names,
    has_unparameterized_pii,
    parameterize_text,
)
from visual_intelligence.domain_models import (
    ClickFriction,
    CtaButtonPlacement,
    InteractiveWidgetType,
    LayoutPattern,
    PricingTransparency,
    SectionType,
    ValuePropositionFraming,
    VerticalCategory,
)

MIN_MAP_RATIO_FOR_MAP_AND_HOURS = 0.3
MIN_BOOKING_SECTION_RATIO = 0.5
MAX_COPY_ANGLE_CHARS = 200
MAX_RATIONALE_CHARS = 400
MAX_DOMAIN_KEYWORDS = 10
HEBREW_WORD_PATTERN = re.compile(r"^[֐-׿]{3,}$")
DARK_BACKGROUND_MAX_LUMINANCE = 0.2
LIGHT_BACKGROUND_MIN_LUMINANCE = 0.4
DEFAULT_FONT_FAMILY = "heebo"
DEFAULT_BORDER_RADIUS = "8px"
ALLOWED_FONT_FAMILIES = ("heebo", "assistant", "rubik")
ALLOWED_BORDER_RADII = ("4px", "8px", "12px")

# The generator's 11 closed blocks. SERVICES maps to `services` (never to `pricing`); PRICING sections map to `pricing`.
SECTION_TO_BLOCK_TYPE = {
    SectionType.HERO: BlockType.HERO,
    SectionType.SERVICES: BlockType.SERVICES,
    SectionType.PRICING: BlockType.PRICING,
    SectionType.TRUST_BAR: BlockType.TRUST_BAR,
    SectionType.GALLERY: BlockType.GALLERY,
    SectionType.BEFORE_AFTER: BlockType.BEFORE_AFTER,
    SectionType.REVIEWS: BlockType.REVIEWS,
    SectionType.FAQ: BlockType.FAQ,
    SectionType.ABOUT: BlockType.STORY,
    SectionType.TEAM: BlockType.STORY,
    SectionType.CONTACT_FORM: BlockType.DYNAMIC_FORM,
    SectionType.MAP: BlockType.CONTACT,
    SectionType.SERVICE_AREAS: BlockType.CONTACT,
}  # every other observed section (booking, CTA banner, blog, footer ...) has no block of its own in the closed schema
CONTACT_FALLBACK_POSITION = 2.0  # the contact block is always last, whatever its observed position
PRICING_FALLBACK_POSITION = 0.35

DEFAULT_HEADINGS_HE = {
    BlockType.SERVICES: "השירותים שלנו",
    BlockType.PRICING: "מחירון שקוף",
    BlockType.TRUST_BAR: "למה לבחור בנו",
    BlockType.GALLERY: "העבודות שלנו",
    BlockType.BEFORE_AFTER: "לפני ואחרי",
    BlockType.REVIEWS: "לקוחות ממליצים",
    BlockType.FAQ: "שאלות נפוצות",
    BlockType.STORY: "קצת עלינו",
    BlockType.DYNAMIC_FORM: "השאירו פרטים ונחזור אליכם",
    BlockType.CONTACT: "יצירת קשר",
}
DEFAULT_CTA_LABELS_HE = {
    "call_now": ("חייגו עכשיו", "התקשרו אלינו", "חייגו לייעוץ חינם", "דברו איתנו עכשיו"),
    "open_lead_modal": ("לקבלת הצעת מחיר", "השאירו פרטים", "קבלו הצעה בחינם", "דברו איתנו בוואטסאפ"),
    "open_booking_modal": ("קביעת תור אונליין", "לקביעת תור", "הזמינו תור עכשיו", "בדקו זמינות לתור"),
}
DEFAULT_BADGES_HE = ("דירוג {rating} ★ בגוגל", "מעל {years} שנות ניסיון", "שירות ב{city} והסביבה")
DEFAULT_HEADLINES_HE = (
    "{service} ב{city} - שירות מקצועי ואמין",
    "{service} מקצועי ב{city} עם מעל {years} שנות ניסיון",
    "הפתרון שלכם ל{service} ב{city}",
    "{service} ב{city} - מחיר הוגן ושירות מהיר",
)
DEFAULT_SUBHEADLINES_HE = (
    "צוות מנוסה, זמינות גבוהה ואחריות מלאה על כל עבודה.",
    "הצעת מחיר שקופה ושירות אישי כבר מהשיחה הראשונה.",
    "{service} ב{city} והסביבה, בלי הפתעות ובלי התחייבות.",
)
FALLBACK_THEME_COLORS = {
    "light": {"primary": "#1E40AF", "primaryText": "#FFFFFF", "background": "#FFFFFF", "surface": "#F5F7FA", "text": "#111827", "mutedText": "#4B5563"},
    "dark": {"primary": "#FACC15", "primaryText": "#111111", "background": "#0F1115", "surface": "#1A1D24", "text": "#F3F4F6", "mutedText": "#A3A9B7"},
}
THEME_DRAFT_FIELD_TO_COLOR_KEY = {
    "primary": "primary", "primary_text": "primaryText", "background": "background",
    "surface": "surface", "text": "text", "muted_text": "mutedText",
}


# ---------------------------------------------------------------------------
# Deterministic structure (no model involved)
# ---------------------------------------------------------------------------


@dataclass
class BlockCandidate:
    block_type: BlockType
    variant: str
    frequency_ratio: float
    mean_relative_position: float


def choose_block_variant(
    block_type: BlockType, layout_pattern: LayoutPattern, theme_mode: ThemeMode, map_frequency_ratio: float, is_whatsapp_lead_flow: bool = False
) -> str:
    """The variant that matches how the cluster's sites lay the block out (and, for the hero, their theme)."""
    if block_type == BlockType.HERO:
        if layout_pattern in (LayoutPattern.FULL_WIDTH_BANNER, LayoutPattern.VERTICAL_LIST):
            return "centered"
        return "split_dark" if theme_mode == ThemeMode.DARK else "split_light"
    if block_type == BlockType.SERVICES:
        if layout_pattern == LayoutPattern.CARDS_GRID:
            return "cards_grid"
        if layout_pattern in (LayoutPattern.VERTICAL_LIST, LayoutPattern.ACCORDION):
            return "icon_list"
        return "compact_cards" if layout_pattern != LayoutPattern.OTHER else "cards_grid"
    if block_type == BlockType.TRUST_BAR:
        return "cards_strip" if layout_pattern == LayoutPattern.CARDS_GRID else "horizontal_badges"
    if block_type == BlockType.BEFORE_AFTER:
        return "featured_slider" if layout_pattern == LayoutPattern.CAROUSEL else "slider_grid"
    if block_type == BlockType.FAQ:
        return "two_columns" if layout_pattern in (LayoutPattern.CARDS_GRID, LayoutPattern.SPLIT_IMAGE_TEXT) else "accordion"
    if block_type == BlockType.DYNAMIC_FORM:  # a WhatsApp lead flow when the CTA opens the lead modal / a chat widget is common
        return "whatsapp_wizard" if is_whatsapp_lead_flow else "inline_quote"
    if block_type == BlockType.PRICING:
        return "cards" if layout_pattern in (LayoutPattern.CARDS_GRID, LayoutPattern.CAROUSEL) else "clean_list"
    if block_type == BlockType.GALLERY:
        if layout_pattern == LayoutPattern.CAROUSEL:
            return "carousel"
        return "grid_3_cols" if layout_pattern == LayoutPattern.CARDS_GRID else "masonry_full"
    if block_type == BlockType.REVIEWS:
        return "grid" if layout_pattern == LayoutPattern.CARDS_GRID else "cards_slider"
    if block_type == BlockType.STORY:  # no side signal in the data: a split layout keeps its image right, everything else left
        return "image_right" if layout_pattern == LayoutPattern.SPLIT_IMAGE_TEXT else "image_left"
    if block_type == BlockType.CONTACT:
        return "map_and_hours" if map_frequency_ratio >= MIN_MAP_RATIO_FOR_MAP_AND_HOURS else "service_areas_only"
    raise ValueError(f"no variant rule for the block type '{block_type.value}'")


def _section_ratio(facts: ClusterFacts, section_type: SectionType) -> float:
    return max((fact.frequency_ratio for fact in facts.section_facts if fact.section_type == section_type), default=0.0)


def derive_block_candidates(facts: ClusterFacts) -> list[BlockCandidate]:
    """Observed sections -> the closed block set, ordered top to bottom with the hero always first."""
    best_by_block: dict[BlockType, dict] = {}
    for fact in facts.section_facts:
        block_type = SECTION_TO_BLOCK_TYPE.get(fact.section_type)
        if block_type is None:
            continue
        entry = best_by_block.get(block_type)
        if entry is None:
            best_by_block[block_type] = {"ratio": fact.frequency_ratio, "position": fact.mean_relative_position, "layout": fact.dominant_layout_pattern}
        else:
            if fact.frequency_ratio > entry["ratio"]:
                entry["ratio"], entry["layout"] = fact.frequency_ratio, fact.dominant_layout_pattern
            entry["position"] = min(entry["position"], fact.mean_relative_position)

    widget_ratio = lambda widget: facts.widget_counts.get(widget.value, 0) / max(1, facts.member_count)  # noqa: E731
    if InteractiveWidgetType.BEFORE_AFTER_SLIDER in facts.required_widgets and BlockType.BEFORE_AFTER not in best_by_block:
        gallery_entry = best_by_block.get(BlockType.GALLERY)
        best_by_block[BlockType.BEFORE_AFTER] = {
            "ratio": round(widget_ratio(InteractiveWidgetType.BEFORE_AFTER_SLIDER), 3),
            "position": gallery_entry["position"] if gallery_entry else 0.5,
            "layout": LayoutPattern.OTHER,
        }
    if InteractiveWidgetType.QUOTE_FORM in facts.required_widgets and BlockType.DYNAMIC_FORM not in best_by_block:
        best_by_block[BlockType.DYNAMIC_FORM] = {"ratio": round(widget_ratio(InteractiveWidgetType.QUOTE_FORM), 3), "position": 0.9, "layout": LayoutPattern.OTHER}
    # Pricing is emitted ONLY for a real PRICING section (handled above) or when the cluster's sites show prices at all.
    if BlockType.PRICING not in best_by_block and facts.pricing_transparency != PricingTransparency.HIDDEN_QUOTE_ONLY:
        services_entry = best_by_block.get(BlockType.SERVICES)
        hidden_site_count = facts.pricing_counts.get(PricingTransparency.HIDDEN_QUOTE_ONLY.value, 0)
        best_by_block[BlockType.PRICING] = {
            "ratio": round((facts.member_count - hidden_site_count) / max(1, facts.member_count), 3),
            "position": services_entry["position"] + 0.01 if services_entry else PRICING_FALLBACK_POSITION,
            "layout": LayoutPattern.OTHER,
        }
    if BlockType.HERO not in best_by_block:  # the generator always needs a hero; ratio 0.0 tells that the data did not show one
        best_by_block[BlockType.HERO] = {"ratio": 0.0, "position": -1.0, "layout": LayoutPattern.OTHER}
    if BlockType.CONTACT not in best_by_block:  # every site needs clear contact / hours / service-area info; ratio 0.0 = not observed
        best_by_block[BlockType.CONTACT] = {"ratio": 0.0, "position": CONTACT_FALLBACK_POSITION, "layout": LayoutPattern.OTHER}

    map_ratio = _section_ratio(facts, SectionType.MAP)
    is_whatsapp_lead_flow = derive_primary_action(facts) == "open_lead_modal" or InteractiveWidgetType.CHAT_WIDGET in facts.required_widgets
    candidates = [
        BlockCandidate(
            block_type=block_type,
            variant=choose_block_variant(block_type, entry["layout"], facts.theme_mode, map_ratio, is_whatsapp_lead_flow),
            frequency_ratio=entry["ratio"],
            mean_relative_position=entry["position"],
        )
        for block_type, entry in best_by_block.items()
    ]
    candidates.sort(
        key=lambda candidate: (
            candidate.block_type != BlockType.HERO,  # the hero is always first ...
            candidate.block_type == BlockType.CONTACT,  # ... and the contact block always last
            candidate.mean_relative_position,
            -candidate.frequency_ratio,
            candidate.block_type.value,
        )
    )
    return candidates


def derive_primary_action(facts: ClusterFacts) -> str:
    """open_booking_modal | open_lead_modal | call_now, from the cluster's friction, CTA placement and booking signals."""
    if (
        facts.vertical_category == VerticalCategory.APPOINTMENTS
        or InteractiveWidgetType.BOOKING_CALENDAR in facts.required_widgets
        or _section_ratio(facts, SectionType.BOOKING) >= MIN_BOOKING_SECTION_RATIO
    ):
        return "open_booking_modal"
    is_sticky_or_floating = facts.primary_cta_placement in (
        CtaButtonPlacement.STICKY_BOTTOM_BAR, CtaButtonPlacement.FLOATING_CORNER, CtaButtonPlacement.HEADER
    )
    if facts.click_friction == ClickFriction.LOW and is_sticky_or_floating:
        return "call_now"
    if InteractiveWidgetType.QUOTE_FORM in facts.required_widgets or facts.click_friction != ClickFriction.LOW:
        return "open_lead_modal"
    return "call_now"


def derive_features_preset(facts: ClusterFacts, primary_action: str) -> FeaturesPreset:
    """Booking, WhatsApp lead form and the emergency badge follow the cluster. The infrastructure flags are deterministic
    defaults of the generator and never depend on the cluster or on the model:
    - showBottomStickyBar and enableAccessibilityWidget are always True (mobile-first bottom bar, opposite-corner accessibility menu);
    - showExactAddress is True by default; onboarding turns it off (and switches `contact` to `service_areas_only`) for a
      business without a physical storefront."""
    return FeaturesPreset(
        enableBooking=primary_action == "open_booking_modal" or InteractiveWidgetType.BOOKING_CALENDAR in facts.required_widgets,
        enableWhatsappLeadForm=primary_action == "open_lead_modal"
        or InteractiveWidgetType.QUOTE_FORM in facts.required_widgets
        or InteractiveWidgetType.CHAT_WIDGET in facts.required_widgets,
        showExactAddress=True,
        enableEmergencyBadge=facts.vertical_category == VerticalCategory.EMERGENCY or facts.value_proposition_framing == ValuePropositionFraming.URGENCY_SPEED,
        showBottomStickyBar=True,
        enableAccessibilityWidget=True,
    )


# ---------------------------------------------------------------------------
# Validation and correction of what the model proposed
# ---------------------------------------------------------------------------


def build_theme_preset(facts: ClusterFacts, draft: ThemeDraft, warnings: list[str]) -> ThemePreset:
    mode = "dark" if facts.theme_mode == ThemeMode.DARK else "light"
    fallback_colors = FALLBACK_THEME_COLORS[mode]
    colors: dict[str, str] = {}
    for draft_field, color_key in THEME_DRAFT_FIELD_TO_COLOR_KEY.items():
        normalized_color = normalize_hex_color(getattr(draft, draft_field))
        if normalized_color is None:
            warnings.append(f"theme_preset.colors.{color_key}: '{getattr(draft, draft_field)}' is not a hex color, replaced by {fallback_colors[color_key]}")
            normalized_color = fallback_colors[color_key]
        colors[color_key] = normalized_color

    background_luminance = compute_relative_luminance(colors["background"])
    is_background_consistent = (
        background_luminance <= DARK_BACKGROUND_MAX_LUMINANCE if mode == "dark" else background_luminance >= LIGHT_BACKGROUND_MIN_LUMINANCE
    )
    if not is_background_consistent:
        warnings.append(f"theme_preset: the proposed background {colors['background']} does not fit the {mode} mode; surface colors replaced")
        for color_key in ("background", "surface", "text", "mutedText"):
            colors[color_key] = fallback_colors[color_key]

    for background_key, text_key in (("primary", "primaryText"), ("background", "text")):
        if compute_contrast_ratio(colors[background_key], colors[text_key]) < MIN_TEXT_CONTRAST_RATIO:
            best_text_color = max(("#FFFFFF", "#000000"), key=lambda candidate: compute_contrast_ratio(colors[background_key], candidate))
            warnings.append(f"theme_preset.colors.{text_key}: contrast on {background_key} was below {MIN_TEXT_CONTRAST_RATIO}, set to {best_text_color}")
            colors[text_key] = best_text_color

    font_family = draft.font_family.strip().lower()
    if font_family not in ALLOWED_FONT_FAMILIES:
        warnings.append(f"theme_preset.fontFamily: '{draft.font_family}' is not allowed, set to {DEFAULT_FONT_FAMILY}")
        font_family = DEFAULT_FONT_FAMILY
    border_radius = draft.border_radius.replace(" ", "").lower()
    if border_radius not in ALLOWED_BORDER_RADII:
        warnings.append(f"theme_preset.borderRadius: '{draft.border_radius}' is not allowed, set to {DEFAULT_BORDER_RADIUS}")
        border_radius = DEFAULT_BORDER_RADIUS
    return ThemePreset(mode=mode, colors=ThemeColors(**colors), fontFamily=font_family, borderRadius=border_radius)


def _is_clean(text: str, known_names: Collection[str]) -> bool:
    return bool(text) and not has_unparameterized_pii(text, known_names) and not re.search(r"[{}]", PLACEHOLDER_PATTERN.sub("", text))


def clean_templates(
    raw_templates: list[str], known_names: Collection[str], max_chars: int, allowed_placeholders: frozenset[str], label: str, warnings: list[str]
) -> list[str]:
    cleaned_templates: list[str] = []
    for raw_template in raw_templates:
        template = parameterize_text(raw_template, known_names)
        if (
            len(template) > max_chars
            or not find_placeholder_names(template) <= allowed_placeholders
            or not _is_clean(template, known_names)
            or re.search(r"\d", template)  # a raw number is a fabricated fact; natural marketing wording itself is allowed
        ):
            warnings.append(f"{label}: dropped '{raw_template[:40]}' (too long, a disallowed placeholder, contact details or a raw number)")
            continue
        if template not in cleaned_templates:
            cleaned_templates.append(template)
    return cleaned_templates


def fill_with_defaults(templates: list[str], defaults: tuple[str, ...], minimum_count: int, maximum_count: int, label: str, warnings: list[str]) -> list[str]:
    result = templates[:maximum_count]
    added_count = 0
    for default_template in defaults:
        if len(result) >= minimum_count:
            break
        if default_template not in result:
            result.append(default_template)
            added_count += 1
    if added_count:
        warnings.append(f"{label}: {added_count} generic default(s) added (the model gave fewer than {minimum_count} valid ones)")
    return result


def clean_cta_labels(raw_labels: list[str], known_names: Collection[str], primary_action: str, warnings: list[str]) -> list[str]:
    labels: list[str] = []
    for raw_label in raw_labels:
        label = parameterize_text(raw_label, known_names)
        if not label or len(label) > MAX_CTA_LABEL_CHARS or re.search(r"[{}\d]", label) or has_unparameterized_pii(label, known_names):
            warnings.append(f"cta_preset.primaryLabelTemplates: dropped '{raw_label[:40]}'")
            continue
        if label not in labels:
            labels.append(label)
    return fill_with_defaults(labels, DEFAULT_CTA_LABELS_HE[primary_action], 3, 4, "cta_preset.primaryLabelTemplates", warnings)


def clean_free_text(raw_text: str, known_names: Collection[str], max_chars: int) -> Optional[str]:
    text = parameterize_text(raw_text, known_names)
    if not text or len(text) > max_chars or not _is_clean(text, known_names):
        return None
    return text


def shorten_at_sentence_end(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    cut_text = text[:max_chars]
    last_sentence_end = max(cut_text.rfind("."), cut_text.rfind("!"), cut_text.rfind("?"))
    return cut_text[: last_sentence_end + 1] if last_sentence_end > 0 else cut_text.rstrip() + "…"


def build_block_sequence(
    candidates: list[BlockCandidate], notes_by_type: dict[BlockType, BlockNote], known_names: Collection[str], warnings: list[str]
) -> list[BlockItem]:
    block_items: list[BlockItem] = []
    for candidate in candidates:
        note = notes_by_type.get(candidate.block_type)
        if candidate.block_type == BlockType.HERO and candidate.frequency_ratio == 0.0:
            warnings.append("block_sequence: no hero was observed in the cluster's data; a hero was added as the mandatory first block")
        if candidate.block_type == BlockType.CONTACT and candidate.frequency_ratio == 0.0:
            warnings.append("block_sequence: no map or service-area block was observed; the mandatory contact block was added at the end")
        heading: Optional[str] = None
        if candidate.block_type != BlockType.HERO:
            proposed_heading = note.default_heading_he if note else None
            heading = clean_free_text(proposed_heading, known_names, MAX_HEADING_CHARS) if proposed_heading else None
            if heading is not None and "{" in heading:  # a section heading is fixed text: no placeholder (a phone number became one)
                heading = None
            if heading is None:
                if proposed_heading:
                    warnings.append(f"block_sequence.{candidate.block_type.value}.default_heading_he: '{proposed_heading[:40]}' replaced by the default heading")
                heading = DEFAULT_HEADINGS_HE[candidate.block_type]
        copy_angle = ""
        if note and note.copy_angle_he:
            copy_angle = clean_free_text(note.copy_angle_he, known_names, MAX_COPY_ANGLE_CHARS) or ""
            if not copy_angle:
                warnings.append(f"block_sequence.{candidate.block_type.value}.copy_angle_he dropped (too long or contact details)")
        block_items.append(
            BlockItem(
                type=candidate.block_type,
                variant=candidate.variant,
                frequency_ratio=candidate.frequency_ratio,
                default_heading_he=heading,
                copy_angle_he=copy_angle,
            )
        )
    return block_items


def extract_domain_keywords(facts: ClusterFacts) -> list[str]:
    """Hebrew words only (no English widget labels, numbers or placeholders) that are not UI vocabulary."""
    keywords = [
        entry.text for entry in facts.shared_hebrew_terms if HEBREW_WORD_PATTERN.match(entry.text) and entry.text not in UI_STOP_WORDS
    ]
    return keywords[:MAX_DOMAIN_KEYWORDS]


def build_cluster_blueprints(
    cluster_facts_list: list[ClusterFacts], synthesis: VerticalSynthesisResponse, known_names: Collection[str] = ()
) -> list[ClusterBlueprint]:
    """Facts (structure) + synthesis (copy and colors), validated. A cluster the model skipped gets no blueprint (partial
    result); duplicated slugs are made unique so that a generator can use them as keys."""
    synthesis_by_cluster_index = {item.cluster_index: item for item in synthesis.clusters}
    blueprints: list[ClusterBlueprint] = []
    used_slugs: set[str] = set()
    for facts in cluster_facts_list:
        cluster_synthesis: Optional[ClusterSynthesis] = synthesis_by_cluster_index.get(facts.cluster_index)
        if cluster_synthesis is None:
            continue
        warnings: list[str] = []
        slug = cluster_synthesis.archetype_slug
        unique_slug, suffix_number = slug, 2
        while unique_slug in used_slugs:
            unique_slug, suffix_number = f"{slug}_{suffix_number}", suffix_number + 1
        used_slugs.add(unique_slug)

        primary_action = derive_primary_action(facts)
        badges = fill_with_defaults(
            clean_templates(cluster_synthesis.badge_templates_he, known_names, MAX_BADGE_CHARS, BADGE_PLACEHOLDERS, "copywriting_templates.badge_templates_he", warnings),
            DEFAULT_BADGES_HE, 1, 4, "copywriting_templates.badge_templates_he", warnings,
        )
        headlines = fill_with_defaults(
            clean_templates(cluster_synthesis.headline_templates_he, known_names, MAX_HEADLINE_CHARS, HEADLINE_PLACEHOLDERS, "copywriting_templates.headline_templates_he", warnings),
            DEFAULT_HEADLINES_HE, 3, 4, "copywriting_templates.headline_templates_he", warnings,
        )
        subheadlines = fill_with_defaults(
            clean_templates(cluster_synthesis.subheadline_templates_he, known_names, MAX_SUBHEADLINE_CHARS, SUBHEADLINE_PLACEHOLDERS, "copywriting_templates.subheadline_templates_he", warnings),
            DEFAULT_SUBHEADLINES_HE, 2, 3, "copywriting_templates.subheadline_templates_he", warnings,
        )
        rationale = clean_free_text(cluster_synthesis.empirical_rationale_he, known_names, 10_000) or ""
        blueprints.append(
            ClusterBlueprint(
                cluster_index=facts.cluster_index,
                archetype_slug=unique_slug,
                archetype_title_he=clean_free_text(cluster_synthesis.archetype_title_he, known_names, 80) or unique_slug,
                member_domains=facts.member_domains,
                theme_preset=build_theme_preset(facts, cluster_synthesis.theme, warnings),
                features_preset=derive_features_preset(facts, primary_action),
                cta_preset=CtaPreset(
                    primaryAction=primary_action,
                    primaryLabelTemplates=clean_cta_labels(cluster_synthesis.cta_label_templates_he, known_names, primary_action, warnings),
                ),
                block_sequence=build_block_sequence(
                    derive_block_candidates(facts), {note.block_type: note for note in cluster_synthesis.block_notes}, known_names, warnings
                ),
                copywriting_templates=CopywritingTemplates(
                    value_proposition_framing=facts.value_proposition_framing,
                    badge_templates_he=badges,
                    headline_templates_he=headlines,
                    subheadline_templates_he=subheadlines,
                    domain_keywords_he=extract_domain_keywords(facts),
                    empirical_rationale_he=shorten_at_sentence_end(rationale, MAX_RATIONALE_CHARS),
                ),
                synthesis_warnings=warnings,
            )
        )
    return blueprints
