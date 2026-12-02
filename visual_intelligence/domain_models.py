"""Domain models: enums, scraper-side input models, the Gemini response schema, and the cached per-site result."""

import json
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError


# ---------------------------------------------------------------------------
# Enums (one term per concept across the whole project)
# ---------------------------------------------------------------------------


class AnalysisStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class PipelineErrorCode(str, Enum):
    MISSING_TARGETS_FILE_ERROR = "MISSING_TARGETS_FILE_ERROR"
    MISSING_SCREENSHOT_ERROR = "MISSING_SCREENSHOT_ERROR"
    MISSING_API_KEY_ERROR = "MISSING_API_KEY_ERROR"
    VLM_RATE_LIMIT_ERROR = "VLM_RATE_LIMIT_ERROR"
    VLM_MODEL_UNAVAILABLE_ERROR = "VLM_MODEL_UNAVAILABLE_ERROR"  # 404, retired model, or no free-tier quota (limit: 0)
    VLM_AUTHENTICATION_ERROR = "VLM_AUTHENTICATION_ERROR"  # 401 / 403, invalid or unauthorized API key
    VLM_TIMEOUT_ERROR = "VLM_TIMEOUT_ERROR"  # the HTTP call exceeded API_HTTP_TIMEOUT_SECONDS
    VLM_REQUEST_ERROR = "VLM_REQUEST_ERROR"
    SCHEMA_VALIDATION_ERROR = "SCHEMA_VALIDATION_ERROR"
    CLUSTERING_INSUFFICIENT_DATA_ERROR = "CLUSTERING_INSUFFICIENT_DATA_ERROR"


class PipelineError(Exception):
    """Every expected failure carries a semantic error code instead of a generic message."""

    def __init__(self, error_code: PipelineErrorCode, message: str) -> None:
        super().__init__(f"{error_code.value}: {message}")
        self.error_code = error_code
        self.message = message


class VerticalCategory(str, Enum):
    EMERGENCY = "emergency"
    APPOINTMENTS = "appointments"
    PORTFOLIO = "portfolio"


class SectionType(str, Enum):
    HERO = "HERO"
    TRUST_BAR = "TRUST_BAR"
    SERVICES = "SERVICES"
    PRICING = "PRICING"
    GALLERY = "GALLERY"
    BEFORE_AFTER = "BEFORE_AFTER"
    REVIEWS = "REVIEWS"
    ABOUT = "ABOUT"
    TEAM = "TEAM"
    FAQ = "FAQ"
    SERVICE_AREAS = "SERVICE_AREAS"
    CONTACT_FORM = "CONTACT_FORM"
    MAP = "MAP"
    BOOKING = "BOOKING"
    CTA_BANNER = "CTA_BANNER"
    BLOG = "BLOG"
    FOOTER = "FOOTER"
    OTHER = "OTHER"


class LayoutPattern(str, Enum):
    CARDS_GRID = "cards_grid"
    VERTICAL_LIST = "vertical_list"
    CAROUSEL = "carousel"
    ACCORDION = "accordion"
    FULL_WIDTH_BANNER = "full_width_banner"
    SPLIT_IMAGE_TEXT = "split_image_text"
    OTHER = "other"


class CtaButtonPlacement(str, Enum):
    HERO_CENTER = "HERO_CENTER"
    STICKY_BOTTOM_BAR = "STICKY_BOTTOM_BAR"
    FLOATING_CORNER = "FLOATING_CORNER"
    HEADER = "HEADER"
    IN_SECTION = "IN_SECTION"


class ClickFriction(str, Enum):
    LOW = "LOW"  # one tap: call / WhatsApp / book
    MEDIUM = "MEDIUM"  # short form or an extra step
    HIGH = "HIGH"  # long form, hidden or ambiguous action


class WhitespaceDensity(str, Enum):
    SPACIOUS = "SPACIOUS"
    BALANCED = "BALANCED"
    CLUTTERED = "CLUTTERED"


class ImageryAuthenticity(str, Enum):
    REAL_FIELD_WORK = "REAL_FIELD_WORK"
    OWNER_PORTRAIT = "OWNER_PORTRAIT"
    GENERIC_STOCK = "GENERIC_STOCK"
    PRODUCT_SHOTS = "PRODUCT_SHOTS"
    MINIMAL_OR_NONE = "MINIMAL_OR_NONE"


class ValuePropositionFraming(str, Enum):
    URGENCY_SPEED = "URGENCY_SPEED"
    LUXURY_CRAFTSMANSHIP = "LUXURY_CRAFTSMANSHIP"
    PERSONAL_TRUST = "PERSONAL_TRUST"
    PRICE_VALUE = "PRICE_VALUE"
    EXPERTISE_CERTIFICATION = "EXPERTISE_CERTIFICATION"
    OTHER = "OTHER"


class PricingTransparency(str, Enum):
    TRANSPARENT_PRICES = "TRANSPARENT_PRICES"
    STARTING_FROM_PRICES = "STARTING_FROM_PRICES"
    HIDDEN_QUOTE_ONLY = "HIDDEN_QUOTE_ONLY"


class InteractiveWidgetType(str, Enum):
    BOOKING_CALENDAR = "BOOKING_CALENDAR"
    PRICE_CALCULATOR = "PRICE_CALCULATOR"
    BEFORE_AFTER_SLIDER = "BEFORE_AFTER_SLIDER"
    QUOTE_FORM = "QUOTE_FORM"
    CHAT_WIDGET = "CHAT_WIDGET"
    GALLERY_LIGHTBOX = "GALLERY_LIGHTBOX"
    EMBEDDED_MAP = "EMBEDDED_MAP"
    VIDEO_PLAYER = "VIDEO_PLAYER"


# ---------------------------------------------------------------------------
# Score type: validated and clamped to 1..10 without changing the JSON schema sent to Gemini
# ---------------------------------------------------------------------------


def clamp_score_to_one_through_ten(raw_score: Any) -> int:
    if isinstance(raw_score, bool):
        raise ValueError("a score must be a number, not a boolean")
    try:
        numeric_score = float(raw_score)
    except (TypeError, ValueError) as conversion_error:
        raise ValueError("a score must be numeric") from conversion_error
    return int(round(min(10.0, max(1.0, numeric_score))))


ScoreOneToTen = Annotated[int, BeforeValidator(clamp_score_to_one_through_ten)]


# ---------------------------------------------------------------------------
# Scraper-side inputs (read from ../output/)
# ---------------------------------------------------------------------------


class BusinessTarget(BaseModel):
    """One benchmarked business. Accepts the scraper's camelCase JSON as well as snake_case."""

    model_config = ConfigDict(populate_by_name=True)

    place_id: Optional[str] = Field(default=None, alias="placeId")
    business_name: str = Field(alias="businessName")
    vertical_category: VerticalCategory = Field(alias="category")
    sub_niche: Optional[str] = Field(default=None, alias="subNiche")
    website_uri: str = Field(alias="websiteUri")
    normalized_domain: str = Field(alias="normalizedDomain")
    rating: float
    review_count: int = Field(alias="userRatingCount")
    formatted_address: Optional[str] = Field(default=None, alias="formattedAddress")
    # False for folders that are in neither targets.json nor carry a target block in analysis.json: such sites get a
    # neutral performance weight instead of being dropped.
    has_known_google_rating: bool = True


class SiteAssets(BaseModel):
    """Absolute paths of the scraper artifacts of one site; a path is None when the file does not exist."""

    site_directory: Path
    mobile_fold_path: Optional[Path] = None
    mobile_full_path: Optional[Path] = None
    desktop_fold_path: Optional[Path] = None
    analysis_json_path: Optional[Path] = None

    @property
    def missing_screenshot_names(self) -> list[str]:
        missing_names: list[str] = []
        if self.mobile_fold_path is None:
            missing_names.append("mobile_fold.png")
        if self.mobile_full_path is None:
            missing_names.append("mobile_full.png")
        if self.desktop_fold_path is None:
            missing_names.append("desktop_fold.png")
        return missing_names


class ScrapedCtaButton(BaseModel):
    button_text: str
    cta_kind: str = "Generic"
    background_color: Optional[str] = None
    is_above_the_fold: bool = False


class ScrapedSiteContext(BaseModel):
    """The text/DOM metadata the scraper already extracted. Passed to the VLM as hints, never as ground truth."""

    page_title: Optional[str] = None
    h1_text: Optional[str] = None
    h2_texts: list[str] = Field(default_factory=list)
    scraped_cta_buttons: list[ScrapedCtaButton] = Field(default_factory=list)
    floating_element_descriptions: list[str] = Field(default_factory=list)
    scraped_section_types: list[str] = Field(default_factory=list)
    cms_platform: Optional[str] = None
    accessibility_widgets: list[str] = Field(default_factory=list)
    booking_systems: list[str] = Field(default_factory=list)
    has_visible_pricing_heuristic: bool = False
    has_faq_heuristic: bool = False
    form_field_placeholders: list[str] = Field(default_factory=list)
    page_height_px: Optional[int] = None

    @classmethod
    def from_analysis_json(cls, analysis_json: dict[str, Any]) -> "ScrapedSiteContext":
        """Tolerant reader for the scraper's analysis.json (camelCase, optional parts)."""
        seo_section = analysis_json.get("seo") or {}
        features_section = analysis_json.get("features") or {}
        h1_section = seo_section.get("h1") or {}
        form_placeholders: list[str] = []
        for form_entry in features_section.get("forms") or []:
            form_placeholders.extend(str(placeholder) for placeholder in (form_entry.get("placeholders") or [])[:4])
        scraped_buttons = [
            ScrapedCtaButton(
                button_text=str(cta_entry.get("text", "")),
                cta_kind=str(cta_entry.get("ctaKind", "Generic")),
                background_color=cta_entry.get("backgroundColor"),
                is_above_the_fold=bool(cta_entry.get("isAboveTheFold", False)),
            )
            for cta_entry in (analysis_json.get("callsToAction") or [])[:12]
        ]
        return cls(
            page_title=seo_section.get("title"),
            h1_text=h1_section.get("text") if isinstance(h1_section, dict) else None,
            h2_texts=[str(text) for text in (seo_section.get("h2Texts") or [])[:8]],
            scraped_cta_buttons=scraped_buttons,
            floating_element_descriptions=[
                str(entry.get("description", ""))[:60] for entry in (analysis_json.get("floatingElements") or [])[:6]
            ],
            scraped_section_types=[str(entry.get("sectionType", "")) for entry in (analysis_json.get("sections") or [])],
            cms_platform=features_section.get("cmsPlatform"),
            accessibility_widgets=[str(name) for name in (features_section.get("accessibilityWidgets") or [])],
            booking_systems=[str(name) for name in (features_section.get("bookingSystems") or [])],
            has_visible_pricing_heuristic=bool(features_section.get("hasVisiblePricing", False)),
            has_faq_heuristic=bool(features_section.get("hasFaq", False)),
            form_field_placeholders=form_placeholders[:8],
            page_height_px=analysis_json.get("pageHeightPx"),
        )


class SiteInputBundle(BaseModel):
    business_target: BusinessTarget
    site_assets: SiteAssets
    scraped_context: Optional[ScrapedSiteContext] = None


# ---------------------------------------------------------------------------
# Gemini response schema (no dict fields: Gemini's response_schema does not support them)
# ---------------------------------------------------------------------------


class CtaButtonObservation(BaseModel):
    button_copy_hebrew: str = Field(description="The exact Hebrew text on the button")
    button_color_description: str = Field(description="Button and text colors, e.g. 'yellow button, black text'")
    contrast_prominence_score_1_to_10: ScoreOneToTen
    placement: CtaButtonPlacement
    click_friction: ClickFriction
    is_above_the_fold_on_mobile: bool


class VisualDesignAssessment(BaseModel):
    color_palette_description: str
    is_dark_mode: bool
    color_harmony_score_1_to_10: ScoreOneToTen
    typography_hierarchy_score_1_to_10: ScoreOneToTen
    whitespace_density: WhitespaceDensity
    imagery_authenticity: ImageryAuthenticity
    aesthetics_score_1_to_10: ScoreOneToTen


class MessagingAssessment(BaseModel):
    h1_text: str = Field(description="The visible H1/headline text, in Hebrew as shown")
    h1_clarity_score_1_to_10: ScoreOneToTen
    value_proposition_framing: ValuePropositionFraming
    pricing_transparency: PricingTransparency
    trust_signals: list[str] = Field(description="Short Hebrew phrases such as '24/7', 'אחריות', 'דירוג גוגל 5.0'")


class UserExperienceAssessment(BaseModel):
    is_truly_responsive: bool = Field(description="Desktop layout adapts sensibly to mobile (not just shrunk)")
    mobile_readability_score_1_to_10: ScoreOneToTen
    navigation_ergonomics_score_1_to_10: ScoreOneToTen
    layout_bugs: list[str] = Field(description="Visible layout/UI bugs; empty when none")
    desktop_to_mobile_delta_summary: str


class SectionFlowItem(BaseModel):
    section_type: SectionType
    layout_pattern: LayoutPattern


class HolisticAnalysisResponse(BaseModel):
    visual_design: VisualDesignAssessment
    cta_buttons: list[CtaButtonObservation]
    has_accessibility_cta_overlap: bool = Field(
        description="An accessibility/chat button overlaps a phone/WhatsApp/booking button on mobile"
    )
    messaging: MessagingAssessment
    user_experience: UserExperienceAssessment
    section_flow_items: list[SectionFlowItem] = Field(description="Top-to-bottom order of the page blocks")
    interactive_widgets: list[InteractiveWidgetType]
    has_booking_widget: bool
    has_visible_pricing: bool
    analyst_notes: Optional[str] = None


def parse_holistic_response(raw_response_json: str) -> HolisticAnalysisResponse:
    """Validate a raw JSON string from the VLM; schema problems become SCHEMA_VALIDATION_ERROR."""
    try:
        return HolisticAnalysisResponse.model_validate(json.loads(raw_response_json))
    except (json.JSONDecodeError, ValidationError) as validation_error:
        raise PipelineError(
            PipelineErrorCode.SCHEMA_VALIDATION_ERROR,
            f"the model response does not match HolisticAnalysisResponse: {str(validation_error)[:400]}",
        ) from validation_error


# ---------------------------------------------------------------------------
# Request payload and cached result
# ---------------------------------------------------------------------------


class ImagePart(BaseModel):
    label: str
    mime_type: str = "image/png"
    image_bytes: bytes


class HolisticAnalysisRequestPayload(BaseModel):
    business_target: BusinessTarget
    prompt_text: str
    image_parts: list[ImagePart]


class CachedSiteAnalysis(BaseModel):
    """What is persisted per site under results/<vertical_category>/<normalized_domain>.analysis.json."""

    business_target: BusinessTarget
    analysis_status: AnalysisStatus
    analyzed_on_iso_date: str  # YYYY-MM-DD
    prompt_version: str
    model_name: str
    error_code: Optional[PipelineErrorCode] = None
    error_message: Optional[str] = None
    holistic_analysis: Optional[HolisticAnalysisResponse] = None
