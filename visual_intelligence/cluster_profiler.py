"""Hebrew labels and summaries for the discovered design-and-UX archetypes (rule based, derived from cluster statistics)."""

from dataclasses import dataclass
from typing import Hashable, Mapping, Sequence

from visual_intelligence.domain_models import (
    ClickFriction,
    CtaButtonPlacement,
    ImageryAuthenticity,
    InteractiveWidgetType,
    LayoutPattern,
    PricingTransparency,
    SectionType,
    ValuePropositionFraming,
    WhitespaceDensity,
)
from visual_intelligence.performance_analyzer import ClusterInsights, ClusterMember, rank_top_performing_members

FRAMING_HEBREW = {
    ValuePropositionFraming.URGENCY_SPEED: "דחיפות ומהירות",
    ValuePropositionFraming.LUXURY_CRAFTSMANSHIP: "יוקרה ואומנות",
    ValuePropositionFraming.PERSONAL_TRUST: "אמון אישי",
    ValuePropositionFraming.PRICE_VALUE: "מחיר והזדמנות",
    ValuePropositionFraming.EXPERTISE_CERTIFICATION: "מומחיות והסמכה",
    ValuePropositionFraming.OTHER: "מסר כללי",
}
PLACEMENT_HEBREW = {
    CtaButtonPlacement.HERO_CENTER: "כפתור מרכזי בהירו",
    CtaButtonPlacement.STICKY_BOTTOM_BAR: "סרגל פעולה תחתון קבוע",
    CtaButtonPlacement.FLOATING_CORNER: "כפתורים צפים בפינה",
    CtaButtonPlacement.HEADER: "כפתור בכותרת העליונה",
    CtaButtonPlacement.IN_SECTION: "כפתורים בתוך הסקציות",
}
WHITESPACE_HEBREW = {
    WhitespaceDensity.SPACIOUS: "מרווח",
    WhitespaceDensity.BALANCED: "מאוזן",
    WhitespaceDensity.CLUTTERED: "עמוס",
}
IMAGERY_HEBREW = {
    ImageryAuthenticity.REAL_FIELD_WORK: "תמונות עבודה אמיתיות",
    ImageryAuthenticity.OWNER_PORTRAIT: "דיוקן בעל העסק",
    ImageryAuthenticity.GENERIC_STOCK: "תמונות סטוק גנריות",
    ImageryAuthenticity.PRODUCT_SHOTS: "צילומי מוצרים",
    ImageryAuthenticity.MINIMAL_OR_NONE: "כמעט ללא תמונות",
}
PRICING_HEBREW = {
    PricingTransparency.TRANSPARENT_PRICES: "מחירים שקופים",
    PricingTransparency.STARTING_FROM_PRICES: "מחירים 'החל מ-'",
    PricingTransparency.HIDDEN_QUOTE_ONLY: "הצעת מחיר בלבד",
}
SECTION_HEBREW = {
    SectionType.HERO: "הירו",
    SectionType.TRUST_BAR: "פס אמון",
    SectionType.SERVICES: "שירותים",
    SectionType.PRICING: "מחירון",
    SectionType.GALLERY: "גלריית עבודות",
    SectionType.BEFORE_AFTER: "לפני/אחרי",
    SectionType.REVIEWS: "המלצות",
    SectionType.ABOUT: "אודות",
    SectionType.TEAM: "צוות",
    SectionType.FAQ: "שאלות נפוצות",
    SectionType.SERVICE_AREAS: "אזורי שירות",
    SectionType.CONTACT_FORM: "טופס יצירת קשר",
    SectionType.MAP: "מפה",
    SectionType.BOOKING: "הזמנת תור",
    SectionType.CTA_BANNER: "באנר קריאה לפעולה",
    SectionType.BLOG: "בלוג",
    SectionType.FOOTER: "כותרת תחתונה",
    SectionType.OTHER: "אחר",
}
WIDGET_HEBREW = {
    InteractiveWidgetType.BOOKING_CALENDAR: "יומן הזמנות",
    InteractiveWidgetType.PRICE_CALCULATOR: "מחשבון מחיר",
    InteractiveWidgetType.BEFORE_AFTER_SLIDER: "סליידר לפני/אחרי",
    InteractiveWidgetType.QUOTE_FORM: "טופס הצעת מחיר",
    InteractiveWidgetType.CHAT_WIDGET: "צ'אט",
    InteractiveWidgetType.GALLERY_LIGHTBOX: "גלריה מוגדלת",
    InteractiveWidgetType.EMBEDDED_MAP: "מפה מוטמעת",
    InteractiveWidgetType.VIDEO_PLAYER: "וידאו",
}
CLICK_FRICTION_HEBREW = {ClickFriction.LOW: "נמוך", ClickFriction.MEDIUM: "בינוני", ClickFriction.HIGH: "גבוה"}
LAYOUT_PATTERN_HEBREW = {
    LayoutPattern.CARDS_GRID: "רשת כרטיסים",
    LayoutPattern.VERTICAL_LIST: "רשימה אנכית",
    LayoutPattern.CAROUSEL: "קרוסלה",
    LayoutPattern.ACCORDION: "אקורדיון",
    LayoutPattern.FULL_WIDTH_BANNER: "באנר ברוחב מלא",
    LayoutPattern.SPLIT_IMAGE_TEXT: "תמונה וטקסט בפיצול",
    LayoutPattern.OTHER: "אחר",
}

MAX_BUSINESS_NAME_LENGTH_CHARS = 40


@dataclass
class ClusterProfile:
    cluster_index: int
    hebrew_label: str
    hebrew_summary: str
    member_domains: list[str]
    top_performing_member_domains: list[str]
    insights: ClusterInsights


def dominant_key(distribution: Mapping[Hashable, float]):
    return next(iter(distribution), None)


def format_percent(share: float) -> str:
    return f"{round(share * 100)}%"


def shorten_business_name(business_name: str) -> str:
    stripped_name = business_name.split("|")[0].strip()
    return stripped_name if len(stripped_name) <= MAX_BUSINESS_NAME_LENGTH_CHARS else stripped_name[:MAX_BUSINESS_NAME_LENGTH_CHARS].rstrip() + "…"


def describe_visual_style_hebrew(insights: ClusterInsights) -> str:
    brightness_text = "כהה" if insights.share_dark_mode >= 0.5 else "בהיר"
    whitespace = dominant_key(insights.whitespace_distribution)
    whitespace_text = WHITESPACE_HEBREW.get(whitespace, "מאוזן")
    return f"עיצוב {brightness_text} ו{whitespace_text}"


def generate_hebrew_cluster_label(insights: ClusterInsights) -> str:
    framing = dominant_key(insights.framing_distribution)
    primary_placement = dominant_key(insights.primary_cta_placement_distribution)
    label_parts = [
        FRAMING_HEBREW.get(framing, "מסר כללי"),
        PLACEMENT_HEBREW.get(primary_placement, "ללא כפתור בולט"),
        describe_visual_style_hebrew(insights),
    ]
    return " · ".join(label_parts)


def generate_hebrew_cluster_summary(insights: ClusterInsights, top_members: Sequence[ClusterMember], share_of_category: float) -> str:
    framing = dominant_key(insights.framing_distribution)
    primary_placement = dominant_key(insights.primary_cta_placement_distribution)
    imagery = dominant_key(insights.imagery_distribution)
    pricing = dominant_key(insights.pricing_distribution)
    sentences = [
        f"קבוצה של {insights.member_count} אתרים ({format_percent(share_of_category)} מהקטגוריה).",
        f"המסר הדומיננטי: {FRAMING_HEBREW.get(framing, 'כללי')} ({format_percent(insights.framing_distribution.get(framing, 0.0))} מהאתרים, משוקלל לפי ביצועים).",
        f"הכפתור הבולט ביותר ממוקם כ{PLACEMENT_HEBREW.get(primary_placement, 'לא ברור')}.",
        f"{describe_visual_style_hebrew(insights)}; תמונות: {IMAGERY_HEBREW.get(imagery, 'לא ידוע')}.",
        f"שקיפות מחירים: {PRICING_HEBREW.get(pricing, 'לא ידועה')}.",
        f"ציון אסתטיקה משוקלל {insights.weighted_aesthetics_score_1_to_10:.1f}/10; קריאות במובייל {insights.weighted_mobile_readability_score_1_to_10:.1f}/10.",
    ]
    if top_members:
        sentences.append(
            "האתרים המובילים בקבוצה: "
            + "; ".join(
                f"{shorten_business_name(member.business_target.business_name)} ("
                + (
                    f"דירוג {member.business_target.rating}, {member.business_target.review_count} ביקורות"
                    if member.business_target.has_known_google_rating
                    else "ללא דירוג גוגל"
                )
                + ")"
                for member in top_members
            )
            + "."
        )
    return " ".join(sentences)


def ensure_unique_labels(cluster_profiles: list[ClusterProfile]) -> None:
    """Two archetypes can share the same dominant traits; distinguish them so the board stays readable."""
    hebrew_suffix_letters = "אבגדהוזחטי"
    occurrences_seen: dict[str, int] = {}
    label_totals: dict[str, int] = {}
    for profile in cluster_profiles:
        label_totals[profile.hebrew_label] = label_totals.get(profile.hebrew_label, 0) + 1
    for profile in cluster_profiles:
        if label_totals[profile.hebrew_label] > 1:
            occurrence_number = occurrences_seen.get(profile.hebrew_label, 0)
            occurrences_seen[profile.hebrew_label] = occurrence_number + 1
            profile.hebrew_label = f"{profile.hebrew_label} (וריאנט {hebrew_suffix_letters[occurrence_number % len(hebrew_suffix_letters)]})"


def build_cluster_profiles(
    members_by_cluster_index: Mapping[int, Sequence[ClusterMember]],
    aggregate_insights_function,
) -> list[ClusterProfile]:
    total_member_count = sum(len(members) for members in members_by_cluster_index.values())
    cluster_profiles: list[ClusterProfile] = []
    for cluster_index in sorted(members_by_cluster_index):
        members = members_by_cluster_index[cluster_index]
        insights = aggregate_insights_function(members)
        top_members = rank_top_performing_members(members)
        cluster_profiles.append(
            ClusterProfile(
                cluster_index=cluster_index,
                hebrew_label=generate_hebrew_cluster_label(insights),
                hebrew_summary=generate_hebrew_cluster_summary(insights, top_members, len(members) / max(1, total_member_count)),
                member_domains=[member.business_target.normalized_domain for member in members],
                top_performing_member_domains=[member.business_target.normalized_domain for member in top_members],
                insights=insights,
            )
        )
    ensure_unique_labels(cluster_profiles)
    return cluster_profiles
