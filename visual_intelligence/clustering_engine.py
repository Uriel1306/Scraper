"""Multi-modal feature fusion and autonomous clustering-method selection.

Method research summary (why these candidates, why this score):
- KMeans: fast, spherical clusters; strong baseline once the features are normalized.
- Agglomerative (Ward): hierarchical, no random initialisation, copes better with unevenly sized groups.
- HDBSCAN: density based, does not need k and can mark outliers; outliers are re-attached to the nearest cluster
  because every site must belong to an archetype.
Internal validation per candidate: silhouette (cohesion/separation), Calinski-Harabasz (variance ratio, normalized
across candidates because it grows with k) and cluster size balance (entropy, with credit only for clusters that have
at least MIN_CLUSTER_SIZE_FOR_FULL_BALANCE_CREDIT members). The weighted sum picks the partition per vertical category.
"""

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from sklearn.cluster import HDBSCAN, AgglomerativeClustering, KMeans
from sklearn.decomposition import PCA
from sklearn.metrics import calinski_harabasz_score, silhouette_score

from visual_intelligence.config import (
    CALINSKI_HARABASZ_WEIGHT,
    CLUSTER_BALANCE_WEIGHT,
    HDBSCAN_MIN_CLUSTER_SIZE_CANDIDATES,
    MAX_CLUSTER_COUNT,
    MIN_CLUSTER_SIZE_FOR_FULL_BALANCE_CREDIT,
    MIN_MEAN_CLUSTER_SIZE,
    MIN_SAMPLE_COUNT_FOR_MODEL_SELECTION,
    RANDOM_STATE_SEED,
    SILHOUETTE_WEIGHT,
    STRUCTURAL_BLOCK_WEIGHT,
    VISUAL_BLOCK_WEIGHT,
    VISUAL_PCA_COMPONENT_COUNT,
)
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode

DEGENERATE_TOTAL_VARIANCE = 1e-12  # summed per-feature variance below this means "all rows are the same point"
ALGORITHM_PRIORITY = {"kmeans": 0, "agglomerative_ward": 1, "hdbscan": 2}  # tie-break: simpler method first


@dataclass
class CandidatePartition:
    algorithm_name: str
    parameter_description: str
    cluster_labels: np.ndarray
    cluster_count: int
    silhouette_score: float
    calinski_harabasz_score: float
    cluster_balance_score: float
    noise_point_count: int = 0
    composite_score: float = 0.0


@dataclass
class ClusteringResult:
    cluster_labels: np.ndarray
    algorithm_name: str
    parameter_description: str
    cluster_count: int
    composite_score: float
    is_fallback: bool
    fallback_reason: Optional[str] = None
    evaluated_candidates: list[CandidatePartition] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Feature fusion
# ---------------------------------------------------------------------------


def scale_matrix_to_unit_mean_norm(matrix: np.ndarray) -> np.ndarray:
    mean_row_norm = float(np.linalg.norm(matrix, axis=1).mean()) if matrix.size else 0.0
    return matrix / mean_row_norm if mean_row_norm > 0 else matrix


def reduce_embedding_block(embedding_matrix: np.ndarray, max_component_count: int = VISUAL_PCA_COMPONENT_COUNT) -> np.ndarray:
    """PCA keeps the strongest visual axes; with very few sites the component count shrinks accordingly."""
    sample_count, feature_count = embedding_matrix.shape
    component_count = min(max_component_count, sample_count - 1, feature_count)
    if component_count < 1:
        return embedding_matrix
    return PCA(n_components=component_count, random_state=RANDOM_STATE_SEED).fit_transform(embedding_matrix)


def build_combined_feature_matrix(
    mobile_fold_embeddings: np.ndarray,
    wireframe_embeddings: np.ndarray,
    structural_feature_matrix: np.ndarray,
    visual_block_weight: float = VISUAL_BLOCK_WEIGHT,
    structural_block_weight: float = STRUCTURAL_BLOCK_WEIGHT,
) -> np.ndarray:
    """[PCA(mobile_fold embedding) | PCA(wireframe embedding) | structural/text/UX features], every block scaled to a
    comparable length so that none of the modalities overwhelms the others."""
    visual_parts = [
        scale_matrix_to_unit_mean_norm(reduce_embedding_block(embedding_block)) * visual_block_weight / np.sqrt(2)
        for embedding_block in (mobile_fold_embeddings, wireframe_embeddings)
    ]
    structural_part = scale_matrix_to_unit_mean_norm(structural_feature_matrix) * structural_block_weight
    return np.hstack([*visual_parts, structural_part])


# ---------------------------------------------------------------------------
# Validation metrics
# ---------------------------------------------------------------------------


def compute_cluster_balance_score(cluster_labels: np.ndarray) -> float:
    """Normalized entropy of the cluster sizes (1.0 = perfectly even), multiplied by the share of clusters that are
    large enough to be meaningful archetypes. A single cluster scores 0."""
    _, cluster_sizes = np.unique(cluster_labels, return_counts=True)
    if len(cluster_sizes) < 2:
        return 0.0
    size_shares = cluster_sizes / cluster_sizes.sum()
    normalized_entropy = float(-(size_shares * np.log(size_shares)).sum() / np.log(len(cluster_sizes)))
    sufficiently_large_share = float((cluster_sizes >= MIN_CLUSTER_SIZE_FOR_FULL_BALANCE_CREDIT).mean())
    return normalized_entropy * sufficiently_large_share


def reassign_noise_points_to_nearest_cluster(feature_matrix: np.ndarray, cluster_labels: np.ndarray) -> np.ndarray:
    """HDBSCAN marks outliers with -1; every site must belong to an archetype, so each goes to the nearest centroid."""
    reassigned_labels = cluster_labels.copy()
    cluster_ids = [cluster_id for cluster_id in np.unique(cluster_labels) if cluster_id >= 0]
    if not cluster_ids:
        return reassigned_labels
    centroids = np.array([feature_matrix[cluster_labels == cluster_id].mean(axis=0) for cluster_id in cluster_ids])
    for noise_position in np.where(cluster_labels < 0)[0]:
        distances = np.linalg.norm(centroids - feature_matrix[noise_position], axis=1)
        reassigned_labels[noise_position] = cluster_ids[int(np.argmin(distances))]
    return reassigned_labels


def _renumber_labels(cluster_labels: np.ndarray) -> np.ndarray:
    _, renumbered_labels = np.unique(cluster_labels, return_inverse=True)
    return renumbered_labels


def compute_max_cluster_count(sample_count: int) -> int:
    """Upper bound of the cluster count: validation metrics need k <= n-1, and with few sites a fine split only finds
    pairs of near-twins (which silhouette loves), not archetypes; two clusters are always allowed."""
    return max(2, min(MAX_CLUSTER_COUNT, sample_count - 1, sample_count // MIN_MEAN_CLUSTER_SIZE))


def _build_candidate(
    feature_matrix: np.ndarray,
    cluster_labels: np.ndarray,
    algorithm_name: str,
    parameter_description: str,
    noise_point_count: int = 0,
) -> Optional[CandidatePartition]:
    sample_count = feature_matrix.shape[0]
    cluster_labels = _renumber_labels(cluster_labels)
    cluster_count = len(np.unique(cluster_labels))
    if cluster_count < 2 or cluster_count > min(sample_count - 1, compute_max_cluster_count(sample_count)):
        return None  # silhouette / Calinski-Harabasz are undefined, or the split is too fine to be an archetype
    return CandidatePartition(
        algorithm_name=algorithm_name,
        parameter_description=parameter_description,
        cluster_labels=cluster_labels,
        cluster_count=cluster_count,
        silhouette_score=float(silhouette_score(feature_matrix, cluster_labels)),
        calinski_harabasz_score=float(calinski_harabasz_score(feature_matrix, cluster_labels)),
        cluster_balance_score=compute_cluster_balance_score(cluster_labels),
        noise_point_count=noise_point_count,
    )


def evaluate_candidate_partitions(feature_matrix: np.ndarray, random_state: int = RANDOM_STATE_SEED) -> list[CandidatePartition]:
    """KMeans and Agglomerative for every cluster count, HDBSCAN for several minimum cluster sizes; composite-scored."""
    sample_count = feature_matrix.shape[0]
    max_cluster_count = min(compute_max_cluster_count(sample_count), sample_count - 1)
    candidates: list[Optional[CandidatePartition]] = []

    for cluster_count in range(2, max_cluster_count + 1):
        kmeans_labels = KMeans(n_clusters=cluster_count, n_init=10, random_state=random_state).fit_predict(feature_matrix)
        candidates.append(_build_candidate(feature_matrix, kmeans_labels, "kmeans", f"k={cluster_count}"))
        agglomerative_labels = AgglomerativeClustering(n_clusters=cluster_count, linkage="ward").fit_predict(feature_matrix)
        candidates.append(_build_candidate(feature_matrix, agglomerative_labels, "agglomerative_ward", f"k={cluster_count}"))

    for min_cluster_size in HDBSCAN_MIN_CLUSTER_SIZE_CANDIDATES:
        if min_cluster_size > sample_count // 2:
            continue
        hdbscan_labels = HDBSCAN(min_cluster_size=min_cluster_size).fit_predict(feature_matrix)
        noise_point_count = int((hdbscan_labels < 0).sum())
        reassigned_labels = reassign_noise_points_to_nearest_cluster(feature_matrix, hdbscan_labels)
        candidates.append(
            _build_candidate(
                feature_matrix,
                reassigned_labels,
                "hdbscan",
                f"min_cluster_size={min_cluster_size}, noise_reassigned={noise_point_count}",
                noise_point_count,
            )
        )

    valid_candidates = [candidate for candidate in candidates if candidate is not None]
    _assign_composite_scores(valid_candidates)
    return valid_candidates


def _assign_composite_scores(candidates: list[CandidatePartition]) -> None:
    if not candidates:
        return
    calinski_scores = np.array([candidate.calinski_harabasz_score for candidate in candidates])
    calinski_range = calinski_scores.max() - calinski_scores.min()
    for candidate in candidates:
        silhouette_unit_score = (candidate.silhouette_score + 1.0) / 2.0
        calinski_unit_score = (
            (candidate.calinski_harabasz_score - calinski_scores.min()) / calinski_range if calinski_range > 0 else 1.0
        )
        candidate.composite_score = (
            SILHOUETTE_WEIGHT * silhouette_unit_score
            + CALINSKI_HARABASZ_WEIGHT * float(calinski_unit_score)
            + CLUSTER_BALANCE_WEIGHT * candidate.cluster_balance_score
        )


def _build_single_cluster_result(sample_count: int, fallback_reason: str) -> ClusteringResult:
    return ClusteringResult(
        cluster_labels=np.zeros(sample_count, dtype=int),
        algorithm_name="single_cluster_fallback",
        parameter_description="k=1",
        cluster_count=1,
        composite_score=0.0,
        is_fallback=True,
        fallback_reason=fallback_reason,
    )


def select_optimal_clusters(feature_matrix: np.ndarray, random_state: int = RANDOM_STATE_SEED) -> ClusteringResult:
    """Pick the best partition for one vertical category. Small samples fall back to one cluster instead of failing;
    an empty sample raises CLUSTERING_INSUFFICIENT_DATA_ERROR."""
    sample_count = feature_matrix.shape[0]
    if sample_count == 0:
        raise PipelineError(PipelineErrorCode.CLUSTERING_INSUFFICIENT_DATA_ERROR, "there are no analyzed sites to cluster")
    if sample_count < MIN_SAMPLE_COUNT_FOR_MODEL_SELECTION:
        return _build_single_cluster_result(
            sample_count, f"only {sample_count} site(s): fewer than {MIN_SAMPLE_COUNT_FOR_MODEL_SELECTION} needed for model selection"
        )

    if float(np.var(feature_matrix, axis=0).sum()) < DEGENERATE_TOTAL_VARIANCE:
        # identical sites carry no structure: any split would be an artifact of the algorithm, not a design archetype
        return _build_single_cluster_result(sample_count, "all sites are identical in feature space")

    candidates = evaluate_candidate_partitions(feature_matrix, random_state)
    if not candidates:
        return _build_single_cluster_result(sample_count, "no valid partition found (the sites are nearly identical)")

    best_candidate = min(
        candidates,
        key=lambda candidate: (-round(candidate.composite_score, 9), candidate.cluster_count, ALGORITHM_PRIORITY[candidate.algorithm_name]),
    )
    return ClusteringResult(
        cluster_labels=best_candidate.cluster_labels,
        algorithm_name=best_candidate.algorithm_name,
        parameter_description=best_candidate.parameter_description,
        cluster_count=best_candidate.cluster_count,
        composite_score=best_candidate.composite_score,
        is_fallback=False,
        evaluated_candidates=candidates,
    )
