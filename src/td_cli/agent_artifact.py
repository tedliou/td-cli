"""The committed Agent Component artifact and its tie to the canonical Agent sources."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

# The Agent Component built in the locked TouchDesigner on the owner's machine is committed here,
# beside the build manifest build_td.py writes for it.
AGENT_ARTIFACT = Path("agent/artifact/td-agent.tox")


def source_revision(source: Path, required_files: list[str]) -> str:
    """Digest of the canonical Agent sources an artifact is built from; newlines are normalized."""
    digest = hashlib.sha256()
    for name in sorted(["manifest.json", *required_files]):
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        normalized_text = (source / name).read_text(encoding="utf-8")
        digest.update(normalized_text.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def agent_artifact_problems(artifact: Path, source: Path) -> tuple[dict[str, Any], list[str]]:
    """Compare a built td-agent.tox and its build manifest with the canonical Agent sources."""
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    evidence_path = artifact.with_suffix(artifact.suffix + ".manifest.json")
    if not artifact.is_file() or not evidence_path.is_file():
        return {}, [f"artifact or its build manifest is missing: {artifact}"]
    evidence: dict[str, Any] = json.loads(evidence_path.read_text(encoding="utf-8"))
    locked = manifest["locked_touchdesigner_version"]
    problems = []
    if evidence.get("source_revision") != source_revision(source, manifest["required_files"]):
        problems.append("artifact is stale relative to canonical source; rebuild it")
    if evidence.get("touchdesigner_version") != locked:
        problems.append(
            f"artifact was built with TouchDesigner {evidence.get('touchdesigner_version')}, "
            f"not the locked {locked}"
        )
    if sorted(evidence.get("operators", [])) != sorted(manifest["required_operators"]):
        problems.append("artifact operator structure does not match manifest")
    if evidence.get("artifact_sha256") != hashlib.sha256(artifact.read_bytes()).hexdigest():
        problems.append("artifact digest does not match its build manifest")
    return evidence, problems
