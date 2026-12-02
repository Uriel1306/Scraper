import pytest

from visual_intelligence.tests.fixtures_factory import build_mock_holistic_response
from visual_intelligence.config import API_RATE_LIMIT_DELAY_SECONDS, DEFAULT_API_RATE_LIMIT_DELAY_SECONDS, GEMINI_MODEL_NAME
from visual_intelligence.domain_models import (
    BusinessTarget,
    HolisticAnalysisRequestPayload,
    HolisticAnalysisResponse,
    ImagePart,
    PipelineError,
    PipelineErrorCode,
)
from visual_intelligence.vlm_client import GeminiHolisticVisionClient, is_rate_limit_error


class FakeSdkError(Exception):
    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


class FakeResponse:
    def __init__(self, parsed=None, text=None) -> None:
        self.parsed = parsed
        self.text = text


class FakeModels:
    def __init__(self, scripted_outcomes) -> None:
        self._scripted_outcomes = list(scripted_outcomes)
        self.received_calls = []

    def generate_content(self, model, contents, config):
        self.received_calls.append({"model": model, "contents": contents, "config": config})
        outcome = self._scripted_outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeGenaiClient:
    def __init__(self, scripted_outcomes) -> None:
        self.models = FakeModels(scripted_outcomes)


class FakeClock:
    """Sleeping advances the clock, so the rate-limit math can be asserted without waiting."""

    def __init__(self) -> None:
        self.now_seconds = 1000.0
        self.sleep_durations: list[float] = []

    def clock(self) -> float:
        return self.now_seconds

    def sleep(self, duration_seconds: float) -> None:
        self.sleep_durations.append(duration_seconds)
        self.now_seconds += duration_seconds


@pytest.fixture
def request_payload() -> HolisticAnalysisRequestPayload:
    return HolisticAnalysisRequestPayload(
        business_target=BusinessTarget(
            business_name="עסק", vertical_category="emergency", website_uri="https://a.co.il/", normalized_domain="a.co.il", rating=4.9, review_count=100
        ),
        prompt_text="analyze this site",
        image_parts=[
            ImagePart(label="mobile_fold", mime_type="image/jpeg", image_bytes=b"\xff\xd8fake-1"),
            ImagePart(label="desktop_fold", mime_type="image/jpeg", image_bytes=b"\xff\xd8fake-2"),
        ],
    )


def build_client(scripted_outcomes, fake_clock: FakeClock, **keyword_arguments) -> tuple[GeminiHolisticVisionClient, FakeGenaiClient]:
    fake_genai_client = FakeGenaiClient(scripted_outcomes)
    keyword_arguments.setdefault("model_names", (GEMINI_MODEL_NAME,))  # these tests cover ONE model; the chain has its own tests below
    keyword_arguments.setdefault("rate_limit_delay_seconds", DEFAULT_API_RATE_LIMIT_DELAY_SECONDS)  # independent of the .env override
    gemini_client = GeminiHolisticVisionClient(
        api_key="unused", genai_client=fake_genai_client, sleep_function=fake_clock.sleep, clock_function=fake_clock.clock, **keyword_arguments
    )
    return gemini_client, fake_genai_client


def test_operating_system_trust_store_is_optional_and_never_raises(monkeypatch):
    import builtins

    from visual_intelligence.vlm_client import use_operating_system_trust_store

    original_import = builtins.__import__

    def import_without_truststore(name, *arguments, **keyword_arguments):
        if name == "truststore":
            raise ImportError("not installed")
        return original_import(name, *arguments, **keyword_arguments)

    monkeypatch.setattr(builtins, "__import__", import_without_truststore)
    assert use_operating_system_trust_store() is False  # falls back to the default certificate list


def test_missing_api_key_is_a_semantic_error():
    with pytest.raises(PipelineError) as raised:
        GeminiHolisticVisionClient(api_key=None)
    assert raised.value.error_code == PipelineErrorCode.MISSING_API_KEY_ERROR


def test_request_carries_prompt_labeled_images_and_the_response_schema(request_payload):
    fake_clock = FakeClock()
    expected_response = build_mock_holistic_response(True)
    gemini_client, fake_genai_client = build_client([FakeResponse(parsed=expected_response)], fake_clock)

    assert gemini_client.analyze(request_payload) == expected_response

    call = fake_genai_client.models.received_calls[0]
    assert call["model"] == GEMINI_MODEL_NAME
    assert call["contents"][0] == "analyze this site"
    assert call["contents"][1] == "[image: mobile_fold]"
    assert len(call["contents"]) == 1 + 2 * 2  # prompt + (label, image) per image
    assert call["config"].response_mime_type == "application/json"
    assert call["config"].response_schema is HolisticAnalysisResponse


def test_json_text_is_validated_when_the_sdk_does_not_parse(request_payload):
    expected_response = build_mock_holistic_response(False)
    gemini_client, _ = build_client([FakeResponse(text=expected_response.model_dump_json())], FakeClock())
    assert gemini_client.analyze(request_payload) == expected_response


def test_empty_or_invalid_model_output_is_a_schema_validation_error(request_payload):
    for broken_response in (FakeResponse(), FakeResponse(text="{\"visual_design\": 1}")):
        gemini_client, _ = build_client([broken_response], FakeClock())
        with pytest.raises(PipelineError) as raised:
            gemini_client.analyze(request_payload)
        assert raised.value.error_code == PipelineErrorCode.SCHEMA_VALIDATION_ERROR


def test_second_call_waits_for_the_five_second_free_tier_gap(request_payload):
    fake_clock = FakeClock()
    gemini_client, _ = build_client([FakeResponse(parsed=build_mock_holistic_response(True))] * 2, fake_clock)
    assert DEFAULT_API_RATE_LIMIT_DELAY_SECONDS == 5.0  # the default; the repository .env may override the effective value
    assert API_RATE_LIMIT_DELAY_SECONDS >= 0

    gemini_client.analyze(request_payload)
    assert fake_clock.sleep_durations == []  # the very first call does not wait
    fake_clock.now_seconds += 1.5  # 1.5 s of "work" between two calls
    gemini_client.analyze(request_payload)
    assert fake_clock.sleep_durations == [pytest.approx(3.5)]


def test_no_extra_wait_when_enough_time_has_passed(request_payload):
    fake_clock = FakeClock()
    gemini_client, _ = build_client([FakeResponse(parsed=build_mock_holistic_response(True))] * 2, fake_clock)
    gemini_client.analyze(request_payload)
    fake_clock.now_seconds += 30
    gemini_client.analyze(request_payload)
    assert fake_clock.sleep_durations == []


def test_rate_limit_is_retried_with_growing_backoff_and_then_succeeds(request_payload):
    fake_clock = FakeClock()
    expected_response = build_mock_holistic_response(True)
    gemini_client, fake_genai_client = build_client(
        [FakeSdkError("429 RESOURCE_EXHAUSTED", 429), FakeSdkError("quota", 429), FakeResponse(parsed=expected_response)],
        fake_clock, retry_backoff_seconds=10.0,
    )
    assert gemini_client.analyze(request_payload) == expected_response
    assert len(fake_genai_client.models.received_calls) == 3
    assert 10.0 in fake_clock.sleep_durations and 20.0 in fake_clock.sleep_durations


def test_exhausted_retries_raise_the_rate_limit_error_code(request_payload):
    fake_clock = FakeClock()
    gemini_client, fake_genai_client = build_client(
        [FakeSdkError("RESOURCE_EXHAUSTED", 429)] * 3, fake_clock, max_retry_count=3, retry_backoff_seconds=1.0
    )
    with pytest.raises(PipelineError) as raised:
        gemini_client.analyze(request_payload)
    assert raised.value.error_code == PipelineErrorCode.VLM_RATE_LIMIT_ERROR
    assert len(fake_genai_client.models.received_calls) == 3


def test_server_errors_are_retried_but_client_errors_are_not(request_payload):
    fake_clock = FakeClock()
    expected_response = build_mock_holistic_response(False)
    gemini_client, fake_genai_client = build_client([FakeSdkError("boom", 503), FakeResponse(parsed=expected_response)], fake_clock)
    assert gemini_client.analyze(request_payload) == expected_response
    assert len(fake_genai_client.models.received_calls) == 2

    bad_request_client, bad_request_genai_client = build_client([FakeSdkError("invalid argument", 400)], FakeClock())
    with pytest.raises(PipelineError) as raised:
        bad_request_client.analyze(request_payload)
    assert raised.value.error_code == PipelineErrorCode.VLM_REQUEST_ERROR
    assert len(bad_request_genai_client.models.received_calls) == 1


def test_rate_limit_detection_does_not_confuse_unrelated_numbers():
    assert is_rate_limit_error(FakeSdkError("anything", 429))
    assert is_rate_limit_error(Exception("RESOURCE_EXHAUSTED: quota exceeded"))
    assert is_rate_limit_error(Exception("HTTP 429 Too Many Requests"))
    assert not is_rate_limit_error(Exception("image id 14290 was rejected"))


NOT_FOUND_TEXT = "404 NOT_FOUND. {'error': {'code': 404, 'message': 'This model models/gemini-2.5-flash is no longer available to new users.'}}"
DAILY_QUOTA_TEXT = "429 RESOURCE_EXHAUSTED. Quota exceeded for metric GenerateRequestsPerDayPerProjectPerModel-FreeTier, limit: 250"
NO_FREE_TIER_TEXT = "429 RESOURCE_EXHAUSTED. Quota exceeded for metric GenerateRequestsPerMinutePerProjectPerModel-FreeTier, limit: 0"


@pytest.mark.parametrize(
    "raised_error, expected_code",
    [
        (FakeSdkError(NOT_FOUND_TEXT, 404), PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR),
        (FakeSdkError("403 PERMISSION_DENIED", 403), PipelineErrorCode.VLM_AUTHENTICATION_ERROR),
        (FakeSdkError("401 UNAUTHENTICATED", 401), PipelineErrorCode.VLM_AUTHENTICATION_ERROR),
        (Exception("API_KEY_INVALID: API key not valid"), PipelineErrorCode.VLM_AUTHENTICATION_ERROR),
        (FakeSdkError(NO_FREE_TIER_TEXT, 429), PipelineErrorCode.VLM_MODEL_UNAVAILABLE_ERROR),
        (FakeSdkError(DAILY_QUOTA_TEXT, 429), PipelineErrorCode.VLM_RATE_LIMIT_ERROR),
    ],
)
def test_unrecoverable_errors_fail_fast_with_one_call_and_no_waiting(request_payload, raised_error, expected_code):
    fake_clock = FakeClock()
    gemini_client, fake_genai_client = build_client([raised_error, FakeResponse(parsed=build_mock_holistic_response(True))], fake_clock)
    with pytest.raises(PipelineError) as raised:
        gemini_client.analyze(request_payload)
    assert raised.value.error_code == expected_code
    assert len(fake_genai_client.models.received_calls) == 1  # no retry loop, no wasted request
    assert fake_clock.sleep_durations == []


def test_the_wait_suggested_by_the_api_is_used_instead_of_a_blind_backoff(request_payload):
    fake_clock = FakeClock()
    expected_response = build_mock_holistic_response(False)
    gemini_client, _ = build_client(
        [FakeSdkError("429 RESOURCE_EXHAUSTED. Please retry in 23.4s.", 429), FakeResponse(parsed=expected_response)], fake_clock, retry_backoff_seconds=999.0
    )
    assert gemini_client.analyze(request_payload) == expected_response
    assert fake_clock.sleep_durations[0] == pytest.approx(24.4)  # suggestion + 1 s, not 999


def test_a_suggested_wait_that_is_too_long_stops_the_run_instead_of_waiting(request_payload):
    fake_clock = FakeClock()
    gemini_client, fake_genai_client = build_client([FakeSdkError("429 RESOURCE_EXHAUSTED. Please retry in 900s.", 429)], fake_clock)
    with pytest.raises(PipelineError) as raised:
        gemini_client.analyze(request_payload)
    assert raised.value.error_code == PipelineErrorCode.VLM_RATE_LIMIT_ERROR
    assert len(fake_genai_client.models.received_calls) == 1 and fake_clock.sleep_durations == []


def test_backoff_without_a_suggestion_is_exponential(request_payload):
    fake_clock = FakeClock()
    gemini_client, _ = build_client(
        [FakeSdkError("429 RESOURCE_EXHAUSTED", 429)] * 3 + [FakeResponse(parsed=build_mock_holistic_response(True))],
        fake_clock, max_retry_count=4, retry_backoff_seconds=5.0,
    )
    gemini_client.analyze(request_payload)
    waits_for_retries = [duration for duration in fake_clock.sleep_durations if duration >= 5.0]
    assert waits_for_retries == [5.0, 10.0, 20.0]


@pytest.mark.parametrize(
    "error_text, expected_seconds",
    [("Please retry in 23.4s.", 23.4), ("{'retryDelay': '37s'}", 37.0), ('"retryDelay": "5s"', 5.0), ("nothing useful here", None)],
)
def test_suggested_retry_delay_is_parsed_from_the_error_text(error_text, expected_seconds):
    from visual_intelligence.vlm_client import extract_suggested_retry_delay_seconds

    assert extract_suggested_retry_delay_seconds(Exception(error_text)) == expected_seconds


class FakeTimeoutError(Exception):
    pass


def test_a_hung_call_is_retried_once_then_fails_cleanly_with_a_timeout_error(request_payload):
    fake_clock = FakeClock()
    gemini_client, fake_genai_client = build_client(
        [FakeTimeoutError("The read operation timed out")] * 3, fake_clock, http_timeout_seconds=45.0
    )
    with pytest.raises(PipelineError) as raised:
        gemini_client.analyze(request_payload)
    assert raised.value.error_code == PipelineErrorCode.VLM_TIMEOUT_ERROR
    assert len(fake_genai_client.models.received_calls) == 2  # one retry only: each attempt costs a full timeout
    assert "45 s" in raised.value.message


def test_a_single_timeout_followed_by_success_recovers(request_payload):
    expected_response = build_mock_holistic_response(True)
    gemini_client, _ = build_client([FakeTimeoutError("timed out"), FakeResponse(parsed=expected_response)], FakeClock())
    assert gemini_client.analyze(request_payload) == expected_response


def test_every_retry_is_logged_with_the_exact_api_message(request_payload, caplog):
    caplog.set_level("WARNING")
    gemini_client, _ = build_client(
        [FakeSdkError("429 RESOURCE_EXHAUSTED. Please retry in 7s.", 429), FakeResponse(parsed=build_mock_holistic_response(True))], FakeClock()
    )
    gemini_client.analyze(request_payload)
    assert "rate_limited" in caplog.text and "Please retry in 7s." in caplog.text and "retrying the chain in 8 s" in caplog.text


def test_the_client_is_built_with_an_explicit_http_timeout(monkeypatch):
    captured = {}

    class RecordingClient:
        def __init__(self, api_key, http_options):
            captured["timeout_ms"] = http_options.timeout

    from google import genai

    monkeypatch.setattr(genai, "Client", RecordingClient)
    from visual_intelligence.vlm_client import create_genai_client

    create_genai_client("key", http_timeout_seconds=40.0)
    assert captured["timeout_ms"] == 40000


# ---------------------------------------------------------------------------
# Free-tier model fallback chain
# ---------------------------------------------------------------------------

CHAIN = ("lite-a", "lite-b", "flash-a")
BUSY_503 = FakeSdkError("503 UNAVAILABLE. This model is currently experiencing high demand.", 503)
RATE_429 = FakeSdkError("429 RESOURCE_EXHAUSTED. Quota exceeded for metric GenerateRequestsPerMinute-FreeTier, limit: 15", 429)


def called_models(fake_genai_client) -> list[str]:
    return [call["model"] for call in fake_genai_client.models.received_calls]


def test_a_503_or_429_fails_over_to_the_next_model_at_once_without_waiting(request_payload):
    fake_clock = FakeClock()
    expected_response = build_mock_holistic_response(True)
    gemini_client, fake_genai_client = build_client([BUSY_503, RATE_429, FakeResponse(parsed=expected_response)], fake_clock, model_names=CHAIN)
    assert gemini_client.analyze(request_payload) == expected_response
    assert called_models(fake_genai_client) == list(CHAIN)
    assert fake_clock.sleep_durations == []  # no retry and no pause on an overloaded model
    assert gemini_client.model_name == "flash-a"  # the model that really answered


def test_a_daily_quota_retires_the_model_for_the_rest_of_the_run(request_payload):
    fake_clock = FakeClock()
    gemini_client, fake_genai_client = build_client(
        [FakeSdkError(DAILY_QUOTA_TEXT, 429), FakeResponse(parsed=build_mock_holistic_response(True)), FakeResponse(parsed=build_mock_holistic_response(False))],
        fake_clock, model_names=CHAIN,
    )
    gemini_client.analyze(request_payload)
    gemini_client.analyze(request_payload)
    assert called_models(fake_genai_client) == ["lite-a", "lite-b", "lite-b"]  # lite-a is never asked again
    assert gemini_client.retired_model_names == ["lite-a"]


def test_a_retired_404_model_is_skipped_and_the_chain_continues(request_payload):
    gemini_client, fake_genai_client = build_client(
        [FakeSdkError(NOT_FOUND_TEXT, 404), FakeResponse(parsed=build_mock_holistic_response(True))], FakeClock(), model_names=CHAIN
    )
    gemini_client.analyze(request_payload)
    assert called_models(fake_genai_client) == ["lite-a", "lite-b"]


def test_the_batch_only_stops_when_every_model_is_out_of_quota(request_payload):
    fake_clock = FakeClock()
    gemini_client, fake_genai_client = build_client(
        [FakeSdkError(DAILY_QUOTA_TEXT, 429)] * 3, fake_clock, model_names=CHAIN
    )
    with pytest.raises(PipelineError) as raised:
        gemini_client.analyze(request_payload)
    assert raised.value.error_code == PipelineErrorCode.VLM_RATE_LIMIT_ERROR
    assert called_models(fake_genai_client) == list(CHAIN) and fake_clock.sleep_durations == []
    for model_name in CHAIN:
        assert model_name in raised.value.message  # the exact message of every model is reported
    with pytest.raises(PipelineError):  # the next site: no call at all, the chain is used up
        gemini_client.analyze(request_payload)
    assert len(fake_genai_client.models.received_calls) == 3


def test_when_every_model_is_busy_the_chain_is_retried_after_a_short_backoff(request_payload):
    fake_clock = FakeClock()
    expected_response = build_mock_holistic_response(True)
    gemini_client, fake_genai_client = build_client(
        [BUSY_503, BUSY_503, BUSY_503, FakeResponse(parsed=expected_response)], fake_clock, model_names=CHAIN, retry_backoff_seconds=10.0
    )
    assert gemini_client.analyze(request_payload) == expected_response
    assert called_models(fake_genai_client) == ["lite-a", "lite-b", "flash-a", "lite-a"]
    assert fake_clock.sleep_durations == [10.0]


def test_persistent_503_on_the_whole_chain_ends_with_a_request_error_naming_every_model(request_payload):
    gemini_client, fake_genai_client = build_client([BUSY_503] * 9, FakeClock(), model_names=CHAIN, retry_backoff_seconds=1.0)
    with pytest.raises(PipelineError) as raised:
        gemini_client.analyze(request_payload)
    assert raised.value.error_code == PipelineErrorCode.VLM_REQUEST_ERROR
    assert len(fake_genai_client.models.received_calls) == 9  # 3 models x 3 rounds, never more
    assert "lite-a" in raised.value.message and "503" in raised.value.message


def test_an_invalid_key_stops_immediately_without_trying_other_models(request_payload):
    gemini_client, fake_genai_client = build_client([FakeSdkError("403 PERMISSION_DENIED", 403)], FakeClock(), model_names=CHAIN)
    with pytest.raises(PipelineError) as raised:
        gemini_client.analyze(request_payload)
    assert raised.value.error_code == PipelineErrorCode.VLM_AUTHENTICATION_ERROR
    assert len(fake_genai_client.models.received_calls) == 1


def test_the_default_chain_starts_with_the_high_quota_lite_model_and_never_contains_paid_models():
    from visual_intelligence.config import DEFAULT_GEMINI_MODEL_CHAIN

    assert DEFAULT_GEMINI_MODEL_CHAIN[0] == "gemini-3.5-flash-lite"
    assert len(set(DEFAULT_GEMINI_MODEL_CHAIN)) == len(DEFAULT_GEMINI_MODEL_CHAIN)
    paid_only_model_names = {"gemini-4-carbon", "gemini-4-argon", "gemini-4-neon", "gemini-3.1-pro-preview"}
    assert not paid_only_model_names & set(DEFAULT_GEMINI_MODEL_CHAIN)
    assert not any("pro" in name.split("-") or "ultra" in name.split("-") for name in DEFAULT_GEMINI_MODEL_CHAIN)


def test_the_model_chain_can_be_configured_from_the_environment(monkeypatch):
    from visual_intelligence import config

    monkeypatch.setenv("GEMINI_MODEL_NAMES", "models/a-flash-lite, b-flash ,a-flash-lite")
    assert config.build_model_chain() == ("a-flash-lite", "b-flash")
    monkeypatch.delenv("GEMINI_MODEL_NAMES")
    monkeypatch.setenv("GEMINI_MODEL_NAME", "custom-flash")
    assert config.build_model_chain() == ("custom-flash",) + config.DEFAULT_GEMINI_MODEL_CHAIN


def test_generate_structured_uses_the_same_chain_with_a_text_only_request_and_its_own_timeout():
    from visual_intelligence.blueprint_models import ClusterSynthesis, VerticalSynthesisResponse

    answer = VerticalSynthesisResponse(clusters=[])
    gemini_client, fake_genai_client = build_client(
        [BUSY_503, FakeResponse(parsed=answer)], FakeClock(), model_names=CHAIN, http_timeout_seconds=45.0
    )
    assert gemini_client.generate_structured("the facts", VerticalSynthesisResponse, 90.0) == answer
    assert called_models(fake_genai_client) == ["lite-a", "lite-b"]  # immediate failover, no waiting
    first_call = fake_genai_client.models.received_calls[0]
    assert first_call["contents"] == ["the facts"]  # no images
    assert first_call["config"].response_schema is VerticalSynthesisResponse
    assert first_call["config"].http_options.timeout == 90000
    assert gemini_client.model_name == "lite-b"


def test_generate_structured_validates_json_text_and_reports_schema_errors():
    from visual_intelligence.blueprint_models import VerticalSynthesisResponse

    gemini_client, _ = build_client([FakeResponse(text='{"clusters": []}')], FakeClock())
    assert gemini_client.generate_structured("x", VerticalSynthesisResponse).clusters == []
    broken_client, _ = build_client([FakeResponse(text="not json")], FakeClock())
    with pytest.raises(PipelineError) as raised:
        broken_client.generate_structured("x", VerticalSynthesisResponse)
    assert raised.value.error_code == PipelineErrorCode.SCHEMA_VALIDATION_ERROR
