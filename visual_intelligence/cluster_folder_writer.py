"""results/<vertical>/clusters/cluster_<index>/: one self-contained folder per cluster, written next to (never into)
cluster_assignments.json:

    clusters/index.json            overview of the vertical: clusters, blueprint status, cache key
    clusters/synthesis_state.json  cache of the LLM synthesis (see blueprint_synthesizer)
    clusters/cluster_<n>/facts.json      exact, deterministic statistics (always)
    clusters/cluster_<n>/members.json    the member sites with their Google data and full holistic analysis (always)
    clusters/cluster_<n>/blueprint.json  the code-ready ClusterBlueprint (only when the synthesis produced it)"""

import json
import re
import shutil
from pathlib import Path

from visual_intelligence.blueprint_models import BlueprintOutcome, ClusterBlueprint, ClusterFacts
from visual_intelligence.config import CLUSTERS_DIRECTORY_NAME
from visual_intelligence.report_writer import CategoryAnalysisResult

CLUSTER_DIRECTORY_PATTERN = re.compile(r"^cluster_\d+$")


def build_clusters_directory(results_directory: Path, vertical_category_value: str) -> Path:
    return results_directory / vertical_category_value / CLUSTERS_DIRECTORY_NAME


def write_json_file(file_path: Path, payload: object) -> Path:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return file_path


def remove_stale_cluster_directories(clusters_directory: Path) -> None:
    """Cluster numbers are not stable between runs: folders of an earlier clustering must not linger next to the new ones."""
    if not clusters_directory.is_dir():
        return
    for child_path in clusters_directory.iterdir():
        if child_path.is_dir() and CLUSTER_DIRECTORY_PATTERN.match(child_path.name):
            shutil.rmtree(child_path)


def build_members_payload(category_result: CategoryAnalysisResult, facts: ClusterFacts, cluster_label: str) -> dict:
    vertical_value = category_result.vertical_category.value
    members_payload = []
    for member, record in zip(category_result.cluster_members, category_result.site_records):
        if record.cluster_index != facts.cluster_index:
            continue
        members_payload.append(
            {
                "normalized_domain": member.business_target.normalized_domain,
                "business_target": member.business_target.model_dump(mode="json"),
                "performance_weight": round(member.performance_weight, 4),
                "analysis_cache_file": f"../../{member.business_target.normalized_domain}.analysis.json",  # relative to this folder
                "holistic_analysis": member.holistic_analysis.model_dump(mode="json"),
            }
        )
    domain_order = {domain: position for position, domain in enumerate(facts.member_domains)}  # same order as facts.json / blueprint.json
    members_payload.sort(key=lambda entry: domain_order[entry["normalized_domain"]])
    return {
        "vertical_category": vertical_value,
        "cluster_index": facts.cluster_index,
        "cluster_label_he": cluster_label,
        "member_count": len(members_payload),
        "members": members_payload,
    }


def write_cluster_directories(category_result: CategoryAnalysisResult, results_directory: Path) -> list[Path]:
    """Returns every written file path. Idempotent: running again with the same clustering rewrites the same files."""
    vertical_value = category_result.vertical_category.value
    clusters_directory = build_clusters_directory(results_directory, vertical_value)
    remove_stale_cluster_directories(clusters_directory)
    outcome: BlueprintOutcome | None = category_result.blueprint_outcome
    blueprint_by_cluster_index: dict[int, ClusterBlueprint] = {blueprint.cluster_index: blueprint for blueprint in outcome.blueprints} if outcome else {}
    label_by_cluster_index = {profile.cluster_index: profile.hebrew_label for profile in category_result.cluster_profiles}

    written_paths: list[Path] = []
    index_entries = []
    for facts in category_result.cluster_facts:
        cluster_directory = clusters_directory / f"cluster_{facts.cluster_index}"
        cluster_label = label_by_cluster_index.get(facts.cluster_index, "")
        written_paths.append(write_json_file(cluster_directory / "facts.json", facts.model_dump(mode="json")))
        written_paths.append(write_json_file(cluster_directory / "members.json", build_members_payload(category_result, facts, cluster_label)))
        blueprint = blueprint_by_cluster_index.get(facts.cluster_index)
        if blueprint is not None:
            written_paths.append(write_json_file(cluster_directory / "blueprint.json", blueprint.model_dump(mode="json")))
        index_entries.append(
            {
                "cluster_index": facts.cluster_index,
                "directory": f"cluster_{facts.cluster_index}",
                "cluster_label_he": cluster_label,
                "member_domains": facts.member_domains,
                "has_blueprint": blueprint is not None,
                "archetype_slug": blueprint.archetype_slug if blueprint else None,
            }
        )
    written_paths.append(
        write_json_file(
            clusters_directory / "index.json",
            {
                "vertical_category": vertical_value,
                "blueprint_status": outcome.status.value if outcome else None,
                "blueprint_cache_key": outcome.cache_key if outcome else None,
                "blueprint_was_cache_hit": outcome.was_cache_hit if outcome else False,
                "blueprint_model_name": outcome.model_name if outcome else None,
                "blueprint_error_code": outcome.error_code.value if outcome and outcome.error_code else None,
                "blueprint_error_message": outcome.error_message if outcome else None,
                "clusters": index_entries,
            },
        )
    )
    return written_paths
