"""The cluster-insights DAG (one direction, no loops, no correction rounds):

    stage 0  loaders + digests (code only, 0 LLM calls)
    agent 1  one call per regular cluster; one call per vertical for its outlier clusters
    agent 2  one call per vertical, over its regular clusters only
    agent 3a one call: the verticals compared with each other
    agent 3b one call: the Hebrew chief editor

Every agent answer is cached; a failed agent is logged and skipped, and every document is still written (its code-computed
statistics never depend on an LLM)."""

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from visual_intelligence.cluster_insights.agents.chief_editor import run_chief_editor
from visual_intelligence.cluster_insights.agents.cluster_deconstructor import run_cluster_deconstructor, run_outlier_summarizer
from visual_intelligence.cluster_insights.agents.cross_domain_comparator import build_vertical_input, run_cross_domain_comparator
from visual_intelligence.cluster_insights.agents.intra_domain_comparator import build_cluster_input, run_intra_domain_comparator
from visual_intelligence.cluster_insights.config import ERRORS_LOG_FILE_NAME
from visual_intelligence.cluster_insights.llm.agent_cache import AgentCache
from visual_intelligence.cluster_insights.llm.structured_agent_call import AgentRunContext, PlannedCall
from visual_intelligence.cluster_insights.loaders.cluster_loader import LoadedCluster, LoadIssue, load_clusters
from visual_intelligence.cluster_insights.loaders.digest_builder import (
    ClusterDigest,
    MergedSite,
    VerticalDigest,
    build_cluster_digest,
    build_vertical_digest,
    merge_cluster_sites,
)
from visual_intelligence.cluster_insights.reporters.claim_resolver import StatRegistry, VerificationNotes, collect_allowed_numbers, resolve_structure
from visual_intelligence.cluster_insights.reporters.markdown_renderer import (
    VERTICAL_TITLES_HE,
    render_architecture_guide_document,
    render_cluster_document,
    render_cross_domain_document,
    render_domain_description_document,
    render_domain_document,
    render_iron_laws_document,
    render_outlier_document,
)

logger = logging.getLogger("cluster_insights")

SINGLE_CLUSTERS_DIRECTORY_NAME = "01_single_clusters"
DOMAIN_DESCRIPTIONS_DIRECTORY_NAME = "02_domain_descriptions"
DOMAIN_COMPARISONS_DIRECTORY_NAME = "03_intra_domain_comparisons"
CROSS_DOMAIN_DIRECTORY_NAME = "04_cross_domain_synthesis"
MAX_CAVEATS = 8


@dataclass
class InsightsOptions:
    results_directory: Path
    raw_output_directory: Path
    insights_directory: Path
    cache_directory: Path
    vertical_filter: Optional[str] = None
    is_dry_run: bool = False
    use_cache: bool = True


@dataclass
class InsightsRunSummary:
    cluster_count: int = 0
    regular_cluster_keys: list[str] = field(default_factory=list)
    outlier_cluster_keys: list[str] = field(default_factory=list)
    api_call_count: int = 0
    cache_hit_count: int = 0
    failure_count: int = 0
    planned_calls: list[PlannedCall] = field(default_factory=list)
    written_files: list[Path] = field(default_factory=list)
    load_issues: list[LoadIssue] = field(default_factory=list)
    blocked_reason: Optional[str] = None

    @property
    def estimated_api_call_count(self) -> int:
        return len(self.planned_calls)


def estimate_step_count(regular_by_vertical: dict[str, list[ClusterDigest]], outliers_by_vertical: dict[str, list[ClusterDigest]]) -> int:
    """Upper bound of the number of agent steps (cached or not): used for the [i/N] progress display and the dry run."""
    regular_total = sum(len(digests) for digests in regular_by_vertical.values())
    outlier_batches = sum(1 for digests in outliers_by_vertical.values() if digests)
    comparisons = sum(1 for digests in regular_by_vertical.values() if len(digests) >= 1)  # one call per vertical: its description + comparison
    cross_steps = 2 if len([digests for digests in regular_by_vertical.values() if digests]) >= 2 else 0
    return regular_total + outlier_batches + comparisons + cross_steps


def _write_document(directory: Path, file_name: str, content: str, summary: InsightsRunSummary) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    file_path = directory / file_name
    file_path.write_text(content, encoding="utf-8")
    summary.written_files.append(file_path)


def _single_cluster_file_name(digest: ClusterDigest, slug: Optional[str], is_outlier: bool) -> str:
    suffix = "__outlier" if is_outlier else (f"__{slug}" if slug else "")
    return f"{digest.vertical_category}__cluster_{digest.cluster_index}{suffix}.md"


def _collect_unique(texts: list[str], limit: int = MAX_CAVEATS) -> list[str]:
    unique_texts: list[str] = []
    for text in texts:
        if text and text not in unique_texts:
            unique_texts.append(text)
    return unique_texts[:limit]


def _resolve_model(model: Any, payload_text: str, registry: StatRegistry, notes: VerificationNotes) -> dict[str, Any]:
    return resolve_structure(model.model_dump(mode="json"), registry, collect_allowed_numbers(payload_text), notes)


def run_cluster_insights(options: InsightsOptions, client: Optional[Any]) -> InsightsRunSummary:
    summary = InsightsRunSummary()
    clusters, load_issues = load_clusters(options.results_directory, options.vertical_filter)
    summary.load_issues = list(load_issues)
    summary.cluster_count = len(clusters)
    for issue in load_issues:
        logger.warning("נתון חסר/פגום: %s - %s", issue.path, issue.message)
    if not clusters:
        return summary

    # ---- stage 0: code only ----------------------------------------------------------------------------------------
    digests: dict[str, ClusterDigest] = {}
    sites_by_cluster: dict[str, list[MergedSite]] = {}
    clusters_by_key: dict[str, LoadedCluster] = {}
    for cluster in clusters:
        sites = merge_cluster_sites(cluster, options.raw_output_directory, summary.load_issues)
        sites_by_cluster[cluster.cluster_key] = sites
        digests[cluster.cluster_key] = build_cluster_digest(cluster, sites)
        clusters_by_key[cluster.cluster_key] = cluster
    regular_by_vertical: dict[str, list[ClusterDigest]] = {}
    outliers_by_vertical: dict[str, list[ClusterDigest]] = {}
    for cluster in clusters:
        target = outliers_by_vertical if cluster.is_outlier else regular_by_vertical
        target.setdefault(cluster.vertical_category, []).append(digests[cluster.cluster_key])
    summary.regular_cluster_keys = [digest.cluster_key for group in regular_by_vertical.values() for digest in group]
    summary.outlier_cluster_keys = [digest.cluster_key for group in outliers_by_vertical.values() for digest in group]

    vertical_digests: dict[str, VerticalDigest] = {
        vertical: build_vertical_digest(vertical, [site for digest in group for site in sites_by_cluster[digest.cluster_key]])
        for vertical, group in regular_by_vertical.items()
    }
    registry = StatRegistry()
    for digest in digests.values():
        registry.register(digest.stats)
    for vertical_digest in vertical_digests.values():
        registry.register(vertical_digest.stats)

    total_steps = estimate_step_count(regular_by_vertical, outliers_by_vertical)
    context = AgentRunContext(
        cache=AgentCache(options.cache_directory, options.use_cache),
        client=client,
        errors_log_path=options.insights_directory / ERRORS_LOG_FILE_NAME,
        is_dry_run=options.is_dry_run,
        total_steps=total_steps,
    )
    single_directory = options.insights_directory / SINGLE_CLUSTERS_DIRECTORY_NAME
    description_directory = options.insights_directory / DOMAIN_DESCRIPTIONS_DIRECTORY_NAME
    domain_directory = options.insights_directory / DOMAIN_COMPARISONS_DIRECTORY_NAME
    cross_directory = options.insights_directory / CROSS_DOMAIN_DIRECTORY_NAME

    # ---- agent 1: regular clusters -----------------------------------------------------------------------------------
    resolved_profiles: dict[str, dict[str, Any]] = {}
    caveats: list[str] = []
    for vertical, group in regular_by_vertical.items():
        for digest in group:
            profile, payload_text = run_cluster_deconstructor(context, digest)
            notes = VerificationNotes()
            resolved_profile = _resolve_model(profile, payload_text, registry, notes) if profile is not None else None
            if resolved_profile is not None:
                resolved_profiles[digest.cluster_key] = resolved_profile
                caveats.extend(resolved_profile["data_caveats_he"])
            if not options.is_dry_run:
                slug = (digest.blueprint_summary or {}).get("archetype")
                _write_document(single_directory, _single_cluster_file_name(digest, slug, False), render_cluster_document(digest, resolved_profile, notes), summary)

    # ---- agent 1b: outliers (one call per vertical) -------------------------------------------------------------------
    for vertical, group in outliers_by_vertical.items():
        batch, payload_text = run_outlier_summarizer(context, vertical, group)
        notes = VerificationNotes()
        items_by_key = {item["cluster_key"]: item for item in _resolve_model(batch, payload_text, registry, notes)["items"]} if batch is not None else {}
        if not options.is_dry_run:
            for digest in group:
                _write_document(single_directory, _single_cluster_file_name(digest, None, True), render_outlier_document(digest, items_by_key.get(digest.cluster_key), notes), summary)

    # ---- agent 2: one comparison per vertical ------------------------------------------------------------------------
    resolved_comparisons: dict[str, dict[str, Any]] = {}
    for vertical, group in regular_by_vertical.items():
        label = f"השוואה תוך-תחומית: {vertical}"
        notes = VerificationNotes()
        comparison_resolved: Optional[dict[str, Any]] = None
        skip_reason: Optional[str] = None
        available = [digest for digest in group if digest.cluster_key in resolved_profiles]
        if options.is_dry_run and len(available) < len(group):
            context.record_dependent_call(label)
            continue
        elif not available:
            skip_reason = "אין אף פרופיל קלאסטר זמין (ראה errors.log)"
        else:
            cluster_inputs = [build_cluster_input(digest, resolved_profiles[digest.cluster_key]) for digest in available]
            outlier_keys = [digest.cluster_key for digest in outliers_by_vertical.get(vertical, [])]
            comparison, payload_text = run_intra_domain_comparator(context, vertical, cluster_inputs, vertical_digests[vertical], outlier_keys)
            if comparison is not None:
                comparison_resolved = _resolve_model(comparison, payload_text, registry, notes)
                resolved_comparisons[vertical] = comparison_resolved
                caveats.extend(comparison_resolved["data_caveats_he"])
            else:
                skip_reason = "קריאת ה-LLM נכשלה או לא בוצעה (ראה errors.log)"
        if not options.is_dry_run:
            outliers = outliers_by_vertical.get(vertical, [])
            _write_document(
                description_directory, f"{vertical}.md",
                render_domain_description_document(vertical, comparison_resolved, group, outliers, vertical_digests.get(vertical), notes, skip_reason), summary,
            )
            _write_document(
                domain_directory, f"{vertical}.md",
                render_domain_document(vertical, comparison_resolved, group, outliers, vertical_digests.get(vertical), notes, skip_reason), summary,
            )

    # ---- agent 3a + 3b: across verticals -----------------------------------------------------------------------------
    cross_resolved: Optional[dict[str, Any]] = None
    editor_resolved: Optional[dict[str, Any]] = None
    cross_notes, editor_notes = VerificationNotes(), VerificationNotes()
    cross_skip_reason: Optional[str] = None
    verticals_with_data = [vertical for vertical in regular_by_vertical if regular_by_vertical[vertical]]
    comparisons_missing = [vertical for vertical in verticals_with_data if vertical not in resolved_comparisons]
    if len(verticals_with_data) < 2:
        cross_skip_reason = "יש רק תחום אחד עם קלאסטרים רגילים, אין מה להשוות בין תחומים"
    elif options.is_dry_run and comparisons_missing:
        context.record_dependent_call("השוואה בין-תחומית")
        context.record_dependent_call("עריכה וסינתזה סופית בעברית")
    else:
        vertical_inputs = [
            build_vertical_input(
                vertical_digests[vertical], resolved_comparisons.get(vertical), len(regular_by_vertical[vertical]),
                [digest.cluster_key for digest in outliers_by_vertical.get(vertical, [])],
            )
            for vertical in verticals_with_data
        ]
        cross, cross_payload = run_cross_domain_comparator(context, vertical_inputs)
        if cross is None:
            cross_skip_reason = "קריאת ה-LLM נכשלה או לא בוצעה (ראה errors.log)"
            if options.is_dry_run:  # the editor's prompt depends on this answer, so it cannot be checked against the cache yet
                context.record_dependent_call("עריכה וסינתזה סופית בעברית")
        else:
            cross_resolved = _resolve_model(cross, cross_payload, registry, cross_notes)
            caveats.extend(cross_resolved["data_caveats_he"])
            domain_iron_rules = {vertical: comparison["iron_rules_he"] for vertical, comparison in resolved_comparisons.items()}
            editor, editor_payload = run_chief_editor(context, cross_resolved, domain_iron_rules, _collect_unique(caveats))
            if editor is not None:
                editor_resolved = _resolve_model(editor, editor_payload, registry, editor_notes)
    if not options.is_dry_run:
        narrative = editor_resolved["narrative_he"] if editor_resolved else None
        _write_document(cross_directory, "01_cross_domain_comparison_he.md", render_cross_domain_document(cross_resolved, narrative, cross_notes, cross_skip_reason), summary)
        _write_document(cross_directory, "02_iron_laws_he.md", render_iron_laws_document(editor_resolved, editor_notes), summary)
        _write_document(cross_directory, "03_architecture_guide_he.md", render_architecture_guide_document(editor_resolved, editor_notes), summary)

    summary.api_call_count = context.stats.api_call_count
    summary.cache_hit_count = context.stats.cache_hit_count
    summary.failure_count = context.stats.failure_count
    summary.planned_calls = list(context.stats.planned_calls)
    summary.blocked_reason = context.blocked_reason
    if not options.is_dry_run:
        _write_document(options.insights_directory, "00_index_he.md", render_index_document(summary, digests, options), summary)
    return summary


def render_index_document(summary: InsightsRunSummary, digests: dict[str, ClusterDigest], options: InsightsOptions) -> str:
    lines = ["# אינדקס: תובנות על קלאסטרים של אתרים", "", "## סיכום הריצה", ""]
    lines += [
        f"- קלאסטרים שנטענו: {summary.cluster_count} ({len(summary.regular_cluster_keys)} רגילים, {len(summary.outlier_cluster_keys)} חריגים)",
        f"- קריאות API שבוצעו: {summary.api_call_count}; תשובות שנלקחו מה-cache: {summary.cache_hit_count}; כשלונות: {summary.failure_count} (פירוט ב-`errors.log`)",
    ]
    if summary.blocked_reason:
        lines.append(f"- הריצה נעצרה לקריאות נוספות: {summary.blocked_reason}")
    lines += ["", "## חריגים (Outliers)", ""]
    lines += [f"- `{key}` ({digests[key].member_count} אתרים): תועד בנפרד ולא נכנס להשוואות" for key in summary.outlier_cluster_keys] or ["- אין"]
    lines += ["", "## מפת המסמכים", ""]
    lines += [f"- `{path.relative_to(options.insights_directory).as_posix()}`" for path in summary.written_files]
    if summary.load_issues:
        lines += ["", "## בעיות בטעינת נתונים", ""] + [f"- `{issue.path}`: {issue.message}" for issue in summary.load_issues]
    lines += ["", "## תחומים", ""] + [f"- {title} (`{key}`)" for key, title in VERTICAL_TITLES_HE.items()]
    return "\n".join(lines) + "\n"
