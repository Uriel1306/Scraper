"""Zero-hallucination layer, in code. The agents write [[ID]] where a verified figure belongs; this module inserts the value that
was computed in stage 0. An unknown id is flagged, and digits the model typed itself that are not in the data it was shown are
listed as unverified (no extra LLM call is spent on checking)."""

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from visual_intelligence.cluster_insights.loaders.digest_builder import StatFact

PLACEHOLDER_PATTERN = re.compile(r"\[\[\s*([A-Za-z0-9_.]+)\s*\]\]")
NUMBER_PATTERN = re.compile(r"\d+(?:[.,]\d+)?")
UNRESOLVED_MARKER = "⟦לא מאומת⟧"


class StatRegistry:
    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def register(self, stats: Iterable[StatFact]) -> None:
        for stat in stats:
            self._values[stat.stat_id] = stat.value_he

    def lookup(self, stat_id: str) -> str | None:
        return self._values.get(stat_id)

    def __len__(self) -> int:
        return len(self._values)


@dataclass
class VerificationNotes:
    """Collected while a document is rendered; printed at its end."""

    unresolved_ids: set[str] = field(default_factory=set)
    unverified_numbers: set[str] = field(default_factory=set)

    @property
    def is_clean(self) -> bool:
        return not self.unresolved_ids and not self.unverified_numbers


def collect_allowed_numbers(*texts: str) -> set[str]:
    """Every number that appears in the data the agent was shown."""
    allowed: set[str] = set()
    for text in texts:
        allowed.update(NUMBER_PATTERN.findall(text))
    return allowed


def resolve_text(text: str, registry: StatRegistry, allowed_numbers: set[str], notes: VerificationNotes) -> str:
    text_without_markers = PLACEHOLDER_PATTERN.sub(" ", text)
    notes.unverified_numbers.update(number for number in NUMBER_PATTERN.findall(text_without_markers) if number not in allowed_numbers)

    def replace_marker(match: re.Match) -> str:
        value = registry.lookup(match.group(1))
        if value is None:
            notes.unresolved_ids.add(match.group(1))
            return UNRESOLVED_MARKER
        return value

    return PLACEHOLDER_PATTERN.sub(replace_marker, text)


def resolve_structure(data: Any, registry: StatRegistry, allowed_numbers: set[str], notes: VerificationNotes) -> Any:
    """Resolves every string inside dicts/lists (the model_dump of an agent answer)."""
    if isinstance(data, str):
        return resolve_text(data, registry, allowed_numbers, notes)
    if isinstance(data, list):
        return [resolve_structure(item, registry, allowed_numbers, notes) for item in data]
    if isinstance(data, dict):
        return {key: resolve_structure(value, registry, allowed_numbers, notes) for key, value in data.items()}
    return data
