"""LLM layer: cache, bounded retries with backoff + jitter, hard timeout, JSON clean-up, run-level stop, claim resolver."""

import logging

import pytest

from visual_intelligence.cluster_insights.agents.schemas import OutlierBatch
from visual_intelligence.cluster_insights.llm.agent_cache import AgentCache
from visual_intelligence.cluster_insights.llm.json_cleaning import extract_json_text, parse_json_text
from visual_intelligence.cluster_insights.llm.structured_agent_call import AgentRunContext
from visual_intelligence.cluster_insights.loaders.digest_builder import StatFact
from visual_intelligence.cluster_insights.reporters.claim_resolver import (
    UNRESOLVED_MARKER,
    StatRegistry,
    VerificationNotes,
    collect_allowed_numbers,
    resolve_structure,
    resolve_text,
)
from visual_intelligence.cluster_insights.tests.support import MockInsightsClient
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode
from visual_intelligence.vlm_client import GeminiHolisticVisionClient

EMPTY_BATCH_TEXT = '{"items": []}'


# --- JSON clean-up ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw_text",
    [EMPTY_BATCH_TEXT, f"```json\n{EMPTY_BATCH_TEXT}\n```", f"```\n{EMPTY_BATCH_TEXT}\n```", f"﻿  {EMPTY_BATCH_TEXT}  ", f"הנה התשובה:\n{EMPTY_BATCH_TEXT}\nבהצלחה!"],
)
def test_markdown_fences_and_surrounding_prose_are_cleaned_before_parsing(raw_text):
    assert parse_json_text(raw_text) == {"items": []}
    assert extract_json_text(raw_text) == EMPTY_BATCH_TEXT


def test_text_that_is_not_json_still_fails_cleanly():
    with pytest.raises(ValueError):
        parse_json_text("```json\nnot json at all\n```")


# --- the shared client: retries, backoff + jitter, timeout, fence tolerance ------------------------------------------


class FakeSdkError(Exception):
    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


class FakeTimeoutError(Exception):
    pass


class FakeResponse:
    def __init__(self, text=None, parsed=None) -> None:
        self.text, self.parsed = text, parsed


class FakeModels:
    def __init__(self, outcomes) -> None:
        self.outcomes = list(outcomes)
        self.received_calls = []

    def generate_content(self, model, contents, config):
        self.received_calls.append({"model": model, "contents": contents, "config": config})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeGenaiClient:
    def __init__(self, outcomes) -> None:
        self.models = FakeModels(outcomes)


def build_client(outcomes, **keyword_arguments):
    sleeps: list[float] = []
    client = GeminiHolisticVisionClient(
        api_key="unused", genai_client=FakeGenaiClient(outcomes), model_names=("only-model",), rate_limit_delay_seconds=0.0,
        retry_backoff_seconds=10.0, sleep_function=sleeps.append, **keyword_arguments,
    )
    return client, sleeps


def test_a_fenced_answer_is_parsed_and_the_call_carries_the_hard_timeout():
    client, _ = build_client([FakeResponse(text=f"```json\n{EMPTY_BATCH_TEXT}\n```")], http_timeout_seconds=45.0)
    assert client.generate_structured("prompt", OutlierBatch, 60.0).items == []
    call = client._genai_client.models.received_calls[0]
    assert call["contents"] == ["prompt"] and call["config"].http_options.timeout == 60000  # milliseconds


def test_retry_waits_with_exponential_backoff_plus_jitter_and_then_succeeds():
    client, sleeps = build_client(
        [FakeSdkError("503 UNAVAILABLE", 503), FakeSdkError("503 UNAVAILABLE", 503), FakeResponse(text=EMPTY_BATCH_TEXT)],
        retry_jitter_ratio=0.25, random_function=lambda: 1.0,
    )
    assert client.generate_structured("prompt", OutlierBatch).items == []
    assert sleeps == [12.5, 25.0]  # 10 s and 20 s, each + 25 % jitter


def test_without_jitter_the_backoff_is_unchanged():
    client, sleeps = build_client([FakeSdkError("503", 503), FakeResponse(text=EMPTY_BATCH_TEXT)])
    client.generate_structured("prompt", OutlierBatch)
    assert sleeps == [10.0]


def test_retries_are_bounded_to_three_rounds():
    client, sleeps = build_client([FakeSdkError("503 UNAVAILABLE", 503)] * 9)
    with pytest.raises(PipelineError) as raised:
        client.generate_structured("prompt", OutlierBatch)
    assert raised.value.error_code == PipelineErrorCode.VLM_REQUEST_ERROR
    assert len(client._genai_client.models.received_calls) == 3 and len(sleeps) == 2


def test_a_call_that_hangs_is_cut_and_reported_as_a_timeout_after_one_retry():
    client, _ = build_client([FakeTimeoutError("The read operation timed out")] * 3)
    with pytest.raises(PipelineError) as raised:
        client.generate_structured("prompt", OutlierBatch, 60.0)
    assert raised.value.error_code == PipelineErrorCode.VLM_TIMEOUT_ERROR and "60 s" in raised.value.message
    assert len(client._genai_client.models.received_calls) == 2


# --- cache ------------------------------------------------------------------------------------------------------


def make_context(tmp_path, client, **keyword_arguments) -> AgentRunContext:
    return AgentRunContext(AgentCache(tmp_path / "cache"), client, tmp_path / "out" / "errors.log", **keyword_arguments)


def test_an_answer_is_cached_and_the_second_identical_call_makes_no_api_call(tmp_path):
    client = MockInsightsClient()
    prompt = '{"cluster":"emergency/0"} data'
    first = make_context(tmp_path, client).run_agent("outlier_batch", "first", prompt, OutlierBatch)
    second_context = make_context(tmp_path, client)
    second = second_context.run_agent("outlier_batch", "second", prompt, OutlierBatch)
    assert first == second and client.call_count == 1
    assert second_context.stats.cache_hit_count == 1 and second_context.stats.api_call_count == 0


def test_a_changed_input_or_agent_is_a_cache_miss(tmp_path):
    client = MockInsightsClient()
    context = make_context(tmp_path, client)
    context.run_agent("outlier_batch", "a", '{"cluster":"emergency/0"}', OutlierBatch)
    context.run_agent("outlier_batch", "b", '{"cluster":"emergency/1"}', OutlierBatch)
    context.run_agent("other_agent", "c", '{"cluster":"emergency/0"}', OutlierBatch)
    assert client.call_count == 3


def test_a_corrupt_cache_file_is_recomputed(tmp_path):
    client = MockInsightsClient()
    make_context(tmp_path, client).run_agent("outlier_batch", "a", "prompt", OutlierBatch)
    for cache_file in (tmp_path / "cache").glob("*.json"):
        cache_file.write_text("{corrupt", encoding="utf-8")
    make_context(tmp_path, client).run_agent("outlier_batch", "a", "prompt", OutlierBatch)
    assert client.call_count == 2


def test_cache_can_be_disabled(tmp_path):
    client = MockInsightsClient()
    for _ in range(2):
        AgentRunContext(AgentCache(tmp_path / "cache", is_enabled=False), client, tmp_path / "errors.log").run_agent("outlier_batch", "a", "prompt", OutlierBatch)
    assert client.call_count == 2


# --- failures -----------------------------------------------------------------------------------------------------


def test_a_failed_agent_is_logged_and_returns_none_without_raising(tmp_path):
    client = MockInsightsClient(failing_models=("OutlierBatch",))
    context = make_context(tmp_path, client)
    assert context.run_agent("outlier_batch", "הסוכן הכושל", "prompt", OutlierBatch) is None
    errors_log = (tmp_path / "out" / "errors.log").read_text(encoding="utf-8")
    assert "הסוכן הכושל" in errors_log and "VLM_REQUEST_ERROR" in errors_log and context.stats.failure_count == 1 and not context.is_blocked


def test_a_quota_failure_stops_all_further_calls_of_the_run(tmp_path):
    client = MockInsightsClient(failing_models=("OutlierBatch",), error=PipelineError(PipelineErrorCode.VLM_RATE_LIMIT_ERROR, "all models rate limited"))
    context = make_context(tmp_path, client)
    assert context.run_agent("outlier_batch", "first", "prompt one", OutlierBatch) is None
    assert context.is_blocked
    assert context.run_agent("outlier_batch", "second", "prompt two", OutlierBatch) is None
    assert client.call_count == 1  # the second call was never sent


def test_progress_is_logged_live_with_step_numbers_and_the_source(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="cluster_insights")
    client = MockInsightsClient()
    make_context(tmp_path, client, total_steps=2).run_agent("outlier_batch", "ניתוח א", "prompt", OutlierBatch)
    make_context(tmp_path, client, total_steps=2).run_agent("outlier_batch", "ניתוח א", "prompt", OutlierBatch)
    assert "[1/2] ניתוח א ... קריאת API" in caplog.text and "הושלם ב-" in caplog.text and "קריאות API עד כה: 1" in caplog.text
    assert "נשמר ב-cache (0 קריאות API)" in caplog.text


def test_the_dry_run_plans_calls_but_never_sends_them(tmp_path):
    client = MockInsightsClient()
    context = make_context(tmp_path, client, is_dry_run=True)
    assert context.run_agent("outlier_batch", "a", "prompt", OutlierBatch) is None
    context.record_dependent_call("b")
    assert client.call_count == 0 and [(call.label, call.is_dependent) for call in context.stats.planned_calls] == [("a", False), ("b", True)]


# --- claim resolver --------------------------------------------------------------------------------------------


def make_registry() -> StatRegistry:
    registry = StatRegistry()
    registry.register([StatFact("E0.S1", "arch", "x", "8/11 אתרים"), StatFact("E.S2", "arch", "y", "חציון 12")])
    return registry


def test_markers_are_replaced_by_the_verified_value():
    notes = VerificationNotes()
    text = resolve_text("יש FAQ ב-[[E0.S1]] ובתחום [[ E.S2 ]].", make_registry(), set(), notes)
    assert text == "יש FAQ ב-8/11 אתרים ובתחום חציון 12." and notes.is_clean


def test_an_unknown_marker_is_flagged_and_never_invented():
    notes = VerificationNotes()
    text = resolve_text("נתון: [[ZZ.S9]]", make_registry(), set(), notes)
    assert text == f"נתון: {UNRESOLVED_MARKER}" and notes.unresolved_ids == {"ZZ.S9"} and not notes.is_clean


def test_numbers_typed_by_the_model_are_unverified_unless_the_data_contains_them():
    notes = VerificationNotes()
    allowed = collect_allowed_numbers('{"value":"24/7 ו-3/4 אתרים"}')
    resolve_text("שירות 24/7 ב-777 אתרים, [[E0.S1]], 3.5 כוכבים", make_registry(), allowed, notes)
    assert notes.unverified_numbers == {"777", "3.5"}  # 24, 7 and 3 are in the data; the numbers inside a marker are never checked


def test_whole_structures_are_resolved_recursively():
    notes = VerificationNotes()
    resolved = resolve_structure({"a": ["[[E0.S1]]", {"b": "[[E.S2]]"}], "n": 5}, make_registry(), set(), notes)
    assert resolved == {"a": ["8/11 אתרים", {"b": "חציון 12"}], "n": 5}
