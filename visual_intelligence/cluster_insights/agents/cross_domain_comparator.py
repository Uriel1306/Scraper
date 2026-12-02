"""Agent 3a - Cross-Domain Comparator: ONE call; each vertical is treated as a whole (all its regular clusters together)."""

from typing import Any, Optional

from visual_intelligence.cluster_insights.agents.prompts import assemble_prompt
from visual_intelligence.cluster_insights.agents.schemas import CrossDomainComparison
from visual_intelligence.cluster_insights.llm.structured_agent_call import AgentRunContext
from visual_intelligence.cluster_insights.loaders.digest_builder import VerticalDigest


def build_cross_prompt(vertical_inputs: list[dict[str, Any]]) -> tuple[str, str]:
    instructions = (
        "TASK: compare the verticals with each other, each vertical as ONE whole. Build a comparison table with EXACTLY 11 rows, one "
        "per parameter and in this order (architecture, scroll_journey, blocks, ctas, visual_design, colors_typography, tone_of_voice, "
        "value_proposition, deep_content, features, variation_space), with the reason for each difference from first principles (the customer's situation: urgent problem, a "
        "personal service, or a project to evaluate). Then extract universal laws that hold in EVERY vertical (with the verified "
        "figures that support them and their exceptions) and laws that hold only in one vertical. A vertical missing from the data "
        "gets 'לא קיים בנתונים' in its column. Use vertical stat ids for figures."
    )
    return assemble_prompt(instructions, {"verticals": vertical_inputs})


def build_vertical_input(vertical_digest: VerticalDigest, resolved_comparison: Optional[dict[str, Any]], regular_cluster_count: int, outlier_keys: list[str]) -> dict[str, Any]:
    return {
        "vertical": vertical_digest.vertical_category,
        "site_count_in_regular_clusters": vertical_digest.site_count,
        "regular_cluster_count": regular_cluster_count,
        "excluded_outliers": outlier_keys,
        "key_stats": vertical_digest.to_prompt_payload(key_stats_only=True)["stats"],
        "intra_domain_comparison": resolved_comparison,
    }


def run_cross_domain_comparator(context: AgentRunContext, vertical_inputs: list[dict[str, Any]]) -> tuple[Optional[CrossDomainComparison], str]:
    prompt_text, payload_text = build_cross_prompt(vertical_inputs)
    comparison = context.run_agent("cross_domain_comparison", f"השוואה בין-תחומית ({len(vertical_inputs)} תחומים)", prompt_text, CrossDomainComparison)
    return comparison, payload_text
