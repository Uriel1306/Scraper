from types import SimpleNamespace

import pytest

from visual_intelligence.config import DEFAULT_GEMINI_MODEL_NAME
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode
from visual_intelligence.model_discovery import (
    ModelProbeResponse,
    build_model_candidate,
    build_probe_image_bytes,
    normalize_model_name,
    rank_model_candidates,
    select_working_model,
    verify_model_with_structured_call,
)
from visual_intelligence.tests.test_vlm_client import FakeResponse, FakeSdkError

GENERATE = ["generateContent", "countTokens"]


def make_model(name: str, supported_actions=None, display_name: str = ""):
    return SimpleNamespace(name=f"models/{name}", supported_actions=GENERATE if supported_actions is None else supported_actions, display_name=display_name or name)


# The model list of a real free-tier key (abbreviated), as printed by `models.list()` on 2026-12-02.
REAL_MODEL_NAMES = [
    "gemini-2.5-computer-use-preview-10-2025", "gemini-2.5-flash", "gemini-2.5-flash-image", "gemini-2.5-flash-lite", "gemini-2.5-flash-preview-tts",
    "gemini-2.5-pro", "gemini-3-flash-preview", "gemini-3-pro-image", "gemini-3.1-flash-image", "gemini-3.1-flash-lite", "gemini-3.1-flash-lite-preview",
    "gemini-3.1-flash-tts-preview", "gemini-3.1-pro-preview", "gemini-3.1-pro-preview-customtools", "gemini-3.5-flash", "gemini-3.5-flash-lite",
    "gemini-3.5-transcribe", "gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash", "gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts",
    "gemini-4-argon", "gemini-flash-latest", "gemini-flash-lite-latest", "gemini-nano-banana-2.1", "gemini-omni-1.1-flash", "gemini-omni-flash-preview",
    "gemini-pro-latest", "gemini-robotics-er-2-preview", "gemma-3-27b-it", "embedding-001",
]


@pytest.mark.parametrize(
    "excluded_name",
    ["gemini-2.5-pro", "gemini-3.1-pro-preview", "gemini-pro-latest", "gemini-3.8-flash-tts", "gemini-2.5-flash-image", "gemini-flash-latest",
     "gemini-omni-1.1-flash", "gemini-3.5-transcribe", "gemini-4-argon", "gemma-3-27b-it", "embedding-001", "gemini-2.5-flash-preview-tts", "gemini-3-flash-exp"],
)
def test_paid_or_unsuitable_models_are_never_candidates(excluded_name):
    assert build_model_candidate(make_model(excluded_name)) is None


def test_a_model_without_generate_content_is_not_a_candidate():
    assert build_model_candidate(make_model("gemini-3.6-flash", supported_actions=["embedContent"])) is None
    assert build_model_candidate(make_model("gemini-3.6-flash", supported_actions=[])) is None


def test_ranking_prefers_stable_plain_flash_then_lite_then_preview_and_newest_first():
    ranked_names = [candidate.model_name for candidate in rank_model_candidates([make_model(name) for name in REAL_MODEL_NAMES])]
    assert ranked_names == [
        "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-2.5-flash",
        "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite",
        "gemini-3-flash-preview", "gemini-3.1-flash-lite-preview",
    ]
    assert not any(token in name for name in ranked_names for token in ("pro", "tts", "image", "latest", "omni", "gemma"))


def test_the_default_model_is_a_free_tier_flash_model():
    default_candidate = build_model_candidate(make_model(DEFAULT_GEMINI_MODEL_NAME))
    assert default_candidate is not None and not default_candidate.is_preview


def test_resource_prefix_is_normalized():
    assert normalize_model_name("models/gemini-3.6-flash") == "gemini-3.6-flash"
    assert normalize_model_name("gemini-3.6-flash") == "gemini-3.6-flash"


class FakeModelsApi:
    """models.list() plus a generate_content whose outcome depends on the requested model."""

    def __init__(self, model_names, outcome_by_model) -> None:
        self._model_names = model_names
        self._outcome_by_model = outcome_by_model
        self.generate_calls: list[dict] = []

    def list(self):
        return [make_model(name) for name in self._model_names]

    def generate_content(self, model, contents, config):
        self.generate_calls.append({"model": model, "contents": contents, "config": config})
        outcome = self._outcome_by_model.get(model, FakeResponse(parsed=ModelProbeResponse(is_image_dark=True, dominant_color_name="dark blue")))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make_client(model_names, outcome_by_model=None):
    return SimpleNamespace(models=FakeModelsApi(model_names, outcome_by_model or {}))


def test_the_probe_is_a_structured_multimodal_request():
    client = make_client(["gemini-3.6-flash"])
    answer = verify_model_with_structured_call(client, "gemini-3.6-flash")
    call = client.models.generate_calls[0]
    assert answer.is_image_dark is True
    assert call["config"].response_schema is ModelProbeResponse and call["config"].response_mime_type == "application/json"
    assert len(call["contents"]) == 2  # a prompt and ONE tiny image: the cheapest possible check
    assert len(build_probe_image_bytes()) < 1000


def test_probe_reads_json_text_when_the_sdk_does_not_parse():
    client = make_client(["gemini-3.6-flash"], {"gemini-3.6-flash": FakeResponse(text='{"is_image_dark": false, "dominant_color_name": "white"}')})
    assert verify_model_with_structured_call(client, "gemini-3.6-flash").dominant_color_name == "white"
    bad_client = make_client(["gemini-3.6-flash"], {"gemini-3.6-flash": FakeResponse(text="not json")})
    with pytest.raises(PipelineError) as raised:
        verify_model_with_structured_call(bad_client, "gemini-3.6-flash")
    assert raised.value.error_code == PipelineErrorCode.SCHEMA_VALIDATION_ERROR


def test_the_first_verified_candidate_is_selected_and_the_rest_is_never_probed():
    client = make_client(["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash"])
    selection = select_working_model(client, sleep_function=lambda _: None)
    assert selection.selected_model_name == "gemini-3.8-flash"
    assert [call["model"] for call in client.models.generate_calls] == ["gemini-3.8-flash"]


def test_temporarily_overloaded_and_retired_models_are_skipped():
    overloaded = FakeSdkError("503 UNAVAILABLE. This model is currently experiencing high demand.", 503)
    retired = FakeSdkError("404 NOT_FOUND. no longer available to new users", 404)
    client = make_client(["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash"], {"gemini-3.8-flash": overloaded, "gemini-3.7-flash": retired})
    sleep_durations: list[float] = []
    selection = select_working_model(client, sleep_function=sleep_durations.append)

    assert selection.selected_model_name == "gemini-3.6-flash"
    assert [(name, code.value if code else None) for name, code in selection.verification_attempts] == [
        ("gemini-3.8-flash", "VLM_REQUEST_ERROR"), ("gemini-3.7-flash", "VLM_MODEL_UNAVAILABLE_ERROR"), ("gemini-3.6-flash", None),
    ]
    assert len(sleep_durations) == 2  # probes are spaced like normal calls (free-tier safe)


def test_a_model_without_free_tier_quota_is_skipped():
    no_free_tier = FakeSdkError("429 RESOURCE_EXHAUSTED. Quota exceeded ... limit: 0", 429)
    client = make_client(["gemini-3.8-flash", "gemini-3.7-flash"], {"gemini-3.8-flash": no_free_tier})
    assert select_working_model(client, sleep_function=lambda _: None).selected_model_name == "gemini-3.7-flash"


@pytest.mark.parametrize(
    "stopping_error, expected_code",
    [(FakeSdkError("403 PERMISSION_DENIED", 403), PipelineErrorCode.VLM_AUTHENTICATION_ERROR), (FakeSdkError("429 RESOURCE_EXHAUSTED per day PerDay", 429), PipelineErrorCode.VLM_RATE_LIMIT_ERROR)],
)
def test_authentication_and_quota_errors_stop_the_search_immediately(stopping_error, expected_code):
    client = make_client(["gemini-3.8-flash", "gemini-3.7-flash"], {"gemini-3.8-flash": stopping_error})
    with pytest.raises(PipelineError) as raised:
        select_working_model(client, sleep_function=lambda _: None)
    assert raised.value.error_code == expected_code
    assert len(client.models.generate_calls) == 1  # no further requests spent


def test_at_most_three_probe_requests_are_spent():
    overloaded = FakeSdkError("503 UNAVAILABLE", 503)
    names = ["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash"]
    client = make_client(names, {name: overloaded for name in names})
    with pytest.raises(PipelineError) as raised:
        select_working_model(client, sleep_function=lambda _: None)
    assert raised.value.error_code == PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR
    assert len(client.models.generate_calls) == 3


def test_a_key_without_any_flash_model_fails_with_a_clear_code():
    with pytest.raises(PipelineError) as raised:
        select_working_model(make_client(["gemini-2.5-pro", "gemini-3.1-pro-preview"]), sleep_function=lambda _: None)
    assert raised.value.error_code == PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR


def test_the_preferred_model_is_tried_first_if_it_is_a_valid_candidate():
    client = make_client(["gemini-3.8-flash", "gemini-3.6-flash"])
    assert select_working_model(client, preferred_model_name="models/gemini-3.6-flash", sleep_function=lambda _: None).selected_model_name == "gemini-3.6-flash"
    paid_client = make_client(["gemini-3.8-flash", "gemini-2.5-pro"])
    assert select_working_model(paid_client, preferred_model_name="gemini-2.5-pro", sleep_function=lambda _: None).selected_model_name == "gemini-3.8-flash"
