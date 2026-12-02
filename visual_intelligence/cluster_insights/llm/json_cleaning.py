"""Robust parsing of model answers (Markdown fences, BOM, prose around the JSON). The implementation is shared with the
visual-intelligence client; it is re-exported here so that the stage has one obvious place for it."""

from visual_intelligence.json_text_cleaning import extract_json_text, parse_json_text

__all__ = ["extract_json_text", "parse_json_text"]
