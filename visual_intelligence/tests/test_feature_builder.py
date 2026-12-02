import numpy as np

from visual_intelligence.tests.fixtures_factory import build_mock_holistic_response
from visual_intelligence.domain_models import CtaButtonPlacement, SectionType
from visual_intelligence.feature_builder import (
    FEATURE_BLOCKS,
    FEATURE_NAMES,
    build_raw_feature_values,
    build_structural_feature_matrix,
    normalize_feature_matrix,
)


def test_feature_names_are_unique_and_match_the_block_layout():
    assert len(FEATURE_NAMES) == len(set(FEATURE_NAMES))
    assert len(FEATURE_NAMES) == sum(len(block.feature_names) for block in FEATURE_BLOCKS)


def test_raw_features_are_complete_and_between_zero_and_one():
    for is_dark_archetype in (True, False):
        feature_values = build_raw_feature_values(build_mock_holistic_response(is_dark_archetype, variation_number=3))
        assert set(feature_values) == set(FEATURE_NAMES)
        assert all(0.0 <= value <= 1.0 for value in feature_values.values())


def test_each_one_hot_group_has_exactly_one_active_column():
    feature_values = build_raw_feature_values(build_mock_holistic_response(True))
    for prefix in ("whitespace__", "imagery__", "framing__", "pricing_transparency__"):
        assert sum(value for name, value in feature_values.items() if name.startswith(prefix)) == 1.0


def test_features_reflect_the_page_content():
    dark_values = build_raw_feature_values(build_mock_holistic_response(True))
    light_values = build_raw_feature_values(build_mock_holistic_response(False))
    assert dark_values["is_dark_mode"] == 1.0 and light_values["is_dark_mode"] == 0.0
    assert dark_values[f"has_cta_placement__{CtaButtonPlacement.HERO_CENTER.value}"] == 1.0
    assert light_values[f"has_cta_placement__{CtaButtonPlacement.STICKY_BOTTOM_BAR.value}"] == 1.0
    assert dark_values[f"has_section__{SectionType.BOOKING.value}"] == 1.0
    assert light_values[f"has_section__{SectionType.BOOKING.value}"] == 0.0
    assert dark_values["has_booking_widget"] == 1.0


def test_a_page_without_any_cta_does_not_break_the_features():
    response_without_cta = build_mock_holistic_response(False).model_copy(update={"cta_buttons": []})
    feature_values = build_raw_feature_values(response_without_cta)
    assert feature_values["max_cta_prominence_score"] == 0.0 and feature_values["cta_count_share"] == 0.0


def test_structural_matrix_has_one_row_per_site_and_one_column_per_feature():
    matrix = build_structural_feature_matrix([build_mock_holistic_response(True), build_mock_holistic_response(False)])
    assert matrix.shape == (2, len(FEATURE_NAMES))
    assert build_structural_feature_matrix([]).shape == (0, len(FEATURE_NAMES))


def test_normalization_bounds_every_block_by_its_weight_regardless_of_width():
    raw_matrix = np.ones((3, len(FEATURE_NAMES)))  # the worst case: every feature fully active
    normalized_matrix = normalize_feature_matrix(raw_matrix)
    column_start = 0
    for feature_block in FEATURE_BLOCKS:
        block_width = len(feature_block.feature_names)
        block_norms = np.linalg.norm(normalized_matrix[:, column_start : column_start + block_width], axis=1)
        assert np.allclose(block_norms, feature_block.block_weight)  # a 20-column block is no louder than a 4-column one
        column_start += block_width


def test_normalization_clips_out_of_range_values_and_removes_nan():
    raw_matrix = np.zeros((1, len(FEATURE_NAMES)))
    raw_matrix[0, 0] = 5.0
    raw_matrix[0, 1] = -2.0
    raw_matrix[0, 2] = np.nan
    normalized_matrix = normalize_feature_matrix(raw_matrix)
    assert np.isfinite(normalized_matrix).all()
    assert normalized_matrix.min() >= 0.0 and normalized_matrix.max() <= 1.0
    assert normalized_matrix[0, 1] == 0.0 and normalized_matrix[0, 2] == 0.0
