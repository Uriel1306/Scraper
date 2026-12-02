"""Agent 1 - Cluster Deconstructor & Synthesizer: ONE call per regular cluster. Also the short outlier summarizer: ONE call per
vertical for all of its outlier clusters (fewer than MIN_CLUSTER_SIZE sites)."""

from typing import Optional

from visual_intelligence.cluster_insights.agents.prompts import assemble_prompt
from visual_intelligence.cluster_insights.agents.schemas import ClusterProfile, OutlierBatch, ParameterKey
from visual_intelligence.cluster_insights.config import MIN_CLUSTER_SIZE
from visual_intelligence.cluster_insights.llm.structured_agent_call import AgentRunContext
from visual_intelligence.cluster_insights.loaders.digest_builder import ClusterDigest

PARAMETER_GUIDE = """Analyze these 11 parameters, in exactly this order, one entry each (use the parameter key):
1 architecture: single page vs multi page, the menu structure and the role of each page (stats group 'arch').
2 scroll_journey: what is visible without scrolling (stats group 'fold') and how the page is built top to bottom to create trust and action (group 'blocks', the typical order).
3 blocks: the full map of blocks (hero, services, pricing, about, gallery, before/after, reviews, FAQ, service areas, forms, footer): their order and WHY.
4 ctas: button types (call, WhatsApp, form, booking), placement incl. sticky bars on mobile, friction level, accessibility-button collisions (group 'cta').
5 visual_design: visual style, image types (REAL_FIELD_WORK, OWNER_PORTRAIT, stock...), card structure, hierarchy (group 'design').
6 colors_typography: dominant palette (background, primary, CTA color), contrast, fonts (group 'design', HEX stats).
7 tone_of_voice: address (1st/2nd person, gender, plural), emotional vs urgent-problem-solving appeal, trust proof (group 'tone' and the representative sites' H1/headings/button texts; say so when the data is only headings).
8 value_proposition: what is sold and how, price transparency, packages or free consultation (group 'offer').
9 deep_content: articles, guides, FAQ, professional explanations: what exists (group 'content') and what is missing in the data.
10 features: booking system, calculators, WhatsApp/chat, accessibility plugins and their collisions, maps, integrations (group 'tech').
11 variation_space: what is a must in this kind of site (group 'variation' must-have blocks) versus the different ways sites implement each part."""


def build_cluster_prompt(digest: ClusterDigest) -> tuple[str, str]:
    instructions = (
        f"TASK: deconstruct ONE cluster of {digest.member_count} sites of the vertical '{digest.vertical_category}' "
        "and write its verified profile. Every statistic you need is in the VERIFIED STATS (id, group, what, value).\n"
        f"{PARAMETER_GUIDE}\n"
        "Also write identity_he, dna_summary_he, 5-8 iron_rules_he (short, concrete, each grounded in the data) and honest data_caveats_he "
        "(for example sections that exist only as scraper headings). Return exactly 11 parameters."
    )
    return assemble_prompt(instructions, digest.to_prompt_payload())


def run_cluster_deconstructor(context: AgentRunContext, digest: ClusterDigest) -> tuple[Optional[ClusterProfile], str]:
    """(profile or None, payload JSON used for the number check)."""
    prompt_text, payload_text = build_cluster_prompt(digest)
    profile = context.run_agent("cluster_profile", f"ניתוח קלאסטר {digest.cluster_key} ({digest.member_count} אתרים)", prompt_text, ClusterProfile)
    return profile, payload_text


def missing_parameter_keys(profile: ClusterProfile) -> list[ParameterKey]:
    present = {analysis.parameter for analysis in profile.parameters}
    return [key for key in ParameterKey if key not in present]


def build_outlier_prompt(vertical_category: str, digests: list[ClusterDigest]) -> tuple[str, str]:
    instructions = (
        f"TASK: these clusters of the vertical '{vertical_category}' have fewer than {MIN_CLUSTER_SIZE} sites each, so they are OUTLIERS: "
        "no statistical conclusion can rest on them and they are NOT part of the vertical's comparison. For every cluster write a short, "
        "honest note: its identity, 3-5 notable traits (figures only via [[ID]]), how it differs from the bigger clusters, and why it is "
        "only an anecdote. Return one item per cluster, with the exact cluster_key."
    )
    payload = {"vertical": vertical_category, "outlier_clusters": [digest.to_prompt_payload() for digest in digests]}
    return assemble_prompt(instructions, payload)


def run_outlier_summarizer(context: AgentRunContext, vertical_category: str, digests: list[ClusterDigest]) -> tuple[Optional[OutlierBatch], str]:
    prompt_text, payload_text = build_outlier_prompt(vertical_category, digests)
    batch = context.run_agent("outlier_batch", f"חריגים בתחום {vertical_category} ({len(digests)} קלאסטרים)", prompt_text, OutlierBatch)
    return batch, payload_text
