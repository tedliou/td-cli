"""Locked-build offline replacement of a known canonical Agent component."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from td_cli import __version__
from td_cli.operator_catalog import LOCKED_TOUCHDESIGNER_VERSION

BUILD = LOCKED_TOUCHDESIGNER_VERSION
LIMIT = 64 * 1024 * 1024
SCRIPT_NAMES = (
    "agent_extension",
    "agent_manifest",
    "socket_callbacks",
    "heartbeat_execute",
    "operator_catalog",
)
LEGACY_HASHES = dict(
    zip(
        SCRIPT_NAMES,
        (
            "6b2dc47cfdc142fbbaf2d52b40ab09d64457651de275834498ade7ba86f36de1",
            "985f4f8ab4701485a139671ad4df6282c60c7601b0d67a5b56a589f3150f2369",
            "a9092602153be233d9ea23b4a907371a18b967a61854a590fd698b17ccbb59fe",
            "9df9b2ae5bf526ccd088e949fcbaa0be6af5e8723440d006fc6dbc8b0749c7a0",
            "565725f8064aeac1320379325c3ab24e2e184068ea14b0e1f136f38736720fef",
        ),
        strict=True,
    )
)
V040_HASHES = dict(
    zip(
        SCRIPT_NAMES,
        (
            "9d222e895040f4cd3130e8c72ae731304d7c3968a39c24ba82e4cc290f3b9fab",
            "71716a7022b8d324876160ae22ead8f73247e127c0d9d9892ffa90b9b8ba28c7",
            "bc53f027d62d3a4fbee7d41102589e75dca6baa3f9a75a1bbde3c65593014725",
            "9f860b1066be541469c339d0e16080fa2977c234da947e2271c390efeeab58b5",
            "565725f8064aeac1320379325c3ab24e2e184068ea14b0e1f136f38736720fef",
        ),
        strict=True,
    )
)
V060_HASHES = {
    "agent_extension": "a76811697816ea1e343c22f61fd5047ab375650d422ae4cec1ccd2bb149014e0",
    "agent_manifest": "58e06f8204c30c2e01f9f096564f749857a803129c695b6039725a92683122fd",
    "socket_callbacks": "c4ee52b72627f1c235fee682b08221871bcc2a8a63e125a31566efb2f5d1fa5d",
    "heartbeat_execute": "370524ddc75776b9dc475925cfde47949946eff850837d2e06f32a01f1a2cc81",
    "operator_catalog": "565725f8064aeac1320379325c3ab24e2e184068ea14b0e1f136f38736720fef",
}
V070_HASHES = {
    **V060_HASHES,
    "agent_manifest": "1eb3a8af05ea4a1876d85e5a32154db8f8d784aed4627ddec98daca9ee8d3dcf",
}
V071_HASHES = {
    **V060_HASHES,
    "agent_extension": "e0da39da44d35570ac427f90e0744090536c24ed08d3794579efc37e9f77b3ce",
    "agent_manifest": "20e20bc2a396ca66799b4480e5d398ae74339dc546f63500c6a55c7b2c946a46",
}
V080_HASHES = {
    **V060_HASHES,
    "agent_extension": "32ed6f7053d57ab7425176e36031dbc10963f42cb6d9d59192c01d8620449a2c",
    "agent_manifest": "181d2e88ceaf337314683aa30e8e70605b2c47b2d4cae4ed8e68b446d5d3c0bd",
}
V090_HASHES = {
    **V060_HASHES,
    "agent_extension": "8dc6ed66613a9d5a2ebe1ed95effafa5bbc15c1128c1c75c39fc9a7aade9bced",
    "agent_manifest": "0be0a9230054bebda1a09c8902f0a2c947d3663363154b9bc7ecc6e8444a6d50",
}
V0100_HASHES = {
    **V060_HASHES,
    "agent_extension": "d88853a6c55786ee1715bd40a81b750bcc78ad65e5e5a8423f1a137c352ea557",
    "agent_manifest": "5621407b8f22044a7746a8fcace4e9ce89abc50c0f96174dd4560e86876ce853",
}
V0110_HASHES = {
    "agent_extension": "6a85e16e679e5f72c5d62e2389914a7346fff589d87138971a62a7296f1a5a7d",
    "agent_manifest": "f8874e02206a27f9465acf5e5b7cd2aa5fc862f27ca32c3bdaa255a4afab3aff",
    "socket_callbacks": "f3a3d5bdbc987386597d07fccabacd62e09050b3a2e5b0136ece6a22ee172d5a",
    "heartbeat_execute": "bf063df9c555f044ecbe7cf23d91e4df16dda5d5b5f48832e0a1490bfa680303",
    "operator_catalog": "565725f8064aeac1320379325c3ab24e2e184068ea14b0e1f136f38736720fef",
}
# Agent 1.0.0 as TouchDesigner 2025.32050 saved it, read with the vendor tools from the v1.0.0
# Release's td-agent.tox.
V100_HASHES = {
    "agent_extension": "f8b58993bde615c93831289f9c9128d3c67c33a8f509e44afcba13ed7c5bdb77",
    "agent_manifest": "9ac846e24a568056c92697a3045a4e6645d4067b711b5bdc68c0e124e44c5106",
    "socket_callbacks": "1942b393aee85e0fc01b500cb97e94fb73bd1a9a5d52a7148376792c7f2437ab",
    "heartbeat_execute": "bf063df9c555f044ecbe7cf23d91e4df16dda5d5b5f48832e0a1490bfa680303",
    "operator_catalog": "565725f8064aeac1320379325c3ab24e2e184068ea14b0e1f136f38736720fef",
}
# The SocketIO DAT events of every approved pre-v4 Agent; Protocol v4 removed request_execute.
PROTOCOL3_EVENTS_TABLE_SHA256 = "3808f124e6bc22c59814941a4df218c186966cc2dd2526794b0383f39d4ee351"
CONNECTION_STATE_VERSIONS = frozenset(
    {"0.6.0", "0.7.0", "0.7.1", "0.8.0", "0.9.0", "0.10.0", "0.11.0", "1.0.0"}
)
# Every approved earlier Agent: its version, the TouchDesigner build it was locked to, and the
# hashes of its scripts as that build embedded them. A project carrying one may still be saved by
# that build, so the vendor tools accept it; the upgraded project is then opened in BUILD.
PREVIOUS_LOCKED_BUILD = "2025.32050"
APPROVED_AGENTS: dict[str, tuple[str, dict[str, str]]] = {
    version: (PREVIOUS_LOCKED_BUILD, hashes)
    for version, hashes in (
        ("0.3.1", LEGACY_HASHES),
        ("0.4.0", V040_HASHES),
        ("0.6.0", V060_HASHES),
        ("0.7.0", V070_HASHES),
        ("0.7.1", V071_HASHES),
        ("0.8.0", V080_HASHES),
        ("0.9.0", V090_HASHES),
        ("0.10.0", V0100_HASHES),
        ("0.11.0", V0110_HASHES),
        ("1.0.0", V100_HASHES),
    )
}
PROJECT_BUILDS = frozenset({BUILD, *(build for build, _ in APPROVED_AGENTS.values())})


class UpgradeError(ValueError):
    pass


def digest(path: Path) -> str:
    if not path.is_file() or path.stat().st_size > LIMIT:
        raise UpgradeError(f"missing or oversized file: {path.name}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def local_file(path: Path, suffix: str) -> Path:
    path = path.absolute()
    if path.suffix.lower() != suffix or str(path).startswith("\\\\"):
        raise UpgradeError(f"expected local {suffix} file")
    for entry in (path, *path.parents):
        if entry.is_symlink() or (
            entry.exists()
            and getattr(entry.stat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise UpgradeError("reparse paths are unsupported")
    if ":" in str(path)[2:]:
        raise UpgradeError("alternate streams are unsupported")
    digest(path)
    return path.resolve()


class VendorTools:
    def __init__(self, directory: Path, deadline: float):
        self.directory = directory.resolve()
        self.deadline = deadline

    def run(self, name: str, path: Path) -> subprocess.CompletedProcess[str]:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise UpgradeError("upgrade deadline exceeded")
        return subprocess.run(
            [str(self.directory / name), path.name],
            cwd=path.parent,
            capture_output=True,
            text=True,
            timeout=min(remaining, 30),
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def expand(self, path: Path, builds: frozenset[str] = frozenset({BUILD})) -> Path:
        result = self.run("toeexpand.exe", path)
        expanded = path.with_name(path.name + ".dir")
        # The locked vendor utility returns 1 on successful expansion.
        if result.returncode != 1 or not expanded.is_dir():
            raise UpgradeError("vendor expansion failed")
        if saved_build(expanded) not in builds:
            raise UpgradeError("project or artifact uses an unsupported TouchDesigner build")
        return expanded

    def collapse(self, path: Path) -> None:
        if self.run("toecollapse.exe", path).returncode != 0:
            raise UpgradeError("vendor collapse failed")
        digest(path)


def saved_build(expanded: Path) -> str | None:
    """The TouchDesigner build an expanded .toe or .tox was saved with."""
    for line in (expanded / ".build").read_text(encoding="utf-8").splitlines():
        if line.startswith("build "):
            return line.removeprefix("build ").strip()
    return None


def snapshot(root: Path) -> dict[str, str]:
    entries = list(root.rglob("*"))
    if len(entries) > 10000:
        raise UpgradeError("expanded project exceeds entry limit")
    return {p.relative_to(root).as_posix(): digest(p) for p in entries if p.is_file()}


def manifest(component: Path) -> dict[str, Any]:
    raw = (component / "agent_manifest.text").read_bytes()
    try:
        result = json.loads(raw[raw.index(b"{") :].decode("utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise UpgradeError("invalid embedded Agent manifest") from exc
    if not isinstance(result, dict) or result.get("locked_touchdesigner_version") not in (
        PROJECT_BUILDS
    ):
        raise UpgradeError("unsupported embedded Agent build")
    return result


def script_hashes(component: Path) -> dict[str, str]:
    return {name: digest(component / (name + ".text")) for name in SCRIPT_NAMES}


def identify(root: Path, target: Path) -> tuple[Path, bool]:
    candidates = list(root.rglob("agent_manifest.text"))
    if len(candidates) != 1:
        raise UpgradeError("project must contain exactly one known Agent")
    component = candidates[0].parent
    info = manifest(component)
    hashes = script_hashes(component)
    same = hashes == script_hashes(target)
    version = info.get("agent_version")
    approved = APPROVED_AGENTS.get(version) if isinstance(version, str) else None
    if not same and (
        approved is None
        or hashes != approved[1]
        or info.get("locked_touchdesigner_version") != approved[0]
    ):
        raise UpgradeError("embedded Agent is modified or has an unsupported version")
    if {p.name for p in component.iterdir()} != {p.name for p in target.iterdir()}:
        raise UpgradeError("embedded Agent has unknown or missing children")
    for candidate in component.iterdir():
        if candidate.suffix != ".n" and candidate.name != "events_table.table":
            continue
        actual = candidate.read_bytes()
        if actual == (target / candidate.name).read_bytes():
            continue
        if (
            candidate.name == "events_table.table"
            and not same
            and hashlib.sha256(actual).hexdigest() == PROTOCOL3_EVENTS_TABLE_SHA256
        ):
            continue
        raise UpgradeError("embedded Agent has modified runtime structure")
    # Parameters define extension initialization and relative callback references.
    for candidate in component.glob("*.parm"):
        actual = candidate.read_bytes()
        wanted = (target / candidate.name).read_bytes()
        if candidate.name == "socketio1.parm":
            actual = actual.replace(b"active 0 off\n", b"").replace(b"active 0 on\n", b"")
            wanted = wanted.replace(b"active 0 off\n", b"").replace(b"active 0 on\n", b"")
        if actual != wanted:
            raise UpgradeError("embedded Agent has modified runtime parameters")
    root_parm = component.with_suffix(".parm")
    root_parameters = root_parm.read_bytes()
    if b"enableexternaltox 0 off\n" in root_parameters:
        root_parameters = b"\n".join(
            line for line in root_parameters.split(b"\n") if not line.startswith(b"externaltox 0 ")
        )

    def without_connection_state(raw):
        lines = raw.splitlines(keepends=True)
        for line in lines:
            if line.startswith(b"Connectionstate ") and line not in {
                b"Connectionstate 67109184 " + state + b"\n"
                for state in (
                    b"stopped",
                    b"waiting_for_daemon",
                    b"connecting",
                    b"online",
                    b"auth_error",
                    b"registration_error",
                )
            }:
                raise UpgradeError("modified Agent connection-state parameter")
        return b"".join(line for line in lines if not line.startswith(b"Connectionstate "))

    if without_connection_state(root_parameters) != without_connection_state(
        target.with_suffix(".parm").read_bytes()
    ):
        raise UpgradeError("embedded Agent has modified root parameters or external linkage")
    custom = component.with_suffix(".cparm")
    target_custom = target.with_suffix(".cparm")
    has_connection_state = same or version in CONNECTION_STATE_VERSIONS
    if has_connection_state and target_custom.exists() and not custom.exists():
        raise UpgradeError("embedded Agent is missing custom parameters")
    if custom.exists() and (
        not has_connection_state
        or not target_custom.exists()
        or custom.read_bytes() != target_custom.read_bytes()
    ):
        raise UpgradeError("embedded Agent has modified custom parameters")
    if not component.with_suffix(".n").read_bytes().startswith(b"COMP:base\n"):
        raise UpgradeError("embedded Agent root is not a base COMP")
    return component, same


def assert_project_closed(project: Path, deadline: float) -> None:
    if os.name != "nt":
        raise UpgradeError("offline upgrade currently requires Windows")
    script = (
        "$ErrorActionPreference='Stop'; "
        "@(Get-CimInstance Win32_Process -Filter \"Name='TouchDesigner.exe'\" | "
        "Select-Object ProcessId,CommandLine) | ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=max(0.1, min(10, deadline - time.monotonic())),
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=False,
    )
    if result.returncode:
        raise UpgradeError("cannot establish TouchDesigner process ownership")
    rows = json.loads(result.stdout or "[]")
    if isinstance(rows, dict):
        rows = [rows]
    if rows:
        raise UpgradeError("close all TouchDesigner processes before offline upgrade")


def upgrade_project(
    project: Path,
    artifact: Path,
    evidence: Path,
    tools_dir: Path,
    expected_sha256: str,
    timeout: float = 90,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    project = local_file(project, ".toe")
    artifact = local_file(artifact, ".tox")
    original = digest(project)
    if original != expected_sha256:
        raise UpgradeError("project digest changed")
    target_evidence = json.loads(evidence.read_text(encoding="utf-8"))
    if (
        target_evidence.get("artifact_sha256") != digest(artifact)
        or target_evidence.get("touchdesigner_version") != BUILD
    ):
        raise UpgradeError("artifact does not match trusted locked-build evidence")
    assert_project_closed(project, deadline)
    vendor = VendorTools(tools_dir, deadline)
    with tempfile.TemporaryDirectory(prefix=".td-agent-upgrade-", dir=project.parent) as temporary:
        scratch = Path(temporary)
        target_file = scratch / "target.tox"
        shutil.copyfile(artifact, target_file)
        if digest(target_file) != target_evidence["artifact_sha256"]:
            raise UpgradeError("artifact changed during staging")
        target_root = vendor.expand(target_file)
        targets = list(target_root.glob("*/agent_manifest.text"))
        if len(targets) != 1:
            raise UpgradeError("target artifact structure is invalid")
        target = targets[0].parent
        if manifest(target).get("agent_version") != __version__:
            raise UpgradeError("unsupported target Agent version")
        staged = scratch / "project.toe"
        shutil.copyfile(project, staged)
        expanded = vendor.expand(staged, PROJECT_BUILDS)
        before = snapshot(expanded)
        component, same = identify(expanded, target)
        operator_path = "/" + component.relative_to(expanded).as_posix()
        if same:
            return {
                "status": "unchanged",
                "path": str(project),
                "sha256": original,
                "agent_path": operator_path,
                "agent_version": __version__,
            }
        # First establish a byte-preserving vendor round-trip baseline.
        vendor.collapse(staged)
        baseline = scratch / "baseline.toe"
        shutil.copyfile(staged, baseline)
        if snapshot(vendor.expand(baseline, PROJECT_BUILDS)) != before:
            raise UpgradeError("vendor round trip changed expanded project content")
        # Keep the existing component root descriptor, location, and parent layout.
        for old in component.iterdir():
            if not old.is_file():
                raise UpgradeError("nested Agent content is unsupported")
            old.unlink()
        for replacement in target.iterdir():
            if not replacement.is_file():
                raise UpgradeError("nested target Agent content is unsupported")
            shutil.copyfile(replacement, component / replacement.name)
        if target.with_suffix(".cparm").exists() and not component.with_suffix(".cparm").exists():
            custom = component.with_suffix(".cparm")
            shutil.copyfile(target.with_suffix(".cparm"), custom)
            root_parm = component.with_suffix(".parm")
            raw = root_parm.read_bytes()
            root_parm.write_bytes(raw[:-2] + b"Connectionstate 67109184 stopped\n" + raw[-2:])
            toc = staged.with_name(staged.name + ".toc")
            if toc.exists():
                relative = custom.relative_to(expanded).as_posix()
                root_entry = component.with_suffix(".parm").relative_to(expanded).as_posix()
                toc.write_text(
                    toc.read_text(encoding="utf-8").replace(
                        root_entry + "\n", relative + "\n" + root_entry + "\n"
                    ),
                    encoding="utf-8",
                    newline="\n",
                )
        expected = snapshot(expanded)
        vendor.collapse(staged)
        verify = scratch / "verify.toe"
        shutil.copyfile(staged, verify)
        verified = vendor.expand(verify, PROJECT_BUILDS)
        observed = snapshot(verified)
        if observed != expected:
            changed = sorted(
                key
                for key in expected.keys() | observed.keys()
                if expected.get(key) != observed.get(key)
            )
            raise UpgradeError(
                "collapsed upgrade does not match intended project content: "
                + ", ".join(changed[:10])
            )
        identify(verified, target)
        payload = staged.read_bytes()
    # Cleanup completes before the only mutation of the original project.
    assert_project_closed(project, deadline)
    if time.monotonic() > deadline or digest(project) != original:
        raise UpgradeError("project changed or upgrade deadline exceeded")
    candidate = project.with_name(project.name + ".agent-candidate-" + uuid.uuid4().hex)
    try:
        with candidate.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        upgraded = digest(candidate)
        backup = project.with_name(project.name + ".agent-backup-" + uuid.uuid4().hex)
        with backup.open("xb") as stream:
            stream.write(project.read_bytes())
            stream.flush()
            os.fsync(stream.fileno())
        if digest(backup) != original or digest(project) != original:
            raise UpgradeError("backup verification failed or project changed")
        os.replace(candidate, project)
        return {
            "status": "upgraded",
            "path": str(project),
            "sha256": upgraded,
            "previous_sha256": original,
            "backup": str(backup),
            "agent_path": operator_path,
            "agent_version": __version__,
        }
    finally:
        if candidate.exists():
            candidate.unlink()
