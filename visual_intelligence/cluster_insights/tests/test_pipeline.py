"""The whole DAG on synthetic clusters with a mocked Gemini client: call counts, outliers, cache, dry run, failures and the Hebrew files."""

import logging

import pytest

from visual_intelligence.cluster_insights.__main__ import main
from visual_intelligence.cluster_insights.pipeline import InsightsOptions, run_cluster_insights
from visual_intelligence.cluster_insights.tests.support import (
    EXPECTED_FIRST_RUN_CALLS,
    EXPECTED_OUTLIER_KEYS,
    EXPECTED_REGULAR_KEYS,
    MockInsightsClient,
    build_results_tree,
)
from visual_intelligence.domain_models import PipelineError, PipelineErrorCode


@pytest.fixture
def tree(tmp_path):
    build_results_tree(tmp_path / "results", tmp_path / "output")
    return tmp_path


def make_options(tree, **overrides) -> InsightsOptions:
    return InsightsOptions(
        results_directory=tree / "results", raw_output_directory=tree / "output",
        insights_directory=tree / "cluster_insights_he", cache_directory=tree / ".cache" / "agent_runs", **overrides,
    )


def read(tree, relative_path: str) -> str:
    return (tree / "cluster_insights_he" / relative_path).read_text(encoding="utf-8")


def test_first_run_makes_exactly_the_planned_calls_and_classifies_outliers(tree):
    client = MockInsightsClient()
    summary = run_cluster_insights(make_options(tree), client)
    assert summary.api_call_count == client.call_count == EXPECTED_FIRST_RUN_CALLS and summary.cache_hit_count == 0 and summary.failure_count == 0
    assert sorted(client.calls) == sorted(["ClusterProfile"] * 5 + ["OutlierBatch", "DomainComparison", "DomainComparison", "DomainComparison", "CrossDomainComparison", "ChiefEditorOutput"])
    assert set(summary.regular_cluster_keys) == set(EXPECTED_REGULAR_KEYS) and set(summary.outlier_cluster_keys) == set(EXPECTED_OUTLIER_KEYS)
    assert all(timeout == 60.0 for timeout in client.timeouts)  # the hard timeout is passed on every call


def test_the_output_tree_and_the_hebrew_documents_are_created(tree):
    run_cluster_insights(make_options(tree), MockInsightsClient())
    base = tree / "cluster_insights_he"
    names = lambda folder: sorted(path.name for path in (base / folder).iterdir())  # noqa: E731
    assert (base / "00_index_he.md").is_file() and (base / "errors.log").exists() is False
    assert names("01_single_clusters") == sorted([
        "appointments__cluster_0__appointments_0.md", "appointments__cluster_1__appointments_1.md", "emergency__cluster_0__emergency_0.md",
        "emergency__cluster_1__emergency_1.md", "portfolio__cluster_0__portfolio_0.md", "appointments__cluster_2__outlier.md", "appointments__cluster_3__outlier.md",
    ])
    assert names("02_domain_descriptions") == ["appointments.md", "emergency.md", "portfolio.md"]
    assert names("03_intra_domain_comparisons") == ["appointments.md", "emergency.md", "portfolio.md"]
    assert names("04_cross_domain_synthesis") == ["01_cross_domain_comparison_he.md", "02_iron_laws_he.md", "03_architecture_guide_he.md"]

    single = read(tree, "01_single_clusters/emergency__cluster_0__emergency_0.md")
    for expected in ("ניתוח לפי פרמטרים (First Principles)", "1. ארכיטקטורת דפים וניווט", "11. מרחב הווריאציות (Variation Space)", "מה קיים:", "למה זה עובד:", "מתי לוותר או להיזהר:", "תמצית חוקי הברזל (Cheat Sheet)", "נתונים מאומתים"):
        assert expected in single
    assert "כיסוי נתונים: 3/4 אתרים" in single  # [[E0.S1]] was replaced by the verified value
    assert "כל המספרים בטקסט נלקחו מהנתונים המאומתים" in single
    assert "חריג (Outlier)" in read(tree, "01_single_clusters/appointments__cluster_2__outlier.md")
    assert "חוק אוניברסלי" in read(tree, "04_cross_domain_synthesis/01_cross_domain_comparison_he.md") and "סיפור קצר ובהיר" in read(tree, "04_cross_domain_synthesis/01_cross_domain_comparison_he.md")
    assert "חוק ברזל אחד" in read(tree, "04_cross_domain_synthesis/02_iron_laws_he.md") and "בנו סביב חיוג" in read(tree, "04_cross_domain_synthesis/03_architecture_guide_he.md")
    index = read(tree, "00_index_he.md")
    assert "קריאות API שבוצעו: 11" in index and "appointments/2" in index and "01_single_clusters/emergency__cluster_0__emergency_0.md" in index


def test_outliers_never_enter_the_intra_domain_comparison(tree):
    client = MockInsightsClient()
    run_cluster_insights(make_options(tree), client)
    appointments_prompt = next(prompt for call, prompt in zip(client.calls, client.prompts) if call == "DomainComparison" and '"vertical":"appointments"' in prompt)
    assert '"cluster_key":"appointments/0"' in appointments_prompt and '"cluster_key":"appointments/1"' in appointments_prompt
    assert '"cluster_key":"appointments/2"' not in appointments_prompt and '"cluster_key":"appointments/3"' not in appointments_prompt
    assert "deliberately excluded" in appointments_prompt
    document = read(tree, "03_intra_domain_comparisons/appointments.md")
    assert "חריגים שלא נכללו בהשוואה ובתיאור" in document and "`appointments/2`" in document
    assert "### `appointments/2`" not in document  # no comparison section for an outlier


def test_a_vertical_with_a_single_regular_cluster_is_described_but_not_compared(tree):
    run_cluster_insights(make_options(tree), MockInsightsClient())
    description = read(tree, "02_domain_descriptions/portfolio.md")
    assert "מי הם ומה ה-DNA המשותף" in description and "נתונים מאומתים של התחום כולו" in description  # still described as a domain
    comparison = read(tree, "03_intra_domain_comparisons/portfolio.md")
    assert "אין מה להשוות בתוך התחום" in comparison


def test_domain_description_file_covers_all_11_parameters_with_what_every_cluster_shares(tree):
    run_cluster_insights(make_options(tree), MockInsightsClient())
    description = read(tree, "02_domain_descriptions/emergency.md")
    for title in ("1. ארכיטקטורת דפים וניווט", "5. עיצוב, היררכיה ויזואלית ומדיה", "11. מרחב הווריאציות (Variation Space)"):
        assert title in description
    assert description.count("### ") >= 11 and "משותף: חציון עמודים חציון 12" in description  # [[E.S2]] resolved to the verified value
    assert "תמצית חוקי הברזל (Cheat Sheet)" in description and "חובה מול אופציונלי" in description
    assert "שונה:" not in description  # the differences belong to the comparison file, not to the description


def test_intra_domain_comparison_file_compares_the_clusters_on_all_11_parameters(tree):
    run_cluster_insights(make_options(tree), MockInsightsClient())
    comparison = read(tree, "03_intra_domain_comparisons/emergency.md")
    assert comparison.count("- **משותף:**") == 11 and comparison.count("- **שונה:**") == 11
    assert "### `emergency/0`" in comparison and "### `emergency/1`" in comparison and "מתאים כש:" in comparison


def test_cross_domain_table_has_one_row_for_each_of_the_11_parameters(tree):
    run_cluster_insights(make_options(tree), MockInsightsClient())
    document = read(tree, "04_cross_domain_synthesis/01_cross_domain_comparison_he.md")
    table_rows = [line for line in document.splitlines() if line.startswith("| ") and "---" not in line and "פרמטר" not in line]
    assert len(table_rows) == 11 and "טבלת השוואה לפי כל 11 הפרמטרים" in document
    assert table_rows[0].startswith("| 1. ארכיטקטורת דפים וניווט") and table_rows[-1].startswith("| 11. מרחב הווריאציות")


def test_second_run_makes_zero_api_calls(tree):
    run_cluster_insights(make_options(tree), MockInsightsClient())
    second_client = MockInsightsClient()
    summary = run_cluster_insights(make_options(tree), second_client)
    assert second_client.call_count == 0 and summary.api_call_count == 0 and summary.cache_hit_count == EXPECTED_FIRST_RUN_CALLS


def test_an_interrupted_run_only_repeats_what_is_missing(tree):
    options = make_options(tree)
    run_cluster_insights(options, MockInsightsClient())
    cache_files = sorted(options.cache_directory.glob("domain_comparison__*.json"))
    cache_files[0].unlink()  # one agent answer is lost
    client = MockInsightsClient()
    summary = run_cluster_insights(options, client)
    assert client.calls == ["DomainComparison"] and summary.cache_hit_count == EXPECTED_FIRST_RUN_CALLS - 1


def test_no_cache_option_ignores_stored_answers(tree):
    run_cluster_insights(make_options(tree), MockInsightsClient())
    client = MockInsightsClient()
    run_cluster_insights(make_options(tree, use_cache=False), client)
    assert client.call_count == EXPECTED_FIRST_RUN_CALLS


def test_dry_run_counts_the_calls_without_sending_or_writing_anything(tree):
    summary = run_cluster_insights(make_options(tree, is_dry_run=True), None)
    assert summary.estimated_api_call_count == EXPECTED_FIRST_RUN_CALLS and summary.api_call_count == 0
    assert sum(1 for call in summary.planned_calls if call.is_dependent) == 5  # 3 domain agents + cross + editor depend on earlier answers
    assert not (tree / "cluster_insights_he").exists() and not (tree / ".cache").exists()


def test_dry_run_after_a_full_run_plans_nothing(tree):
    run_cluster_insights(make_options(tree), MockInsightsClient())
    summary = run_cluster_insights(make_options(tree, is_dry_run=True), None)
    assert summary.estimated_api_call_count == 0 and summary.cache_hit_count == EXPECTED_FIRST_RUN_CALLS


def test_dry_run_after_a_partial_cache_counts_only_the_missing_calls(tree):
    options = make_options(tree)
    run_cluster_insights(options, MockInsightsClient())
    for cache_file in options.cache_directory.glob("cluster_profile__*.json"):
        if "[[E0.S1]]" in cache_file.read_text(encoding="utf-8"):  # the cached profile of emergency/0
            cache_file.unlink()
    summary = run_cluster_insights(make_options(tree, is_dry_run=True), None)
    # the lost profile is planned; the comparison that depends on it and everything after it is unknown until it exists
    assert summary.estimated_api_call_count == 1 + 1 + 2 and any(call.is_dependent for call in summary.planned_calls)


def test_a_failed_agent_is_logged_and_the_rest_of_the_run_continues(tree):
    client = MockInsightsClient(failing_models=("ClusterProfile",))
    summary = run_cluster_insights(make_options(tree), client)
    assert summary.failure_count == 5 and client.calls.count("ClusterProfile") == 5 and "OutlierBatch" in client.calls
    errors = read(tree, "errors.log")
    assert errors.count("VLM_REQUEST_ERROR") == 5 and "emergency/0" in errors
    single = read(tree, "01_single_clusters/emergency__cluster_0__emergency_0.md")
    assert "לא זמין" in single and "נתונים מאומתים" in single and "3/4 אתרים" in single  # the code-computed statistics are still delivered
    assert "אין אף פרופיל קלאסטר זמין" in read(tree, "03_intra_domain_comparisons/emergency.md") and "אין אף פרופיל קלאסטר זמין" in read(tree, "02_domain_descriptions/emergency.md")
    assert (tree / "cluster_insights_he" / "00_index_he.md").is_file()


def test_a_quota_failure_stops_further_calls_but_still_writes_every_document(tree):
    client = MockInsightsClient(failing_models=("ClusterProfile",), error=PipelineError(PipelineErrorCode.VLM_RATE_LIMIT_ERROR, "all models rate limited"))
    summary = run_cluster_insights(make_options(tree), client)
    assert client.call_count == 1 and summary.blocked_reason and "VLM_RATE_LIMIT_ERROR" in summary.blocked_reason
    assert len(list((tree / "cluster_insights_he" / "01_single_clusters").iterdir())) == 7
    assert "הריצה נעצרה לקריאות נוספות" in read(tree, "00_index_he.md")


def test_unverified_numbers_and_unknown_markers_are_reported_at_the_end_of_the_document(tree):
    run_cluster_insights(make_options(tree), MockInsightsClient(include_bad_claims=True))
    single = read(tree, "01_single_clusters/emergency__cluster_0__emergency_0.md")
    assert "⟦לא מאומת⟧" in single and "ZZ.S99" in single and "777" in single and "לא מאומת" in single.split("## הערות אמינות")[1]


def test_broken_inputs_are_reported_and_the_rest_is_analyzed(tree):
    (tree / "results" / "emergency" / "clusters" / "cluster_1" / "facts.json").write_text("", encoding="utf-8")
    summary = run_cluster_insights(make_options(tree), MockInsightsClient())
    assert any("cluster_1" in issue.path for issue in summary.load_issues) and "emergency/1" not in summary.regular_cluster_keys
    assert "בעיות בטעינת נתונים" in read(tree, "00_index_he.md")


def test_progress_is_logged_with_numbers_sources_and_the_call_counter(tree, caplog):
    caplog.set_level(logging.INFO, logger="cluster_insights")
    run_cluster_insights(make_options(tree), MockInsightsClient())
    assert "[1/11] ניתוח קלאסטר" in caplog.text and "[11/11] עריכה וסינתזה סופית בעברית" in caplog.text and "קריאות API עד כה: 11" in caplog.text
    caplog.clear()
    run_cluster_insights(make_options(tree), MockInsightsClient())
    assert caplog.text.count("נשמר ב-cache (0 קריאות API)") == 11


def test_the_cli_dry_run_prints_the_call_estimate(tree, capsys):
    exit_code = main([
        "--dry-run", "--results-directory", str(tree / "results"), "--raw-output-directory", str(tree / "output"),
        "--insights-directory", str(tree / "cluster_insights_he"), "--cache-directory", str(tree / ".cache" / "agent_runs"),
    ])
    output = capsys.readouterr().out
    assert exit_code == 0 and "קריאות API שיבוצעו: 11" in output and "5 רגילים, 2 חריגים" in output and not (tree / "cluster_insights_he").exists()
