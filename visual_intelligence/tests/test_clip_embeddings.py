"""Real CLIP embeddings through sentence-transformers. The model is downloaded once and cached; when it cannot be
loaded (offline machine, package missing) these tests are skipped instead of failing."""

import numpy as np
import pytest
from PIL import Image

from visual_intelligence.embedding_backend import SentenceTransformerImageEmbedder, create_image_embedder
from visual_intelligence.pipeline import PipelineOptions, run_visual_intelligence_pipeline
from visual_intelligence.tests.fixtures_factory import MockVisionClient, build_synthetic_output_directory

pytestmark = pytest.mark.real_clip


@pytest.fixture(scope="module")
def clip_embedder() -> SentenceTransformerImageEmbedder:
    try:
        return SentenceTransformerImageEmbedder()
    except Exception as load_error:
        pytest.skip(f"CLIP cannot be loaded here: {type(load_error).__name__}: {str(load_error)[:100]}")


def test_clip_returns_unit_length_512_dimensional_rows(clip_embedder):
    embedding_matrix = clip_embedder.embed_images([Image.new("RGB", (390, 844), (10, 10, 12)), Image.new("RGB", (390, 844), (250, 250, 245))])
    assert embedding_matrix.shape == (2, 512)
    assert np.allclose(np.linalg.norm(embedding_matrix, axis=1), 1.0, atol=1e-4)


def test_clip_places_similar_pages_closer_than_different_ones(clip_embedder):
    dark_page = Image.new("RGB", (390, 844), (10, 10, 12))
    nearly_dark_page = Image.new("RGB", (390, 844), (22, 20, 26))
    bright_striped_page = Image.new("RGB", (390, 844), (255, 255, 255))
    for row_px in range(0, 844, 60):
        for column_px in range(390):
            bright_striped_page.putpixel((column_px, row_px), (255, 110, 0))
    embedding_matrix = clip_embedder.embed_images([dark_page, nearly_dark_page, bright_striped_page])
    similarity_to_twin = float(embedding_matrix[0] @ embedding_matrix[1])
    similarity_to_stranger = float(embedding_matrix[0] @ embedding_matrix[2])
    assert similarity_to_twin > similarity_to_stranger


def test_auto_mode_picks_clip_when_it_can_be_loaded(clip_embedder):
    assert create_image_embedder("auto").embedder_name == "sentence-transformers:clip-ViT-B-32"
    assert create_image_embedder("clip").embedder_name == "sentence-transformers:clip-ViT-B-32"


def test_the_pipeline_separates_the_synthetic_archetypes_with_real_clip_embeddings(clip_embedder, tmp_path):
    output_directory = tmp_path / "output"
    build_synthetic_output_directory(output_directory)
    run_summary = run_visual_intelligence_pipeline(
        PipelineOptions(output_directory=output_directory, results_directory=tmp_path / "results", iso_date="2026-12-02"),
        MockVisionClient(),
        clip_embedder,
    )
    assert run_summary.embedder_name == "sentence-transformers:clip-ViT-B-32"
    for category_result in run_summary.category_results:
        assert not category_result.clustering_result.is_fallback
        cluster_by_domain = {record.business_target.normalized_domain: record.cluster_index for record in category_result.site_records}
        dark_clusters = {cluster for domain, cluster in cluster_by_domain.items() if domain.startswith("dark")}
        light_clusters = {cluster for domain, cluster in cluster_by_domain.items() if domain.startswith("light")}
        assert dark_clusters.isdisjoint(light_clusters)
