import pytest
from PIL import Image

from visual_intelligence.config import MAX_SLICE_COUNT, SLICE_HEIGHT_PX, SLICE_OVERLAP_PX
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode
from visual_intelligence.image_processor import (
    build_blurred_layout_wireframe,
    compute_slice_boundaries,
    create_thumbnail_data_uri,
    limit_image_width,
    load_screenshot_image,
    prepare_image_slices,
)


def test_slice_limit_matches_the_free_tier_requirement():
    assert (MAX_SLICE_COUNT, SLICE_HEIGHT_PX, SLICE_OVERLAP_PX) == (4, 1200, 150)


def test_short_page_is_a_single_slice():
    assert compute_slice_boundaries(844, 1200, 150, 4) == [(0, 844)]
    assert compute_slice_boundaries(1200, 1200, 150, 4) == [(0, 1200)]


def test_natural_slice_count_uses_the_requested_height_and_overlap():
    boundaries = compute_slice_boundaries(2500, 1200, 150, 4)
    assert len(boundaries) == 3  # stride 1050: 1 + ceil((2500-1200)/1050)
    assert boundaries[0] == (0, 1200)
    assert all(bottom - top == 1200 for top, bottom in boundaries)
    assert boundaries[-1][1] == 2500


@pytest.mark.parametrize("image_height_px", [1201, 1800, 2349, 3000, 4350, 4351, 7794, 12932, 35846])
@pytest.mark.parametrize("max_slice_count", [1, 2, 4, 8])
def test_boundaries_cover_the_whole_image_with_the_minimum_overlap(image_height_px, max_slice_count):
    boundaries = compute_slice_boundaries(image_height_px, 1200, 150, max_slice_count)
    assert len(boundaries) <= max_slice_count
    assert boundaries[0][0] == 0
    assert boundaries[-1][1] == image_height_px
    for (previous_top, previous_bottom), (next_top, next_bottom) in zip(boundaries, boundaries[1:]):
        assert next_top > previous_top
        if len(boundaries) > 1:
            assert previous_bottom - next_top >= 150  # no content falls between two slices
    assert all(0 <= top < bottom <= image_height_px for top, bottom in boundaries)


def test_a_very_tall_page_stays_within_four_slices_by_growing_the_window():
    boundaries = compute_slice_boundaries(35846, 1200, 150, 4)
    assert len(boundaries) == 4
    assert boundaries[0][1] - boundaries[0][0] > 1200  # the window grew instead of dropping the middle of the page


@pytest.mark.parametrize(
    "image_height_px, slice_height_px, slice_overlap_px, max_slice_count",
    [(0, 1200, 150, 4), (1000, 0, 0, 4), (1000, 500, 500, 4), (1000, 500, -1, 4), (1000, 500, 100, 0)],
)
def test_invalid_slice_parameters_are_rejected(image_height_px, slice_height_px, slice_overlap_px, max_slice_count):
    with pytest.raises(ValueError):
        compute_slice_boundaries(image_height_px, slice_height_px, slice_overlap_px, max_slice_count)


def test_prepare_image_slices_crops_the_expected_rows_and_never_upscales():
    page_image = Image.new("RGB", (390, 3000), (255, 255, 255))
    image_slices = prepare_image_slices(page_image)
    assert len(image_slices) <= MAX_SLICE_COUNT
    assert all(image_slice.slice_image.width == 390 for image_slice in image_slices)  # narrower than the limit: untouched
    assert all(image_slice.slice_image.height == image_slice.height_px for image_slice in image_slices)


def test_wide_images_are_scaled_down_but_narrow_ones_are_not():
    assert limit_image_width(Image.new("RGB", (1440, 900)), 768).size == (768, 480)
    assert limit_image_width(Image.new("RGB", (390, 844)), 768).size == (390, 844)


@pytest.mark.parametrize("page_height_px", [500, 2000, 20000])
def test_wireframe_always_has_the_fixed_canvas_and_is_rgb(page_height_px):
    wireframe_image = build_blurred_layout_wireframe(Image.new("RGB", (390, page_height_px), (10, 10, 10)))
    assert wireframe_image.size == (224, 448)
    assert wireframe_image.mode == "RGB"


def test_wireframe_blurs_away_fine_detail():
    striped_image = Image.new("RGB", (390, 2000), (255, 255, 255))
    for row_px in range(0, 2000, 2):
        for column_px in range(0, 390, 10):
            striped_image.putpixel((column_px, row_px), (0, 0, 0))
    wireframe_image = build_blurred_layout_wireframe(striped_image).convert("L")
    pixel_values = list(wireframe_image.crop((0, 0, 224, 300)).tobytes())
    assert max(pixel_values) - min(pixel_values) < 32  # a one-pixel pattern is blurred away and not amplified into structure


def test_wireframe_keeps_real_layout_bands():
    page_image = Image.new("RGB", (390, 4000), (255, 255, 255))
    for row_px in range(1000, 2000):
        for column_px in range(390):
            page_image.putpixel((column_px, row_px), (0, 0, 0))  # one big dark block in the middle of the page
    wireframe_values = build_blurred_layout_wireframe(page_image).convert("L")
    assert wireframe_values.getpixel((100, 5)) > 200 and wireframe_values.getpixel((100, 160)) < 60


def test_missing_screenshot_raises_the_semantic_error_code(tmp_path):
    with pytest.raises(PipelineError) as raised:
        load_screenshot_image(tmp_path / "mobile_fold.png", "mobile_fold.png")
    assert raised.value.error_code == PipelineErrorCode.MISSING_SCREENSHOT_ERROR
    with pytest.raises(PipelineError) as raised_for_none:
        load_screenshot_image(None, "mobile_full.png")
    assert raised_for_none.value.error_code == PipelineErrorCode.MISSING_SCREENSHOT_ERROR


def test_corrupt_screenshot_is_reported_as_missing_screenshot(tmp_path):
    corrupt_path = tmp_path / "mobile_fold.png"
    corrupt_path.write_bytes(b"this is not a png")
    with pytest.raises(PipelineError) as raised:
        load_screenshot_image(corrupt_path, "mobile_fold.png")
    assert raised.value.error_code == PipelineErrorCode.MISSING_SCREENSHOT_ERROR


def test_thumbnail_is_an_inline_jpeg_data_uri():
    thumbnail_data_uri = create_thumbnail_data_uri(Image.new("RGB", (390, 844), (200, 30, 30)), 200)
    assert thumbnail_data_uri.startswith("data:image/jpeg;base64,")
