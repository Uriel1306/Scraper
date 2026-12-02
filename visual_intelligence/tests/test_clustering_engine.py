import numpy as np
import pytest

from visual_intelligence.clustering_engine import (
    build_combined_feature_matrix,
    compute_cluster_balance_score,
    evaluate_candidate_partitions,
    reassign_noise_points_to_nearest_cluster,
    reduce_embedding_block,
    select_optimal_clusters,
)
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode


def build_separated_blobs(points_per_blob: int = 8, blob_count: int = 3, feature_count: int = 6, seed: int = 7):
    random_generator = np.random.default_rng(seed)
    centers = np.eye(blob_count, feature_count) * 6.0
    feature_matrix = np.vstack([centers[blob_index] + random_generator.normal(0, 0.25, (points_per_blob, feature_count)) for blob_index in range(blob_count)])
    true_labels = np.repeat(np.arange(blob_count), points_per_blob)
    return feature_matrix, true_labels


def labels_match_up_to_renaming(predicted_labels, true_labels) -> bool:
    return all(len(set(predicted_labels[true_labels == true_label])) == 1 for true_label in np.unique(true_labels)) and len(set(predicted_labels)) == len(set(true_labels))


def test_three_well_separated_groups_are_recovered():
    feature_matrix, true_labels = build_separated_blobs(blob_count=3)
    clustering_result = select_optimal_clusters(feature_matrix)
    assert not clustering_result.is_fallback
    assert clustering_result.cluster_count == 3
    assert labels_match_up_to_renaming(clustering_result.cluster_labels, true_labels)


def test_two_groups_are_recovered_as_two():
    feature_matrix, true_labels = build_separated_blobs(blob_count=2)
    clustering_result = select_optimal_clusters(feature_matrix)
    assert clustering_result.cluster_count == 2
    assert labels_match_up_to_renaming(clustering_result.cluster_labels, true_labels)


def test_all_three_algorithm_families_are_evaluated_and_scored():
    feature_matrix, _ = build_separated_blobs()
    candidates = evaluate_candidate_partitions(feature_matrix)
    assert {candidate.algorithm_name for candidate in candidates} == {"kmeans", "agglomerative_ward", "hdbscan"}
    assert all(0.0 <= candidate.composite_score <= 1.0 for candidate in candidates)
    assert all(-1.0 <= candidate.silhouette_score <= 1.0 for candidate in candidates)
    assert all(len(candidate.cluster_labels) == len(feature_matrix) for candidate in candidates)
    assert all(candidate.cluster_count >= 2 for candidate in candidates)


def test_the_selected_partition_has_the_highest_composite_score():
    feature_matrix, _ = build_separated_blobs()
    clustering_result = select_optimal_clusters(feature_matrix)
    best_composite_score = max(candidate.composite_score for candidate in clustering_result.evaluated_candidates)
    assert clustering_result.composite_score == pytest.approx(best_composite_score)


def test_selection_is_deterministic():
    feature_matrix, _ = build_separated_blobs()
    first_result = select_optimal_clusters(feature_matrix)
    second_result = select_optimal_clusters(feature_matrix)
    assert first_result.algorithm_name == second_result.algorithm_name
    assert np.array_equal(first_result.cluster_labels, second_result.cluster_labels)


@pytest.mark.parametrize("sample_count", [1, 2, 3])
def test_a_small_sample_falls_back_to_one_cluster_instead_of_failing(sample_count):
    clustering_result = select_optimal_clusters(np.random.default_rng(1).normal(size=(sample_count, 5)))
    assert clustering_result.is_fallback and clustering_result.cluster_count == 1
    assert list(clustering_result.cluster_labels) == [0] * sample_count
    assert clustering_result.fallback_reason


def test_an_empty_sample_raises_the_semantic_error():
    with pytest.raises(PipelineError) as raised:
        select_optimal_clusters(np.empty((0, 5)))
    assert raised.value.error_code == PipelineErrorCode.CLUSTERING_INSUFFICIENT_DATA_ERROR


def test_identical_sites_fall_back_to_one_cluster():
    clustering_result = select_optimal_clusters(np.ones((6, 4)))
    assert clustering_result.is_fallback and clustering_result.cluster_count == 1


def test_four_to_five_sites_still_get_a_real_model_selection():
    feature_matrix, _ = build_separated_blobs(points_per_blob=2, blob_count=2)
    clustering_result = select_optimal_clusters(feature_matrix)
    assert not clustering_result.is_fallback and clustering_result.cluster_count == 2


def test_balance_score_rewards_even_clusters_and_penalizes_skew_and_singletons():
    even_score = compute_cluster_balance_score(np.array([0] * 5 + [1] * 5))
    skewed_score = compute_cluster_balance_score(np.array([0] * 9 + [1]))
    assert even_score == pytest.approx(1.0)
    assert 0.0 <= skewed_score < even_score
    assert compute_cluster_balance_score(np.zeros(10, dtype=int)) == 0.0


def test_noise_points_join_the_nearest_cluster():
    feature_matrix = np.array([[0.0, 0], [0.1, 0], [10.0, 10], [10.1, 10], [9.0, 9.5], [0.5, 0.2]])
    cluster_labels = np.array([0, 0, 1, 1, -1, -1])
    reassigned_labels = reassign_noise_points_to_nearest_cluster(feature_matrix, cluster_labels)
    assert list(reassigned_labels) == [0, 0, 1, 1, 1, 0]
    assert (reassigned_labels >= 0).all()


def test_pca_reduction_shrinks_with_small_samples_and_keeps_the_row_count():
    embedding_matrix = np.random.default_rng(3).normal(size=(5, 50))
    reduced_matrix = reduce_embedding_block(embedding_matrix, max_component_count=8)
    assert reduced_matrix.shape == (5, 4)  # at most sample_count - 1 components


def test_combined_matrix_is_finite_and_balances_the_modalities():
    random_generator = np.random.default_rng(5)
    mobile_fold_embeddings = random_generator.normal(size=(12, 40))
    wireframe_embeddings = random_generator.normal(size=(12, 40))
    structural_matrix = random_generator.random((12, 30))
    combined_matrix = build_combined_feature_matrix(mobile_fold_embeddings, wireframe_embeddings, structural_matrix)
    assert combined_matrix.shape[0] == 12
    assert np.isfinite(combined_matrix).all()
    assert combined_matrix.shape[1] == 8 + 8 + 30  # two PCA blocks of 8 components + the structural block
