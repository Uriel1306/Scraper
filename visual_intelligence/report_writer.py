"""Deliverables: INSIGHTS_<vertical_category>.md (Hebrew blueprint) and visual_clusters.html (self-contained RTL board)."""

import html
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from visual_intelligence.blueprint_models import BlueprintOutcome, BlueprintStatus, ClusterBlueprint, ClusterFacts
from visual_intelligence.clustering_engine import ClusteringResult
from visual_intelligence.cluster_profiler import (
    CLICK_FRICTION_HEBREW,
    FRAMING_HEBREW,
    IMAGERY_HEBREW,
    LAYOUT_PATTERN_HEBREW,
    PLACEMENT_HEBREW,
    PRICING_HEBREW,
    SECTION_HEBREW,
    WIDGET_HEBREW,
    ClusterProfile,
    format_percent,
    shorten_business_name,
)
from visual_intelligence.domain_models import (
    BusinessTarget,
    ClickFriction,
    CtaButtonPlacement,
    HolisticAnalysisResponse,
    PipelineErrorCode,
    VerticalCategory,
)
from visual_intelligence.performance_analyzer import ClusterInsights, ClusterMember, rank_top_performing_members

CATEGORY_HEBREW = {
    VerticalCategory.EMERGENCY: "שירותי חירום",
    VerticalCategory.APPOINTMENTS: "קביעת תורים ויופי",
    VerticalCategory.PORTFOLIO: "פרויקטים ותיק עבודות",
}
MIN_SHARE_FOR_DEFAULT_RECOMMENDATION = 0.3


@dataclass
class SiteReportRecord:
    business_target: BusinessTarget
    cluster_index: int
    cluster_label: str
    holistic_analysis: HolisticAnalysisResponse
    mobile_thumbnail_data_uri: str = ""
    desktop_thumbnail_data_uri: str = ""


@dataclass
class FailedSiteRecord:
    normalized_domain: str
    error_code: Optional[PipelineErrorCode]
    error_message: str


@dataclass
class CategoryAnalysisResult:
    vertical_category: VerticalCategory
    site_records: list[SiteReportRecord]
    cluster_members: list[ClusterMember]
    cluster_profiles: list[ClusterProfile]
    category_insights: ClusterInsights
    clustering_result: ClusteringResult
    embedder_name: str
    failed_sites: list[FailedSiteRecord] = field(default_factory=list)
    cluster_facts: list[ClusterFacts] = field(default_factory=list)  # exact Python statistics, always present
    blueprint_outcome: Optional[BlueprintOutcome] = None  # None = synthesis not attempted


# ---------------------------------------------------------------------------
# Markdown (Hebrew engineering and UX blueprint)
# ---------------------------------------------------------------------------


def _format_distribution(distribution: dict, hebrew_labels: dict, top_item_count: int = 3) -> str:
    entries = [f"{hebrew_labels.get(key, str(key))} {format_percent(share)}" for key, share in list(distribution.items())[:top_item_count]]
    return ", ".join(entries) if entries else "אין נתונים"


def _format_weighted_texts(weighted_texts: list[tuple[str, float]]) -> str:
    return ", ".join(f"«{text}» ({format_percent(share)})" for text, share in weighted_texts) if weighted_texts else "אין נתונים"


def build_template_recommendations(insights: ClusterInsights, members: list[ClusterMember]) -> list[str]:
    """Concrete defaults for the website builder, each derived from the (performance-weighted) data of the category."""
    recommendations: list[str] = []
    sticky_share = insights.primary_cta_placement_distribution.get(CtaButtonPlacement.STICKY_BOTTOM_BAR, 0.0)
    hero_share = insights.primary_cta_placement_distribution.get(CtaButtonPlacement.HERO_CENTER, 0.0)
    floating_share = insights.placement_distribution.get(CtaButtonPlacement.FLOATING_CORNER, 0.0)
    if sticky_share >= MIN_SHARE_FOR_DEFAULT_RECOMMENDATION:
        recommendations.append(f"סרגל פעולה תחתון קבוע (חיוג + WhatsApp) כברירת מחדל במובייל: הכפתור הבולט ביותר ב-{format_percent(sticky_share)} מהאתרים המובילים.")
    if hero_share >= MIN_SHARE_FOR_DEFAULT_RECOMMENDATION:
        recommendations.append(f"כפתור פעולה ראשי במרכז ההירו (לפני הקיפול): {format_percent(hero_share)} מהאתרים בנו עליו את הדף.")
    if floating_share >= MIN_SHARE_FOR_DEFAULT_RECOMMENDATION:
        recommendations.append(f"כפתורי WhatsApp/חיוג צפים בפינה: קיימים ב-{format_percent(floating_share)} מהכפתורים (משוקלל).")
    if insights.share_with_accessibility_cta_overlap >= 0.15:
        recommendations.append(
            f"תוסף נגישות חייב לא להתנגש בכפתורי הפעולה: ב-{format_percent(insights.share_with_accessibility_cta_overlap)} מהאתרים כפתור הנגישות חופף לכפתור חיוג/WhatsApp. הגדירו מרווח קבוע ואזור פעולה נפרד."
        )
    if insights.share_truly_responsive < 0.75:
        recommendations.append(f"רק {format_percent(insights.share_truly_responsive)} מהאתרים באמת רספונסיביים: תכננו מובייל קודם, לא התאמה של דסקטופ מכווץ.")
    pricing_leader = next(iter(insights.pricing_distribution), None)
    if pricing_leader is not None:
        recommendations.append(f"בלוק מחירון: הגישה הנפוצה היא {PRICING_HEBREW.get(pricing_leader, str(pricing_leader))} ({format_percent(insights.pricing_distribution[pricing_leader])}); אפשרו שלושת המצבים כאפשרות בתבנית.")
    if insights.section_consensus_order:
        order_text = " ← ".join(SECTION_HEBREW.get(section_type, section_type.value) for section_type, _ in insights.section_consensus_order)
        recommendations.append(f"רצף בלוקים ברירת מחדל: {order_text}.")
    if insights.top_trust_signals:
        recommendations.append("שדה 'אותות אמון' בהירו עם הדוגמאות: " + ", ".join(text for text, _ in insights.top_trust_signals[:3]) + ".")
    if insights.widget_distribution:
        widget_text = ", ".join(WIDGET_HEBREW.get(widget, widget.value) for widget in list(insights.widget_distribution)[:3])
        recommendations.append(f"ווידג'טים אינטראקטיביים שכדאי לתמוך בהם: {widget_text}.")
    return recommendations


def render_insights_markdown(category_result: CategoryAnalysisResult, report_iso_date: str) -> str:
    vertical_category = category_result.vertical_category
    insights = category_result.category_insights
    clustering_result = category_result.clustering_result
    top_members = rank_top_performing_members(category_result.cluster_members, 5)
    low_friction_share = _compute_low_friction_share(category_result.cluster_members)

    markdown_lines: list[str] = [
        f"# תובנות עיצוב ו-UX: {CATEGORY_HEBREW[vertical_category]} (`{vertical_category.value}`)",
        "",
        f"- **תאריך הפקה:** {report_iso_date}",
        f"- **אתרים שנותחו:** {insights.member_count}",
        f"- **שיטת הקיבוץ שנבחרה:** `{clustering_result.algorithm_name}` ({clustering_result.parameter_description}); {clustering_result.cluster_count} קבוצות; ציון מורכב {clustering_result.composite_score:.3f}"
        + (f"; **גיבוי (מדגם קטן):** {clustering_result.fallback_reason}" if clustering_result.is_fallback else ""),
        f"- **מודל הטמעה ויזואלית:** `{category_result.embedder_name}`",
        "- **משקול:** כל אתר נספר לפי ביצועיו בגוגל (דירוג × לוגריתם ביקורות), כך שאתרים מצליחים משפיעים יותר על הממוצעים.",
        "",
        "## 1. ארכיטיפים שהתגלו",
        "",
    ]
    for profile in category_result.cluster_profiles:
        markdown_lines.extend([f"### {profile.hebrew_label}", "", profile.hebrew_summary, ""])
        markdown_lines.append("| אתר | דירוג | ביקורות | אסתטיקה |")
        markdown_lines.append("|---|---|---|---|")
        records_by_domain = {record.business_target.normalized_domain: record for record in category_result.site_records}
        for domain in profile.top_performing_member_domains:
            record = records_by_domain.get(domain)
            if record is not None:
                markdown_lines.append(
                    f"| {shorten_business_name(record.business_target.business_name)} (`{domain}`) | {record.business_target.rating} | {record.business_target.review_count} | {record.holistic_analysis.visual_design.aesthetics_score_1_to_10}/10 |"
                )
        markdown_lines.append("")

    markdown_lines.extend(
        [
            "## 2. אסטרטגיות CTA מנצחות",
            "",
            f"- **טקסטי הכפתורים הנפוצים (משוקלל לפי בולטות וביצועים):** {_format_weighted_texts(insights.top_cta_copies)}",
            f"- **מיקום הכפתור הבולט ביותר:** {_format_distribution(insights.primary_cta_placement_distribution, PLACEMENT_HEBREW, 5)}",
            f"- **אתרים עם כפתור בחיכוך נמוך (הקשה אחת):** {format_percent(low_friction_share)} (חיכוך נמוך = {CLICK_FRICTION_HEBREW[ClickFriction.LOW]})",
            f"- **התנגשות כפתור נגישות עם כפתורי פעולה במובייל:** {format_percent(insights.share_with_accessibility_cta_overlap)} מהאתרים",
            "",
            "## 3. נוסחאות קופירייטינג ומסרים",
            "",
            f"- **מסגור הצעת הערך:** {_format_distribution(insights.framing_distribution, FRAMING_HEBREW, 4)}",
            f"- **שקיפות מחירים:** {_format_distribution(insights.pricing_distribution, PRICING_HEBREW)}",
            f"- **אותות אמון נפוצים:** {_format_weighted_texts(insights.top_trust_signals)}",
            "- **כותרות H1 של האתרים המובילים:**",
        ]
    )
    for member in top_members:
        markdown_lines.append(f"  - «{member.holistic_analysis.messaging.h1_text}» ({shorten_business_name(member.business_target.business_name)})")
    markdown_lines.extend(
        [
            "",
            "## 4. חובות רספונסיביות ו-UX",
            "",
            f"- **אתרים רספונסיביים באמת:** {format_percent(insights.share_truly_responsive)}",
            f"- **קריאות במובייל (משוקלל):** {insights.weighted_mobile_readability_score_1_to_10:.1f}/10",
            f"- **באגים חזותיים נפוצים:** {_format_weighted_texts(insights.common_layout_bugs)}",
            f"- **תמונות:** {_format_distribution(insights.imagery_distribution, IMAGERY_HEBREW)}",
            f"- **מצב כהה:** {format_percent(insights.share_dark_mode)} מהאתרים",
            "",
            "## 5. רצף בלוקים מומלץ",
            "",
        ]
    )
    for section_type, share in insights.section_consensus_order:
        markdown_lines.append(f"1. {SECTION_HEBREW.get(section_type, section_type.value)} ({format_percent(share)} מהאתרים)")
    layout_patterns = _collect_common_layout_patterns(category_result.cluster_members)
    if layout_patterns:
        markdown_lines.extend(["", "**תבניות פריסה נפוצות לבלוקים:** " + ", ".join(layout_patterns)])
    markdown_lines.extend(["", "## 6. המלצות לברירות מחדל בתבנית", ""])
    markdown_lines.extend(f"- {recommendation}" for recommendation in build_template_recommendations(insights, category_result.cluster_members))

    markdown_lines.extend(render_blueprint_markdown_lines(category_result, section_number=7))

    if category_result.failed_sites:
        markdown_lines.extend(["", "## 8. אתרים שלא נותחו", ""])
        markdown_lines.extend(
            f"- `{failed.normalized_domain}`: {failed.error_code.value if failed.error_code else 'UNKNOWN'}: {failed.error_message}"
            for failed in category_result.failed_sites
        )
    return "\n".join(markdown_lines) + "\n"


def render_blueprint_markdown_lines(category_result: CategoryAnalysisResult, section_number: int) -> list[str]:
    """Code-ready archetype blueprints (the same data as clusters/cluster_<n>/blueprint.json), or a clear note why not."""
    outcome = category_result.blueprint_outcome
    markdown_lines = ["", f"## {section_number}. בלופרינט לבנייה אוטומטית (לפי ארכיטיפ)", ""]
    if outcome is None or not outcome.blueprints:
        reason = outcome.error_message if outcome is not None and outcome.error_message else "הסינתזה לא הורצה"
        markdown_lines.append(f"_הבלופרינטים אינם זמינים בהרצה זו ({reason}). הקיבוץ והסטטיסטיקות הדטרמיניסטיות נשמרו ב-`clusters/cluster_<n>/facts.json`; הרצה חוזרת תנסה שוב._")
        return markdown_lines
    if outcome.status == BlueprintStatus.PARTIAL:
        markdown_lines.append(f"_בלופרינט חלקי: {outcome.error_message}_")
        markdown_lines.append("")
    for blueprint in sorted(outcome.blueprints, key=lambda item: item.cluster_index):
        markdown_lines.extend(_render_single_blueprint(blueprint))
    return markdown_lines


def _render_single_blueprint(blueprint: ClusterBlueprint) -> list[str]:
    tokens = blueprint.design_tokens_spec
    cta = blueprint.cta_specification
    messaging = blueprint.messaging_and_trust_spec
    lines = [
        f"### {blueprint.archetype_title_he} (`{blueprint.archetype_slug}`, קבוצה {blueprint.cluster_index})",
        "",
        blueprint.empirical_intersection_summary_he,
        "",
        f"- **אתרים בקבוצה:** {', '.join(f'`{domain}`' for domain in blueprint.member_domains)}",
        f"- **נצפה בקבוצה (אין להעתיק ליקויים):** {blueprint.observed_traits.responsive_site_count}/{blueprint.observed_traits.member_count} רספונסיביים באמת, {blueprint.observed_traits.cluttered_site_count} עמוסים, {blueprint.observed_traits.accessibility_overlap_site_count} עם התנגשות כפתור נגישות; באגים: {'; '.join(blueprint.observed_traits.observed_layout_bugs) or 'אין'}",
        f"- **ערכת נושא:** `{tokens.theme_mode.value}` · `dir={tokens.direction}` · רוחב מכל `{tokens.max_container_width_px}px` · גופן מובייל מינימלי `{tokens.min_mobile_body_font_px}px` · **ריווח:** `{tokens.whitespace_density.value}` · **תמונות:** {IMAGERY_HEBREW.get(tokens.imagery_style, tokens.imagery_style.value)}",
        "- **תפקידי צבע:**",
    ]
    lines.extend(
        f"  - `{role.role}` `{role.hex}` / טקסט `{role.contrast_text_hex}` (יחס {role.contrast_ratio}): {role.color_description_he} ({role.contrast_note})"
        for role in tokens.color_roles
    )
    lines.append("- **כללי פריסה (מודרניים):**")
    lines.extend(f"  - {rule}" for rule in tokens.layout_rules)
    lines.append("- **מעקות UX למובייל:**")
    lines.extend(f"  - {rule}" for rule in tokens.mobile_ux_guardrails)
    lines.extend(["", "| # | בלוק | תבנית | שכיחות | תפקיד | רכיבים נדרשים |", "|---|---|---|---|---|---|"])
    for position, section in enumerate(blueprint.canonical_section_blueprint, start=1):
        lines.append(
            f"| {position} | {SECTION_HEBREW.get(section.section_type, section.section_type.value)} (`{section.section_type.value}`) | "
            f"`{section.layout_pattern.value}` | {format_percent(section.frequency_ratio)} | {section.purpose_he} | {', '.join(section.required_elements)} |"
        )
    lines.extend(
        [
            "",
            f"- **CTA ראשי:** `{cta.primary_placement.value}` · **משני:** {', '.join(f'`{placement.value}`' for placement in cta.secondary_placements) or 'אין'} · **חיכוך:** `{cta.click_friction.value}`",
            f"- **תבניות טקסט לכפתורים:** {' | '.join(cta.canonical_hebrew_cta_templates) or 'אין חזרתיות'}",
        ]
    )
    lines.extend(f"  - {rule}" for rule in cta.button_style_rules)
    lines.extend(
        [
            f"- **מסגור הצעת הערך:** {FRAMING_HEBREW.get(messaging.value_proposition_framing, messaging.value_proposition_framing.value)} · **מחירים:** {PRICING_HEBREW.get(messaging.pricing_transparency, messaging.pricing_transparency.value)}",
            f"- **נוסחת H1:** {messaging.h1_formula_he}",
            f"- **דוגמאות H1:** {' | '.join(f'«{example}»' for example in messaging.h1_examples_he)}",
            f"- **מונחים משותפים:** {', '.join(messaging.shared_hebrew_terms) or 'אין'}",
            f"- **אותות אמון נדרשים:** {', '.join(messaging.required_trust_signals) or 'אין'}",
            f"- **רכיבים אינטראקטיביים נדרשים:** {', '.join(WIDGET_HEBREW.get(widget, widget.value) for widget in blueprint.required_widgets) or 'אין'}",
            "",
        ]
    )
    return lines


def _compute_low_friction_share(members: list[ClusterMember]) -> float:
    total_weight = sum(member.performance_weight for member in members)
    if total_weight <= 0:
        return 0.0
    low_friction_weight = sum(
        member.performance_weight
        for member in members
        if any(button.click_friction == ClickFriction.LOW for button in member.holistic_analysis.cta_buttons)
    )
    return low_friction_weight / total_weight


def _collect_common_layout_patterns(members: list[ClusterMember]) -> list[str]:
    pattern_counts: dict[str, int] = {}
    for member in members:
        for flow_item in member.holistic_analysis.section_flow_items:
            label = f"{SECTION_HEBREW.get(flow_item.section_type, flow_item.section_type.value)}: {LAYOUT_PATTERN_HEBREW.get(flow_item.layout_pattern, flow_item.layout_pattern.value)}"
            pattern_counts[label] = pattern_counts.get(label, 0) + 1
    return [label for label, _ in sorted(pattern_counts.items(), key=lambda pair: (-pair[1], pair[0]))[:6]]


def write_insights_markdown(category_result: CategoryAnalysisResult, results_directory: Path, report_iso_date: str) -> Path:
    results_directory.mkdir(parents=True, exist_ok=True)
    output_path = results_directory / f"INSIGHTS_{category_result.vertical_category.value}.md"
    output_path.write_text(render_insights_markdown(category_result, report_iso_date), encoding="utf-8")
    return output_path


# ---------------------------------------------------------------------------
# HTML board (single self-contained file: data, styles, script and thumbnails are all inline)
# ---------------------------------------------------------------------------

BOARD_STYLE = """
:root{--background:#f6f7f9;--surface:#fff;--text:#1d2330;--muted:#60697a;--border:#dfe3ea;--accent:#2457d6}
@media (prefers-color-scheme:dark){:root{--background:#12151c;--surface:#1b2030;--text:#eceff6;--muted:#9aa4b8;--border:#2c3448;--accent:#7aa2ff}}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,"Segoe UI",Arial,sans-serif;background:var(--background);color:var(--text);line-height:1.5}
header{padding:20px 16px;border-bottom:1px solid var(--border);background:var(--surface)}h1{margin:0 0 4px;font-size:1.4rem}
.meta{color:var(--muted);font-size:.9rem}
.filters{display:flex;flex-wrap:wrap;gap:12px;padding:14px 16px;background:var(--surface);border-bottom:1px solid var(--border);position:sticky;top:0;z-index:5}
.filters label{display:flex;flex-direction:column;font-size:.8rem;color:var(--muted);gap:4px}
.filters select,.filters input{padding:6px 8px;border:1px solid var(--border);border-radius:6px;background:var(--background);color:var(--text);font-size:.9rem}
main{padding:16px;max-width:1400px;margin:0 auto}.cluster{margin-bottom:28px}
.cluster h2{margin:0 0 4px;font-size:1.1rem}.cluster p{margin:0 0 12px;color:var(--muted);font-size:.9rem}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:10px;display:flex;flex-direction:column;gap:6px}
.card .shots{display:flex;gap:6px;align-items:flex-start}.card img{border:1px solid var(--border);border-radius:6px;max-width:100%}
.card .shots img.mobile{width:38%}.card .shots img.desktop{width:60%}
.card h3{margin:0;font-size:.95rem}.card .facts{font-size:.8rem;color:var(--muted)}
.tag{display:inline-block;padding:1px 8px;border-radius:999px;background:var(--background);border:1px solid var(--border);font-size:.75rem;margin:2px 0 0 4px}
.blueprint{margin:0 0 12px;padding:8px 12px;background:var(--surface);border:1px solid var(--border);border-radius:8px}.blueprint summary{cursor:pointer;font-weight:600}.blueprint h4{margin:10px 0 2px;font-size:.9rem}.blueprint ul{margin:0;padding-inline-start:20px;font-size:.85rem;color:var(--muted)}
.empty{padding:40px;text-align:center;color:var(--muted)}
"""

BOARD_SCRIPT = """
const boardData = JSON.parse(document.getElementById('board-data').textContent);
const state = {category: '', cluster: '', minAesthetics: 1, minRating: 0, placement: '', search: ''};
const el = (tag, className, text) => { const node = document.createElement(tag); if (className) node.className = className; if (text !== undefined) node.textContent = text; return node; };
function fillSelect(select, options, allLabel) {
  select.replaceChildren(new Option(allLabel, ''));
  options.forEach(([value, label]) => select.appendChild(new Option(label, value)));
}
function siteMatches(site) {
  return (!state.category || site.category === state.category)
    && (!state.cluster || site.clusterKey === state.cluster)
    && site.aestheticsScore >= state.minAesthetics
    && site.rating >= state.minRating
    && (!state.placement || site.ctaPlacements.includes(state.placement))
    && (!state.search || (site.name + ' ' + site.domain).toLowerCase().includes(state.search));
}
function listItems(parent, items) { const list = el('ul'); items.forEach(item => list.appendChild(el('li', '', item))); parent.appendChild(list); }
function renderBlueprint(blueprint) {
  const details = el('details', 'blueprint');
  details.appendChild(el('summary', '', 'בלופרינט: ' + blueprint.archetype_title_he + ' (' + blueprint.archetype_slug + ')'));
  const tokens = blueprint.design_tokens_spec, cta = blueprint.cta_specification, messaging = blueprint.messaging_and_trust_spec;
  details.appendChild(el('p', '', blueprint.empirical_intersection_summary_he));
  details.appendChild(el('h4', '', 'עיצוב: ' + tokens.theme_mode + ' · ' + tokens.whitespace_density + ' · ' + tokens.imagery_style));
  listItems(details, tokens.color_roles.map(r => r.role + ' ' + r.hex + ' / ' + r.contrast_text_hex + ': ' + r.color_description_he).concat(tokens.layout_rules, tokens.mobile_ux_guardrails));
  details.appendChild(el('h4', '', 'רצף בלוקים'));
  listItems(details, blueprint.canonical_section_blueprint.map(s => s.section_type + ' [' + s.layout_pattern + '] ' + Math.round(s.frequency_ratio * 100) + '% · ' + s.purpose_he + ' · ' + s.required_elements.join(', ')));
  details.appendChild(el('h4', '', 'CTA: ' + cta.primary_placement + ' · ' + cta.click_friction));
  listItems(details, cta.canonical_hebrew_cta_templates.concat(cta.button_style_rules));
  details.appendChild(el('h4', '', 'מסרים ואמון'));
  listItems(details, [messaging.h1_formula_he].concat(messaging.h1_examples_he, messaging.shared_hebrew_terms, messaging.required_trust_signals));
  return details;
}
function render() {
  const main = document.getElementById('board');
  main.replaceChildren();
  let visibleCount = 0;
  boardData.clusters.filter(c => !state.category || c.category === state.category).forEach(cluster => {
    const sites = boardData.sites.filter(s => s.clusterKey === cluster.key && siteMatches(s));
    if (!sites.length) return;
    visibleCount += sites.length;
    const section = el('section', 'cluster');
    section.appendChild(el('h2', '', cluster.categoryLabel + ' · ' + cluster.label + ' (' + sites.length + ')'));
    section.appendChild(el('p', '', cluster.summary));
    if (cluster.blueprint) section.appendChild(renderBlueprint(cluster.blueprint));
    const cards = el('div', 'cards');
    sites.forEach(site => {
      const card = el('article', 'card');
      const shots = el('div', 'shots');
      [['mobile', site.mobileThumbnail], ['desktop', site.desktopThumbnail]].forEach(([kind, source]) => {
        if (!source) return;
        const image = el('img', kind); image.src = source; image.alt = site.name + ' ' + kind; image.loading = 'lazy'; shots.appendChild(image);
      });
      card.appendChild(shots);
      const title = el('h3'); const link = el('a', '', site.name); link.href = site.url; link.target = '_blank'; link.rel = 'noopener noreferrer'; title.appendChild(link);
      card.appendChild(title);
      card.appendChild(el('div', 'facts', 'דירוג גוגל ' + site.rating + ' (' + site.reviewCount + ' ביקורות) · אסתטיקה ' + site.aestheticsScore + '/10'));
      const tags = el('div');
      site.ctaPlacements.forEach(p => tags.appendChild(el('span', 'tag', boardData.placementLabels[p] || p)));
      tags.appendChild(el('span', 'tag', site.isDarkMode ? 'כהה' : 'בהיר'));
      card.appendChild(tags);
      if (site.topCtaCopies.length) card.appendChild(el('div', 'facts', 'CTA: ' + site.topCtaCopies.join(' | ')));
      cards.appendChild(card);
    });
    section.appendChild(cards);
    main.appendChild(section);
  });
  if (!visibleCount) main.appendChild(el('div', 'empty', 'אין אתרים שמתאימים למסננים'));
  document.getElementById('count').textContent = visibleCount + ' אתרים מוצגים מתוך ' + boardData.sites.length;
}
function refreshClusterOptions() {
  fillSelect(document.getElementById('filter-cluster'), boardData.clusters.filter(c => !state.category || c.category === state.category).map(c => [c.key, c.categoryLabel + ' · ' + c.label]), 'כל הקבוצות');
}
document.getElementById('filter-category').addEventListener('change', e => { state.category = e.target.value; state.cluster = ''; refreshClusterOptions(); render(); });
document.getElementById('filter-cluster').addEventListener('change', e => { state.cluster = e.target.value; render(); });
document.getElementById('filter-aesthetics').addEventListener('input', e => { state.minAesthetics = Number(e.target.value); document.getElementById('aesthetics-value').textContent = e.target.value; render(); });
document.getElementById('filter-rating').addEventListener('input', e => { state.minRating = Number(e.target.value); document.getElementById('rating-value').textContent = e.target.value; render(); });
document.getElementById('filter-placement').addEventListener('change', e => { state.placement = e.target.value; render(); });
document.getElementById('filter-search').addEventListener('input', e => { state.search = e.target.value.trim().toLowerCase(); render(); });
fillSelect(document.getElementById('filter-category'), boardData.categories.map(c => [c.key, c.label]), 'כל הקטגוריות');
fillSelect(document.getElementById('filter-placement'), Object.entries(boardData.placementLabels), 'כל מיקומי ה-CTA');
refreshClusterOptions();
render();
"""


def build_board_data(category_results: list[CategoryAnalysisResult]) -> dict:
    categories = []
    clusters = []
    sites = []
    for category_result in category_results:
        category_key = category_result.vertical_category.value
        category_label = CATEGORY_HEBREW[category_result.vertical_category]
        categories.append({"key": category_key, "label": category_label})
        blueprints_by_cluster_index = {
            blueprint.cluster_index: blueprint for blueprint in (category_result.blueprint_outcome.blueprints if category_result.blueprint_outcome else [])
        }
        for profile in category_result.cluster_profiles:
            clusters.append(
                {
                    "key": f"{category_key}:{profile.cluster_index}",
                    "category": category_key,
                    "categoryLabel": category_label,
                    "label": profile.hebrew_label,
                    "summary": profile.hebrew_summary,
                    "blueprint": blueprints_by_cluster_index[profile.cluster_index].model_dump(mode="json")
                    if profile.cluster_index in blueprints_by_cluster_index else None,
                }
            )
        for record in category_result.site_records:
            analysis = record.holistic_analysis
            sites.append(
                {
                    "category": category_key,
                    "clusterKey": f"{category_key}:{record.cluster_index}",
                    "name": shorten_business_name(record.business_target.business_name),
                    "domain": record.business_target.normalized_domain,
                    "url": record.business_target.website_uri,
                    "rating": record.business_target.rating,
                    "reviewCount": record.business_target.review_count,
                    "aestheticsScore": analysis.visual_design.aesthetics_score_1_to_10,
                    "isDarkMode": analysis.visual_design.is_dark_mode,
                    "ctaPlacements": sorted({button.placement.value for button in analysis.cta_buttons}),
                    "topCtaCopies": [
                        button.button_copy_hebrew
                        for button in sorted(analysis.cta_buttons, key=lambda button: -button.contrast_prominence_score_1_to_10)[:3]
                    ],
                    "mobileThumbnail": record.mobile_thumbnail_data_uri,
                    "desktopThumbnail": record.desktop_thumbnail_data_uri,
                }
            )
    return {
        "categories": categories,
        "clusters": clusters,
        "sites": sites,
        "placementLabels": {placement.value: PLACEMENT_HEBREW[placement] for placement in CtaButtonPlacement},
    }


def serialize_json_for_inline_script(data: dict) -> str:
    """JSON that is safe inside <script type="application/json">. Every '<', '>' and '&' becomes a \\uXXXX escape, which is
    still valid JSON but can never form a closing tag or an HTML comment; U+2028/U+2029 are escaped as well."""
    return (
        json.dumps(data, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


def render_visual_clusters_html(category_results: list[CategoryAnalysisResult], report_iso_date: str) -> str:
    board_data = build_board_data(category_results)
    return f"""<!doctype html>
<html lang="he" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>לוח ארכיטיפים חזותיים</title>
<style>{BOARD_STYLE}</style>
</head>
<body>
<header>
  <h1>לוח ארכיטיפים חזותיים של אתרי שירות מקומיים</h1>
  <div class="meta">תאריך הפקה: {html.escape(report_iso_date)} · <span id="count"></span></div>
</header>
<div class="filters">
  <label>קטגוריה<select id="filter-category"></select></label>
  <label>קבוצה<select id="filter-cluster"></select></label>
  <label>אסתטיקה מינימלית: <span id="aesthetics-value">1</span><input id="filter-aesthetics" type="range" min="1" max="10" value="1"></label>
  <label>דירוג גוגל מינימלי: <span id="rating-value">0</span><input id="filter-rating" type="range" min="0" max="5" step="0.1" value="0"></label>
  <label>מיקום CTA<select id="filter-placement"></select></label>
  <label>חיפוש<input id="filter-search" type="search" placeholder="שם או דומיין"></label>
</div>
<main id="board"></main>
<script type="application/json" id="board-data">{serialize_json_for_inline_script(board_data)}</script>
<script>{BOARD_SCRIPT}</script>
</body>
</html>
"""


def write_visual_clusters_html(category_results: list[CategoryAnalysisResult], results_directory: Path, report_iso_date: str) -> Path:
    results_directory.mkdir(parents=True, exist_ok=True)
    output_path = results_directory / "visual_clusters.html"
    output_path.write_text(render_visual_clusters_html(category_results, report_iso_date), encoding="utf-8")
    return output_path
