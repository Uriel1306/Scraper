"""Synthetic clusters + a mocked Gemini client for the cluster-insights tests (no network, no CLIP, no real output)."""

import json
import re
from pathlib import Path
from typing import Any, Optional

from visual_intelligence.cluster_insights.agents.schemas import ParameterKey
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode
from visual_intelligence.tests.fixtures_factory import build_mock_holistic_response

# vertical -> sizes of cluster 0, 1, 2 ... (MIN_CLUSTER_SIZE = 3: sizes 1 and 2 are outliers)
CLUSTER_SIZES = {"emergency": [4, 3], "appointments": [3, 3, 2, 1], "portfolio": [3]}
SITE_WITHOUT_RAW_DATA = "eme0-3.co.il"
EXPECTED_REGULAR_KEYS = ["emergency/0", "emergency/1", "appointments/0", "appointments/1", "portfolio/0"]
EXPECTED_OUTLIER_KEYS = ["appointments/2", "appointments/3"]
# first run on an empty cache: 5 regular clusters + 1 outlier batch + 3 domain agents (description + comparison, one per vertical) + cross + editor
EXPECTED_FIRST_RUN_CALLS = 11


def build_raw_analysis(domain: str, page_count: int = 12) -> dict[str, Any]:
    return {
        "seo": {"h1": {"text": "כותרת ראשית", "fontSizePx": 32}, "h2Texts": ["שירותים", "איך מזמינים?", "צור קשר"], "schemaTypes": ["Organization", "WebSite"]},
        "aboveFold": {"hasH1AboveFold": True, "hasClickToCallAboveFold": True, "hasWhatsappAboveFold": False, "hasLeadFormAboveFold": False, "hasHeroMediaAboveFold": True},
        "sections": [
            {"sectionType": "Hero", "headingText": "כותרת", "topOffsetPx": 0, "heightPx": 700},
            {"sectionType": "Reviews", "headingText": "ממליצים", "topOffsetPx": 2000, "heightPx": 600},
        ],
        "callsToAction": [
            {"text": "חייגו עכשיו", "href": "tel:0501234567", "ctaKind": "ClickToCall", "isAboveTheFold": True},
            {"text": "050-1234567", "href": "tel:0501234567", "ctaKind": "ClickToCall", "isAboveTheFold": False},
        ],
        "floatingElements": [{"description": "div", "position": "fixed", "pinnedEdge": "bottom", "href": "https://wa.me/1", "isWhatsapp": True, "isClickToCall": False}],
        "contacts": {"phoneNumbers": ["0501234567"], "whatsappLinks": ["https://wa.me/1"], "emailLinks": [], "navigationLinks": []},
        "features": {
            "cmsPlatform": "WordPress", "bookingSystems": [], "thirdPartyIframeHosts": ["youtube.com"], "accessibilityWidgets": ["Enable"],
            "galleryImageCount": 20, "formCount": 1, "hasVisiblePricing": True, "hasMapEmbed": False, "hasFaq": True,
        },
        "designTokens": {"bodyBackgroundColor": "#FFFFFF", "primaryCtaBackgroundColor": "#FF6600", "primaryTextColor": "#111111", "headingFontFamilies": ["Heebo"], "bodyFontFamilies": ["Heebo"]},
        "navigation": {
            "internalLinks": [
                {"text": "ראשי", "href": "https://x/"}, {"text": "מחירון", "href": "https://x/p"},
                {"text": ".st0{fill:#FFF;}", "href": "https://x/#"}, {"text": "0", "href": "https://x/cart"},
            ],
            "pageCategories": ["מחירון"],
        },
        "sitemap": {"isAvailable": True, "pageCount": page_count, "slugs": ["/", "/about", "/blog/tips", "/product/a", "/privacy-policy", "/test"]},
        "pageHeightPx": 4000,
    }


def build_member_entry(domain: str, vertical: str, is_dark: bool, variation: int) -> dict[str, Any]:
    return {
        "normalized_domain": domain,
        "business_target": {
            "business_name": domain, "vertical_category": vertical, "sub_niche": "niche", "website_uri": f"https://{domain}/",
            "normalized_domain": domain, "rating": 4.5, "review_count": 100, "has_known_google_rating": True,
        },
        "performance_weight": 1.0 - variation * 0.01,
        "analysis_cache_file": f"../../{domain}.analysis.json",
        "holistic_analysis": build_mock_holistic_response(is_dark, variation).model_dump(mode="json"),
    }


def build_results_tree(results_directory: Path, raw_output_directory: Path, sizes: Optional[dict[str, list[int]]] = None) -> dict[str, list[str]]:
    """results/<vertical>/clusters/cluster_<n>/{facts,members,blueprint}.json + output/<vertical>/<domain>/analysis.json."""
    domains_by_cluster: dict[str, list[str]] = {}
    for vertical, cluster_sizes in (sizes or CLUSTER_SIZES).items():
        for cluster_index, size in enumerate(cluster_sizes):
            domains = [f"{vertical[:3]}{cluster_index}-{number}.co.il" for number in range(size)]
            domains_by_cluster[f"{vertical}/{cluster_index}"] = domains
            cluster_directory = results_directory / vertical / "clusters" / f"cluster_{cluster_index}"
            cluster_directory.mkdir(parents=True, exist_ok=True)
            members = [build_member_entry(domain, vertical, cluster_index % 2 == 0, number) for number, domain in enumerate(domains)]
            (cluster_directory / "members.json").write_text(
                json.dumps({"vertical_category": vertical, "cluster_index": cluster_index, "cluster_label_he": f"תווית {vertical} {cluster_index}", "member_count": size, "members": members}, ensure_ascii=False),
                encoding="utf-8",
            )
            (cluster_directory / "facts.json").write_text(
                json.dumps({"canonical_cta_copies": [{"text": "קביעת תור", "site_count": size}], "trust_signals": [{"text": "אחריות מלאה", "site_count": size}]}, ensure_ascii=False), encoding="utf-8"
            )
            (cluster_directory / "blueprint.json").write_text(
                json.dumps({"archetype_slug": f"{vertical}_{cluster_index}", "block_sequence": [{"type": "hero", "variant": "centered"}], "cta_preset": {"primaryAction": "call_now"}}), encoding="utf-8"
            )
            for domain in domains:
                if domain == SITE_WITHOUT_RAW_DATA:
                    continue  # a member whose scraper file is gone: "not in the data"
                site_directory = raw_output_directory / vertical / domain
                site_directory.mkdir(parents=True, exist_ok=True)
                (site_directory / "analysis.json").write_text(json.dumps(build_raw_analysis(domain), ensure_ascii=False), encoding="utf-8")
    return domains_by_cluster


class MockInsightsClient:
    """Deterministic stand-in for the shared Gemini client: builds a valid answer for each response model."""

    model_name = "mock-insights-model"

    def __init__(self, failing_models: tuple[str, ...] = (), error: Optional[PipelineError] = None, include_bad_claims: bool = False) -> None:
        self.calls: list[str] = []
        self.prompts: list[str] = []
        self.timeouts: list[Optional[float]] = []
        self.failing_models = failing_models
        self.error = error or PipelineError(PipelineErrorCode.VLM_REQUEST_ERROR, "mock failure")
        self.include_bad_claims = include_bad_claims

    @property
    def call_count(self) -> int:
        return len(self.calls)

    def generate_structured(self, prompt_text: str, response_model, http_timeout_seconds=None):
        self.calls.append(response_model.__name__)
        self.prompts.append(prompt_text)
        self.timeouts.append(http_timeout_seconds)
        if response_model.__name__ in self.failing_models:
            raise self.error
        return response_model.model_validate(getattr(self, f"_build_{response_model.__name__}")(prompt_text))

    @staticmethod
    def _unique(pattern: str, text: str) -> list[str]:
        return list(dict.fromkeys(re.findall(pattern, text)))

    def _build_ClusterProfile(self, prompt: str) -> dict[str, Any]:
        prefix = re.search(r'"id":"([A-Z]\d*)\.S1"', prompt).group(1)
        extra = " [[ZZ.S99]] ו-777" if self.include_bad_claims else ""
        return {
            "identity_he": "אתר שירות מקומי",
            "dna_summary_he": f"הקלאסטר בנוי סביב פעולה אחת. כיסוי נתונים: [[{prefix}.S1]].{extra}",
            "parameters": [
                {"parameter": key.value, "what_exists_he": f"מה קיים: [[{prefix}.S1]]", "why_it_works_he": "כי זה מקצר דרך", "when_to_skip_he": "כשאין צורך"}
                for key in ParameterKey
            ],
            "iron_rules_he": ["כלל ראשון", "כלל שני"],
            "data_caveats_he": ["אין טקסט גוף מלא"],
        }

    def _build_OutlierBatch(self, prompt: str) -> dict[str, Any]:
        return {
            "items": [
                {"cluster_key": key, "identity_he": "אתר חריג", "notable_traits_he": ["תכונה בולטת"], "how_it_differs_he": "שונה מהגדולים", "caveat_he": "מדגם קטן מדי"}
                for key in self._unique(r'"cluster":"([a-z]+/\d+)"', prompt)
            ]
        }

    def _build_DomainComparison(self, prompt: str) -> dict[str, Any]:
        prefix = re.search(r'"id":"([A-Z])\.S2"', prompt).group(1)
        return {
            "domain_identity_he": "תחום של שירות מקומי",
            "domain_dna_he": f"DNA משותף לכל האתרים. חציון עמודים [[{prefix}.S2]].",
            "parameters": [
                {"parameter": key.value, "common_to_all_he": f"משותף: חציון עמודים [[{prefix}.S2]]", "how_clusters_differ_he": "שונים בפרטים"}
                for key in ParameterKey
            ],
            "differences": [
                {"cluster_key": key, "distinguishing_traits_he": ["ייחוד"], "best_fit_when_he": "כשצריך"}
                for key in self._unique(r'"cluster_key":"([a-z]+/\d+)"', prompt)
            ],
            "must_have_vs_optional_he": ["חובה: Hero"],
            "iron_rules_he": ["כלל תחום"],
            "data_caveats_he": [],
        }

    def _build_CrossDomainComparison(self, prompt: str) -> dict[str, Any]:
        prefix = re.search(r'"id":"([A-Z])\.S2"', prompt).group(1)
        return {
            "rows": [
                {"parameter": key.value, "emergency_he": f"[[{prefix}.S2]]", "appointments_he": "אחר", "portfolio_he": "אחר", "why_different_he": "סיבה"}
                for key in ParameterKey
            ],
            "universal_laws": [{"law_he": "חוק אוניברסלי", "evidence_he": f"נתון [[{prefix}.S2]]", "exceptions_he": "אין"}],
            "domain_specific_laws_he": ["חוק ייחודי"],
            "data_caveats_he": [],
        }

    def _build_ChiefEditorOutput(self, prompt: str) -> dict[str, Any]:
        return {
            "narrative_he": "סיפור קצר ובהיר על שלושת העולמות.",
            "architecture_guide": [{"title_he": "חירום", "body_he": "בנו סביב חיוג."}],
            "iron_laws_he": ["חוק ברזל אחד", "חוק ברזל שני"],
            "data_caveats_he": ["מגבלה"],
        }
