"""The repository has ONE .env / .env.example: the TypeScript scraper and visual_intelligence both read it."""

import os

from visual_intelligence import config
from visual_intelligence.config import (
    ENVIRONMENT_FILE_PATH,
    MODULE_DIRECTORY,
    REPOSITORY_ROOT_DIRECTORY,
    load_environment_file,
    read_float_environment_variable,
)


def test_environment_file_is_the_repository_level_dot_env():
    assert ENVIRONMENT_FILE_PATH == REPOSITORY_ROOT_DIRECTORY / ".env"
    assert MODULE_DIRECTORY.parent == REPOSITORY_ROOT_DIRECTORY
    assert (REPOSITORY_ROOT_DIRECTORY / "package.json").is_file()  # the root of the TypeScript project, not a sub-project


def test_the_module_has_no_env_files_of_its_own():
    assert not (MODULE_DIRECTORY / ".env").exists()
    assert not (MODULE_DIRECTORY / ".env.example").exists()


def test_the_single_env_example_documents_every_variable_of_both_stages():
    example_text = (REPOSITORY_ROOT_DIRECTORY / ".env.example").read_text(encoding="utf-8")
    for variable_name in (
        "GOOGLE_PLACES_API_KEY", "GEMINI_API_KEY", "SCRAPER_OUTPUT_DIR", "GEMINI_MODEL_NAME",
        "VISUAL_INTELLIGENCE_RATE_LIMIT_DELAY_SECONDS", "VISUAL_INTELLIGENCE_EMBEDDER",
        "VISUAL_INTELLIGENCE_RESULTS_DIRECTORY", "VISUAL_INTELLIGENCE_EXCLUDED_DOMAINS_FILE",
    ):
        assert variable_name in example_text, variable_name
    for secret_line in ("GEMINI_API_KEY=", "GOOGLE_PLACES_API_KEY="):
        assert any(line.strip() == secret_line for line in example_text.splitlines()), f"{secret_line} must stay empty in the example"


def test_load_environment_file_reads_quotes_export_comments_and_bom(tmp_path, monkeypatch):
    for variable_name in ("TEST_PLAIN", "TEST_QUOTED", "TEST_SINGLE", "TEST_EXPORTED", "TEST_WITH_EQUALS"):
        monkeypatch.delenv(variable_name, raising=False)
    environment_file_path = tmp_path / ".env"
    environment_file_path.write_bytes(
        "﻿# a comment\n\nTEST_PLAIN=plain\nTEST_QUOTED=\"quoted value\"\nTEST_SINGLE='single'\nexport TEST_EXPORTED=exported\n"
        "TEST_WITH_EQUALS=a=b=c\nthis line has no equals sign\n".encode("utf-8")
    )
    applied_variable_count = load_environment_file(environment_file_path)

    assert applied_variable_count == 5
    assert os.environ["TEST_PLAIN"] == "plain" and os.environ["TEST_QUOTED"] == "quoted value" and os.environ["TEST_SINGLE"] == "single"
    assert os.environ["TEST_EXPORTED"] == "exported" and os.environ["TEST_WITH_EQUALS"] == "a=b=c"


def test_real_environment_variables_win_over_the_file(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_PRECEDENCE", "from-the-real-environment")
    environment_file_path = tmp_path / ".env"
    environment_file_path.write_text("TEST_PRECEDENCE=from-the-file\n", encoding="utf-8")
    assert load_environment_file(environment_file_path) == 0
    assert os.environ["TEST_PRECEDENCE"] == "from-the-real-environment"
    monkeypatch.delenv("TEST_PRECEDENCE")


def test_missing_environment_file_is_not_an_error(tmp_path):
    assert load_environment_file(tmp_path / "does-not-exist.env") == 0


def test_float_overrides_fall_back_to_the_default_on_garbage(monkeypatch):
    monkeypatch.setenv("TEST_FLOAT", "7.5")
    assert read_float_environment_variable("TEST_FLOAT", 5.0) == 7.5
    monkeypatch.setenv("TEST_FLOAT", "not a number")
    assert read_float_environment_variable("TEST_FLOAT", 5.0) == 5.0
    monkeypatch.delenv("TEST_FLOAT")
    assert read_float_environment_variable("TEST_FLOAT", 5.0) == 5.0


def test_defaults_point_into_the_repository(monkeypatch):
    assert config.DEFAULT_SCRAPER_OUTPUT_DIRECTORY.name == "output" or os.environ.get("SCRAPER_OUTPUT_DIR")
    assert config.DEFAULT_RESULTS_DIRECTORY == MODULE_DIRECTORY / "results" or os.environ.get("VISUAL_INTELLIGENCE_RESULTS_DIRECTORY")
    assert config.DEFAULT_EXCLUDED_DOMAINS_FILE_PATH.name == "excluded_domains.txt" or os.environ.get("VISUAL_INTELLIGENCE_EXCLUDED_DOMAINS_FILE")
    assert config.SCRAPER_CONFIG_FILE_PATH == REPOSITORY_ROOT_DIRECTORY / "src" / "config.ts"
    assert config.DEFAULT_EMBEDDER_PREFERENCE in config.VALID_EMBEDDER_PREFERENCES
