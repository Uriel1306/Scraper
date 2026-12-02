"""Checkpointing: every successful agent answer is stored under .cache/agent_runs/ keyed by a hash of (agent, prompt version,
full prompt text). The prompt contains the whole input, so the same input gives the same key: a second run makes 0 API calls and
an interrupted run only repeats what is missing. A corrupt cache file is treated as a miss."""

import hashlib
import json
from pathlib import Path
from typing import Optional, TypeVar

from pydantic import BaseModel, ValidationError

ResponseModelT = TypeVar("ResponseModelT", bound=BaseModel)


class AgentCache:
    def __init__(self, directory: Path, is_enabled: bool = True) -> None:
        self.directory = directory
        self.is_enabled = is_enabled

    @staticmethod
    def build_key(agent_name: str, prompt_version: str, prompt_text: str) -> str:
        return hashlib.sha256(f"{agent_name}\n{prompt_version}\n{prompt_text}".encode("utf-8")).hexdigest()

    def _file_path(self, agent_name: str, key: str) -> Path:
        return self.directory / f"{agent_name}__{key[:24]}.json"

    def load(self, agent_name: str, key: str, response_model: type[ResponseModelT]) -> Optional[ResponseModelT]:
        if not self.is_enabled:
            return None
        file_path = self._file_path(agent_name, key)
        if not file_path.is_file():
            return None
        try:
            stored = json.loads(file_path.read_text(encoding="utf-8"))
            if stored.get("key") != key:
                return None
            return response_model.model_validate(stored["response"])
        except (OSError, ValueError, KeyError, ValidationError):
            return None  # corrupt or from an older schema: recomputed

    def save(self, agent_name: str, key: str, response: BaseModel) -> None:
        if not self.is_enabled:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        payload = {"agent": agent_name, "key": key, "response": response.model_dump(mode="json")}
        self._file_path(agent_name, key).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
