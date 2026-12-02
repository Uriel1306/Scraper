import json

import pytest

from visual_intelligence.tests.fixtures_factory import build_analysis_json, build_mock_holistic_response
from visual_intelligence.domain_models import (
    AnalysisStatus,
    BusinessTarget,
    HolisticAnalysisResponse,
    PipelineError,
    PipelineErrorCode,
    ScrapedSiteContext,
    VerticalCategory,
    clamp_score_to_one_through_ten,
    parse_holistic_response,
)


@pytest.mark.parametrize("raw_score, expected_score", [(15, 10), (0, 1), (-3, 1), (7, 7), ("7", 7), (6.6, 7), (1, 1), (10, 10)])
def test_scores_are_clamped_into_one_through_ten(raw_score, expected_score):
    assert clamp_score_to_one_through_ten(raw_score) == expected_score


@pytest.mark.parametrize("invalid_score", [True, "high", None, [5]])
def test_non_numeric_scores_are_rejected(invalid_score):
    with pytest.raises(ValueError):
        clamp_score_to_one_through_ten(invalid_score)


def test_valid_response_round_trips_through_json():
    original_response = build_mock_holistic_response(is_dark_archetype=True)
    parsed_response = parse_holistic_response(original_response.model_dump_json())
    assert parsed_response == original_response


def test_out_of_range_scores_in_a_model_response_are_clamped_not_rejected():
    response_payload = json.loads(build_mock_holistic_response(False).model_dump_json())
    response_payload["visual_design"]["aesthetics_score_1_to_10"] = 42
    assert parse_holistic_response(json.dumps(response_payload)).visual_design.aesthetics_score_1_to_10 == 10


def test_unknown_enum_value_becomes_a_schema_validation_error():
    response_payload = json.loads(build_mock_holistic_response(False).model_dump_json())
    response_payload["cta_buttons"][0]["placement"] = "SOMEWHERE_ELSE"
    with pytest.raises(PipelineError) as raised:
        parse_holistic_response(json.dumps(response_payload))
    assert raised.value.error_code == PipelineErrorCode.SCHEMA_VALIDATION_ERROR


def test_missing_required_field_and_malformed_json_are_schema_validation_errors():
    response_payload = json.loads(build_mock_holistic_response(False).model_dump_json())
    del response_payload["messaging"]
    for broken_response_text in (json.dumps(response_payload), "{not json"):
        with pytest.raises(PipelineError) as raised:
            parse_holistic_response(broken_response_text)
        assert raised.value.error_code == PipelineErrorCode.SCHEMA_VALIDATION_ERROR


def test_optional_field_defaults_to_none_and_required_ones_are_enforced():
    assert build_mock_holistic_response(False).analyst_notes is None
    with pytest.raises(Exception):
        HolisticAnalysisResponse.model_validate({})


def test_response_schema_is_gemini_friendly_and_converts_with_the_sdk():
    """Gemini's response_schema supports no free-form dict fields; the google-genai SDK must be able to convert the model."""
    schema_text = json.dumps(HolisticAnalysisResponse.model_json_schema())
    assert "additionalProperties" not in schema_text
    from types import SimpleNamespace

    from google.genai import _transformers

    converted_schema = _transformers.t_schema(SimpleNamespace(vertexai=False), HolisticAnalysisResponse)
    assert "visual_design" in converted_schema.properties and "section_flow_items" in converted_schema.properties


def test_pipeline_error_message_contains_its_code():
    pipeline_error = PipelineError(PipelineErrorCode.VLM_RATE_LIMIT_ERROR, "quota")
    assert "VLM_RATE_LIMIT_ERROR" in str(pipeline_error)
    assert pipeline_error.message == "quota"


def test_analysis_status_values_are_the_four_lifecycle_states():
    assert {status.value for status in AnalysisStatus} == {"PENDING", "PROCESSING", "COMPLETED", "FAILED"}


def test_business_target_reads_the_scrapers_camel_case_json_and_snake_case():
    camel_case_target = BusinessTarget.model_validate(
        {
            "businessName": "עסק", "category": "emergency", "websiteUri": "https://a.co.il/", "normalizedDomain": "a.co.il",
            "rating": 4.9, "userRatingCount": 321, "subNiche": "locksmiths", "extraScraperField": 1,
        }
    )
    assert camel_case_target.vertical_category == VerticalCategory.EMERGENCY
    assert camel_case_target.review_count == 321
    assert camel_case_target.has_known_google_rating is True
    snake_case_target = BusinessTarget.model_validate(camel_case_target.model_dump())
    assert snake_case_target == camel_case_target


def test_scraped_context_reads_a_realistic_analysis_json():
    scraped_context = ScrapedSiteContext.from_analysis_json(build_analysis_json("a.co.il", "emergency", include_target_block=True))
    assert scraped_context.h1_text == "כותרת ראשית"
    assert scraped_context.scraped_cta_buttons[0].cta_kind == "ClickToCall"
    assert scraped_context.scraped_section_types == ["Hero", "Footer"]
    assert scraped_context.accessibility_widgets == ["Enable"]
    assert scraped_context.page_height_px == 3200


def test_scraped_context_tolerates_a_nearly_empty_analysis_json():
    scraped_context = ScrapedSiteContext.from_analysis_json({})
    assert scraped_context.h2_texts == [] and scraped_context.page_title is None
    assert ScrapedSiteContext.from_analysis_json({"seo": {"h1": None}, "features": None}).h1_text is None
