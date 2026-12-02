import pytest

from visual_intelligence.tests.fixtures_factory import build_mock_holistic_response
from visual_intelligence.config import MIN_PERFORMANCE_WEIGHT, NEUTRAL_PERFORMANCE_WEIGHT
from visual_intelligence.domain_models import (
    BusinessTarget,
    CtaButtonPlacement,
    SectionType,
    ValuePropositionFraming,
)
from visual_intelligence.performance_analyzer import (
    ClusterMember,
    aggregate_cluster_insights,
    compute_performance_weights,
    compute_quality_score,
    compute_section_consensus_order,
    compute_weighted_distribution,
    compute_weighted_share,
    normalize_hebrew_copy,
    rank_top_performing_members,
)


def make_target(domain: str, rating: float, review_count: int, has_known_google_rating: bool = True) -> BusinessTarget:
    return BusinessTarget(
        business_name=domain, vertical_category="emergency", website_uri=f"https://{domain}/", normalized_domain=domain,
        rating=rating, review_count=review_count, has_known_google_rating=has_known_google_rating,
    )


def make_member(domain: str, rating: float, review_count: int, is_dark: bool) -> ClusterMember:
    target = make_target(domain, rating, review_count)
    weight = compute_performance_weights([target, make_target("best.co.il", 5.0, 5000)])[domain]
    return ClusterMember(target, build_mock_holistic_response(is_dark), weight)


def test_quality_score_prefers_many_reviews_over_a_perfect_rating():
    assert compute_quality_score(4.7, 3000) > compute_quality_score(5.0, 40)
    assert compute_quality_score(5.0, 0) == 0.0


def test_weights_are_relative_to_the_best_site_and_monotonic():
    weights = compute_performance_weights([make_target("top.co.il", 5.0, 3000), make_target("mid.co.il", 4.8, 300), make_target("low.co.il", 4.5, 40)])
    assert weights["top.co.il"] == pytest.approx(1.0)
    assert weights["top.co.il"] > weights["mid.co.il"] > weights["low.co.il"] >= MIN_PERFORMANCE_WEIGHT


def test_weight_never_drops_below_the_floor_even_for_a_site_without_reviews():
    weights = compute_performance_weights([make_target("top.co.il", 5.0, 5000), make_target("new.co.il", 4.5, 0)])
    assert weights["new.co.il"] == MIN_PERFORMANCE_WEIGHT


def test_a_site_with_an_unknown_rating_gets_the_neutral_weight_instead_of_being_dropped():
    weights = compute_performance_weights([make_target("known.co.il", 4.9, 800), make_target("unknown.co.il", 0.0, 0, has_known_google_rating=False)])
    assert weights["unknown.co.il"] == NEUTRAL_PERFORMANCE_WEIGHT
    assert weights["known.co.il"] == pytest.approx(1.0)  # the unknown site does not distort the scale of the known ones


def test_weights_of_an_all_unknown_or_empty_sample_are_well_defined():
    assert compute_performance_weights([]) == {}
    assert compute_performance_weights([make_target("a.co.il", 0.0, 0, False)]) == {"a.co.il": NEUTRAL_PERFORMANCE_WEIGHT}
    assert compute_performance_weights([make_target("b.co.il", 0.0, 0)]) == {"b.co.il": 1.0}


def test_weighted_distribution_sums_to_one_and_is_sorted_by_share():
    distribution = compute_weighted_distribution([("a", 1.0), ("b", 3.0), ("a", 1.0)])
    assert sum(distribution.values()) == pytest.approx(1.0)
    assert list(distribution) == ["b", "a"] and distribution["b"] == pytest.approx(0.6)
    assert compute_weighted_distribution([]) == {}


def test_weighted_share_counts_better_sites_more():
    assert compute_weighted_share([(True, 1.0), (False, 1.0)]) == pytest.approx(0.5)
    assert compute_weighted_share([(True, 9.0), (False, 1.0)]) == pytest.approx(0.9)
    assert compute_weighted_share([]) == 0.0


def test_hebrew_copy_is_normalized_for_grouping():
    assert normalize_hebrew_copy("  התקשרו   עכשיו ←") == "התקשרו עכשיו"
    assert normalize_hebrew_copy("קביעת תור!") == "קביעת תור"


def test_top_performing_members_are_ranked_by_weight():
    members = [make_member("low.co.il", 4.5, 40, True), make_member("high.co.il", 4.9, 4000, True), make_member("mid.co.il", 4.7, 300, True)]
    assert [member.business_target.normalized_domain for member in rank_top_performing_members(members, 2)] == ["high.co.il", "mid.co.il"]


def test_insights_are_dominated_by_the_better_performing_sites():
    popular_dark_site = make_member("popular.co.il", 5.0, 4000, True)
    obscure_light_sites = [make_member(f"obscure-{number}.co.il", 4.5, 0, False) for number in range(3)]
    insights = aggregate_cluster_insights([popular_dark_site, *obscure_light_sites])

    assert insights.member_count == 4
    # three light sites outnumber the single dark one, but its weight (about 1.0 vs the 0.05 floor each) wins the weighted statistics
    assert insights.share_dark_mode > 0.5
    assert next(iter(insights.framing_distribution)) == ValuePropositionFraming.LUXURY_CRAFTSMANSHIP
    assert insights.top_cta_copies[0][0] == "קביעת תור"
    assert next(iter(insights.primary_cta_placement_distribution)) == CtaButtonPlacement.HERO_CENTER


def test_section_consensus_orders_sections_top_to_bottom_and_drops_rare_ones():
    members = [make_member(f"site-{number}.co.il", 4.8, 500, False) for number in range(4)]
    consensus_sections = [section_type for section_type, _ in compute_section_consensus_order(members)]
    assert consensus_sections[0] == SectionType.HERO and consensus_sections[-1] == SectionType.FOOTER
    assert consensus_sections.index(SectionType.SERVICES) < consensus_sections.index(SectionType.REVIEWS)
    assert SectionType.BOOKING not in consensus_sections  # none of these sites has it


def test_aggregating_an_empty_group_does_not_crash():
    insights = aggregate_cluster_insights([])
    assert insights.member_count == 0 and insights.top_cta_copies == [] and insights.share_dark_mode == 0.0
