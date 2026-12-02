"""One structured LLM call per vertical (all clusters together) that turns the pre-aggregated Python facts into SDUI archetype
presets, with a deterministic cache so that an unchanged clustering costs 0 API calls.

Graceful degradation: nothing here raises. When the free-tier quota is used up, the models are overloaded or the answer is
invalid, the outcome is UNAVAILABLE/PARTIAL; clustering and the deterministic facts stay intact and the next run retries."""

import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from pydantic import ValidationError

from visual_intelligence.blueprint_aggregator import compute_rating_differences
from visual_intelligence.blueprint_builder import build_cluster_blueprints, derive_block_candidates, derive_primary_action
from visual_intelligence.blueprint_models import (
    BlueprintOutcome,
    BlueprintStatus,
    ClusterBlueprint,
    ClusterFacts,
    VerticalSynthesisResponse,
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

SYNTHESIS_INSTRUCTIONS = """You write archetype presets for a Next.js website generator that renders Israeli local-service sites
from a closed set of React blocks (hero, services, pricing, trust_bar, gallery, before_after, reviews, faq, story, dynamic_form,
contact). Below are the clusters (archetypes) of ONE vertical. Every number, count and enum was computed in Python and is exact:
never contradict it, never output statistics. The block order/variants ("blocks"), the CTA action ("cta_primary_action"), the
feature flags and the theme mode are already decided; you write only the language and the colors.

HARD RULES (Python validates them and drops or replaces violations):
- Texts are GENERAL templates. NEVER write a phone number, e-mail, URL, street address, raw digits, or the name of a business or
  owner: the owner supplies those during onboarding. Do not copy scraped H1s or CTA texts; abstract them.
- Natural Hebrew marketing wording is welcome and expected (for example "ברמה הגבוהה ביותר", "ללא פשרות", "שירות אישי"); only
  contact details, raw numbers and names are forbidden.
- Placeholders: badges may use only {rating} {years} {city}; headlines and subheadlines only {service} {city} {years}.
- Do NOT describe CSS, HTML, responsive behavior or accessibility: React components already handle them.

For EVERY cluster (same cluster_index) return:
- archetype_slug (unique snake_case English) and archetype_title_he (short Hebrew name).
- theme: #RRGGBB values for primary, primary_text (text on primary, contrast >= 4.5:1), background (dark for theme_mode DARK, light
  for LIGHT), surface, text (on background, contrast >= 4.5:1), muted_text; derive them from palette_descriptions. font_family is
  exactly one of heebo | assistant | rubik; border_radius exactly one of 4px | 8px | 12px.
- block_notes: one entry for each block listed in "blocks": default_heading_he (Hebrew section heading, at most 60 characters;
  null for hero) and copy_angle_he (one Hebrew sentence on what that block's copy should emphasize).
- cta_label_templates_he: 3-4 Hebrew button labels, at most 25 characters each, fitting cta_primary_action (booking / lead form /
  call), e.g. "קביעת תור אונליין", "לקבלת הצעת מחיר", "חייגו לייעוץ חינם".
- badge_templates_he: 1-4 hero badges, at most 40 characters, e.g. "דירוג {rating} ★ בגוגל", "מעל {years} שנות ניסיון".
- headline_templates_he: 3-4 high-converting H1 templates, at most 80 characters, e.g. "{service} ב{city} - הגעה תוך שעה".
- subheadline_templates_he: 2-3 subheadlines, at most 180 characters.
- empirical_rationale_he: 2-3 Hebrew sentences: why this block order, theme and CTA action fit the cluster, and how it differs
  from sibling clusters (use rating_differences carefully: they describe this sample, not causation).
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
# Prompt (compact: only what the model needs to word the preset)
# ---------------------------------------------------------------------------


def build_prompt_fact_payload(facts: ClusterFacts) -> dict[str, Any]:
    return {
        "cluster_index": facts.cluster_index,
        "vertical_category": facts.vertical_category.value,
        "member_count": facts.member_count,
        "mean_google_rating": facts.mean_google_rating,
        "mean_review_count": facts.mean_review_count,
        "theme_mode": facts.theme_mode.value,
        "whitespace_density": facts.whitespace_density.value,
        "imagery_style": facts.imagery_style.value,
        "primary_cta_placement": facts.primary_cta_placement.value,
        "click_friction": facts.click_friction.value,
        "cta_primary_action": derive_primary_action(facts),
        "value_proposition_framing": facts.value_proposition_framing.value,
        "pricing_transparency": facts.pricing_transparency.value,
        "blocks": [
            {"type": candidate.block_type.value, "variant": candidate.variant, "frequency_ratio": candidate.frequency_ratio}
            for candidate in derive_block_candidates(facts)
        ],
        "observed_cta_copies": [entry.text for entry in facts.canonical_cta_copies],
        "observed_h1_patterns": facts.h1_texts,
        "domain_keywords": [entry.text for entry in facts.shared_hebrew_terms],
        "trust_signals": [entry.text for entry in facts.trust_signals],
        "palette_descriptions": facts.color_palette_descriptions,
        "rating_differences": [difference.model_dump(mode="json") for difference in facts.rating_differences],
    }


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
    try:
        blueprints = build_cluster_blueprints(list(cluster_facts_list), synthesis, known_names)
    except ValueError as build_error:  # pydantic's ValidationError is a ValueError: a preset the schema rejects never crashes the run
        logger.warning("%s: the blueprints could not be built (%s); clusters and facts are kept", vertical_category.value, build_error)
        return BlueprintOutcome(
            status=BlueprintStatus.UNAVAILABLE, cache_key=cache_key, api_call_count=1,
            error_code=PipelineErrorCode.SCHEMA_VALIDATION_ERROR, error_message=f"the blueprints could not be built: {str(build_error)[:300]}",
        )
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
