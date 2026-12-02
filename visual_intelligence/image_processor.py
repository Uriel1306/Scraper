"""Screenshot preparation: sliding-window slicing, width limiting, blurred layout wireframe and thumbnails."""

import base64
import io
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PIL import Image, ImageFilter, ImageOps

from visual_intelligence.config import (
    BLUR_RADIUS_PX,
    MAX_IMAGE_WIDTH_PX,
    MAX_SLICE_COUNT,
    SLICE_HEIGHT_PX,
    SLICE_OVERLAP_PX,
    THUMBNAIL_JPEG_QUALITY_1_TO_95,
    WIREFRAME_CANVAS_HEIGHT_PX,
    WIREFRAME_CANVAS_WIDTH_PX,
)
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode

# The scraper's full-page mobile screenshots reach 390 x 35,846 px, far beyond Pillow's default decompression-bomb guard
# only when stitched by other tools; the guard stays enabled, these files are well below it.


MIN_CONTRAST_RANGE_FOR_AUTOCONTRAST = 32  # gray levels (0-255)


@dataclass(frozen=True)
class ImageSlice:
    top_px: int
    bottom_px: int
    slice_image: Image.Image

    @property
    def height_px(self) -> int:
        return self.bottom_px - self.top_px


def load_screenshot_image(screenshot_path: Optional[Path], screenshot_name: str) -> Image.Image:
    """Open a screenshot as RGB. A missing or unreadable file raises MISSING_SCREENSHOT_ERROR."""
    if screenshot_path is None or not Path(screenshot_path).is_file():
        raise PipelineError(PipelineErrorCode.MISSING_SCREENSHOT_ERROR, f"{screenshot_name} does not exist")
    try:
        with Image.open(screenshot_path) as opened_image:
            return opened_image.convert("RGB")
    except (OSError, ValueError) as decode_error:
        raise PipelineError(
            PipelineErrorCode.MISSING_SCREENSHOT_ERROR, f"{screenshot_name} cannot be decoded: {decode_error}"
        ) from decode_error


def limit_image_width(source_image: Image.Image, max_image_width_px: int = MAX_IMAGE_WIDTH_PX) -> Image.Image:
    """Scale down (never up) so that the width does not exceed max_image_width_px; aspect ratio is kept."""
    if source_image.width <= max_image_width_px:
        return source_image
    scale_factor = max_image_width_px / source_image.width
    scaled_height_px = max(1, round(source_image.height * scale_factor))
    return source_image.resize((max_image_width_px, scaled_height_px), Image.Resampling.LANCZOS)


def compute_slice_boundaries(
    image_height_px: int,
    slice_height_px: int = SLICE_HEIGHT_PX,
    slice_overlap_px: int = SLICE_OVERLAP_PX,
    max_slice_count: int = MAX_SLICE_COUNT,
) -> list[tuple[int, int]]:
    """Return (top_px, bottom_px) windows covering the whole image, consecutive windows overlapping by at least
    slice_overlap_px. A page that would need more than max_slice_count windows is still covered completely: the
    window height grows instead of dropping content."""
    if image_height_px <= 0:
        raise ValueError("image_height_px must be positive")
    if slice_height_px <= 0 or max_slice_count < 1:
        raise ValueError("slice_height_px and max_slice_count must be positive")
    if not 0 <= slice_overlap_px < slice_height_px:
        raise ValueError("slice_overlap_px must be in [0, slice_height_px)")

    if image_height_px <= slice_height_px:
        return [(0, image_height_px)]

    window_height_px = slice_height_px
    stride_px = window_height_px - slice_overlap_px
    natural_slice_count = 1 + math.ceil((image_height_px - window_height_px) / stride_px)
    if natural_slice_count <= max_slice_count:
        slice_count = natural_slice_count
    else:
        slice_count = max_slice_count
        window_height_px = math.ceil((image_height_px + (slice_count - 1) * slice_overlap_px) / slice_count)
        stride_px = window_height_px - slice_overlap_px

    boundaries: list[tuple[int, int]] = []
    previous_top_px = -1
    for slice_index in range(slice_count):
        top_px = image_height_px - window_height_px if slice_index == slice_count - 1 else slice_index * stride_px
        top_px = max(0, top_px, previous_top_px + 1)
        boundaries.append((top_px, min(top_px + window_height_px, image_height_px)))
        previous_top_px = top_px
    return boundaries


def prepare_image_slices(
    page_image: Image.Image,
    slice_height_px: int = SLICE_HEIGHT_PX,
    slice_overlap_px: int = SLICE_OVERLAP_PX,
    max_slice_count: int = MAX_SLICE_COUNT,
    max_image_width_px: int = MAX_IMAGE_WIDTH_PX,
) -> list[ImageSlice]:
    """Cut a full-page screenshot into overlapping vertical slices (width limited, never upscaled)."""
    image_slices: list[ImageSlice] = []
    for top_px, bottom_px in compute_slice_boundaries(page_image.height, slice_height_px, slice_overlap_px, max_slice_count):
        cropped_image = page_image.crop((0, top_px, page_image.width, bottom_px))
        image_slices.append(ImageSlice(top_px, bottom_px, limit_image_width(cropped_image, max_image_width_px)))
    return image_slices


def build_blurred_layout_wireframe(
    page_image: Image.Image,
    blur_radius_px: int = BLUR_RADIUS_PX,
    canvas_width_px: int = WIREFRAME_CANVAS_WIDTH_PX,
    canvas_height_px: int = WIREFRAME_CANVAS_HEIGHT_PX,
) -> Image.Image:
    """A content-free layout map of the whole page: grayscale, squeezed to a fixed canvas and blurred, so that only
    the rhythm of blocks (dark/light bands, density, image areas) survives. Pages taller than the canvas ratio are
    compressed vertically on purpose: relative block positions matter, not true proportions."""
    target_height_px = min(canvas_height_px, max(1, round(page_image.height * canvas_width_px / page_image.width)))
    squeezed_image = page_image.convert("L").resize((canvas_width_px, target_height_px), Image.Resampling.BOX)
    blurred_image = squeezed_image.filter(ImageFilter.GaussianBlur(blur_radius_px))
    lowest_level, highest_level = blurred_image.getextrema()
    if highest_level - lowest_level >= MIN_CONTRAST_RANGE_FOR_AUTOCONTRAST:
        # stretching a nearly flat page would turn tiny noise into fake layout structure, so only real contrast is stretched
        blurred_image = ImageOps.autocontrast(blurred_image)
    wireframe_canvas = Image.new("L", (canvas_width_px, canvas_height_px), color=255)
    wireframe_canvas.paste(blurred_image, (0, 0))
    return wireframe_canvas.convert("RGB")


def encode_image_as_png_bytes(source_image: Image.Image) -> bytes:
    output_buffer = io.BytesIO()
    source_image.save(output_buffer, format="PNG", optimize=True)
    return output_buffer.getvalue()


def encode_image_as_jpeg_bytes(source_image: Image.Image, jpeg_quality_1_to_95: int = 88) -> bytes:
    """Smaller than PNG for screenshots: keeps the Gemini request well under its inline-data size limit."""
    output_buffer = io.BytesIO()
    source_image.convert("RGB").save(output_buffer, format="JPEG", quality=jpeg_quality_1_to_95)
    return output_buffer.getvalue()


def create_thumbnail_data_uri(
    source_image: Image.Image,
    thumbnail_width_px: int,
    jpeg_quality_1_to_95: int = THUMBNAIL_JPEG_QUALITY_1_TO_95,
) -> str:
    """A small base64 JPEG so that the HTML board can be a single self-contained file."""
    thumbnail_image = limit_image_width(source_image.convert("RGB"), thumbnail_width_px)
    output_buffer = io.BytesIO()
    thumbnail_image.save(output_buffer, format="JPEG", quality=jpeg_quality_1_to_95, optimize=True)
    encoded_text = base64.b64encode(output_buffer.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded_text}"
