"""Gemini access behind a small protocol, so the pipeline (and its tests) never depend on the network.

Free-tier discipline and "never look frozen":
- every HTTP call has a hard timeout (API_HTTP_TIMEOUT_SECONDS): a hung socket fails cleanly instead of blocking for minutes;
- calls to one model are spaced API_RATE_LIMIT_DELAY_SECONDS apart;
- an ordered chain of free-tier models is used: a model that answers 429 or 503 is skipped at once (no retry on an
  overloaded model); only when EVERY model failed is there a short backoff and another round (at most API_MAX_RETRY_COUNT);
- a retired model (404), a model without free-tier quota (limit: 0) and a used-up daily quota drop that model for the rest of
  the run; an invalid key (401/403) raises at once; when no model is left the error is raised and the batch stops."""

import logging
import random
import re
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Optional, Protocol, Sequence, TypeVar

from pydantic import BaseModel

from visual_intelligence.config import (
    API_HTTP_TIMEOUT_SECONDS,
    API_MAX_RETRY_COUNT,
    API_RATE_LIMIT_DELAY_SECONDS,
    API_RETRY_BACKOFF_SECONDS,
    GEMINI_MODEL_CHAIN,
    GEMINI_THINKING_LEVEL,
    MAX_PROVIDER_SUGGESTED_RETRY_WAIT_SECONDS,
)
from visual_intelligence.json_text_cleaning import extract_json_text
from visual_intelligence.domain_models import (
    HolisticAnalysisRequestPayload,
    HolisticAnalysisResponse,
    PipelineError,
    PipelineErrorCode,
)

logger = logging.getLogger(__name__)

ResponseModelT = TypeVar("ResponseModelT", bound=BaseModel)

MAX_TIMEOUT_ATTEMPTS = 2  # a model that timed out is tried once more, never more: each attempt costs a full timeout
ERROR_TEXT_LENGTH_IN_LOG_CHARS = 400


def use_operating_system_trust_store() -> bool:
    """Make Python's TLS stack trust what the operating system trusts (certificate verification stays ON).
    Needed behind antivirus / corporate proxies that re-sign HTTPS with a root certificate that Python's bundled
    certifi list does not know: without it every Gemini call fails with CERTIFICATE_VERIFY_FAILED. Returns False
    when the optional truststore package is unavailable (the default certificate list is then used)."""
    try:
        import truststore

        truststore.inject_into_ssl()
        return True
    except ImportError:
        return False


def create_genai_client(api_key: Optional[str], http_timeout_seconds: float = API_HTTP_TIMEOUT_SECONDS) -> Any:
    if not api_key:
        raise PipelineError(
            PipelineErrorCode.MISSING_API_KEY_ERROR,
            "GEMINI_API_KEY is not set (copy .env.example to .env and fill it in)",
        )
    use_operating_system_trust_store()  # before the SDK builds its HTTP client
    from google import genai  # imported lazily so that unit tests never need network or credentials
    from google.genai import types

    return genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=int(http_timeout_seconds * 1000)))  # milliseconds


class HolisticVisionClient(Protocol):
    model_name: str

    def analyze(self, request_payload: HolisticAnalysisRequestPayload) -> HolisticAnalysisResponse: ...


# ---------------------------------------------------------------------------
# Error classification (the SDK raises its own error types: classify by status code and message)
# ---------------------------------------------------------------------------


def _status_code_of(raised_error: Exception) -> Optional[int]:
    status_code = getattr(raised_error, "code", None) or getattr(raised_error, "status_code", None)
    return status_code if isinstance(status_code, int) else None


def is_rate_limit_error(raised_error: Exception) -> bool:
    error_text = str(raised_error)
    return _status_code_of(raised_error) == 429 or "RESOURCE_EXHAUSTED" in error_text or re.search(r"\b429\b", error_text) is not None


def is_daily_quota_error(raised_error: Exception) -> bool:
    """Per-day quota (RPD): waiting a minute cannot help, so the model is dropped for the run."""
    return re.search(r"PerDay|per day|requests per day|daily", str(raised_error), re.IGNORECASE) is not None


def has_no_free_tier_quota(raised_error: Exception) -> bool:
    """'limit: 0' in a quota error means this model has no free-tier allowance for the key at all."""
    return re.search(r"limit['\"]?\s*:\s*0\b", str(raised_error)) is not None


def is_model_unavailable_error(raised_error: Exception) -> bool:
    error_text = str(raised_error)
    return _status_code_of(raised_error) == 404 or "NOT_FOUND" in error_text or "no longer available" in error_text


def is_authentication_error(raised_error: Exception) -> bool:
    error_text = str(raised_error)
    return _status_code_of(raised_error) in (401, 403) or any(
        marker in error_text for marker in ("API_KEY_INVALID", "UNAUTHENTICATED", "PERMISSION_DENIED")
    )


def is_timeout_error(raised_error: Exception) -> bool:
    error_text = str(raised_error).lower()
    return (
        "timeout" in type(raised_error).__name__.lower()
        or "timed out" in error_text
        or "deadline_exceeded" in error_text
        or _status_code_of(raised_error) == 504
    )


def is_transient_server_error(raised_error: Exception) -> bool:
    status_code = _status_code_of(raised_error)
    return status_code is not None and 500 <= status_code < 600


def extract_suggested_retry_delay_seconds(raised_error: Exception) -> Optional[float]:
    """Gemini says how long to wait: 'Please retry in 23.4s' or "'retryDelay': '23s'"."""
    match = re.search(r"retry in ([\d.]+)\s*s|retryDelay['\"]?\s*:\s*['\"]?([\d.]+)s", str(raised_error), re.IGNORECASE)
    if match is None:
        return None
    return float(match.group(1) or match.group(2))


def classify_request_error(raised_error: Exception) -> Optional[PipelineError]:
    """The non-retryable failures as semantic PipelineErrors; None for everything that may be retried or is generic."""
    short_message = str(raised_error)[:ERROR_TEXT_LENGTH_IN_LOG_CHARS]
    if is_authentication_error(raised_error):
        return PipelineError(PipelineErrorCode.VLM_AUTHENTICATION_ERROR, f"the API key was rejected: {short_message}")
    if is_rate_limit_error(raised_error) and has_no_free_tier_quota(raised_error):
        return PipelineError(
            PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR, f"this model has no free-tier quota for the key (limit: 0): {short_message}"
        )
    if is_model_unavailable_error(raised_error):
        return PipelineError(PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR, f"the model is not available: {short_message}")
    if is_rate_limit_error(raised_error) and is_daily_quota_error(raised_error):
        return PipelineError(PipelineErrorCode.VLM_RATE_LIMIT_ERROR, f"the daily free-tier quota is used up: {short_message}")
    return None


def build_thinking_config(thinking_level: str) -> Optional[Any]:
    """Gemini 3 'thinking' models can spend minutes reasoning before a structured answer. Describing a page does not need
    deep reasoning, so the level is kept low by default ('default' leaves the model's own setting untouched)."""
    if thinking_level in ("", "default"):
        return None
    from google.genai import types

    return types.ThinkingConfig(thinking_level=types.ThinkingLevel[thinking_level.upper()])


# ---------------------------------------------------------------------------
# The client with its free-tier model chain
# ---------------------------------------------------------------------------


class ModelAttemptKind(str, Enum):
    """Why a model could not answer, which decides whether another model, another round or a stop follows."""

    RATE_LIMITED = "rate_limited"  # 429 (per-minute): worth another try later
    SERVER_BUSY = "server_busy"  # 5xx / 503 "high demand": worth another try later
    TIMED_OUT = "timed_out"
    RETIRED = "retired"  # 404, no free-tier quota (limit: 0) or daily quota used up: skip for the rest of the run


@dataclass
class ModelAttemptFailure:
    kind: ModelAttemptKind
    error_message: str
    pipeline_error: Optional[PipelineError] = None  # the semantic error of a RETIRED model
    suggested_wait_seconds: Optional[float] = None


class GeminiHolisticVisionClient:
    """One multi-image call per site, answered as JSON that is validated against HolisticAnalysisResponse; plus text-only
    structured calls (generate_structured) for the per-vertical blueprint synthesis.

    A chain of free-tier models is used: every model is tried once per round, in order. A model that answers 429 or 503 is
    skipped immediately (no retry on an overloaded model); only when EVERY model of the chain failed does the client wait
    a short backoff (10 s, 20 s, or the wait Gemini suggests) and start the next round, at most max_retry_count rounds.
    Models that are retired or out of daily quota are dropped for the rest of the run; when none is left the error is
    raised, which stops the batch."""

    def __init__(
        self,
        api_key: Optional[str],
        model_name: Optional[str] = None,
        rate_limit_delay_seconds: float = API_RATE_LIMIT_DELAY_SECONDS,
        max_retry_count: int = API_MAX_RETRY_COUNT,
        retry_backoff_seconds: float = API_RETRY_BACKOFF_SECONDS,
        http_timeout_seconds: float = API_HTTP_TIMEOUT_SECONDS,
        thinking_level: str = GEMINI_THINKING_LEVEL,
        sleep_function: Callable[[float], None] = time.sleep,
        clock_function: Callable[[], float] = time.monotonic,
        genai_client: Optional[Any] = None,
        model_names: Optional[Sequence[str]] = None,
        retry_jitter_ratio: float = 0.0,
        random_function: Callable[[], float] = random.random,
    ) -> None:
        """model_name = a single model (no fallback); model_names = an explicit chain; neither = the configured chain."""
        if model_names is not None:
            self.model_names = tuple(model_names)
        elif model_name is not None:
            self.model_names = (model_name,)
        else:
            self.model_names = GEMINI_MODEL_CHAIN
        if not self.model_names:
            raise PipelineError(PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR, "the model chain is empty")
        self._last_used_model_name: Optional[str] = None
        self._genai_client = genai_client if genai_client is not None else create_genai_client(api_key, http_timeout_seconds)
        self._rate_limit_delay_seconds = rate_limit_delay_seconds
        self._max_retry_count = max_retry_count
        self._retry_backoff_seconds = retry_backoff_seconds
        self._http_timeout_seconds = http_timeout_seconds
        self._thinking_level = thinking_level
        self._sleep_function = sleep_function
        self._clock_function = clock_function
        self._last_call_started_at_seconds_by_model: dict[str, float] = {}
        self._retired_models: dict[str, PipelineError] = {}
        self._http_timeout_seconds_for_messages = http_timeout_seconds
        self._retry_jitter_ratio = retry_jitter_ratio  # 0.25 = up to 25 % extra wait, so that parallel runs do not retry in lockstep
        self._random_function = random_function

    @property
    def model_name(self) -> str:
        """The model that produced the latest answer (before any answer: the first model of the chain)."""
        return self._last_used_model_name or self.model_names[0]

    @property
    def retired_model_names(self) -> list[str]:
        return list(self._retired_models)

    # --- public calls -------------------------------------------------------

    def analyze(self, request_payload: HolisticAnalysisRequestPayload) -> HolisticAnalysisResponse:
        model_response = self._generate_with_chain(
            self._build_contents(request_payload), self._build_generation_config(HolisticAnalysisResponse), self._http_timeout_seconds
        )
        return self._read_response(model_response, HolisticAnalysisResponse)

    def generate_structured(self, prompt_text: str, response_model: type[ResponseModelT], http_timeout_seconds: Optional[float] = None) -> ResponseModelT:
        """A text-only structured call (no images) through the same free-tier model chain, with immediate 429/503 failover."""
        timeout_seconds = http_timeout_seconds or self._http_timeout_seconds
        model_response = self._generate_with_chain(
            [prompt_text], self._build_generation_config(response_model, timeout_seconds), timeout_seconds
        )
        return self._read_response(model_response, response_model)

    # --- request building ---------------------------------------------------

    def _wait_for_rate_limit_window(self, model_name: str) -> None:
        last_call_started_at_seconds = self._last_call_started_at_seconds_by_model.get(model_name)
        if last_call_started_at_seconds is None:
            return  # quotas are per model: a model that was not called yet is called at once
        seconds_to_wait = self._rate_limit_delay_seconds - (self._clock_function() - last_call_started_at_seconds)
        if seconds_to_wait > 0:
            self._sleep_function(seconds_to_wait)

    def _build_contents(self, request_payload: HolisticAnalysisRequestPayload) -> list[Any]:
        from google.genai import types

        contents: list[Any] = [request_payload.prompt_text]
        for image_part in request_payload.image_parts:
            contents.append(f"[image: {image_part.label}]")
            contents.append(types.Part.from_bytes(data=image_part.image_bytes, mime_type=image_part.mime_type))
        return contents

    def _build_generation_config(self, response_model: type[BaseModel], http_timeout_seconds: Optional[float] = None) -> Any:
        from google.genai import types

        configuration_arguments: dict[str, Any] = dict(
            response_mime_type="application/json", response_schema=response_model, temperature=0.2
        )
        thinking_config = build_thinking_config(self._thinking_level)
        if thinking_config is not None:
            configuration_arguments["thinking_config"] = thinking_config
        if http_timeout_seconds is not None and http_timeout_seconds != self._http_timeout_seconds:
            configuration_arguments["http_options"] = types.HttpOptions(timeout=int(http_timeout_seconds * 1000))  # a longer text answer
        return types.GenerateContentConfig(**configuration_arguments)

    def _call_model(self, model_name: str, contents: list[Any], generation_config: Any) -> Any:
        self._wait_for_rate_limit_window(model_name)
        self._last_call_started_at_seconds_by_model[model_name] = self._clock_function()
        return self._genai_client.models.generate_content(model=model_name, contents=contents, config=generation_config)

    # --- failure handling ---------------------------------------------------

    def _classify_failure(self, raised_error: Exception) -> ModelAttemptFailure:
        """Failures that end the whole call (rejected key, bad request) are raised here; the rest belong to one model."""
        error_message = str(raised_error)[:ERROR_TEXT_LENGTH_IN_LOG_CHARS]
        non_retryable_error = classify_request_error(raised_error)
        if non_retryable_error is not None:
            if non_retryable_error.error_code == PipelineErrorCode.VLM_AUTHENTICATION_ERROR:
                raise non_retryable_error from raised_error  # the key is wrong for every model
            return ModelAttemptFailure(ModelAttemptKind.RETIRED, error_message, non_retryable_error)
        if is_rate_limit_error(raised_error):
            return ModelAttemptFailure(
                ModelAttemptKind.RATE_LIMITED, error_message, suggested_wait_seconds=extract_suggested_retry_delay_seconds(raised_error)
            )
        if is_timeout_error(raised_error):
            return ModelAttemptFailure(ModelAttemptKind.TIMED_OUT, f"{type(raised_error).__name__}: {error_message}")
        if is_transient_server_error(raised_error):
            return ModelAttemptFailure(ModelAttemptKind.SERVER_BUSY, error_message)
        raise PipelineError(PipelineErrorCode.VLM_REQUEST_ERROR, f"Gemini request failed: {error_message}") from raised_error

    def _compute_round_wait_seconds(self, round_failures: dict[str, ModelAttemptFailure], round_number: int) -> Optional[float]:
        """Pause before the next round; None = a suggested wait is too long, so stop instead of sleeping."""
        suggested_waits = [
            failure.suggested_wait_seconds + 1.0 for failure in round_failures.values() if failure.suggested_wait_seconds is not None
        ]
        if suggested_waits:
            wait_seconds = min(suggested_waits)
        elif all(failure.kind == ModelAttemptKind.TIMED_OUT for failure in round_failures.values()):
            return 0.0  # a timeout already took its time
        else:
            wait_seconds = self._retry_backoff_seconds * 2 ** (round_number - 1)
        if wait_seconds > MAX_PROVIDER_SUGGESTED_RETRY_WAIT_SECONDS:
            return None
        return wait_seconds * (1.0 + self._retry_jitter_ratio * self._random_function())

    def _build_exhausted_error(self, latest_failures: dict[str, ModelAttemptFailure], round_count: int) -> PipelineError:
        """Everything failed: one semantic error that carries the exact message of every model."""
        failures = dict(latest_failures)
        for retired_model_name, retired_error in self._retired_models.items():
            failures.setdefault(retired_model_name, ModelAttemptFailure(ModelAttemptKind.RETIRED, retired_error.message, retired_error))
        details = " | ".join(f"{model_name}: {failure.error_message}" for model_name, failure in failures.items())
        failure_kinds = {failure.kind for failure in failures.values()}
        if ModelAttemptKind.RATE_LIMITED in failure_kinds:
            return PipelineError(
                PipelineErrorCode.VLM_RATE_LIMIT_ERROR, f"all {len(failures)} model(s) rate limited after {round_count} round(s): {details}"
            )
        if failure_kinds == {ModelAttemptKind.RETIRED}:
            retired_codes = {failure.pipeline_error.error_code for failure in failures.values() if failure.pipeline_error is not None}
            error_code = (
                PipelineErrorCode.VLM_RATE_LIMIT_ERROR
                if PipelineErrorCode.VLM_RATE_LIMIT_ERROR in retired_codes
                else PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR
            )
            return PipelineError(error_code, f"no usable model is left in the chain: {details}")
        if ModelAttemptKind.TIMED_OUT in failure_kinds and ModelAttemptKind.SERVER_BUSY not in failure_kinds:
            return PipelineError(
                PipelineErrorCode.VLM_TIMEOUT_ERROR, f"no answer within {self._http_timeout_seconds_for_messages:.0f} s from any model: {details}"
            )
        return PipelineError(PipelineErrorCode.VLM_REQUEST_ERROR, f"all {len(failures)} model(s) failed after {round_count} round(s): {details}")

    def _is_model_usable(self, model_name: str, timeout_counts: dict[str, int]) -> bool:
        return model_name not in self._retired_models and timeout_counts.get(model_name, 0) < MAX_TIMEOUT_ATTEMPTS

    # --- the chain ----------------------------------------------------------

    def _generate_with_chain(self, contents: list[Any], generation_config: Any, timeout_seconds: float) -> Any:
        """The raw SDK response of the first model that answers; raises one PipelineError when the whole chain failed."""
        self._http_timeout_seconds_for_messages = timeout_seconds
        timeout_counts: dict[str, int] = {}
        latest_failures: dict[str, ModelAttemptFailure] = {}
        completed_round_count = 0

        for round_number in range(1, self._max_retry_count + 1):
            completed_round_count = round_number
            round_failures: dict[str, ModelAttemptFailure] = {}
            for model_name in self.model_names:
                if not self._is_model_usable(model_name, timeout_counts):
                    continue
                try:
                    model_response = self._call_model(model_name, contents, generation_config)
                except Exception as raised_error:
                    failure = self._classify_failure(raised_error)
                    round_failures[model_name] = latest_failures[model_name] = failure
                    if failure.kind == ModelAttemptKind.RETIRED:
                        assert failure.pipeline_error is not None
                        self._retired_models[model_name] = failure.pipeline_error
                    elif failure.kind == ModelAttemptKind.TIMED_OUT:
                        timeout_counts[model_name] = timeout_counts.get(model_name, 0) + 1
                    logger.warning("%s: %s - %s", model_name, failure.kind.value, failure.error_message)
                    continue
                self._last_used_model_name = model_name
                return model_response

            models_left = [name for name in self.model_names if self._is_model_usable(name, timeout_counts)]
            retriable_failures = {name: failure for name, failure in round_failures.items() if name in models_left}
            if not models_left or not retriable_failures or round_number == self._max_retry_count:
                break
            wait_seconds = self._compute_round_wait_seconds(retriable_failures, round_number)
            if wait_seconds is None:
                break  # the API asks for a long pause: stop with the exact messages instead of sleeping
            logger.warning(
                "every available model failed (round %d/%d); retrying the chain in %.0f s", round_number, self._max_retry_count, wait_seconds
            )
            if wait_seconds > 0:
                self._sleep_function(wait_seconds)
        raise self._build_exhausted_error(latest_failures, completed_round_count)

    @staticmethod
    def _read_response(model_response: Any, response_model: type[ResponseModelT]) -> ResponseModelT:
        parsed_response = getattr(model_response, "parsed", None)
        if isinstance(parsed_response, response_model):
            return parsed_response
        response_text = getattr(model_response, "text", None)
        if not response_text:
            raise PipelineError(PipelineErrorCode.SCHEMA_VALIDATION_ERROR, "the model returned an empty response")
        try:
            return response_model.model_validate_json(extract_json_text(response_text))  # tolerates a ```json fence around the answer
        except ValueError as validation_error:
            raise PipelineError(
                PipelineErrorCode.SCHEMA_VALIDATION_ERROR,
                f"the model response does not match {response_model.__name__}: {str(validation_error)[:400]}",
            ) from validation_error
