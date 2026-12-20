from __future__ import annotations

import hashlib
import json
import re
import time
import zipfile
from pathlib import Path
from typing import Any

from td_cli import __version__
from td_cli.agent_artifact import agent_artifact_problems
from td_cli.licensing import license_files

RELEASE_VERSION = __version__
# Canonical SemVer from 0.1.0 on, with an optional alpha, beta, or rc pre-release; 0.0.x stays
# unreleasable and build metadata is never accepted.
RELEASE_VERSION_PATTERN = re.compile(
    r"^(?:0\.[1-9]\d*|[1-9]\d*\.(?:0|[1-9]\d*))\.(?:0|[1-9]\d*)"
    r"(?:-(?:alpha|beta|rc)\.(?:0|[1-9]\d*))?$"
)


def is_approved_release_version(value: str) -> bool:
    return RELEASE_VERSION_PATTERN.fullmatch(value) is not None


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_agent_artifact(artifact: Path, source: Path) -> dict[str, Any]:
    """The build manifest of a current artifact for this Release, or ValueError."""
    evidence, problems = agent_artifact_problems(artifact, source)
    if _load_json(source / "manifest.json").get("agent_version") != RELEASE_VERSION:
        problems.append("Agent manifest version does not match pyproject.toml")
    if problems:
        raise ValueError("Agent Component artifact: " + "; ".join(problems))
    return evidence


def _write_zip(path: Path, files: dict[str, Path | bytes], source_epoch: int) -> None:
    timestamp = time.gmtime(max(source_epoch, 315532800))[:6]
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, timestamp)
            info.create_system = 0
            info.external_attr = 0
            info.compress_type = zipfile.ZIP_DEFLATED
            content = files[name]
            data = content if isinstance(content, bytes) else content.read_bytes()
            archive.writestr(info, data, compresslevel=9)


def _native_files(bundle: Path) -> dict[str, Path]:
    """The native td is one exe; a leftover PyInstaller runtime beside it is not shipped."""
    executable = bundle / f"{bundle.name}.exe"
    if not executable.is_file():
        raise ValueError(f"Release input is missing: {executable}")
    return {executable.name: executable}


def _onedir_files(bundle: Path) -> dict[str, Path]:
    """Map every file of one onedir bundle to archive names.

    The exe sits beside its PyInstaller contents_directory, named "<bundle>-runtime" in packaging.
    """
    files = {
        path.relative_to(bundle).as_posix(): path
        for path in sorted(bundle.rglob("*"))
        if path.is_file()
    }
    runtime = f"{bundle.name}-runtime"
    if not any(name.startswith(f"{runtime}/") for name in files):
        raise ValueError(f"Release input is missing: {bundle / runtime}")
    files.setdefault(f"{bundle.name}.exe", bundle / f"{bundle.name}.exe")
    return files


def package_release(
    executables: Path,
    agent_source: Path,
    output: Path,
    *,
    source_epoch: int,
    artifact: Path | None = None,
    source_commit: str | None = None,
) -> list[Path]:
    """Package the four Release ZIPs, SHA256SUMS and the install scripts into ``output``.

    The Agent Component is the committed ``td-agent.tox`` (by default ``artifact/`` inside
    ``agent_source``); it must be current for the canonical sources and the locked build.
    """
    artifact = artifact or agent_source / "artifact" / "td-agent.tox"
    evidence = validate_agent_artifact(artifact, agent_source)
    touchdesigner_version = str(evidence["touchdesigner_version"])
    component_manifest: dict[str, Any] = {
        **evidence,
        "agent_version": RELEASE_VERSION,
        "locked_touchdesigner_version": touchdesigner_version,
    }
    if source_commit is not None:
        component_manifest["source_commit"] = source_commit
    notices = license_files(Path("."))
    output.mkdir(parents=True, exist_ok=True)
    layouts: dict[str, dict[str, Path | bytes]] = {
        f"td-v{RELEASE_VERSION}-windows-x86_64.zip": {**_native_files(executables / "td")},
        f"td-daemon-v{RELEASE_VERSION}-windows-x86_64.zip": {
            **_onedir_files(executables / "td-daemon")
        },
        f"td-agent-cli-v{RELEASE_VERSION}-windows-x86_64.zip": {
            **_onedir_files(executables / "td-agent")
        },
        f"td-agent-component-v{RELEASE_VERSION}-td{touchdesigner_version}.zip": {
            "td-agent.tox": artifact,
            "manifest.json": (
                json.dumps(component_manifest, indent=2, sort_keys=True) + "\n"
            ).encode("utf-8"),
        },
    }
    for files in layouts.values():
        files.update(notices)
    missing = [
        str(path)
        for files in layouts.values()
        for path in files.values()
        if isinstance(path, Path) and not path.is_file()
    ]
    if missing:
        raise ValueError(f"Release input is missing: {', '.join(missing)}")
    artifacts = []
    for name in sorted(layouts):
        path = output / name
        _write_zip(path, layouts[name], source_epoch)
        artifacts.append(path)
    checksum_lines = [
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}" for path in artifacts
    ]
    (output / "SHA256SUMS").write_text(
        "\n".join(checksum_lines) + "\n", encoding="utf-8", newline="\n"
    )
    install_template = Path("packaging/install.ps1").read_text(encoding="utf-8")
    install_script = install_template.replace("__VERSION__", RELEASE_VERSION).replace(
        "__TOUCHDESIGNER_VERSION__", touchdesigner_version
    )
    (output / "install.ps1").write_text(install_script, encoding="utf-8", newline="\n")
    (output / "uninstall.ps1").write_text(
        Path("packaging/uninstall.ps1").read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
    )
    return artifacts
