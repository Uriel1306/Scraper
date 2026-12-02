"""Reads the scraper's output/<vertical>/<domain>/analysis.json and slims it down to what the analysis needs: URL lists, schema
types, hrefs and CSS noise never reach the LLM."""

import re
from collections import Counter
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote

from visual_intelligence.cluster_insights.loaders.cluster_loader import read_json_object

MAX_MENU_ITEMS = 15
MAX_MENU_TEXT_CHARS = 30
MAX_H2_TEXTS = 12
MAX_CONTENT_SLUG_EXAMPLES = 6
MAX_SLUG_EXAMPLE_CHARS = 50

ECOMMERCE_SLUG_PATTERN = re.compile(r"^/?(product|products|shop|cart|checkout|my-account|account|store|מוצר|מוצרים|חנות)(/|$)", re.IGNORECASE)
LEGAL_SLUG_PATTERN = re.compile(r"privacy|terms|accessibility|cookie|תקנון|מדיניות|נגישות|הצהרת|פרטיות", re.IGNORECASE)
CONTENT_SLUG_PATTERN = re.compile(r"blog|article|post|news|guide|tips|faq|בלוג|מאמר|מדריך|טיפים|חדשות|שאלות", re.IGNORECASE)
JUNK_SLUG_PATTERN = re.compile(r"(^|/)(test\d*|sample-page|demo)(/|$)", re.IGNORECASE)


def clean_menu_texts(raw_texts: list[Any]) -> list[str]:
    """Visible menu labels only: CSS fragments, counters and over-long strings are noise."""
    menu_texts: list[str] = []
    for raw_text in raw_texts:
        text = " ".join(str(raw_text or "").split())
        if not text or len(text) > MAX_MENU_TEXT_CHARS or any(character in text for character in "{};:") or not re.search(r"[A-Za-z֐-׿]", text):
            continue
        if text not in menu_texts:
            menu_texts.append(text)
    return menu_texts[:MAX_MENU_ITEMS]


def classify_sitemap_slugs(slugs: list[Any]) -> dict[str, Any]:
    class_counter: Counter = Counter()
    content_examples: list[str] = []
    for raw_slug in slugs:
        slug = unquote(str(raw_slug or ""))
        if not slug or slug == "/":
            continue
        if JUNK_SLUG_PATTERN.search(slug):
            slug_class = "junk"
        elif ECOMMERCE_SLUG_PATTERN.search(slug):
            slug_class = "ecommerce"
        elif LEGAL_SLUG_PATTERN.search(slug):
            slug_class = "legal"
        elif CONTENT_SLUG_PATTERN.search(slug):
            slug_class = "content"
            if len(content_examples) < MAX_CONTENT_SLUG_EXAMPLES:
                content_examples.append(slug[:MAX_SLUG_EXAMPLE_CHARS])
        else:
            slug_class = "other"
        class_counter[slug_class] += 1
    return {"class_counts": dict(class_counter), "content_slug_examples": content_examples}


def slim_raw_analysis(raw: dict[str, Any]) -> dict[str, Any]:
    """Tolerant of missing parts: every absent key becomes an empty value, never an exception."""
    seo = raw.get("seo") if isinstance(raw.get("seo"), dict) else {}
    h1 = seo.get("h1") if isinstance(seo.get("h1"), dict) else {}
    above_fold = raw.get("aboveFold") if isinstance(raw.get("aboveFold"), dict) else {}
    features = raw.get("features") if isinstance(raw.get("features"), dict) else {}
    design_tokens = raw.get("designTokens") if isinstance(raw.get("designTokens"), dict) else {}
    navigation = raw.get("navigation") if isinstance(raw.get("navigation"), dict) else {}
    sitemap = raw.get("sitemap") if isinstance(raw.get("sitemap"), dict) else {}
    contacts = raw.get("contacts") if isinstance(raw.get("contacts"), dict) else {}
    page_height_px = raw.get("pageHeightPx") if isinstance(raw.get("pageHeightPx"), (int, float)) and raw.get("pageHeightPx") else None

    sections = []
    for section in raw.get("sections") or []:
        if not isinstance(section, dict) or not section.get("sectionType"):
            continue
        offset_px = section.get("topOffsetPx")
        relative_position = round(offset_px / page_height_px, 3) if page_height_px and isinstance(offset_px, (int, float)) else None
        sections.append({"type": str(section["sectionType"]), "relative_position": relative_position})

    cta_entries = [
        {"kind": str(cta.get("ctaKind") or "Generic"), "text": " ".join(str(cta.get("text") or "").split())[:40], "above_fold": bool(cta.get("isAboveTheFold"))}
        for cta in raw.get("callsToAction") or []
        if isinstance(cta, dict)
    ]
    floating_elements = [element for element in raw.get("floatingElements") or [] if isinstance(element, dict)]
    accessibility_widgets = [str(name) for name in features.get("accessibilityWidgets") or []]
    return {
        "h1_text": str(h1.get("text") or ""),
        "h2_texts": [" ".join(str(text).split())[:60] for text in (seo.get("h2Texts") or [])[:MAX_H2_TEXTS]],
        "above_fold": {
            "has_h1": bool(above_fold.get("hasH1AboveFold")),
            "has_click_to_call": bool(above_fold.get("hasClickToCallAboveFold")),
            "has_whatsapp": bool(above_fold.get("hasWhatsappAboveFold")),
            "has_lead_form": bool(above_fold.get("hasLeadFormAboveFold")),
            "has_hero_media": bool(above_fold.get("hasHeroMediaAboveFold")),
        },
        "sections": sections,
        "page_height_px": page_height_px,
        "ctas": cta_entries,
        "floating": {
            "has_whatsapp": any(element.get("isWhatsapp") for element in floating_elements),
            "has_click_to_call": any(element.get("isClickToCall") for element in floating_elements),
            "bottom_fixed_count": sum(1 for element in floating_elements if element.get("pinnedEdge") == "bottom"),
        },
        "contacts": {
            "phone_count": len(contacts.get("phoneNumbers") or []),
            "whatsapp_count": len(contacts.get("whatsappLinks") or []),
            "email_count": len(contacts.get("emailLinks") or []),
        },
        "features": {
            "cms_platform": str(features.get("cmsPlatform") or "") or None,
            "booking_systems": [str(name) for name in features.get("bookingSystems") or []],
            "accessibility_widgets": accessibility_widgets,
            "iframe_hosts": [str(host) for host in features.get("thirdPartyIframeHosts") or []],
            "gallery_image_count": features.get("galleryImageCount") if isinstance(features.get("galleryImageCount"), (int, float)) else None,
            "form_count": features.get("formCount") if isinstance(features.get("formCount"), (int, float)) else None,
            "has_visible_pricing": bool(features.get("hasVisiblePricing")),
            "has_map_embed": bool(features.get("hasMapEmbed")),
            "has_faq": bool(features.get("hasFaq")),
        },
        "design_tokens": {
            "body_background": design_tokens.get("bodyBackgroundColor"),
            "card_surface": design_tokens.get("cardSurfaceColor"),
            "primary_text": design_tokens.get("primaryTextColor"),
            "primary_cta_background": design_tokens.get("primaryCtaBackgroundColor"),
            "heading_fonts": [str(font) for font in design_tokens.get("headingFontFamilies") or []][:3],
            "body_fonts": [str(font) for font in design_tokens.get("bodyFontFamilies") or []][:3],
        },
        "menu_items": clean_menu_texts([link.get("text") for link in navigation.get("internalLinks") or [] if isinstance(link, dict)]),
        "page_categories": [str(category) for category in navigation.get("pageCategories") or []],
        "sitemap": {
            "is_available": bool(sitemap.get("isAvailable")),
            "page_count": sitemap.get("pageCount") if isinstance(sitemap.get("pageCount"), (int, float)) else None,
            **classify_sitemap_slugs(sitemap.get("slugs") or []),
        },
    }


def load_raw_site(output_directory: Path, vertical_category: str, normalized_domain: str) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """(slimmed analysis, None) or (None, reason): an absent or damaged scraper file just means 'not in the data'."""
    raw, problem = read_json_object(output_directory / vertical_category / normalized_domain / "analysis.json")
    if raw is None:
        return None, problem
    return slim_raw_analysis(raw), None
