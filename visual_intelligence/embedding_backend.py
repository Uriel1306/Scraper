"""Visual embeddings. CLIP through sentence-transformers is preferred; a lightweight offline histogram embedder is the
explicit fallback (and the one used by tests), so the pipeline always runs and always says which embedder it used."""

import logging
from typing import Protocol, Sequence

import numpy as np
from PIL import Image, ImageFilter

logger = logging.getLogger(__name__)

DEFAULT_CLIP_MODEL_NAME = "clip-ViT-B-32"
HISTOGRAM_GRID_SIDE_COUNT = 4
HISTOGRAM_BIN_COUNT = 16
HISTOGRAM_WORKING_SIZE_PX = 64


class ImageEmbedder(Protocol):
    embedder_name: str

    def embed_images(self, source_images: Sequence[Image.Image]) -> np.ndarray:
        """Returns one L2-normalized row per image."""
        ...


def normalize_rows_to_unit_length(matrix: np.ndarray) -> np.ndarray:
    row_lengths = np.linalg.norm(matrix, axis=1, keepdims=True)
    row_lengths[row_lengths == 0] = 1.0
    return matrix / row_lengths


class HistogramImageEmbedder:
    """Offline fallback: coarse color layout (4x4 mean RGB), grayscale histogram and per-cell edge density."""

    embedder_name = "histogram-offline-fallback"

    def embed_images(self, source_images: Sequence[Image.Image]) -> np.ndarray:
        embedding_rows = [self._embed_single_image(source_image) for source_image in source_images]
        return normalize_rows_to_unit_length(np.array(embedding_rows, dtype=float).reshape(len(source_images), -1))

    @staticmethod
    def _embed_single_image(source_image: Image.Image) -> np.ndarray:
        working_image = source_image.convert("RGB").resize(
            (HISTOGRAM_WORKING_SIZE_PX, HISTOGRAM_WORKING_SIZE_PX), Image.Resampling.BOX
        )
        pixel_array = np.asarray(working_image, dtype=float) / 255.0
        grayscale_array = np.asarray(working_image.convert("L"), dtype=float) / 255.0
        edge_array = np.asarray(working_image.convert("L").filter(ImageFilter.FIND_EDGES), dtype=float) / 255.0
        cell_size_px = HISTOGRAM_WORKING_SIZE_PX // HISTOGRAM_GRID_SIDE_COUNT

        color_layout: list[float] = []
        edge_layout: list[float] = []
        for row_index in range(HISTOGRAM_GRID_SIDE_COUNT):
            for column_index in range(HISTOGRAM_GRID_SIDE_COUNT):
                row_slice = slice(row_index * cell_size_px, (row_index + 1) * cell_size_px)
                column_slice = slice(column_index * cell_size_px, (column_index + 1) * cell_size_px)
                color_layout.extend(pixel_array[row_slice, column_slice].mean(axis=(0, 1)))
                edge_layout.append(float(edge_array[row_slice, column_slice].mean()))
        grayscale_histogram, _ = np.histogram(grayscale_array, bins=HISTOGRAM_BIN_COUNT, range=(0.0, 1.0))
        grayscale_histogram = grayscale_histogram / max(1, grayscale_histogram.sum())
        return np.concatenate([color_layout, grayscale_histogram, np.array(edge_layout) * 4.0])


class SentenceTransformerImageEmbedder:
    """CLIP (or any sentence-transformers image model). The weights are downloaded once, on first use."""

    def __init__(self, model_name: str = DEFAULT_CLIP_MODEL_NAME) -> None:
        from sentence_transformers import SentenceTransformer  # heavy import, deliberately lazy

        self.embedder_name = f"sentence-transformers:{model_name}"
        self._model = SentenceTransformer(model_name)

    def embed_images(self, source_images: Sequence[Image.Image]) -> np.ndarray:
        embeddings = self._model.encode(list(source_images), convert_to_numpy=True, normalize_embeddings=True)
        return np.asarray(embeddings, dtype=float)


def create_image_embedder(embedder_preference: str = "auto") -> ImageEmbedder:
    """'clip' = require CLIP; 'histogram' = offline fallback; 'auto' = CLIP, and only when it cannot be loaded (package or
    model weights unavailable) the fallback, with a warning so that a degraded run is never silent."""
    if embedder_preference == "histogram":
        return HistogramImageEmbedder()
    try:
        return SentenceTransformerImageEmbedder()
    except Exception as load_error:  # ImportError, or the weights cannot be downloaded / read
        if embedder_preference == "clip":
            raise
        logger.warning(
            "CLIP could not be loaded (%s: %s): using the offline histogram embedder instead "
            "(pip install -r visual_intelligence/requirements.txt, and allow the one-time model download)",
            type(load_error).__name__, str(load_error)[:120],
        )
        return HistogramImageEmbedder()
