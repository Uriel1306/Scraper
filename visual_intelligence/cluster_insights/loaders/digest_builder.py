"""Stage 0 (no LLM): merges cluster files with the scraper's analysis.json and computes EXACT statistics.

Every statistic gets a stable id ('A0.S12' = cluster 0 of appointments, 'E.S3' = the whole emergency vertical). The agents write the
id where a figure belongs and the code inserts the verified value, so a model can never invent or mistype a number."""

import statistics
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from visual_intelligence.cluster_insights.config import (
    MAX_EXAMPLE_HEADINGS,
    MAX_REPRESENTATIVE_SITES,
    MAX_TOP_ITEMS,
    MUST_HAVE_MIN_SHARE,
    SINGLE_PAGE_MAX_SITEMAP_PAGES,
    vertical_code,
)
from visual_intelligence.cluster_insights.loaders.cluster_loader import LoadedCluster, LoadIssue
from visual_intelligence.cluster_insights.loaders.raw_site_loader import load_raw_site

NOT_IN_DATA_HE = "לא קיים בנתונים"
MAX_PALETTE_COUNT = 5
MAX_TEXT_CHARS = 90


@dataclass(frozen=True)
class StatFact:
    stat_id: str
    group: str
    label_he: str
    value_he: str
    is_key: bool = False  # key stats are the ones shown to the comparison agents


class StatCollector:
    def __init__(self, prefix: str) -> None:
        self.prefix = prefix
        self.facts: list[StatFact] = []

    def add(self, group: str, label_he: str, value_he: str, is_key: bool = False) -> StatFact:
        stat = StatFact(f"{self.prefix}.S{len(self.facts) + 1}", group, label_he, value_he or NOT_IN_DATA_HE, is_key)
        self.facts.append(stat)
        return stat


@dataclass
class MergedSite:
    domain: str
    business: dict[str, Any]
    weight: float
    holistic: dict[str, Any]
    raw: Optional[dict[str, Any]] = None


@dataclass
class ClusterDigest:
    cluster_key: str
    prefix: str
    vertical_category: str
    cluster_index: int
    label_he: str
    member_count: int
    is_outlier: bool
    member_domains: list[str]
    stats: list[StatFact]
    examples: list[dict[str, Any]]
    blueprint_summary: Optional[dict[str, Any]] = None

    def to_prompt_payload(self, key_stats_only: bool = False) -> dict[str, Any]:
        stats = [stat for stat in self.stats if stat.is_key] if key_stats_only else self.stats
        payload: dict[str, Any] = {
            "cluster": self.cluster_key,
            "label_he": self.label_he,
            "site_count": self.member_count,
            "is_outlier": self.is_outlier,
            "stats": [{"id": stat.stat_id, "group": stat.group, "what": stat.label_he, "value": stat.value_he} for stat in stats],
        }
        if not key_stats_only:
            payload["representative_sites"] = self.examples
            if self.blueprint_summary:
                payload["blueprint_hint"] = self.blueprint_summary
        return payload


@dataclass
class VerticalDigest:
    vertical_category: str
    prefix: str
    site_count: int
    stats: list[StatFact]

    def to_prompt_payload(self, key_stats_only: bool = True) -> dict[str, Any]:
        stats = [stat for stat in self.stats if stat.is_key] if key_stats_only else self.stats
        return {
            "vertical": self.vertical_category,
            "site_count": self.site_count,
            "stats": [{"id": stat.stat_id, "what": stat.label_he, "value": stat.value_he} for stat in stats],
        }


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def get_in(data: Any, *keys: str, default: Any = None) -> Any:
    for key in keys:
        if not isinstance(data, dict) or key not in data:
            return default
        data = data[key]
    return data


def fraction(count: int, total: int, unit: str = "אתרים") -> str:
    return f"{count}/{total} {unit}"


def top_counts(counter: Counter, total: int, limit: int = MAX_TOP_ITEMS) -> str:
    """'X (6/11), Y (5/11)' ordered by count, ties alphabetical (deterministic)."""
    ordered = sorted(counter.items(), key=lambda pair: (-pair[1], str(pair[0])))[:limit]
    return ", ".join(f"{name} ({count}/{total})" for name, count in ordered) if ordered else NOT_IN_DATA_HE


def shorten(text: Any, max_chars: int = MAX_TEXT_CHARS) -> str:
    cleaned = " ".join(str(text or "").split())
    return cleaned if len(cleaned) <= max_chars else cleaned[:max_chars].rstrip() + "…"


def mean_text(values: Iterable[float]) -> Optional[str]:
    numbers = [value for value in values if isinstance(value, (int, float))]
    return f"{statistics.fmean(numbers):.1f}" if numbers else None


def count_sites(sites: list[MergedSite], predicate) -> int:
    return sum(1 for site in sites if predicate(site))


def site_set_counter(sites: list[MergedSite], extractor) -> Counter:
    """Counts SITES (a value repeated inside one site counts once)."""
    counter: Counter = Counter()
    for site in sites:
        counter.update({value for value in extractor(site) if value})
    return counter


def primary_button(site: MergedSite) -> Optional[dict[str, Any]]:
    buttons = [button for button in site.holistic.get("cta_buttons") or [] if isinstance(button, dict)]
    return max(buttons, key=lambda button: button.get("contrast_prominence_score_1_to_10") or 0) if buttons else None


# ---------------------------------------------------------------------------
# the statistics of one group of sites (a cluster, or all normal clusters of a vertical)
# ---------------------------------------------------------------------------


def compute_group_stats(prefix: str, sites: list[MergedSite], facts: Optional[dict[str, Any]] = None) -> list[StatFact]:
    collector = StatCollector(prefix)
    total = len(sites)
    raw_sites = [site for site in sites if site.raw]
    raw_total = len(raw_sites)

    _add_architecture_stats(collector, raw_sites, raw_total, total)
    _add_fold_stats(collector, raw_sites, raw_total)
    _add_block_stats(collector, sites, raw_sites, total)
    _add_cta_stats(collector, sites, raw_sites, total, raw_total, facts)
    _add_design_stats(collector, sites, raw_sites, total, raw_total)
    _add_tone_and_offer_stats(collector, sites, raw_sites, total, raw_total, facts)
    _add_content_and_tech_stats(collector, sites, raw_sites, total, raw_total, facts)
    return collector.facts


def _add_architecture_stats(collector: StatCollector, raw_sites: list[MergedSite], raw_total: int, total: int) -> None:
    collector.add("arch", "אתרים שיש עליהם נתוני סקרייפר (analysis.json)", fraction(raw_total, total))
    page_counts = [site.raw["sitemap"]["page_count"] for site in raw_sites if site.raw["sitemap"].get("page_count") is not None]
    if page_counts:
        single_page_like = sum(1 for count in page_counts if count <= SINGLE_PAGE_MAX_SITEMAP_PAGES)
        collector.add(
            "arch", "מספר עמודים ב-sitemap (חציון, טווח)",
            f"חציון {statistics.median(page_counts):g}, טווח {min(page_counts):g}-{max(page_counts):g}, ידוע ב-{fraction(len(page_counts), total)}", True,
        )
        collector.add(
            "arch", f"אתרים עם עד {SINGLE_PAGE_MAX_SITEMAP_PAGES} עמודים ב-sitemap (דף בודד או כמעט)", fraction(single_page_like, len(page_counts)), True
        )
    else:
        collector.add("arch", "מספר עמודים ב-sitemap", NOT_IN_DATA_HE)
    collector.add("arch", "פריטי תפריט נפוצים", top_counts(site_set_counter(raw_sites, lambda site: site.raw["menu_items"]), raw_total), True)
    collector.add("arch", "סוגי עמודים בתפריט (pageCategory)", top_counts(site_set_counter(raw_sites, lambda site: site.raw["page_categories"]), raw_total))
    collector.add(
        "arch", "אתרים עם עמודי חנות/מוצרים ב-sitemap",
        fraction(count_sites(raw_sites, lambda site: site.raw["sitemap"]["class_counts"].get("ecommerce", 0) > 0), raw_total),
    )


def _add_fold_stats(collector: StatCollector, raw_sites: list[MergedSite], raw_total: int) -> None:
    for key, label, is_key in (
        ("has_h1", "כותרת H1 במסך הראשון (Above the Fold)", False),
        ("has_click_to_call", "חיוג בלחיצה במסך הראשון", True),
        ("has_whatsapp", "וואטסאפ במסך הראשון", True),
        ("has_lead_form", "טופס לידים במסך הראשון", False),
        ("has_hero_media", "מדיית Hero (תמונה/וידאו) במסך הראשון", False),
    ):
        collector.add("fold", label, fraction(count_sites(raw_sites, lambda site, key=key: site.raw["above_fold"][key]), raw_total), is_key)


def _add_block_stats(collector: StatCollector, sites: list[MergedSite], raw_sites: list[MergedSite], total: int) -> None:
    site_count_by_type: Counter = Counter()
    position_sum_by_type: Counter = Counter()
    layout_counter_by_type: dict[str, Counter] = {}
    for site in sites:
        flow = [item for item in site.holistic.get("section_flow_items") or [] if isinstance(item, dict) and item.get("section_type")]
        seen: set[str] = set()
        for index, item in enumerate(flow):
            section_type = str(item["section_type"])
            if section_type in seen:
                continue
            seen.add(section_type)
            site_count_by_type[section_type] += 1
            position_sum_by_type[section_type] += index / max(1, len(flow) - 1)
            layout_counter_by_type.setdefault(section_type, Counter())[str(item.get("layout_pattern") or "other")] += 1
    ordered_types = sorted(site_count_by_type, key=lambda name: (-site_count_by_type[name], name))
    for rank, section_type in enumerate(ordered_types[:12]):
        mean_position = position_sum_by_type[section_type] / site_count_by_type[section_type]
        layouts = top_counts(layout_counter_by_type[section_type], site_count_by_type[section_type], 2)
        collector.add(
            "blocks", f"בלוק {section_type}",
            f"{fraction(site_count_by_type[section_type], total)}, מיקום ממוצע {round(mean_position * 100)}% מהעמוד, פריסה: {layouts}", rank < 8,
        )
    typical = sorted((name for name in site_count_by_type if site_count_by_type[name] / max(1, total) >= 0.5), key=lambda name: position_sum_by_type[name] / site_count_by_type[name])
    collector.add("blocks", "סדר הבלוקים הטיפוסי (בלוקים שיש ביותר ממחצית האתרים)", " ← ".join(typical) if typical else NOT_IN_DATA_HE, True)
    must_have = [name for name in ordered_types if site_count_by_type[name] / max(1, total) >= MUST_HAVE_MIN_SHARE]
    optional = [name for name in ordered_types if name not in must_have]
    collector.add("variation", f"בלוקים 'חובה' (לפחות {round(MUST_HAVE_MIN_SHARE * 100)}% מהאתרים)", ", ".join(must_have) or NOT_IN_DATA_HE, True)
    collector.add("variation", "בלוקים אופציונליים (פחות מהסף)", ", ".join(f"{name} ({site_count_by_type[name]}/{total})" for name in optional) or NOT_IN_DATA_HE)
    heights = [site.raw["page_height_px"] for site in raw_sites if site.raw["page_height_px"]]
    collector.add("blocks", "גובה עמוד הבית בפיקסלים (חציון)", f"{statistics.median(heights):.0f} (ידוע ב-{fraction(len(heights), total)})" if heights else NOT_IN_DATA_HE)


def _add_cta_stats(collector: StatCollector, sites: list[MergedSite], raw_sites: list[MergedSite], total: int, raw_total: int, facts: Optional[dict[str, Any]]) -> None:
    primaries = [primary_button(site) for site in sites]
    placements = Counter(button.get("placement") for button in primaries if button)
    frictions = Counter(button.get("click_friction") for button in primaries if button)
    collector.add("cta", "מיקום כפתור הפעולה הבולט ביותר (CTA)", top_counts(placements, total), True)
    collector.add("cta", "רמת חיכוך הכפתור הבולט (LOW = לחיצה אחת)", top_counts(frictions, total), True)
    kinds_with_any: Counter = Counter()
    kinds_above_fold: Counter = Counter()
    for site in raw_sites:
        kinds_with_any.update({cta["kind"] for cta in site.raw["ctas"]})
        kinds_above_fold.update({cta["kind"] for cta in site.raw["ctas"] if cta["above_fold"]})
    for rank, kind in enumerate(sorted(kinds_with_any, key=lambda name: (-kinds_with_any[name], name))[:6]):
        collector.add("cta", f"כפתורים מסוג {kind}", f"{fraction(kinds_with_any[kind], raw_total)} (מעל הקפל: {kinds_above_fold[kind]}/{raw_total})", rank < 4)
    collector.add("cta", "וואטסאפ צף (כפתור קבוע על המסך)", fraction(count_sites(raw_sites, lambda site: site.raw["floating"]["has_whatsapp"]), raw_total), True)
    collector.add("cta", "חיוג צף (כפתור קבוע על המסך)", fraction(count_sites(raw_sites, lambda site: site.raw["floating"]["has_click_to_call"]), raw_total))
    collector.add("cta", "אתרים עם רכיב קבוע בתחתית המסך", fraction(count_sites(raw_sites, lambda site: site.raw["floating"]["bottom_fixed_count"] > 0), raw_total))
    collector.add("cta", "התנגשות כפתור נגישות עם כפתורי פעולה במובייל", fraction(count_sites(sites, lambda site: site.holistic.get("has_accessibility_cta_overlap")), total), True)
    text_counter = site_set_counter(raw_sites, lambda site: [cta["text"] for cta in site.raw["ctas"] if cta["text"] and len(cta["text"]) <= 30 and not any(char.isdigit() for char in cta["text"])])
    collector.add("cta", "טקסטי כפתורים נפוצים (ללא מספרים)", top_counts(text_counter, raw_total, 8))
    if facts and facts.get("canonical_cta_copies"):
        collector.add("cta", "תבניות טקסט לכפתורים (מנוקות, מ-facts.json)", ", ".join(f"{item['text']} ({item['site_count']}/{total})" for item in facts["canonical_cta_copies"][:6]))


def _add_design_stats(collector: StatCollector, sites: list[MergedSite], raw_sites: list[MergedSite], total: int, raw_total: int) -> None:
    visual = lambda site, key: get_in(site.holistic, "visual_design", key)  # noqa: E731
    collector.add("design", "סוג התמונות (imagery)", top_counts(Counter(visual(site, "imagery_authenticity") for site in sites), total), True)
    collector.add("design", "צפיפות ריווח (whitespace)", top_counts(Counter(visual(site, "whitespace_density") for site in sites), total))
    collector.add("design", "עיצוב כהה (Dark Mode)", fraction(count_sites(sites, lambda site: visual(site, "is_dark_mode")), total), True)
    collector.add("design", "ציון אסתטיקה ממוצע (1-10)", mean_text(visual(site, "aesthetics_score_1_to_10") for site in sites) or NOT_IN_DATA_HE, True)
    harmony = mean_text(visual(site, "color_harmony_score_1_to_10") for site in sites) or NOT_IN_DATA_HE
    typography = mean_text(visual(site, "typography_hierarchy_score_1_to_10") for site in sites) or NOT_IN_DATA_HE
    collector.add("design", "ציון הרמוניית צבעים וטיפוגרפיה (ממוצע 1-10)", f"צבעים {harmony}, טיפוגרפיה {typography}")
    collector.add("design", "קריאות במובייל (ממוצע 1-10)", mean_text(get_in(site.holistic, "user_experience", "mobile_readability_score_1_to_10") for site in sites) or NOT_IN_DATA_HE)
    collector.add("design", "אתרים רספונסיביים באמת", fraction(count_sites(sites, lambda site: get_in(site.holistic, "user_experience", "is_truly_responsive")), total))
    palettes: list[str] = []
    for site in sites:
        palette = shorten(visual(site, "color_palette_description"))
        if palette and palette not in palettes:
            palettes.append(palette)
    collector.add("design", "תיאורי פלטת צבעים (דוגמאות)", " | ".join(palettes[:MAX_PALETTE_COUNT]) or NOT_IN_DATA_HE)
    tokens = lambda key: Counter(str(site.raw["design_tokens"][key]).lower() for site in raw_sites if site.raw["design_tokens"].get(key))  # noqa: E731
    collector.add("design", "צבע רקע הגוף (HEX) נפוץ", top_counts(tokens("body_background"), raw_total, 4))
    collector.add("design", "צבע רקע כפתור ראשי (HEX) נפוץ", top_counts(tokens("primary_cta_background"), raw_total, 4))
    collector.add("design", "צבע טקסט ראשי (HEX) נפוץ", top_counts(tokens("primary_text"), raw_total, 4))
    heading_fonts = site_set_counter(raw_sites, lambda site: site.raw["design_tokens"]["heading_fonts"])
    body_fonts = site_set_counter(raw_sites, lambda site: site.raw["design_tokens"]["body_fonts"])
    collector.add("design", "גופני כותרות נפוצים", top_counts(heading_fonts, raw_total, 4))
    collector.add("design", "גופני טקסט נפוצים", top_counts(body_fonts, raw_total, 4))


def _add_tone_and_offer_stats(collector: StatCollector, sites: list[MergedSite], raw_sites: list[MergedSite], total: int, raw_total: int, facts: Optional[dict[str, Any]]) -> None:
    messaging = lambda site, key: get_in(site.holistic, "messaging", key)  # noqa: E731
    collector.add("tone", "מסגור הצעת הערך", top_counts(Counter(messaging(site, "value_proposition_framing") for site in sites), total), True)
    collector.add("tone", "בהירות ה-H1 (ממוצע 1-10)", mean_text(messaging(site, "h1_clarity_score_1_to_10") for site in sites) or NOT_IN_DATA_HE)
    if facts and facts.get("trust_signals"):
        collector.add("tone", "אותות אמון נפוצים (מנוקים, מ-facts.json)", ", ".join(f"{item['text']} ({item['site_count']}/{total})" for item in facts["trust_signals"][:8]), True)
    collector.add("offer", "תתי-נישות (מי העסקים)", top_counts(Counter(site.business.get("sub_niche") for site in sites), total))
    collector.add("offer", "שקיפות מחירים", top_counts(Counter(messaging(site, "pricing_transparency") for site in sites), total), True)
    collector.add("offer", "מחירים גלויים באתר (לפי הסקרייפר)", fraction(count_sites(raw_sites, lambda site: site.raw["features"]["has_visible_pricing"]), raw_total))
    rated = [site for site in sites if site.business.get("has_known_google_rating", True) and isinstance(site.business.get("rating"), (int, float))]
    collector.add(
        "offer", "דירוג גוגל וביקורות (ממוצע)",
        f"דירוג {mean_text(site.business['rating'] for site in rated)}, ביקורות {mean_text(site.business.get('review_count') for site in rated)} (ידוע ב-{fraction(len(rated), total)})" if rated else NOT_IN_DATA_HE, True,
    )


def _add_content_and_tech_stats(collector: StatCollector, sites: list[MergedSite], raw_sites: list[MergedSite], total: int, raw_total: int, facts: Optional[dict[str, Any]]) -> None:
    collector.add("content", "שאלות ותשובות (FAQ) לפי הסקרייפר", fraction(count_sites(raw_sites, lambda site: site.raw["features"]["has_faq"]), raw_total), True)
    collector.add("content", "אתרים עם כותרת H2 בצורת שאלה", fraction(count_sites(raw_sites, lambda site: any("?" in text for text in site.raw["h2_texts"])), raw_total))
    collector.add("content", "אתרים עם עמודי תוכן (בלוג/מאמרים/מדריכים) ב-sitemap", fraction(count_sites(raw_sites, lambda site: site.raw["sitemap"]["class_counts"].get("content", 0) > 0), raw_total))
    examples = [slug for site in raw_sites for slug in site.raw["sitemap"]["content_slug_examples"]][:6]
    collector.add("content", "דוגמאות לכתובות עמודי תוכן", " | ".join(examples) or NOT_IN_DATA_HE)
    gallery_sizes = [site.raw["features"]["gallery_image_count"] for site in raw_sites if site.raw["features"]["gallery_image_count"] is not None]
    collector.add("content", "מספר תמונות בגלריה (חציון)", f"{statistics.median(gallery_sizes):g} (ידוע ב-{fraction(len(gallery_sizes), total)})" if gallery_sizes else NOT_IN_DATA_HE)
    collector.add("tech", "פלטפורמת האתר (CMS)", top_counts(Counter(site.raw["features"]["cms_platform"] for site in raw_sites if site.raw["features"]["cms_platform"]), raw_total, 5))
    collector.add("tech", "מערכות הזמנת תורים מזוהות", top_counts(site_set_counter(raw_sites, lambda site: site.raw["features"]["booking_systems"]), raw_total, 5))
    collector.add("tech", "תוספי נגישות", top_counts(site_set_counter(raw_sites, lambda site: site.raw["features"]["accessibility_widgets"]), raw_total, 5), True)
    collector.add("tech", "אתרים עם טופס כלשהו", fraction(count_sites(raw_sites, lambda site: (site.raw["features"]["form_count"] or 0) > 0), raw_total))
    collector.add("tech", "אתרים עם מפה מוטמעת", fraction(count_sites(raw_sites, lambda site: site.raw["features"]["has_map_embed"]), raw_total))
    collector.add("tech", "אתרים עם יומן הזמנות (לפי ניתוח חזותי)", fraction(count_sites(sites, lambda site: site.holistic.get("has_booking_widget")), total), True)
    collector.add("tech", "רכיבים אינטראקטיביים (לפי ניתוח חזותי)", top_counts(site_set_counter(sites, lambda site: site.holistic.get("interactive_widgets") or []), total, 6))
    bugs = site_set_counter(sites, lambda site: [shorten(bug, 70) for bug in get_in(site.holistic, "user_experience", "layout_bugs", default=[])])
    collector.add("tech", "באגים חזותיים נפוצים", top_counts(bugs, total, 4))


# ---------------------------------------------------------------------------
# merging and digests
# ---------------------------------------------------------------------------


def merge_cluster_sites(cluster: LoadedCluster, output_directory: Path, issues: list[LoadIssue]) -> list[MergedSite]:
    sites: list[MergedSite] = []
    for member in cluster.members:
        raw, problem = load_raw_site(output_directory, cluster.vertical_category, member.normalized_domain)
        if raw is None and problem != "file is missing":
            issues.append(LoadIssue(f"{cluster.vertical_category}/{member.normalized_domain}/analysis.json", f"scraper data ignored: {problem}"))
        sites.append(MergedSite(member.normalized_domain, member.business, member.performance_weight, member.holistic, raw))
    return sites


def build_examples(sites: list[MergedSite]) -> list[dict[str, Any]]:
    examples = []
    for site in sorted(sites, key=lambda item: (-item.weight, item.domain))[:MAX_REPRESENTATIVE_SITES]:
        buttons = [shorten(button.get("button_copy_hebrew"), 30) for button in site.holistic.get("cta_buttons") or [] if isinstance(button, dict)]
        examples.append(
            {
                "domain": site.domain,
                "rating": site.business.get("rating"),
                "reviews": site.business.get("review_count"),
                "h1": shorten(get_in(site.holistic, "messaging", "h1_text"), 80),
                "headings": [shorten(text, 50) for text in (site.raw["h2_texts"] if site.raw else [])[:MAX_EXAMPLE_HEADINGS]],
                "cta_copies": buttons[:3],
                "trust_signals": [shorten(text, 40) for text in (get_in(site.holistic, "messaging", "trust_signals", default=[]) or [])[:3]],
                "palette": shorten(get_in(site.holistic, "visual_design", "color_palette_description"), 80),
            }
        )
    return examples


def summarize_blueprint(blueprint: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if not blueprint:
        return None
    return {
        "archetype": blueprint.get("archetype_slug"),
        "blocks": [f"{block.get('type')}:{block.get('variant')}" for block in blueprint.get("block_sequence") or [] if isinstance(block, dict)],
        "cta_action": get_in(blueprint, "cta_preset", "primaryAction"),
    }


def build_cluster_digest(cluster: LoadedCluster, sites: list[MergedSite]) -> ClusterDigest:
    return ClusterDigest(
        cluster_key=cluster.cluster_key,
        prefix=cluster.prefix,
        vertical_category=cluster.vertical_category,
        cluster_index=cluster.cluster_index,
        label_he=cluster.label_he,
        member_count=cluster.member_count,
        is_outlier=cluster.is_outlier,
        member_domains=[site.domain for site in sites],
        stats=compute_group_stats(cluster.prefix, sites, cluster.facts),
        examples=build_examples(sites),
        blueprint_summary=summarize_blueprint(cluster.blueprint),
    )


def build_vertical_digest(vertical_category: str, sites: list[MergedSite]) -> VerticalDigest:
    prefix = vertical_code(vertical_category)
    return VerticalDigest(vertical_category, prefix, len(sites), compute_group_stats(prefix, sites))
