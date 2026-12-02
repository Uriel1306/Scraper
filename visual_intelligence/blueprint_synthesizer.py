"""One structured LLM call per vertical (all clusters together) that turns the pre-aggregated Python facts into code-ready
blueprints, with a deterministic cache so that an unchanged clustering costs 0 API calls.

Graceful degradation: nothing here raises. When the free-tier quota is used up, the models are overloaded or the answer is
invalid, the outcome is UNAVAILABLE/PARTIAL; clustering and the deterministic facts stay intact and the next run retries."""

import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from pydantic import ValidationError

from visual_intelligence.blueprint_aggregator import compute_rating_differences
from visual_intelligence.blueprint_models import (
    BlueprintOutcome,
    BlueprintStatus,
    ClusterBlueprint,
    ClusterFacts,
    VerticalSynthesisResponse,
    build_cluster_blueprints,
)
from visual_intelligence.blueprint_sanitizer import collect_known_names
from visual_intelligence.config import BLUEPRINT_HTTP_TIMEOUT_SECONDS, BLUEPRINT_PROMPT_VERSION
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode, VerticalCategory
from visual_intelligence.performance_analyzer import ClusterMember

logger = logging.getLogger(__name__)

SYNTHESIS_STATE_FILE_NAME = "synthesis_state.json"
RUN_LEVEL_ERROR_CODES = frozenset(
    {PipelineErrorCode.VLM_RATE_LIMIT_ERROR, PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR, PipelineErrorCode.VLM_AUTHENTICATION_ERROR}
)

SYNTHESIS_INSTRUCTIONS = """You are a senior product designer writing a machine-consumable design spec for a website generator.
Below are the clusters (archetypes) of ONE vertical of Israeli local-service websites. Every number, count, enum value and
list was computed in Python and is exact: never contradict it and never output statistics yourself.

CODE-SAFETY RULES (a generator will paste your text into real sites; Python validates them and drops violations):
- NEVER write a phone number, e-mail, URL, street address, or the name of a specific business or owner. Use placeholders:
  {phone} {email} {website} {address} {owner_name} {business_name} {years} {rating} {review_count} {customer_count} {city} {service}.
  Examples: "חייגו עכשיו {phone}", "לקביעת ייעוץ עם {owner_name}", "מעל {years} שנות ניסיון", "דירוג {rating} בגוגל ({review_count} ביקורות)".
- The cluster facts show OBSERVED traits, including legacy problems (non-responsive pages, cluttered layouts, layout_bug_texts,
  accessibility-button overlap). Do NOT copy those problems. Adopt the cluster's WINNING CONVERSION STRUCTURE (its dominant
  sections and their order, imagery style, value-proposition framing, CTA placement and friction) and FIX the observed bugs.

For EVERY cluster (same cluster_index values) return:
- archetype_slug: unique snake_case English identifier; archetype_title_he: a short Hebrew name.
- color_roles: 4-6 roles (background, surface, text, primary, accent, cta ...). Each has color_description_he (Hebrew), a concrete
  CSS `hex` (#RRGGBB) chosen to match the cluster's color_palette_descriptions and `contrast_text_hex` (#RRGGBB) for text on it,
  reaching contrast >= 4.5:1; contrast_note says how readability is kept.
- max_container_width_px: an integer 960-1440 that fits the cluster's section layouts and whitespace density.
- layout_rules: 4-8 concrete, MODERNIZED CSS / responsive directives (grid columns, spacing scale, sticky bars, breakpoints).
- mobile_ux_guardrails: 3-6 concrete rules that fix this cluster's observed bugs (always include: fluid responsive scaling,
  body font >= 16px on mobile, zero overlap between floating icons and the primary CTA).
- section_notes: for each listed section a Hebrew purpose_he and the concrete required_elements (UI parts).
- button_style_rules: concrete styling and prominence rules for the CTAs (size, color roles, icon, label length, position).
- h1_formula_he: the structural H1 pattern in Hebrew built from placeholders ({service}, {city}, {years}, {value_proposition}),
  abstracted from h1_texts and shared terms; no specific business or owner name.
- empirical_intersection_summary_he: 3-5 Hebrew sentences: what unites the cluster, how it differs from its sibling clusters,
  and which traits go with higher Google ratings or review counts (use rating_differences; they describe this sample and are
  not proof of causation, so word them carefully).
Answer only as JSON matching the response schema."""


# ---------------------------------------------------------------------------
# Deterministic cache key
# ---------------------------------------------------------------------------


def build_canonical_partition(cluster_facts_list: Sequence[ClusterFacts]) -> list[list[str]]:
    """The clustering as a set of member sets: independent of the cluster numbering, which may change between runs."""
    return sorted(sorted(facts.member_domains) for facts in cluster_facts_list)


def build_blueprint_cache_key(vertical_category: VerticalCategory, cluster_facts_list: Sequence[ClusterFacts], prompt_version: str = BLUEPRINT_PROMPT_VERSION) -> str:
    key_material = json.dumps(
        {"vertical_category": vertical_category.value, "partition": build_canonical_partition(cluster_facts_list), "prompt_version": prompt_version},
        ensure_ascii=False, sort_keys=True,
    )
    return hashlib.sha256(key_material.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Prompt (compact: only what the model needs to word the blueprint)
# ---------------------------------------------------------------------------

PROMPT_FACT_FIELDS = (
    "cluster_index", "member_count", "responsive_site_count", "cluttered_site_count", "accessibility_overlap_site_count", "mean_google_rating", "mean_review_count", "theme_mode", "whitespace_density", "imagery_style",
    "mean_aesthetics_score", "mean_mobile_readability_score", "section_facts", "primary_cta_placement", "secondary_cta_placements",
    "click_friction", "canonical_cta_copies", "value_proposition_framing", "pricing_transparency", "required_widgets", "h1_texts",
    "shared_hebrew_terms", "trust_signals", "color_palette_descriptions", "layout_bug_texts", "rating_differences",
)


def build_prompt_fact_payload(facts: ClusterFacts) -> dict[str, Any]:
    dumped_facts = facts.model_dump(mode="json")
    return {field_name: dumped_facts[field_name] for field_name in PROMPT_FACT_FIELDS}


def build_synthesis_prompt(vertical_category: VerticalCategory, cluster_facts_list: Sequence[ClusterFacts], category_members: Sequence[ClusterMember]) -> str:
    payload = {
        "vertical_category": vertical_category.value,
        "category_rating_differences": [difference.model_dump(mode="json") for difference in compute_rating_differences(category_members)],
        "clusters": [build_prompt_fact_payload(facts) for facts in cluster_facts_list],
    }
    return SYNTHESIS_INSTRUCTIONS + "\n\nVERIFIED FACTS (JSON):\n" + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------------------
# State file (cache) of one vertical
# ---------------------------------------------------------------------------


def load_cached_blueprints(state_file_path: Path, cache_key: str, cluster_facts_list: Sequence[ClusterFacts]) -> Optional[BlueprintOutcome]:
    """A COMPLETE state with the same key, re-attached to the CURRENT cluster numbers by member set. None = no valid cache."""
    if not state_file_path.is_file():
        return None
    try:
        raw_state = json.loads(state_file_path.read_text(encoding="utf-8"))
        if raw_state.get("cache_key") != cache_key or raw_state.get("status") != BlueprintStatus.COMPLETE.value:
            return None
        cached_blueprints = [ClusterBlueprint.model_validate(item) for item in raw_state.get("blueprints", [])]
    except (OSError, ValueError, ValidationError, AttributeError):
        return None
    cluster_index_by_member_set = {frozenset(facts.member_domains): facts.cluster_index for facts in cluster_facts_list}
    remapped_blueprints: list[ClusterBlueprint] = []
    for blueprint in cached_blueprints:
        current_cluster_index = cluster_index_by_member_set.get(frozenset(blueprint.member_domains))
        if current_cluster_index is None:
            return None
        remapped_blueprints.append(blueprint.model_copy(update={"cluster_index": current_cluster_index}))
    if len(remapped_blueprints) != len(cluster_facts_list):
        return None
    return BlueprintOutcome(
        status=BlueprintStatus.COMPLETE, blueprints=sorted(remapped_blueprints, key=lambda item: item.cluster_index),
        cache_key=cache_key, was_cache_hit=True, model_name=raw_state.get("model_name"),
    )


def save_blueprint_state(state_file_path: Path, outcome: BlueprintOutcome, cluster_facts_list: Sequence[ClusterFacts]) -> None:
    state_file_path.parent.mkdir(parents=True, exist_ok=True)
    state_payload = {
        "cache_key": outcome.cache_key,
        "prompt_version": BLUEPRINT_PROMPT_VERSION,
        "status": outcome.status.value,
        "model_name": outcome.model_name,
        "canonical_partition": build_canonical_partition(cluster_facts_list),
        "blueprints": [blueprint.model_dump(mode="json") for blueprint in outcome.blueprints],
    }
    state_file_path.write_text(json.dumps(state_payload, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# The synthesis step
# ---------------------------------------------------------------------------


def synthesize_vertical_blueprints(
    vertical_category: VerticalCategory,
    cluster_facts_list: Sequence[ClusterFacts],
    category_members: Sequence[ClusterMember],
    structured_client: Optional[Any],
    clusters_directory: Path,
) -> BlueprintOutcome:
    """Cache hit -> 0 calls. Otherwise ONE call for all clusters of the vertical. Never raises."""
    cache_key = build_blueprint_cache_key(vertical_category, cluster_facts_list)
    state_file_path = clusters_directory / SYNTHESIS_STATE_FILE_NAME
    cached_outcome = load_cached_blueprints(state_file_path, cache_key, cluster_facts_list)
    if cached_outcome is not None:
        logger.info("%s: cluster blueprints unchanged (cache key %s...), 0 API calls", vertical_category.value, cache_key[:10])
        return cached_outcome

    if structured_client is None or not hasattr(structured_client, "generate_structured"):
        return BlueprintOutcome(
            status=BlueprintStatus.UNAVAILABLE, cache_key=cache_key,
            error_message="no Gemini client in this run (--skip-analysis): blueprints are generated by a normal run",
        )

    logger.info("%s: synthesizing %d cluster blueprints in ONE call...", vertical_category.value, len(cluster_facts_list))
    prompt_text = build_synthesis_prompt(vertical_category, cluster_facts_list, category_members)
    try:
        synthesis = structured_client.generate_structured(prompt_text, VerticalSynthesisResponse, BLUEPRINT_HTTP_TIMEOUT_SECONDS)
    except PipelineError as pipeline_error:
        logger.warning("%s: blueprint synthesis skipped (%s); clusters and facts are kept, a re-run retries", vertical_category.value, pipeline_error)
        return BlueprintOutcome(
            status=BlueprintStatus.UNAVAILABLE, cache_key=cache_key, api_call_count=1,
            error_code=pipeline_error.error_code, error_message=pipeline_error.message,
        )

    known_names: set[str] = set()
    for member in category_members:
        known_names |= collect_known_names(member.business_target.business_name, member.business_target.normalized_domain)
    blueprints = build_cluster_blueprints(list(cluster_facts_list), synthesis, known_names)
    status = BlueprintStatus.COMPLETE if len(blueprints) == len(cluster_facts_list) else BlueprintStatus.PARTIAL
    outcome = BlueprintOutcome(
        status=status, blueprints=blueprints, cache_key=cache_key, api_call_count=1,
        model_name=getattr(structured_client, "model_name", None),
    )
    if status == BlueprintStatus.PARTIAL:
        outcome.error_message = f"the model answered for {len(blueprints)} of {len(cluster_facts_list)} clusters; a re-run retries"
        logger.warning("%s: %s", vertical_category.value, outcome.error_message)
    save_blueprint_state(state_file_path, outcome, cluster_facts_list)
    return outcome


def is_run_level_failure(outcome: BlueprintOutcome) -> bool:
    """Quota, retired models or a rejected key: calling again for the next vertical would only waste requests."""
    return outcome.error_code in RUN_LEVEL_ERROR_CODES


def find_blueprint_by_cluster_index(outcome: Optional[BlueprintOutcome]) -> Mapping[int, ClusterBlueprint]:
    return {blueprint.cluster_index: blueprint for blueprint in outcome.blueprints} if outcome is not None else {}
