"""Renders the Hebrew Markdown documents. Inputs are already-resolved dictionaries (every [[ID]] replaced by its verified value), so
the renderer only lays them out. Every document that has verified statistics shows them in a table written by code, so a document
is useful even when an LLM step failed."""

from typing import Any, Optional

from visual_intelligence.cluster_insights.agents.schemas import PARAMETER_TITLES_HE, ParameterKey
from visual_intelligence.cluster_insights.config import MIN_CLUSTER_SIZE
from visual_intelligence.cluster_insights.loaders.digest_builder import NOT_IN_DATA_HE, ClusterDigest, StatFact, VerticalDigest
from visual_intelligence.cluster_insights.reporters.claim_resolver import VerificationNotes

GROUP_TITLES_HE = {
    "arch": "ארכיטקטורה וניווט",
    "fold": "המסך הראשון (Above the Fold)",
    "blocks": "בלוקים ומסע הגלילה",
    "cta": "כפתורים והנעה לפעולה (CTA)",
    "design": "עיצוב, צבעים וטיפוגרפיה",
    "tone": "סגנון פנייה ומסרים",
    "offer": "הצעת הערך",
    "content": "תוכן",
    "tech": "פיצ'רים וטכנולוגיה",
    "variation": "מרחב הווריאציות",
}
VERTICAL_TITLES_HE = {"emergency": "שירותי חירום", "appointments": "תורים ויופי", "portfolio": "פרויקטים ותיק עבודות"}


def escape_table_cell(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def bullet_lines(items: list[str]) -> list[str]:
    return [f"- {item}" for item in items] if items else [f"- {NOT_IN_DATA_HE}"]


def render_stats_table(stats: list[StatFact]) -> list[str]:
    lines: list[str] = []
    for group, title in GROUP_TITLES_HE.items():
        group_stats = [stat for stat in stats if stat.group == group]
        if not group_stats:
            continue
        lines.extend([f"#### {title}", "", "| נתון | ערך מאומת |", "|---|---|"])
        lines.extend(f"| {escape_table_cell(stat.label_he)} | {escape_table_cell(stat.value_he)} |" for stat in group_stats)
        lines.append("")
    return lines


def render_notes(notes: VerificationNotes) -> list[str]:
    lines = ["## הערות אמינות", ""]
    if notes.is_clean:
        return lines + ["כל המספרים בטקסט נלקחו מהנתונים המאומתים (נבדק בקוד).", ""]
    if notes.unresolved_ids:
        lines.append(f"- מזהי נתונים שלא קיימים (הוחלפו בסימון ⟦לא מאומת⟧): {', '.join(sorted(notes.unresolved_ids))}")
    if notes.unverified_numbers:
        lines.append(f"- מספרים שנכתבו בטקסט ואינם מופיעים בנתונים שהוצגו למודל (לא מאומת): {', '.join(sorted(notes.unverified_numbers))}")
    return lines + [""]


def render_cheat_sheet(iron_rules: list[str]) -> list[str]:
    return ["## תמצית חוקי הברזל (Cheat Sheet)", "", *bullet_lines(iron_rules), ""]


def render_caveats(caveats: list[str]) -> list[str]:
    return ["## מגבלות הנתונים", "", *bullet_lines(caveats), ""] if caveats else []


def _cluster_header(digest: ClusterDigest) -> list[str]:
    lines = [
        f"# קלאסטר {digest.cluster_key}: {digest.label_he or 'ללא תווית'}",
        "",
        f"- **תחום:** {VERTICAL_TITLES_HE.get(digest.vertical_category, digest.vertical_category)} (`{digest.vertical_category}`)",
        f"- **אתרים בקלאסטר:** {digest.member_count} - {', '.join(f'`{domain}`' for domain in digest.member_domains)}",
    ]
    if digest.blueprint_summary:
        lines.append(f"- **ארכיטיפ בבלופרינט:** `{digest.blueprint_summary.get('archetype')}`; סדר בלוקים: {' ← '.join(digest.blueprint_summary.get('blocks') or []) or NOT_IN_DATA_HE}")
    return lines + [""]


def render_cluster_document(digest: ClusterDigest, profile: Optional[dict[str, Any]], notes: VerificationNotes, failure_note: Optional[str] = None) -> str:
    lines = _cluster_header(digest)
    if profile is None:
        lines += [f"> ניתוח ה-LLM של הקלאסטר לא זמין בריצה זו ({failure_note or 'ראה errors.log'}). הנתונים המאומתים שחולצו בקוד מופיעים למטה; הרצה חוזרת תשלים את החסר.", ""]
    else:
        lines += ["## הזהות וה-DNA של הקלאסטר", "", f"**{profile['identity_he']}**", "", profile["dna_summary_he"], "", "## ניתוח לפי פרמטרים (First Principles)", ""]
        by_parameter = {analysis["parameter"]: analysis for analysis in profile["parameters"]}
        for key in ParameterKey:
            analysis = by_parameter.get(key.value)
            lines += [f"### {PARAMETER_TITLES_HE[key]}", ""]
            if analysis is None:
                lines += [f"- {NOT_IN_DATA_HE} (המודל לא החזיר פרמטר זה)", ""]
                continue
            lines += [f"- **מה קיים:** {analysis['what_exists_he']}", f"- **למה זה עובד:** {analysis['why_it_works_he']}", f"- **מתי לוותר או להיזהר:** {analysis['when_to_skip_he']}", ""]
    lines += ["## נתונים מאומתים (חולצו בקוד, ללא LLM)", "", *render_stats_table(digest.stats)]
    if digest.examples:
        lines += ["## אתרים מייצגים", ""]
        for example in digest.examples:
            lines.append(f"- `{example['domain']}` (דירוג {example['rating']}, {example['reviews']} ביקורות): H1 «{example['h1']}»; כפתורים: {', '.join(example['cta_copies']) or NOT_IN_DATA_HE}")
        lines.append("")
    if profile is not None:
        lines += render_caveats(profile["data_caveats_he"])
        lines += render_cheat_sheet(profile["iron_rules_he"])
    else:
        lines += render_cheat_sheet([])
    lines += render_notes(notes)
    return "\n".join(lines) + "\n"


def render_outlier_document(digest: ClusterDigest, item: Optional[dict[str, Any]], notes: VerificationNotes) -> str:
    lines = _cluster_header(digest)
    lines += [f"> **חריג (Outlier):** פחות מ-{MIN_CLUSTER_SIZE} אתרים, ולכן אין מובהקות סטטיסטית. הקלאסטר מתועד כאן בקצרה ואינו נכנס להשוואה התוך-תחומית ולממוצעי התחום.", ""]
    if item is None:
        lines += ["> סיכום ה-LLM לא זמין בריצה זו; הנתונים המאומתים מופיעים למטה.", ""]
    else:
        lines += ["## מי הם", "", f"**{item['identity_he']}**", "", "## מאפיינים בולטים", "", *bullet_lines(item["notable_traits_he"]), "", "## במה שונים מהקלאסטרים הגדולים", "", item["how_it_differs_he"], "", f"**למה לא להסיק ממנו:** {item['caveat_he']}", ""]
    lines += ["## נתונים מאומתים (חולצו בקוד, ללא LLM)", "", *render_stats_table(digest.stats)]
    lines += render_cheat_sheet([f"אל תבססו החלטה על קלאסטר של {digest.member_count} אתרים בלבד; בדקו אם התופעה חוזרת בקלאסטרים הגדולים."])
    lines += render_notes(notes)
    return "\n".join(lines) + "\n"


def _parameters_by_key(entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {entry["parameter"]: entry for entry in entries}


def _regular_clusters_table(regular_digests: list[ClusterDigest], outlier_digests: list[ClusterDigest]) -> list[str]:
    lines = ["| קלאסטר | אתרים | תווית |", "|---|---|---|"]
    lines += [f"| `{digest.cluster_key}` | {digest.member_count} | {escape_table_cell(digest.label_he)} |" for digest in regular_digests]
    if outlier_digests:
        lines += ["", f"**חריגים שלא נכללו בהשוואה ובתיאור התחום (פחות מ-{MIN_CLUSTER_SIZE} אתרים):** " + ", ".join(f"`{digest.cluster_key}` ({digest.member_count})" for digest in outlier_digests)]
    return lines + [""]


def render_domain_description_document(
    vertical_category: str,
    comparison: Optional[dict[str, Any]],
    regular_digests: list[ClusterDigest],
    outlier_digests: list[ClusterDigest],
    vertical_digest: Optional[VerticalDigest],
    notes: VerificationNotes,
    skip_reason: Optional[str] = None,
) -> str:
    """The domain as a whole: what is common to ALL of its clusters, on every one of the 11 parameters."""
    title = VERTICAL_TITLES_HE.get(vertical_category, vertical_category)
    lines = [f"# תיאור התחום: {title} (`{vertical_category}`)", "", "## הקלאסטרים שמרכיבים את התחום", "", *_regular_clusters_table(regular_digests, outlier_digests)]
    if comparison is None:
        lines += [f"> תיאור התחום לא הופק בריצה זו ({skip_reason or 'ראה errors.log'}). הנתונים המאומתים של התחום מופיעים למטה.", ""]
    else:
        lines += ["## מי הם ומה ה-DNA המשותף", "", f"**{comparison['domain_identity_he']}**", "", comparison["domain_dna_he"], "", "## מה משותף לכל הקלאסטרים, לפי פרמטרים", ""]
        by_parameter = _parameters_by_key(comparison["parameters"])
        for key in ParameterKey:
            entry = by_parameter.get(key.value)
            lines += [f"### {PARAMETER_TITLES_HE[key]}", "", f"- {entry['common_to_all_he'] if entry else NOT_IN_DATA_HE}", ""]
        lines += ["## חובה מול אופציונלי", "", *bullet_lines(comparison["must_have_vs_optional_he"]), ""]
    if vertical_digest is not None:
        lines += [f"## נתונים מאומתים של התחום כולו ({vertical_digest.site_count} אתרים בקלאסטרים הרגילים)", "", *render_stats_table(vertical_digest.stats)]
    if comparison is not None:
        lines += render_caveats(comparison["data_caveats_he"])
    lines += render_cheat_sheet(comparison["iron_rules_he"] if comparison else [])
    lines += render_notes(notes)
    return "\n".join(lines) + "\n"


def render_domain_document(
    vertical_category: str,
    comparison: Optional[dict[str, Any]],
    regular_digests: list[ClusterDigest],
    outlier_digests: list[ClusterDigest],
    vertical_digest: Optional[VerticalDigest],
    notes: VerificationNotes,
    skip_reason: Optional[str] = None,
) -> str:
    """The clusters of ONE domain compared with each other, on every one of the 11 parameters."""
    title = VERTICAL_TITLES_HE.get(vertical_category, vertical_category)
    lines = [f"# השוואה בין הקלאסטרים בתוך התחום: {title} (`{vertical_category}`)", "", "## הקלאסטרים שנכללו בהשוואה", "", *_regular_clusters_table(regular_digests, outlier_digests)]
    if len(regular_digests) < 2:
        lines += ["> יש רק קלאסטר רגיל אחד בתחום, ולכן אין מה להשוות בתוך התחום; מה שמאפיין אותו מופיע בקובץ תיאור התחום.", ""]
    if comparison is None:
        lines += [f"> ההשוואה לא הופקה בריצה זו ({skip_reason or 'ראה errors.log'}). הנתונים המאומתים של התחום מופיעים למטה.", ""]
    else:
        lines += ["## במה הקלאסטרים שונים זה מזה, לפי פרמטרים", ""]
        by_parameter = _parameters_by_key(comparison["parameters"])
        for key in ParameterKey:
            entry = by_parameter.get(key.value)
            lines += [f"### {PARAMETER_TITLES_HE[key]}", "", f"- **משותף:** {entry['common_to_all_he'] if entry else NOT_IN_DATA_HE}", f"- **שונה:** {entry['how_clusters_differ_he'] if entry else NOT_IN_DATA_HE}", ""]
        lines += ["## מה מייחד כל קלאסטר ומתי לבחור בו", ""]
        for difference in comparison["differences"]:
            lines += [f"### `{difference['cluster_key']}`", "", *bullet_lines(difference["distinguishing_traits_he"]), "", f"**מתאים כש:** {difference['best_fit_when_he']}", ""]
    if vertical_digest is not None:
        lines += [f"## נתונים מאומתים של התחום כולו ({vertical_digest.site_count} אתרים בקלאסטרים הרגילים)", "", *render_stats_table(vertical_digest.stats)]
    if comparison is not None:
        lines += render_caveats(comparison["data_caveats_he"])
    lines += render_cheat_sheet(comparison["iron_rules_he"] if comparison else [])
    lines += render_notes(notes)
    return "\n".join(lines) + "\n"


def render_cross_domain_document(cross: Optional[dict[str, Any]], narrative: Optional[str], notes: VerificationNotes, skip_reason: Optional[str] = None) -> str:
    lines = ["# השוואת-על בין התחומים", ""]
    if cross is None:
        lines += [f"> ההשוואה הבין-תחומית לא הופקה בריצה זו ({skip_reason or 'ראה errors.log'}).", ""]
    else:
        if narrative:
            lines += ["## הסיפור בקצרה", "", narrative, ""]
        lines += ["## טבלת השוואה לפי כל 11 הפרמטרים", "", "| פרמטר | חירום | תורים ויופי | פרויקטים | למה ההבדל |", "|---|---|---|---|---|"]
        rows_by_parameter = {row["parameter"]: row for row in cross["rows"]}
        for key in ParameterKey:
            row = rows_by_parameter.get(key.value)
            if row is None:
                lines.append(f"| {escape_table_cell(PARAMETER_TITLES_HE[key])} | {NOT_IN_DATA_HE} | {NOT_IN_DATA_HE} | {NOT_IN_DATA_HE} | המודל לא החזיר שורה לפרמטר זה |")
                continue
            lines.append(
                f"| {escape_table_cell(PARAMETER_TITLES_HE[key])} | {escape_table_cell(row['emergency_he'])} | {escape_table_cell(row['appointments_he'])} | {escape_table_cell(row['portfolio_he'])} | {escape_table_cell(row['why_different_he'])} |"
            )
        lines += ["", "## חוקים אוניברסליים (מתקיימים בכל התחומים)", ""]
        for law in cross["universal_laws"]:
            lines += [f"- **{law['law_he']}** (ראיה: {law['evidence_he']}; חריגים: {law['exceptions_he']})"]
        lines += ["", "## חוקים ייחודיים לתחום", "", *bullet_lines(cross["domain_specific_laws_he"]), ""]
        lines += render_caveats(cross["data_caveats_he"])
        lines += render_cheat_sheet([law["law_he"] for law in cross["universal_laws"]])
    lines += render_notes(notes)
    return "\n".join(lines) + "\n"


def render_iron_laws_document(editor: Optional[dict[str, Any]], notes: VerificationNotes) -> str:
    lines = ["# מפת חוקי הברזל האוניברסליים", ""]
    if editor is None:
        lines += ["> העורך הראשי לא הופק בריצה זו (ראה errors.log).", ""]
    else:
        lines += render_cheat_sheet(editor["iron_laws_he"]) + render_caveats(editor["data_caveats_he"])
    return "\n".join(lines + render_notes(notes)) + "\n"


def render_architecture_guide_document(editor: Optional[dict[str, Any]], notes: VerificationNotes) -> str:
    lines = ["# מדריך ארכיטקטורה לבניית אתרים, בגישת First Principles", ""]
    if editor is None:
        lines += ["> העורך הראשי לא הופק בריצה זו (ראה errors.log).", ""]
    else:
        for section in editor["architecture_guide"]:
            lines += [f"## {section['title_he']}", "", section["body_he"], ""]
        lines += render_cheat_sheet(editor["iron_laws_he"]) + render_caveats(editor["data_caveats_he"])
    return "\n".join(lines + render_notes(notes)) + "\n"
