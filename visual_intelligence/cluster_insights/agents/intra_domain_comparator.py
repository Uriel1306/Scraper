"""Agent 2 - Intra-Domain Comparator: ONE call per vertical, over its regular clusters only (outliers never skew it)."""

from typing import Any, Optional

from visual_intelligence.cluster_insights.agents.prompts import assemble_prompt
from visual_intelligence.cluster_insights.agents.schemas import DomainComparison
from visual_intelligence.cluster_insights.llm.structured_agent_call import AgentRunContext
from visual_intelligence.cluster_insights.loaders.digest_builder import ClusterDigest, VerticalDigest


def build_domain_prompt(
    vertical_category: str, cluster_inputs: list[dict[str, Any]], vertical_digest: VerticalDigest, outlier_keys: list[str]
) -> tuple[str, str]:
    instructions = (
        f"TASK: describe the vertical '{vertical_category}' as a whole and compare its regular clusters with each other. Write (1) the "
        "vertical's identity and shared DNA, (2) for EACH of the 11 parameters (architecture, scroll_journey, blocks, ctas, "
        "visual_design, colors_typography, tone_of_voice, value_proposition, deep_content, features, variation_space, in this order, "
        "exactly one entry each): what ALL clusters share, and how the clusters differ (name the cluster keys; with a single cluster "
        "write that there is nothing to compare), (3) what sets each cluster apart from its siblings and when it is the right "
        "choice, (4) what is mandatory versus a free choice, and short iron rules. Use the clusters' profiles (already verified; their "
        "figures are inserted) and the key stats; for a figure of one cluster use that cluster's stat id, for the whole vertical use "
        "the vertical stat ids. Return one 'differences' item per cluster with the exact cluster_key."
        + (f" The outlier clusters {', '.join(outlier_keys)} are deliberately excluded; do not mention their numbers." if outlier_keys else "")
    )
    payload = {"vertical": vertical_category, "clusters": cluster_inputs, "vertical_stats": vertical_digest.to_prompt_payload(key_stats_only=True)}
    return assemble_prompt(instructions, payload)


def build_cluster_input(digest: ClusterDigest, resolved_profile: dict[str, Any]) -> dict[str, Any]:
    return {
        "cluster_key": digest.cluster_key,
        "label_he": digest.label_he,
        "site_count": digest.member_count,
        "profile": resolved_profile,
        "key_stats": digest.to_prompt_payload(key_stats_only=True)["stats"],
    }


def run_intra_domain_comparator(
    context: AgentRunContext,
    vertical_category: str,
    cluster_inputs: list[dict[str, Any]],
    vertical_digest: VerticalDigest,
    outlier_keys: list[str],
) -> tuple[Optional[DomainComparison], str]:
    prompt_text, payload_text = build_domain_prompt(vertical_category, cluster_inputs, vertical_digest, outlier_keys)
    comparison = context.run_agent("domain_comparison", f"השוואה תוך-תחומית: {vertical_category} ({len(cluster_inputs)} קלאסטרים)", prompt_text, DomainComparison)
    return comparison, payload_text
