import re

import numpy as np
from PIL import Image

from visual_intelligence.tests.test_performance_analyzer import make_member
from visual_intelligence.cluster_profiler import (
    FRAMING_HEBREW,
    IMAGERY_HEBREW,
    PLACEMENT_HEBREW,
    PRICING_HEBREW,
    SECTION_HEBREW,
    WIDGET_HEBREW,
    build_cluster_profiles,
    generate_hebrew_cluster_label,
)
from visual_intelligence.domain_models import (
    CtaButtonPlacement,
    ImageryAuthenticity,
    InteractiveWidgetType,
    PricingTransparency,
    SectionType,
    ValuePropositionFraming,
)
from visual_intelligence.embedding_backend import HistogramImageEmbedder, create_image_embedder
from visual_intelligence.performance_analyzer import aggregate_cluster_insights

HEBREW_LETTER_PATTERN = re.compile(r"[א-ת]")


def test_every_enum_member_has_a_hebrew_label():
    assert set(FRAMING_HEBREW) == set(ValuePropositionFraming)
    assert set(PLACEMENT_HEBREW) == set(CtaButtonPlacement)
    assert set(IMAGERY_HEBREW) == set(ImageryAuthenticity)
    assert set(PRICING_HEBREW) == set(PricingTransparency)
    assert set(SECTION_HEBREW) == set(SectionType)
    assert set(WIDGET_HEBREW) == set(InteractiveWidgetType)


def test_labels_and_summaries_are_hebrew_and_reflect_the_cluster():
    dark_members = [make_member(f"dark-{number}.co.il", 4.9, 500 + number * 100, True) for number in range(3)]
    light_members = [make_member(f"light-{number}.co.il", 4.8, 300 + number * 50, False) for number in range(3)]
    cluster_profiles = build_cluster_profiles({0: dark_members, 1: light_members}, aggregate_cluster_insights)

    assert len(cluster_profiles) == 2
    dark_profile, light_profile = cluster_profiles
    assert HEBREW_LETTER_PATTERN.search(dark_profile.hebrew_label) and HEBREW_LETTER_PATTERN.search(dark_profile.hebrew_summary)
    assert "יוקרה ואומנות" in dark_profile.hebrew_label and "כהה" in dark_profile.hebrew_label
    assert "דחיפות ומהירות" in light_profile.hebrew_label and "סרגל פעולה תחתון קבוע" in light_profile.hebrew_label
    assert dark_profile.hebrew_label != light_profile.hebrew_label
    assert "50%" in dark_profile.hebrew_summary  # 3 of 6 sites
    assert dark_profile.top_performing_member_domains[0] == "dark-2.co.il"  # the most reviewed site leads
    assert "דירוג 4.9" in dark_profile.hebrew_summary


def test_identical_archetypes_get_distinguishable_labels():
    first_group = [make_member(f"light-a{number}.co.il", 4.8, 300, False) for number in range(3)]
    second_group = [make_member(f"light-b{number}.co.il", 4.8, 300, False) for number in range(3)]
    cluster_profiles = build_cluster_profiles({0: first_group, 1: second_group}, aggregate_cluster_insights)
    assert cluster_profiles[0].hebrew_label != cluster_profiles[1].hebrew_label
    assert "וריאנט" in cluster_profiles[0].hebrew_label


def test_a_single_cluster_gets_a_label_without_variant_suffix():
    members = [make_member("light-1.co.il", 4.8, 300, False)]
    cluster_profiles = build_cluster_profiles({0: members}, aggregate_cluster_insights)
    assert "וריאנט" not in cluster_profiles[0].hebrew_label
    assert generate_hebrew_cluster_label(aggregate_cluster_insights(members)) == cluster_profiles[0].hebrew_label


def test_histogram_embedder_returns_unit_length_rows_and_separates_different_images():
    dark_image = Image.new("RGB", (390, 844), (10, 10, 12))
    light_image = Image.new("RGB", (390, 844), (250, 250, 245))
    embedding_matrix = HistogramImageEmbedder().embed_images([dark_image, dark_image, light_image])

    assert embedding_matrix.shape[0] == 3
    assert np.allclose(np.linalg.norm(embedding_matrix, axis=1), 1.0)
    assert np.allclose(embedding_matrix[0], embedding_matrix[1])
    assert np.linalg.norm(embedding_matrix[0] - embedding_matrix[2]) > 0.05


def test_embedder_factory_falls_back_to_the_offline_embedder_without_clip(monkeypatch):
    import builtins

    original_import = builtins.__import__

    def import_without_sentence_transformers(name, *arguments, **keyword_arguments):
        if name.startswith("sentence_transformers"):
            raise ImportError("not installed")
        return original_import(name, *arguments, **keyword_arguments)

    monkeypatch.setattr(builtins, "__import__", import_without_sentence_transformers)
    assert create_image_embedder("auto").embedder_name == "histogram-offline-fallback"
    assert create_image_embedder("histogram").embedder_name == "histogram-offline-fallback"
    try:
        create_image_embedder("clip")
        raised_import_error = False
    except ImportError:
        raised_import_error = True
    assert raised_import_error  # asking explicitly for CLIP must not silently degrade
