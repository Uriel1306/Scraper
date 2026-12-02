import json
from html.parser import HTMLParser

import numpy as np

from visual_intelligence.tests.fixtures_factory import build_mock_holistic_response
from visual_intelligence.tests.test_performance_analyzer import make_member
from visual_intelligence.clustering_engine import ClusteringResult
from visual_intelligence.cluster_profiler import build_cluster_profiles
from visual_intelligence.domain_models import VerticalCategory
from visual_intelligence.performance_analyzer import aggregate_cluster_insights
from visual_intelligence.report_writer import (
    CategoryAnalysisResult,
    FailedSiteRecord,
    SiteReportRecord,
    build_template_recommendations,
    render_insights_markdown,
    render_visual_clusters_html,
    serialize_json_for_inline_script,
)

ISO_DATE = "2026-12-02"
HOSTILE_NAME = "</script><img src=x onerror=alert(1)> & <b>bold</b>"


def build_category_result(vertical_category: VerticalCategory = VerticalCategory.EMERGENCY, business_name: str = "עסק לדוגמה") -> CategoryAnalysisResult:
    dark_members = [make_member(f"dark-{number}.co.il", 4.9, 400 + number * 50, True) for number in range(3)]
    light_members = [make_member(f"light-{number}.co.il", 4.7, 200 + number * 50, False) for number in range(3)]
    all_members = dark_members + light_members
    for member in all_members:
        member.business_target = member.business_target.model_copy(update={"business_name": business_name, "vertical_category": vertical_category})
    cluster_profiles = build_cluster_profiles({0: dark_members, 1: light_members}, aggregate_cluster_insights)
    labels_by_index = {profile.cluster_index: profile.hebrew_label for profile in cluster_profiles}
    site_records = [
        SiteReportRecord(
            business_target=member.business_target,
            cluster_index=0 if member in dark_members else 1,
            cluster_label=labels_by_index[0 if member in dark_members else 1],
            holistic_analysis=member.holistic_analysis,
            mobile_thumbnail_data_uri="data:image/jpeg;base64,AAAA",
            desktop_thumbnail_data_uri="data:image/jpeg;base64,BBBB",
        )
        for member in all_members
    ]
    return CategoryAnalysisResult(
        vertical_category=vertical_category,
        site_records=site_records,
        cluster_members=all_members,
        cluster_profiles=cluster_profiles,
        category_insights=aggregate_cluster_insights(all_members),
        clustering_result=ClusteringResult(np.array([0, 0, 0, 1, 1, 1]), "kmeans", "k=2", 2, 0.91, False),
        embedder_name="histogram-offline-fallback",
        failed_sites=[FailedSiteRecord("broken.co.il", None, "missing screenshots")],
    )


class StructureCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.element_ids: list[str] = []
        self.tags: list[str] = []
        self.root_attributes: dict[str, str] = {}
        self.script_contents: dict[str, str] = {}
        self._current_script_id = None
        self.external_references: list[str] = []

    def handle_starttag(self, tag, attributes):
        attribute_map = dict(attributes)
        self.tags.append(tag)
        if tag == "html":
            self.root_attributes = attribute_map
        if "id" in attribute_map:
            self.element_ids.append(attribute_map["id"])
        if tag == "script":
            self._current_script_id = attribute_map.get("id", "inline-script")
            self.script_contents[self._current_script_id] = ""
        for attribute_name in ("src", "href"):
            if attribute_map.get(attribute_name, "").startswith(("http://", "https://", "//")):
                self.external_references.append(attribute_map[attribute_name])
        if tag == "link":
            self.external_references.append("link-tag")

    def handle_endtag(self, tag):
        if tag == "script":
            self._current_script_id = None

    def handle_data(self, data):
        if self._current_script_id is not None:
            self.script_contents[self._current_script_id] += data


def test_markdown_is_a_dated_hebrew_blueprint_with_all_sections():
    markdown_text = render_insights_markdown(build_category_result(), ISO_DATE)
    assert f"**תאריך הפקה:** {ISO_DATE}" in markdown_text
    for expected_heading in ("ארכיטיפים שהתגלו", "אסטרטגיות CTA מנצחות", "נוסחאות קופירייטינג", "חובות רספונסיביות", "רצף בלוקים מומלץ", "המלצות לברירות מחדל"):
        assert expected_heading in markdown_text
    assert "`kmeans`" in markdown_text and "histogram-offline-fallback" in markdown_text
    assert "קביעת תור" in markdown_text and "התקשרו עכשיו" in markdown_text
    assert "broken.co.il" in markdown_text  # failures are reported, not hidden


def test_recommendations_are_derived_from_the_data():
    category_result = build_category_result()
    recommendation_text = " ".join(build_template_recommendations(category_result.category_insights, category_result.cluster_members))
    assert "סרגל פעולה תחתון קבוע" in recommendation_text or "כפתור פעולה ראשי במרכז ההירו" in recommendation_text
    assert "רצף בלוקים ברירת מחדל" in recommendation_text


def test_html_is_a_self_contained_rtl_board_with_all_filters():
    html_text = render_visual_clusters_html([build_category_result(), build_category_result(VerticalCategory.APPOINTMENTS)], ISO_DATE)
    structure = StructureCollector()
    structure.feed(html_text)

    assert structure.root_attributes.get("lang") == "he" and structure.root_attributes.get("dir") == "rtl"
    for filter_id in ("filter-category", "filter-cluster", "filter-aesthetics", "filter-rating", "filter-placement", "filter-search", "board", "board-data"):
        assert filter_id in structure.element_ids
    assert structure.external_references == []  # nothing is loaded from the network: the file is self-contained
    board_data = json.loads(structure.script_contents["board-data"])
    assert len(board_data["sites"]) == 12 and len(board_data["clusters"]) == 4
    assert {site["category"] for site in board_data["sites"]} == {"emergency", "appointments"}
    assert board_data["sites"][0]["mobileThumbnail"].startswith("data:image/jpeg;base64,")
    assert set(board_data["placementLabels"]) == {"HERO_CENTER", "STICKY_BOTTOM_BAR", "FLOATING_CORNER", "HEADER", "IN_SECTION"}
    assert ISO_DATE in html_text


def test_hostile_business_names_cannot_break_out_of_the_data_script():
    html_text = render_visual_clusters_html([build_category_result(business_name=HOSTILE_NAME)], ISO_DATE)
    structure = StructureCollector()
    structure.feed(html_text)
    assert "img" not in structure.tags  # the injected <img> never became an element
    assert json.loads(structure.script_contents["board-data"])["sites"][0]["name"].startswith("</script>")  # survives as plain data


def test_inline_json_never_contains_a_closing_script_tag_or_line_separators():
    serialized_json = serialize_json_for_inline_script({"text": "</script><!-- x    "})
    assert "</" not in serialized_json and "<!--" not in serialized_json and " " not in serialized_json
    assert json.loads(serialized_json)["text"] == "</script><!-- x    "


def test_html_script_uses_text_content_not_inner_html():
    html_text = render_visual_clusters_html([build_category_result()], ISO_DATE)
    assert "innerHTML" not in html_text  # all dynamic text goes through textContent
    assert build_mock_holistic_response(True)  # fixture sanity
