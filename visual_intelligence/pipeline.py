"""End-to-end orchestration: discover site folders -> holistic VLM analysis (cached) -> embeddings + features ->
clustering per vertical category -> Hebrew insight reports and the HTML board."""

import datetime
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from visual_intelligence.blueprint_aggregator import compute_all_cluster_facts
from visual_intelligence.blueprint_models import BlueprintOutcome, BlueprintStatus
from visual_intelligence.blueprint_synthesizer import is_run_level_failure, synthesize_vertical_blueprints
from visual_intelligence.cluster_folder_writer import build_clusters_directory, write_cluster_directories
from visual_intelligence.clustering_engine import ClusteringResult, build_combined_feature_matrix, select_optimal_clusters
from visual_intelligence.cluster_profiler import build_cluster_profiles
from visual_intelligence.config import (
    DEFAULT_RESULTS_DIRECTORY,
    DEFAULT_SCRAPER_OUTPUT_DIRECTORY,
    THUMBNAIL_DESKTOP_WIDTH_PX,
    THUMBNAIL_MOBILE_WIDTH_PX,
)
from visual_intelligence.data_loader import discover_sites
from visual_intelligence.domain_models import (
    AnalysisStatus,
    CachedSiteAnalysis,
    PipelineError,
    PipelineErrorCode,
    SiteInputBundle,
    VerticalCategory,
)
from visual_intelligence.embedding_backend import ImageEmbedder
from visual_intelligence.feature_builder import build_structural_feature_matrix, normalize_feature_matrix
from visual_intelligence.holistic_analyzer import (
    AnalysisBatchResult,
    analyze_all_sites,
    build_cache_file_path,
    is_cached_analysis_reusable,
    load_cached_analysis,
)
from visual_intelligence.image_processor import (
    build_blurred_layout_wireframe,
    create_thumbnail_data_uri,
    load_screenshot_image,
)
from visual_intelligence.performance_analyzer import ClusterMember, aggregate_cluster_insights, compute_performance_weights
from visual_intelligence.report_writer import (
    CategoryAnalysisResult,
    FailedSiteRecord,
    SiteReportRecord,
    write_insights_markdown,
    write_visual_clusters_html,
)
from visual_intelligence.site_filter import ExclusionRules, SiteExclusion
from visual_intelligence.vlm_client import HolisticVisionClient

logger = logging.getLogger(__name__)


@dataclass
class PipelineOptions:
    output_directory: Path = DEFAULT_SCRAPER_OUTPUT_DIRECTORY
    results_directory: Path = DEFAULT_RESULTS_DIRECTORY
    vertical_category_filter: Optional[VerticalCategory] = None
    limit_per_vertical_category: Optional[int] = None
    skip_analysis: bool = False  # use cached analyses only; never call the vision client
    iso_date: Optional[str] = None
    exclusion_rules: Optional[ExclusionRules] = None  # None = analyze every folder (the CLI builds the default rules)
    is_limited_to_targets: bool = False  # True = ignore folders that targets.json no longer lists
    synthesize_blueprints: bool = True  # one extra structured call per vertical (cached); False = clusters and facts only


@dataclass
class PipelineRunSummary:
    iso_date: str
    discovered_site_count: int
    analysis_batch: AnalysisBatchResult
    embedder_name: str
    category_results: list[CategoryAnalysisResult] = field(default_factory=list)
    written_file_paths: list[Path] = field(default_factory=list)
    site_exclusions: list[SiteExclusion] = field(default_factory=list)


def collect_cached_analyses(site_input_bundles: list[SiteInputBundle], results_directory: Path) -> AnalysisBatchResult:
    """--skip-analysis: whatever is already cached is used, everything else stays pending (no API call)."""
    batch_result = AnalysisBatchResult()
    for site_input_bundle in site_input_bundles:
        cached_analysis = load_cached_analysis(build_cache_file_path(results_directory, site_input_bundle.business_target))
        if is_cached_analysis_reusable(cached_analysis):
            assert cached_analysis is not None
            batch_result.site_analyses.append(cached_analysis)
            batch_result.reused_from_cache_count += 1
        elif cached_analysis is not None and cached_analysis.analysis_status == AnalysisStatus.FAILED:
            batch_result.site_analyses.append(cached_analysis)
            batch_result.failed_count += 1
        else:
            batch_result.pending_domains.append(site_input_bundle.business_target.normalized_domain)
    return batch_result


def _build_category_result(
    vertical_category: VerticalCategory,
    completed_analyses: list[CachedSiteAnalysis],
    bundles_by_domain: dict[tuple[VerticalCategory, str], SiteInputBundle],
    failed_sites: list[FailedSiteRecord],
    image_embedder: ImageEmbedder,
) -> Optional[CategoryAnalysisResult]:
    """Embeddings, features, clustering, profiles and thumbnails of one vertical category."""
    usable_analyses: list[CachedSiteAnalysis] = []
    mobile_fold_images = []
    wireframe_images = []
    desktop_thumbnail_uris: list[str] = []
    mobile_thumbnail_uris: list[str] = []
    for cached_analysis in completed_analyses:
        site_input_bundle = bundles_by_domain[(vertical_category, cached_analysis.business_target.normalized_domain)]
        site_assets = site_input_bundle.site_assets
        try:
            mobile_fold_image = load_screenshot_image(site_assets.mobile_fold_path, "mobile_fold.png")
            mobile_full_image = load_screenshot_image(site_assets.mobile_full_path, "mobile_full.png")
        except PipelineError as pipeline_error:
            failed_sites.append(FailedSiteRecord(cached_analysis.business_target.normalized_domain, pipeline_error.error_code, pipeline_error.message))
            continue
        usable_analyses.append(cached_analysis)
        mobile_fold_images.append(mobile_fold_image)
        wireframe_images.append(build_blurred_layout_wireframe(mobile_full_image))
        mobile_thumbnail_uris.append(create_thumbnail_data_uri(mobile_fold_image, THUMBNAIL_MOBILE_WIDTH_PX))
        try:
            desktop_image = load_screenshot_image(site_assets.desktop_fold_path, "desktop_fold.png")
            desktop_thumbnail_uris.append(create_thumbnail_data_uri(desktop_image, THUMBNAIL_DESKTOP_WIDTH_PX))
        except PipelineError:
            desktop_thumbnail_uris.append("")
    if not usable_analyses:
        return None

    logger.info(
        "%s: embedding %d screenshots (%s), then clustering...",
        vertical_category.value, len(usable_analyses), image_embedder.embedder_name,
    )
    holistic_analyses = [cached_analysis.holistic_analysis for cached_analysis in usable_analyses]
    assert all(analysis is not None for analysis in holistic_analyses)
    business_targets = [cached_analysis.business_target for cached_analysis in usable_analyses]
    performance_weights = compute_performance_weights(business_targets)

    feature_matrix = build_combined_feature_matrix(
        mobile_fold_embeddings=image_embedder.embed_images(mobile_fold_images),
        wireframe_embeddings=image_embedder.embed_images(wireframe_images),
        structural_feature_matrix=normalize_feature_matrix(build_structural_feature_matrix(holistic_analyses)),
    )
    clustering_result: ClusteringResult = select_optimal_clusters(feature_matrix)

    cluster_members = [
        ClusterMember(business_target, holistic_analysis, performance_weights[business_target.normalized_domain])
        for business_target, holistic_analysis in zip(business_targets, holistic_analyses)
    ]
    members_by_cluster_index: dict[int, list[ClusterMember]] = {}
    for member, cluster_index in zip(cluster_members, clustering_result.cluster_labels):
        members_by_cluster_index.setdefault(int(cluster_index), []).append(member)
    cluster_profiles = build_cluster_profiles(members_by_cluster_index, aggregate_cluster_insights)
    label_by_cluster_index = {profile.cluster_index: profile.hebrew_label for profile in cluster_profiles}

    site_records = [
        SiteReportRecord(
            business_target=member.business_target,
            cluster_index=int(cluster_index),
            cluster_label=label_by_cluster_index[int(cluster_index)],
            holistic_analysis=member.holistic_analysis,
            mobile_thumbnail_data_uri=mobile_thumbnail_uri,
            desktop_thumbnail_data_uri=desktop_thumbnail_uri,
        )
        for member, cluster_index, mobile_thumbnail_uri, desktop_thumbnail_uri in zip(
            cluster_members, clustering_result.cluster_labels, mobile_thumbnail_uris, desktop_thumbnail_uris
        )
    ]
    return CategoryAnalysisResult(
        vertical_category=vertical_category,
        site_records=site_records,
        cluster_members=cluster_members,
        cluster_profiles=cluster_profiles,
        category_insights=aggregate_cluster_insights(cluster_members),
        clustering_result=clustering_result,
        embedder_name=image_embedder.embedder_name,
        failed_sites=failed_sites,
        cluster_facts=compute_all_cluster_facts(members_by_cluster_index),
    )


def write_cluster_assignments(category_result: CategoryAnalysisResult, results_directory: Path, report_iso_date: str) -> Path:
    clustering_result = category_result.clustering_result
    assignments_payload = {
        "report_iso_date": report_iso_date,
        "vertical_category": category_result.vertical_category.value,
        "embedder_name": category_result.embedder_name,
        "clustering": {
            "algorithm_name": clustering_result.algorithm_name,
            "parameter_description": clustering_result.parameter_description,
            "cluster_count": clustering_result.cluster_count,
            "composite_score": round(clustering_result.composite_score, 6),
            "is_fallback": clustering_result.is_fallback,
            "fallback_reason": clustering_result.fallback_reason,
        },
        "evaluated_candidates": [
            {
                "algorithm_name": candidate.algorithm_name,
                "parameter_description": candidate.parameter_description,
                "cluster_count": candidate.cluster_count,
                "silhouette_score": round(candidate.silhouette_score, 6),
                "calinski_harabasz_score": round(candidate.calinski_harabasz_score, 6),
                "cluster_balance_score": round(candidate.cluster_balance_score, 6),
                "composite_score": round(candidate.composite_score, 6),
            }
            for candidate in clustering_result.evaluated_candidates
        ],
        "assignments": [
            {
                "normalized_domain": record.business_target.normalized_domain,
                "cluster_index": record.cluster_index,
                "cluster_label": record.cluster_label,
            }
            for record in category_result.site_records
        ],
    }
    output_path = results_directory / category_result.vertical_category.value / "cluster_assignments.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(assignments_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path


def run_visual_intelligence_pipeline(
    options: PipelineOptions,
    vision_client: Optional[HolisticVisionClient],
    image_embedder: ImageEmbedder,
) -> PipelineRunSummary:
    iso_date = options.iso_date or datetime.date.today().isoformat()
    discovery_result = discover_sites(
        options.output_directory,
        options.vertical_category_filter,
        options.limit_per_vertical_category,
        options.exclusion_rules,
        options.is_limited_to_targets,
    )
    site_input_bundles = discovery_result.site_input_bundles
    logger.info(
        "discovered %d site folders under %s (%d excluded: stores, portals, dead domains)",
        len(site_input_bundles), options.output_directory, len(discovery_result.site_exclusions),
    )

    if options.skip_analysis:
        analysis_batch = collect_cached_analyses(site_input_bundles, options.results_directory)
    else:
        if vision_client is None:
            raise PipelineError(PipelineErrorCode.MISSING_API_KEY_ERROR, "a vision client is required unless skip_analysis is set")
        analysis_batch = analyze_all_sites(site_input_bundles, vision_client, options.results_directory, iso_date)
    logger.info(
        "analysis step finished: %d from cache, %d new, %d failed, %d pending",
        analysis_batch.reused_from_cache_count, analysis_batch.newly_analyzed_count,
        analysis_batch.failed_count, len(analysis_batch.pending_domains),
    )

    bundles_by_domain = {
        (bundle.business_target.vertical_category, bundle.business_target.normalized_domain): bundle for bundle in site_input_bundles
    }
    run_summary = PipelineRunSummary(
        iso_date=iso_date,
        discovered_site_count=len(site_input_bundles),
        analysis_batch=analysis_batch,
        embedder_name=image_embedder.embedder_name,
        site_exclusions=discovery_result.site_exclusions,
    )
    is_synthesis_blocked = False
    for vertical_category in VerticalCategory:
        category_analyses = [
            cached_analysis
            for cached_analysis in analysis_batch.site_analyses
            if cached_analysis.business_target.vertical_category == vertical_category
        ]
        completed_analyses = [
            cached_analysis
            for cached_analysis in category_analyses
            if cached_analysis.analysis_status == AnalysisStatus.COMPLETED and cached_analysis.holistic_analysis is not None
        ]
        failed_sites = [
            FailedSiteRecord(cached_analysis.business_target.normalized_domain, cached_analysis.error_code, cached_analysis.error_message or "")
            for cached_analysis in category_analyses
            if cached_analysis.analysis_status == AnalysisStatus.FAILED
        ]
        if not completed_analyses:
            continue
        category_result = _build_category_result(vertical_category, completed_analyses, bundles_by_domain, failed_sites, image_embedder)
        if category_result is None:
            continue
        run_summary.category_results.append(category_result)
        if options.synthesize_blueprints and not is_synthesis_blocked:
            category_result.blueprint_outcome = synthesize_vertical_blueprints(
                vertical_category,
                category_result.cluster_facts,
                category_result.cluster_members,
                vision_client,
                build_clusters_directory(options.results_directory, vertical_category.value),
            )
            is_synthesis_blocked = is_run_level_failure(category_result.blueprint_outcome)  # quota/key problem: no more calls this run
        run_summary.written_file_paths.append(write_insights_markdown(category_result, options.results_directory, iso_date))
        run_summary.written_file_paths.append(write_cluster_assignments(category_result, options.results_directory, iso_date))
        run_summary.written_file_paths.extend(write_cluster_directories(category_result, options.results_directory))

    if run_summary.category_results:
        run_summary.written_file_paths.append(write_visual_clusters_html(run_summary.category_results, options.results_directory, iso_date))
    run_summary.written_file_paths.append(write_run_summary(run_summary, options.results_directory))
    return run_summary


def write_run_summary(run_summary: PipelineRunSummary, results_directory: Path) -> Path:
    analysis_batch = run_summary.analysis_batch
    summary_payload = {
        "report_iso_date": run_summary.iso_date,
        "discovered_site_count": run_summary.discovered_site_count,
        "embedder_name": run_summary.embedder_name,
        "reused_from_cache_count": analysis_batch.reused_from_cache_count,
        "newly_analyzed_count": analysis_batch.newly_analyzed_count,
        "failed_count": analysis_batch.failed_count,
        "was_stopped_by_rate_limit": analysis_batch.was_stopped_by_rate_limit,
        "stop_error_code": analysis_batch.stop_error_code.value if analysis_batch.stop_error_code else None,
        "pending_domains": analysis_batch.pending_domains,
        "excluded_site_count": len(run_summary.site_exclusions),
        "excluded_sites": [
            {
                "vertical_category": exclusion.vertical_category.value,
                "normalized_domain": exclusion.normalized_domain,
                "exclusion_reason": exclusion.exclusion_reason.value,
            }
            for exclusion in run_summary.site_exclusions
        ],
        "failed_sites": [
            {
                "vertical_category": cached_analysis.business_target.vertical_category.value,
                "normalized_domain": cached_analysis.business_target.normalized_domain,
                "error_code": cached_analysis.error_code.value if cached_analysis.error_code else None,
                "error_message": cached_analysis.error_message,
            }
            for cached_analysis in analysis_batch.site_analyses
            if cached_analysis.analysis_status == AnalysisStatus.FAILED
        ],
        "blueprints": {
            result.vertical_category.value: {
                "status": result.blueprint_outcome.status.value,
                "was_cache_hit": result.blueprint_outcome.was_cache_hit,
                "api_call_count": result.blueprint_outcome.api_call_count,
                "blueprint_count": len(result.blueprint_outcome.blueprints),
                "error_code": result.blueprint_outcome.error_code.value if result.blueprint_outcome.error_code else None,
                "error_message": result.blueprint_outcome.error_message,
            }
            for result in run_summary.category_results
            if result.blueprint_outcome is not None
        },
        "clustered_site_count_per_category": {
            result.vertical_category.value: len(result.site_records) for result in run_summary.category_results
        },
    }
    output_path = results_directory / "run_summary.json"
    results_directory.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path
