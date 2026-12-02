"""One place that wraps every agent call: cache lookup, hard timeout (via the shared client), bounded retries and model failover
(inside the client), errors.log, live progress and call counting. A failed agent returns None; the pipeline keeps going."""

import datetime
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, TypeVar

from pydantic import BaseModel

from visual_intelligence.cluster_insights.config import AGENT_HTTP_TIMEOUT_SECONDS, INSIGHTS_PROMPT_VERSION
from visual_intelligence.cluster_insights.llm.agent_cache import AgentCache
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode

logger = logging.getLogger("cluster_insights")

ResponseModelT = TypeVar("ResponseModelT", bound=BaseModel)
RUN_LEVEL_ERROR_CODES = frozenset(
    {PipelineErrorCode.VLM_RATE_LIMIT_ERROR, PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR, PipelineErrorCode.VLM_AUTHENTICATION_ERROR}
)


@dataclass
class PlannedCall:
    label: str
    is_dependent: bool  # True: its input is produced by an earlier agent that has no cached answer yet, so its cache state is unknown


@dataclass
class RunStats:
    api_call_count: int = 0
    cache_hit_count: int = 0
    failure_count: int = 0
    planned_calls: list[PlannedCall] = field(default_factory=list)


class AgentRunContext:
    def __init__(
        self,
        cache: AgentCache,
        client: Optional[Any],
        errors_log_path: Path,
        is_dry_run: bool = False,
        total_steps: int = 0,
        timeout_seconds: float = AGENT_HTTP_TIMEOUT_SECONDS,
        clock_function: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cache = cache
        self.client = client
        self.errors_log_path = errors_log_path
        self.is_dry_run = is_dry_run
        self.total_steps = total_steps
        self.timeout_seconds = timeout_seconds
        self._clock_function = clock_function
        self.stats = RunStats()
        self.step_number = 0
        self.blocked_reason: Optional[str] = None  # set after a quota / key failure: no further calls are made

    @property
    def is_blocked(self) -> bool:
        return self.blocked_reason is not None

    def _progress_prefix(self) -> str:
        return f"[{self.step_number}/{self.total_steps}]" if self.total_steps else f"[{self.step_number}]"

    def log_error(self, label: str, error_code: str, message: str) -> None:
        self.errors_log_path.parent.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.datetime.now().isoformat(timespec="seconds")
        with self.errors_log_path.open("a", encoding="utf-8") as errors_log:
            errors_log.write(f"{timestamp} | {label} | {error_code} | {message}\n")

    def record_dependent_call(self, label: str) -> None:
        """Dry run: a call whose prompt cannot be built yet because an upstream answer is not cached."""
        self.step_number += 1
        self.stats.planned_calls.append(PlannedCall(label, is_dependent=True))
        logger.info("%s %s ... תלוי בשלב קודם שעדיין אין לו תשובה ב-cache (ייספר כקריאת API)", self._progress_prefix(), label)

    def run_agent(self, agent_name: str, label: str, prompt_text: str, response_model: type[ResponseModelT]) -> Optional[ResponseModelT]:
        self.step_number += 1
        key = self.cache.build_key(agent_name, INSIGHTS_PROMPT_VERSION, prompt_text)
        cached_response = self.cache.load(agent_name, key, response_model)
        if cached_response is not None:
            self.stats.cache_hit_count += 1
            logger.info("%s %s ... נשמר ב-cache (0 קריאות API)", self._progress_prefix(), label)
            return cached_response
        if self.is_dry_run:
            self.stats.planned_calls.append(PlannedCall(label, is_dependent=False))
            logger.info("%s %s ... לא ב-cache: תבוצע קריאת API", self._progress_prefix(), label)
            return None
        if self.is_blocked:
            logger.warning("%s %s ... דילוג: %s", self._progress_prefix(), label, self.blocked_reason)
            return None
        if self.client is None:
            self.stats.failure_count += 1
            self.log_error(label, PipelineErrorCode.MISSING_API_KEY_ERROR.value, "no Gemini client")
            return None

        logger.info("%s %s ... קריאת API (timeout %.0f שניות)", self._progress_prefix(), label, self.timeout_seconds)
        started_at_seconds = self._clock_function()
        self.stats.api_call_count += 1
        try:
            response = self.client.generate_structured(prompt_text, response_model, self.timeout_seconds)
        except PipelineError as pipeline_error:
            self.stats.failure_count += 1
            self.log_error(label, pipeline_error.error_code.value, pipeline_error.message[:500])
            logger.error("%s %s ... נכשל: %s (נרשם ב-errors.log, ממשיכים הלאה)", self._progress_prefix(), label, pipeline_error.error_code.value)
            if pipeline_error.error_code in RUN_LEVEL_ERROR_CODES:
                self.blocked_reason = f"{pipeline_error.error_code.value}: אין טעם בקריאות נוספות בריצה הזו"
            return None
        self.cache.save(agent_name, key, response)
        logger.info(
            "%s %s ... הושלם ב-%.1f שניות (מודל %s, קריאות API עד כה: %d)",
            self._progress_prefix(), label, self._clock_function() - started_at_seconds, getattr(self.client, "model_name", "?"), self.stats.api_call_count,
        )
        return response
