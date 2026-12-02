"""Synthetic scraper output and a deterministic mock vision client (no network, no Gemini)."""

import json
import re
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw

from visual_intelligence.domain_models import (
    ClickFriction,
    CtaButtonObservation,
    CtaButtonPlacement,
    HolisticAnalysisRequestPayload,
    HolisticAnalysisResponse,
    ImageryAuthenticity,
    InteractiveWidgetType,
    LayoutPattern,
    MessagingAssessment,
    PipelineError,
    PipelineErrorCode,
    PricingTransparency,
    SectionFlowItem,
    SectionType,
    UserExperienceAssessment,
    ValuePropositionFraming,
    VisualDesignAssessment,
    WhitespaceDensity,
)

DARK_ARCHETYPE_PREFIX = "dark"
LIGHT_ARCHETYPE_PREFIX = "light"


def build_mock_holistic_response(is_dark_archetype: bool, variation_number: int = 0) -> HolisticAnalysisResponse:
    """Two clearly different archetypes so that clustering has real structure to find."""
    if is_dark_archetype:
        return HolisticAnalysisResponse(
            visual_design=VisualDesignAssessment(
                color_palette_description="black and gold",
                is_dark_mode=True,
                color_harmony_score_1_to_10=8,
                typography_hierarchy_score_1_to_10=8,
                whitespace_density=WhitespaceDensity.SPACIOUS,
                imagery_authenticity=ImageryAuthenticity.OWNER_PORTRAIT,
                aesthetics_score_1_to_10=8 + variation_number % 2,
            ),
            cta_buttons=[
                CtaButtonObservation(
                    button_copy_hebrew="קביעת תור",
                    button_color_description="gold button, black text",
                    contrast_prominence_score_1_to_10=9,
                    placement=CtaButtonPlacement.HERO_CENTER,
                    click_friction=ClickFriction.LOW,
                    is_above_the_fold_on_mobile=True,
                )
            ],
            has_accessibility_cta_overlap=False,
            messaging=MessagingAssessment(
                h1_text="חוויית טיפוח ברמה אחרת",
                h1_clarity_score_1_to_10=7,
                value_proposition_framing=ValuePropositionFraming.LUXURY_CRAFTSMANSHIP,
                pricing_transparency=PricingTransparency.TRANSPARENT_PRICES,
                trust_signals=["דירוג גוגל 5.0", "מאז 2015"],
            ),
            user_experience=UserExperienceAssessment(
                is_truly_responsive=True,
                mobile_readability_score_1_to_10=8,
                navigation_ergonomics_score_1_to_10=7,
                layout_bugs=[],
                desktop_to_mobile_delta_summary="the hero is rebuilt as a single column",
            ),
            section_flow_items=[
                SectionFlowItem(section_type=SectionType.HERO, layout_pattern=LayoutPattern.FULL_WIDTH_BANNER),
                SectionFlowItem(section_type=SectionType.SERVICES, layout_pattern=LayoutPattern.CARDS_GRID),
                SectionFlowItem(section_type=SectionType.PRICING, layout_pattern=LayoutPattern.VERTICAL_LIST),
                SectionFlowItem(section_type=SectionType.GALLERY, layout_pattern=LayoutPattern.CAROUSEL),
                SectionFlowItem(section_type=SectionType.REVIEWS, layout_pattern=LayoutPattern.CAROUSEL),
                SectionFlowItem(section_type=SectionType.BOOKING, layout_pattern=LayoutPattern.SPLIT_IMAGE_TEXT),
                SectionFlowItem(section_type=SectionType.FOOTER, layout_pattern=LayoutPattern.OTHER),
            ],
            interactive_widgets=[InteractiveWidgetType.BOOKING_CALENDAR],
            has_booking_widget=True,
            has_visible_pricing=True,
        )
    return HolisticAnalysisResponse(
        visual_design=VisualDesignAssessment(
            color_palette_description="white and orange",
            is_dark_mode=False,
            color_harmony_score_1_to_10=6,
            typography_hierarchy_score_1_to_10=6,
            whitespace_density=WhitespaceDensity.BALANCED,
            imagery_authenticity=ImageryAuthenticity.GENERIC_STOCK,
            aesthetics_score_1_to_10=5 + variation_number % 2,
        ),
        cta_buttons=[
            CtaButtonObservation(
                button_copy_hebrew="התקשרו עכשיו",
                button_color_description="green button, white text",
                contrast_prominence_score_1_to_10=9,
                placement=CtaButtonPlacement.STICKY_BOTTOM_BAR,
                click_friction=ClickFriction.LOW,
                is_above_the_fold_on_mobile=True,
            ),
            CtaButtonObservation(
                button_copy_hebrew="וואטסאפ",
                button_color_description="green circle",
                contrast_prominence_score_1_to_10=7,
                placement=CtaButtonPlacement.FLOATING_CORNER,
                click_friction=ClickFriction.LOW,
                is_above_the_fold_on_mobile=True,
            ),
        ],
        has_accessibility_cta_overlap=variation_number % 3 == 0,
        messaging=MessagingAssessment(
            h1_text="מנעולן זמין 24/7 בתל אביב",
            h1_clarity_score_1_to_10=9,
            value_proposition_framing=ValuePropositionFraming.URGENCY_SPEED,
            pricing_transparency=PricingTransparency.HIDDEN_QUOTE_ONLY,
            trust_signals=["24/7", "הגעה תוך 20 דקות", "אחריות"],
        ),
        user_experience=UserExperienceAssessment(
            is_truly_responsive=variation_number % 4 != 0,
            mobile_readability_score_1_to_10=7,
            navigation_ergonomics_score_1_to_10=6,
            layout_bugs=["כפתור הנגישות מכסה את כפתור הוואטסאפ"] if variation_number % 3 == 0 else [],
            desktop_to_mobile_delta_summary="desktop columns collapse into a long list",
        ),
        section_flow_items=[
            SectionFlowItem(section_type=SectionType.HERO, layout_pattern=LayoutPattern.FULL_WIDTH_BANNER),
            SectionFlowItem(section_type=SectionType.TRUST_BAR, layout_pattern=LayoutPattern.CARDS_GRID),
            SectionFlowItem(section_type=SectionType.SERVICES, layout_pattern=LayoutPattern.CARDS_GRID),
            SectionFlowItem(section_type=SectionType.REVIEWS, layout_pattern=LayoutPattern.CAROUSEL),
            SectionFlowItem(section_type=SectionType.SERVICE_AREAS, layout_pattern=LayoutPattern.VERTICAL_LIST),
            SectionFlowItem(section_type=SectionType.CONTACT_FORM, layout_pattern=LayoutPattern.SPLIT_IMAGE_TEXT),
            SectionFlowItem(section_type=SectionType.FOOTER, layout_pattern=LayoutPattern.OTHER),
        ],
        interactive_widgets=[InteractiveWidgetType.QUOTE_FORM],
        has_booking_widget=False,
        has_visible_pricing=False,
    )


class MockVisionClient:
    """Deterministic stand-in for Gemini: the archetype follows the domain prefix ('dark…' or 'light…')."""

    model_name = "mock-vision-model"

    def __init__(self, failing_domain_errors: Optional[dict[str, PipelineError]] = None) -> None:
        self.analyzed_domains: list[str] = []
        self.received_payloads: list[HolisticAnalysisRequestPayload] = []
        self._failing_domain_errors = failing_domain_errors or {}

    @property
    def call_count(self) -> int:
        return len(self.analyzed_domains)

    def analyze(self, request_payload: HolisticAnalysisRequestPayload) -> HolisticAnalysisResponse:
        domain = request_payload.business_target.normalized_domain
        self.analyzed_domains.append(domain)
        self.received_payloads.append(request_payload)
        if domain in self._failing_domain_errors:
            raise self._failing_domain_errors[domain]
        variation_number = sum(ord(character) for character in domain) % 7
        return build_mock_holistic_response(domain.startswith(DARK_ARCHETYPE_PREFIX), variation_number)

    # --- blueprint synthesis (one call per vertical) ---------------------------------------------------------
    synthesis_prompts: list[str]
    synthesis_error: Optional[PipelineError] = None  # raised by generate_structured when set
    skipped_cluster_indexes: tuple[int, ...] = ()  # clusters the "model" forgets to answer (a PARTIAL result)

    @property
    def synthesis_call_count(self) -> int:
        return len(self.__dict__.setdefault("synthesis_prompts", []))

    def generate_structured(self, prompt_text: str, response_model, http_timeout_seconds=None):
        self.__dict__.setdefault("synthesis_prompts", []).append(prompt_text)
        if self.synthesis_error is not None:
            raise self.synthesis_error
        cluster_indexes = [int(number) for number in re.findall(r'"cluster_index":(\d+)', prompt_text)]
        return response_model.model_validate(
            {
                "clusters": [
                    {
                        "cluster_index": cluster_index,
                        "archetype_slug": "Mock Archetype!",
                        "archetype_title_he": f"ארכיטיפ {cluster_index}",
                        "theme": {
                            "primary": "#1D4ED8", "primary_text": "#FFFFFF", "background": "#FFFFFF", "surface": "#F5F7FA",
                            "text": "#111827", "muted_text": "#4B5563", "font_family": "heebo", "border_radius": "8px",
                        },
                        "block_notes": [
                            {"block_type": "hero", "default_heading_he": None, "copy_angle_he": "הבטחה ברורה ופעולה אחת"},
                            {"block_type": "services", "default_heading_he": "השירותים שלנו", "copy_angle_he": "פירוט שירותים קצר"},
                            {"block_type": "pricing", "default_heading_he": "מחירון שקוף", "copy_angle_he": "להדגיש מחירים הוגנים"},
                            {"block_type": "trust_bar", "default_heading_he": "למה לבחור בנו", "copy_angle_he": "אותות אמון"},
                            {"block_type": "reviews", "default_heading_he": "לקוחות ממליצים", "copy_angle_he": "אמון חברתי"},
                            {"block_type": "faq", "default_heading_he": "שאלות נפוצות", "copy_angle_he": "הסרת התנגדויות"},
                            {"block_type": "dynamic_form", "default_heading_he": "השאירו פרטים", "copy_angle_he": "טופס קצר"},
                            {"block_type": "contact", "default_heading_he": "יצירת קשר", "copy_angle_he": "אזורי שירות ושעות"},
                        ],
                        "cta_label_templates_he": ["לקבלת הצעת מחיר", "חייגו לייעוץ חינם", "דברו איתנו עכשיו"],
                        "badge_templates_he": ["דירוג {rating} ★ בגוגל", "מעל {years} שנות ניסיון"],
                        "headline_templates_he": ["{service} ב{city} - הגעה מהירה", "{service} מקצועי ב{city}", "הפתרון שלכם ל{service}"],
                        "subheadline_templates_he": ["צוות מנוסה ואחריות מלאה על העבודה.", "הצעת מחיר שקופה כבר בשיחה הראשונה."],
                        "empirical_rationale_he": "אתרים דומים במבנה ובמסר.",
                    }
                    for cluster_index in cluster_indexes
                    if cluster_index not in self.skipped_cluster_indexes
                ]
            }
        )


def write_synthetic_screenshot(file_path: Path, size_px: tuple[int, int], is_dark: bool, band_count: int = 6) -> None:
    background_color = (24, 24, 28) if is_dark else (250, 250, 247)
    accent_color = (212, 175, 55) if is_dark else (255, 120, 0)
    synthetic_image = Image.new("RGB", size_px, background_color)
    drawer = ImageDraw.Draw(synthetic_image)
    band_height_px = max(1, size_px[1] // (band_count * 2))
    for band_index in range(band_count):
        top_px = band_index * band_height_px * 2
        drawer.rectangle((8, top_px + 4, size_px[0] - 8, top_px + band_height_px), fill=accent_color if band_index % 2 == 0 else (120, 120, 130))
    file_path.parent.mkdir(parents=True, exist_ok=True)
    synthetic_image.save(file_path)


def build_analysis_json(domain: str, vertical_category: str, include_target_block: bool, rating: float = 4.8, review_count: int = 120) -> dict:
    analysis_json: dict = {
        "finalUrl": f"https://{domain}/",
        "seo": {"title": f"{domain} title", "h1": {"text": "כותרת ראשית", "fontSizePx": 32}, "h2Texts": ["שירותים", "צור קשר"]},
        "sections": [{"sectionType": "Hero", "headingText": "כותרת"}, {"sectionType": "Footer", "headingText": None}],
        "callsToAction": [{"text": "התקשרו עכשיו", "ctaKind": "ClickToCall", "backgroundColor": "#00aa00", "isAboveTheFold": True}],
        "floatingElements": [{"description": "וואטסאפ", "pinnedEdge": "bottom"}],
        "features": {"cmsPlatform": "WordPress", "accessibilityWidgets": ["Enable"], "bookingSystems": [], "hasVisiblePricing": False, "hasFaq": True, "forms": []},
        "pageHeightPx": 3200,
    }
    if include_target_block:
        analysis_json["target"] = {
            "placeId": f"place-{domain}",
            "businessName": f"עסק {domain}",
            "category": vertical_category,
            "subNiche": "locksmiths",
            "searchQuery": "מנעולן בתל אביב",
            "websiteUri": f"https://{domain}/",
            "normalizedDomain": domain,
            "rating": rating,
            "userRatingCount": review_count,
            "formattedAddress": "תל אביב",
        }
    return analysis_json


def write_synthetic_site(
    output_directory: Path,
    vertical_category: str,
    domain: str,
    is_dark: bool,
    include_analysis: bool = True,
    include_target_block: bool = True,
    screenshot_names: tuple[str, ...] = ("mobile_fold.png", "mobile_full.png", "desktop_fold.png"),
    rating: float = 4.8,
    review_count: int = 120,
    full_page_height_px: int = 3000,
) -> Path:
    site_directory = output_directory / vertical_category / domain
    site_directory.mkdir(parents=True, exist_ok=True)
    screenshot_sizes = {"mobile_fold.png": (390, 844), "mobile_full.png": (390, full_page_height_px), "desktop_fold.png": (1440, 900)}
    for screenshot_name in screenshot_names:
        write_synthetic_screenshot(site_directory / screenshot_name, screenshot_sizes[screenshot_name], is_dark)
    if include_analysis:
        analysis_json = build_analysis_json(domain, vertical_category, include_target_block, rating, review_count)
        (site_directory / "analysis.json").write_text(json.dumps(analysis_json, ensure_ascii=False), encoding="utf-8")
    return site_directory


def build_target_entry(vertical_category: str, domain: str, rating: float, review_count: int) -> dict:
    return {
        "placeId": f"place-{domain}",
        "businessName": f"עסק {domain}",
        "category": vertical_category,
        "subNiche": "locksmiths",
        "searchQuery": "מנעולן בתל אביב",
        "websiteUri": f"https://{domain}/",
        "normalizedDomain": domain,
        "rating": rating,
        "userRatingCount": review_count,
        "formattedAddress": "תל אביב",
    }


def build_synthetic_output_directory(output_directory: Path) -> dict[str, list[str]]:
    """A miniature scraper output with every situation the real one has:
    - sites that are in targets.json,
    - a stale folder with analysis.json that is NOT in targets.json (rating comes from analysis.json),
    - a folder in neither (no rating at all),
    - a folder with missing screenshots, and an empty folder.
    Returns the domains per situation."""
    target_entries: list[dict] = []
    in_targets_domains: list[str] = []
    for vertical_category in ("emergency", "appointments"):
        for site_number in range(1, 6):
            for archetype_prefix, is_dark in ((LIGHT_ARCHETYPE_PREFIX, False), (DARK_ARCHETYPE_PREFIX, True)):
                if vertical_category == "emergency" and archetype_prefix == DARK_ARCHETYPE_PREFIX and site_number > 3:
                    continue
                if vertical_category == "appointments" and archetype_prefix == LIGHT_ARCHETYPE_PREFIX and site_number > 3:
                    continue
                domain = f"{archetype_prefix}-{site_number}.co.il"
                rating = 4.5 + (site_number % 5) * 0.1
                review_count = 40 + site_number * 150
                write_synthetic_site(
                    output_directory, vertical_category, domain, is_dark,
                    include_target_block=False, rating=rating, review_count=review_count,
                    full_page_height_px=2500 + site_number * 700,
                )
                target_entries.append(build_target_entry(vertical_category, domain, rating, review_count))
                in_targets_domains.append(f"{vertical_category}/{domain}")

    write_synthetic_site(output_directory, "emergency", "light-stale.co.il", False, include_target_block=True, rating=4.9, review_count=900)
    write_synthetic_site(output_directory, "emergency", "dark-no-rating.co.il", True, include_analysis=False)
    write_synthetic_site(output_directory, "emergency", "broken-missing-images.co.il", False, screenshot_names=("mobile_fold.png",))
    (output_directory / "emergency" / "empty-folder.co.il").mkdir(parents=True, exist_ok=True)
    (output_directory / "emergency" / ".hidden-folder").mkdir(parents=True, exist_ok=True)
    (output_directory / "emergency" / "stray-file.txt").write_text("not a site", encoding="utf-8")
    target_entries.append(build_target_entry("emergency", "domain-without-folder.co.il", 5.0, 999))

    (output_directory / "targets.json").write_text(
        json.dumps({"generatedAt": "2026-12-02T00:00:00Z", "targetCount": len(target_entries), "targets": target_entries}, ensure_ascii=False),
        encoding="utf-8",
    )
    return {
        "in_targets": in_targets_domains,
        "stale_with_analysis": ["emergency/light-stale.co.il"],
        "no_rating_anywhere": ["emergency/dark-no-rating.co.il"],
        "missing_screenshots": ["emergency/broken-missing-images.co.il", "emergency/empty-folder.co.il"],
    }
