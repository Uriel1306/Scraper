"""Finds the Gemini model this API key can really use on the FREE tier.

Guardrails (cost must stay $0.00):
- only gemini-* models of the Flash family that support generateContent are candidates; Pro / Ultra, deep-research,
  TTS, image-generation, live/audio, embedding, robotics, computer-use and unstable aliases (-latest, -exp) are never picked;
- a candidate is accepted only after a tiny structured (response_schema) multimodal call succeeded;
- a model that answers 404, or 429 with 'limit: 0' (no free-tier quota), is skipped; an authentication error or a
  real rate limit stops the search immediately instead of spending more requests.
"""

import io
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from PIL import Image
from pydantic import BaseModel

from visual_intelligence.config import API_RATE_LIMIT_DELAY_SECONDS
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode

EXCLUDED_NAME_TOKENS = frozenset({
    "pro", "ultra", "deep", "research", "embedding", "embeddings", "tts", "image", "images", "imagen", "veo", "live", "audio", "native",
    "transcribe", "robotics", "computer", "learnlm", "aqa", "customtools", "latest", "exp", "experimental", "omni",
})
REQUIRED_NAME_TOKEN = "flash"  # the family with a free tier that is also cheap to run
MODEL_RESOURCE_PREFIX = "models/"
PROBE_PROMPT = "Look at the image. Is it dark, and what is its dominant color? Answer in the requested JSON format."
MAX_VERIFICATION_ATTEMPTS = 3


class ModelProbeResponse(BaseModel):
    is_image_dark: bool
    dominant_color_name: str


@dataclass(frozen=True)
class ModelCandidate:
    model_name: str  # without the "models/" prefix
    display_name: Optional[str]
    version_number: float
    is_preview: bool
    is_flash_lite: bool
    has_snapshot_suffix: bool

    @property
    def rank_key(self) -> tuple:
        """Stable before preview, plain Flash before Flash-Lite (better visual understanding), newest version first."""
        return (self.is_preview, self.is_flash_lite, -self.version_number, self.has_snapshot_suffix, self.model_name)


@dataclass
class ModelSelection:
    selected_model_name: str
    probe_response: ModelProbeResponse
    ranked_candidates: list[ModelCandidate]
    verification_attempts: list[tuple[str, Optional[PipelineErrorCode]]] = field(default_factory=list)


def normalize_model_name(raw_model_name: str) -> str:
    return raw_model_name.removeprefix(MODEL_RESOURCE_PREFIX)


def build_model_candidate(raw_model: Any) -> Optional[ModelCandidate]:
    """None for everything that must never be selected (see the module docstring)."""
    model_name = normalize_model_name(str(getattr(raw_model, "name", "") or ""))
    supported_actions = getattr(raw_model, "supported_actions", None) or getattr(raw_model, "supported_generation_methods", None) or []
    if not model_name.startswith("gemini-") or "generateContent" not in supported_actions:
        return None
    name_tokens = model_name.split("-")
    if REQUIRED_NAME_TOKEN not in name_tokens or EXCLUDED_NAME_TOKENS & set(name_tokens):
        return None
    version_match = re.match(r"gemini-(\d+(?:\.\d+)?)", model_name)
    return ModelCandidate(
        model_name=model_name,
        display_name=getattr(raw_model, "display_name", None),
        version_number=float(version_match.group(1)) if version_match else 0.0,
        is_preview="preview" in name_tokens,
        is_flash_lite="lite" in name_tokens,
        has_snapshot_suffix=bool(re.search(r"-\d{3,}$", model_name)),
    )


def rank_model_candidates(raw_models: Iterable[Any]) -> list[ModelCandidate]:
    candidates = {candidate.model_name: candidate for candidate in map(build_model_candidate, raw_models) if candidate is not None}
    return sorted(candidates.values(), key=lambda candidate: candidate.rank_key)


def build_probe_image_bytes() -> bytes:
    output_buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (12, 12, 40)).save(output_buffer, format="PNG")
    return output_buffer.getvalue()


def verify_model_with_structured_call(genai_client: Any, model_name: str) -> ModelProbeResponse:
    """One tiny call: image input plus a response_schema. Failures are raised as semantic PipelineErrors."""
    from google.genai import types

    from visual_intelligence.vlm_client import classify_request_error, is_rate_limit_error

    try:
        model_response = genai_client.models.generate_content(
            model=model_name,
            contents=[PROBE_PROMPT, types.Part.from_bytes(data=build_probe_image_bytes(), mime_type="image/png")],
            config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=ModelProbeResponse, temperature=0.0),
        )
    except Exception as raised_error:
        non_retryable_error = classify_request_error(raised_error)
        if non_retryable_error is not None:
            raise non_retryable_error from raised_error
        error_code = PipelineErrorCode.VLM_RATE_LIMIT_ERROR if is_rate_limit_error(raised_error) else PipelineErrorCode.VLM_REQUEST_ERROR
        raise PipelineError(error_code, f"probe call failed: {str(raised_error)[:300]}") from raised_error

    parsed_response = getattr(model_response, "parsed", None)
    if isinstance(parsed_response, ModelProbeResponse):
        return parsed_response
    try:
        return ModelProbeResponse.model_validate_json(getattr(model_response, "text", None) or "")
    except ValueError as validation_error:
        raise PipelineError(PipelineErrorCode.SCHEMA_VALIDATION_ERROR, f"the probe response is not valid JSON for the schema: {validation_error}") from validation_error


def select_working_model(
    genai_client: Any,
    preferred_model_name: Optional[str] = None,
    max_verification_attempts: int = MAX_VERIFICATION_ATTEMPTS,
    sleep_function: Callable[[float], None] = time.sleep,
) -> ModelSelection:
    """List the models, rank the free-tier candidates and return the first one that passes the probe. At most
    max_verification_attempts probe calls are spent (the probe is a normal, quota-counted request)."""
    ranked_candidates = rank_model_candidates(genai_client.models.list())
    if not ranked_candidates:
        raise PipelineError(PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR, "the API key lists no usable Gemini Flash model")
    if preferred_model_name:
        preferred_name = normalize_model_name(preferred_model_name)
        ranked_candidates.sort(key=lambda candidate: candidate.model_name != preferred_name)  # stable: keeps the ranking otherwise

    verification_attempts: list[tuple[str, Optional[PipelineErrorCode]]] = []
    for candidate in ranked_candidates[:max_verification_attempts]:
        if verification_attempts:
            sleep_function(API_RATE_LIMIT_DELAY_SECONDS)
        try:
            probe_response = verify_model_with_structured_call(genai_client, candidate.model_name)
        except PipelineError as pipeline_error:
            verification_attempts.append((candidate.model_name, pipeline_error.error_code))
            if pipeline_error.error_code in (PipelineErrorCode.VLM_AUTHENTICATION_ERROR, PipelineErrorCode.VLM_RATE_LIMIT_ERROR):
                raise  # the key is rejected or the quota is used up: more probes would only waste requests
            continue  # retired model, no free tier, temporary overload (503) or an odd answer: try the next candidate
        verification_attempts.append((candidate.model_name, None))
        return ModelSelection(candidate.model_name, probe_response, ranked_candidates, verification_attempts)
    raise PipelineError(
        PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR,
        f"none of the first {len(verification_attempts)} candidates works for this key: {', '.join(name for name, _ in verification_attempts)}",
    )
