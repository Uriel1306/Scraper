"""Reads the clusters written by the visual-intelligence pipeline: results/<vertical>/clusters/cluster_<n>/{facts,members,blueprint}.json.
An empty, corrupt or incomplete file never stops the run: it becomes a LoadIssue and the cluster is skipped (or loaded without
its optional parts)."""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from visual_intelligence.cluster_insights.config import MIN_CLUSTER_SIZE, vertical_code

CLUSTER_DIRECTORY_PATTERN = re.compile(r"^cluster_(\d+)$")


@dataclass
class LoadIssue:
    path: str
    message: str


@dataclass
class LoadedMember:
    normalized_domain: str
    business: dict[str, Any]
    performance_weight: float
    holistic: dict[str, Any]


@dataclass
class LoadedCluster:
    vertical_category: str
    cluster_index: int
    label_he: str
    facts: dict[str, Any]
    blueprint: Optional[dict[str, Any]]
    members: list[LoadedMember] = field(default_factory=list)

    @property
    def cluster_key(self) -> str:
        return f"{self.vertical_category}/{self.cluster_index}"

    @property
    def prefix(self) -> str:
        return f"{vertical_code(self.vertical_category)}{self.cluster_index}"

    @property
    def member_count(self) -> int:
        return len(self.members)

    @property
    def is_outlier(self) -> bool:
        return self.member_count < MIN_CLUSTER_SIZE


def read_json_object(file_path: Path) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """(data, None) or (None, reason). Missing, empty, corrupt and non-object files all return a reason."""
    if not file_path.is_file():
        return None, "file is missing"
    try:
        text = file_path.read_text(encoding="utf-8-sig")
    except OSError as read_error:
        return None, f"cannot be read: {read_error}"
    if not text.strip():
        return None, "file is empty"
    try:
        data = json.loads(text)
    except json.JSONDecodeError as decode_error:
        return None, f"corrupt JSON: {decode_error}"
    if not isinstance(data, dict):
        return None, "the JSON root is not an object"
    return data, None


def _load_members(members_data: dict[str, Any], issues: list[LoadIssue], members_path: Path) -> list[LoadedMember]:
    members: list[LoadedMember] = []
    for raw_member in members_data.get("members") or []:
        if not isinstance(raw_member, dict) or not isinstance(raw_member.get("holistic_analysis"), dict) or not raw_member.get("normalized_domain"):
            issues.append(LoadIssue(str(members_path), "a member without domain or holistic_analysis was skipped"))
            continue
        members.append(
            LoadedMember(
                normalized_domain=str(raw_member["normalized_domain"]),
                business=raw_member.get("business_target") if isinstance(raw_member.get("business_target"), dict) else {},
                performance_weight=float(raw_member.get("performance_weight") or 0.0),
                holistic=raw_member["holistic_analysis"],
            )
        )
    members.sort(key=lambda member: (-member.performance_weight, member.normalized_domain))
    return members


def load_clusters(results_directory: Path, vertical_filter: Optional[str] = None) -> tuple[list[LoadedCluster], list[LoadIssue]]:
    clusters: list[LoadedCluster] = []
    issues: list[LoadIssue] = []
    if not results_directory.is_dir():
        return clusters, [LoadIssue(str(results_directory), "the results directory does not exist")]
    for vertical_directory in sorted(path for path in results_directory.iterdir() if path.is_dir()):
        clusters_directory = vertical_directory / "clusters"
        if not clusters_directory.is_dir() or (vertical_filter and vertical_directory.name != vertical_filter):
            continue
        for cluster_directory in sorted(clusters_directory.iterdir(), key=lambda path: path.name):
            directory_match = CLUSTER_DIRECTORY_PATTERN.match(cluster_directory.name)
            if not directory_match or not cluster_directory.is_dir():
                continue
            facts, facts_problem = read_json_object(cluster_directory / "facts.json")
            members_data, members_problem = read_json_object(cluster_directory / "members.json")
            if facts is None or members_data is None:
                issues.append(LoadIssue(str(cluster_directory), f"cluster skipped: facts.json {facts_problem or 'ok'}; members.json {members_problem or 'ok'}"))
                continue
            blueprint, blueprint_problem = read_json_object(cluster_directory / "blueprint.json")
            if blueprint is None and blueprint_problem != "file is missing":
                issues.append(LoadIssue(str(cluster_directory / "blueprint.json"), f"blueprint ignored: {blueprint_problem}"))
            members = _load_members(members_data, issues, cluster_directory / "members.json")
            if not members:
                issues.append(LoadIssue(str(cluster_directory), "cluster skipped: no usable member"))
                continue
            clusters.append(
                LoadedCluster(
                    vertical_category=vertical_directory.name,
                    cluster_index=int(directory_match.group(1)),
                    label_he=str(members_data.get("cluster_label_he") or ""),
                    facts=facts,
                    blueprint=blueprint,
                    members=members,
                )
            )
    return clusters, issues
