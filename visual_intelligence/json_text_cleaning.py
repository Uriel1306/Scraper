"""Makes the text of a model answer parseable: strips a Markdown fence (```json ... ```), a BOM and prose around the outermost
JSON object/array, so that a harmless wrapper never turns into a parse error."""

import json
import re
from typing import Any

FENCED_BLOCK_PATTERN = re.compile(r"^\s*```(?:json|JSON)?\s*(.*?)\s*```\s*$", re.DOTALL)


def extract_json_text(raw_text: str) -> str:
    text = raw_text.strip().lstrip("﻿")
    fenced_match = FENCED_BLOCK_PATTERN.match(text)
    if fenced_match is not None:
        text = fenced_match.group(1).strip()
    if text and text[0] not in "{[":
        start_positions = [position for position in (text.find("{"), text.find("[")) if position != -1]
        if start_positions:
            text = text[min(start_positions):]
    if text and text[-1] not in "}]":
        end_position = max(text.rfind("}"), text.rfind("]"))
        if end_position != -1:
            text = text[: end_position + 1]
    return text


def parse_json_text(raw_text: str) -> Any:
    """json.loads of the cleaned text; raises ValueError (json.JSONDecodeError) when it is still not JSON."""
    return json.loads(extract_json_text(raw_text))
