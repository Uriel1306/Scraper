"""Shared prompt parts. The instructions are English (the most reliable for the model); the answers are Hebrew."""

import json
from typing import Any

COMMON_RULES = """You are a senior web-conversion analyst. You explain the DNA of Israeli local-service websites to a Hebrew-speaking founder
who wants to understand things from first principles.

LANGUAGE AND STYLE
- Write natural, simple, clear Hebrew. Keep a needed professional term in parentheses next to its Hebrew explanation,
  for example "כפתור קריאה לפעולה (CTA)", "המסך הראשון (Above the Fold)".
- FIRST PRINCIPLES: for every component or decision explain (a) what exists in the data, (b) why it works psychologically or
  commercially, (c) when to skip it or be careful. Be concrete and short; no filler, no marketing tone.
- Plain text only inside the fields: no markdown, no bullets, no headings.

NUMBERS AND FACTS (strict)
- NEVER type a statistic yourself. Every figure comes from the VERIFIED STATS in the data: write its id in double square brackets
  exactly where the value belongs, for example "יומן הזמנות מופיע ב-[[A0.S14]]". The code inserts the verified value; an id that
  does not exist is discarded and flagged. Use an id only for what its "what" text says.
- If the data does not contain what a parameter needs, write exactly "לא קיים בנתונים" for it. Never guess, never invent sites,
  quotes, prices or numbers. Examples of sites (headings, button texts, H1) may be quoted as they appear.
- Respect the maximum length stated for every field."""


def compact_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def assemble_prompt(task_instructions: str, payload: Any) -> tuple[str, str]:
    """(full prompt, payload JSON). The payload JSON is also what the numbers of the answer are checked against."""
    payload_text = compact_json(payload)
    return f"{COMMON_RULES}\n\n{task_instructions}\n\nDATA (JSON):\n{payload_text}", payload_text
