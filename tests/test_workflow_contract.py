import json
import runpy
import subprocess
from pathlib import Path

import pytest

from td_cli import __version__
from td_cli.release import is_approved_release_version

CI = Path(".github/workflows/ci.yml")


def _job(name: str) -> str:
    """The text of one job in ci.yml, up to the next top-level job."""
    text = CI.read_text(encoding="utf-8")
    start = text.index(f"\n  {name}:\n")
    following = [
        index
        for index in (text.find(f"\n  {other}:\n", start + 1) for other in _jobs(text))
        if index > start
    ]
    return text[start : min(following, default=len(text))]


def _jobs(text: str) -> list[str]:
    return [
        line.strip().rstrip(":")
        for line in text.splitlines()
        if line.startswith("  ") and not line.startswith("   ") and line.rstrip().endswith(":")
    ]


def test_merging_to_main_is_releasing() -> None:
    """CI is the only workflow that runs on main; its release job publishes after ci passes.

    gate.yml runs only on pull requests (the Whetstone PR gate), so it never releases.
    """
    assert sorted(path.name for path in Path(".github/workflows").glob("*.yml")) == [
        "ci.yml",
        "gate.yml",
    ]
    gate = Path(".github/workflows/gate.yml").read_text(encoding="utf-8")
    assert "\n  pull_request:" in gate and "push:" not in gate
    assert "workflow_dispatch" not in CI.read_text(encoding="utf-8")
    release = _job("release")
    assert "if: github.event_name == 'push' && github.ref == 'refs/heads/main'" in release
    assert "needs: [ci]" in release
    assert "contents: write" in release
    assert "runs-on: windows-2022" in release
    assert "uv run python scripts/publish_release.py" in release
    assert "GH_TOKEN: ${{ github.token }}" in release
    assert "environment:" not in release


def test_ci_requires_a_current_committed_agent_component() -> None:
    assert "needs: [quality-and-tests, executable-build-smoke, agent-artifact]" in _job("ci")
    check = _job("agent-artifact")
    assert "td-agent inspect-artifact agent/artifact/td-agent.tox --source agent" in check


@pytest.mark.parametrize(
    "value",
    [
        "0.1.2",
        "0.2.0",
        "0.2.1",
        "0.2.0-alpha.0",
        "0.2.0-beta.1",
        "0.2.0-rc.2",
        "1.0.0",
        "1.0.0-rc.1",
        "1.1.0",
        "10.2.3",
    ],
)
def test_release_version_policy_accepts_supported_semver(value: str) -> None:
    assert is_approved_release_version(value)


@pytest.mark.parametrize(
    "value",
    [
        "0.0.1",
        "0.02.0",
        "0.2.00",
        "0.2.0-rc.01",
        "0.2.0-preview.1",
        "0.2.0+build.1",
        "01.0.0",
        "1.00.0",
        "1.0.0+build.1",
    ],
)
def test_release_version_policy_rejects_unapproved_or_noncanonical_versions(value: str) -> None:
    assert not is_approved_release_version(value)


def test_workflows_pin_actions_to_commit_shas() -> None:
    for path in Path(".github/workflows").glob("*.yml"):
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            if "uses:" in line:
                ref = line.split("#", 1)[0].rsplit("@", 1)
                assert len(ref) == 2 and len(ref[1].strip()) == 40


def test_hosted_executable_smoke_runs_the_daemon_lifecycle() -> None:
    workflow = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert 'td-daemon.exe" start' in workflow
    assert 'td-daemon.exe" status --json' in workflow
    assert 'td-daemon.exe" stop' in workflow


PUBLISH = runpy.run_path("scripts/publish_release.py")
CHANGELOG = """# Changelog

## [Unreleased]

## [9.9.9]

Later.

## [1.1.0] - 2026-12-20

### Added

- Python.

## [1.0.0] - 2026-10-25

Older.

[1.1.0]: https://github.com/tedliou/td-cli/compare/v1.0.0...v1.1.0
"""


def test_release_notes_are_the_version_section_of_the_changelog() -> None:
    assert PUBLISH["changelog_section"](CHANGELOG, "1.1.0") == "### Added\n\n- Python."
    assert PUBLISH["changelog_section"](CHANGELOG, "1.0.0") == "Older."
    assert PUBLISH["changelog_section"](CHANGELOG, "1.2.0") == ""


def test_the_project_changelog_describes_the_current_version() -> None:
    changelog = Path("CHANGELOG.md").read_text(encoding="utf-8")
    assert PUBLISH["changelog_section"](changelog, __version__)


def test_release_command_creates_the_tag_on_the_commit_with_every_asset() -> None:
    command = PUBLISH["release_command"](
        "v1.1.0", "abc", Path("notes.md"), [Path("a.zip"), Path("install.ps1")], prerelease=False
    )
    assert command == [
        "gh", "release", "create", "v1.1.0", "--target", "abc", "--title", "v1.1.0",
        "--notes-file", "notes.md", "a.zip", "install.ps1",
    ]  # fmt: skip
    prerelease = PUBLISH["release_command"]("v1.2.0-rc.1", "abc", Path("n"), [], prerelease=True)
    assert prerelease[-2:] == ["--prerelease", "--latest=false"]


class FakeRuns:
    """Stands in for gh, git and the build; records every command."""

    def __init__(self, *, tags: list[str]) -> None:
        self.tags = tags
        self.commands: list[list[str]] = []

    def __call__(self, command, **kwargs):
        assert kwargs.get("timeout"), command
        self.commands.append(list(command))
        stdout = ""
        if command[:2] == ["gh", "api"] and "matching-refs" in command[-1]:
            stdout = json.dumps([{"ref": f"refs/tags/{tag}"} for tag in self.tags])
        elif command[:2] == ["gh", "api"] and command[-1].endswith("/releases"):
            stdout = json.dumps([[{"id": 7, "draft": True, "tag_name": f"v{__version__}"}]])
        elif command[0] == "git":
            stdout = "1700000000\n"
        elif command[1:2] == ["scripts/build_release.py"]:
            output = Path(command[command.index("--output") + 1])
            output.mkdir()
            for name in ("SHA256SUMS", "install.ps1", f"td-v{__version__}-windows-x86_64.zip"):
                (output / name).write_text(name)
        elif command[:3] == ["gh", "release", "create"]:
            notes = Path(command[command.index("--notes-file") + 1]).read_text(encoding="utf-8")
            self.notes = notes
        return subprocess.CompletedProcess(command, 0, stdout, "")


@pytest.fixture
def release_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_SHA", "f" * 40)
    (tmp_path / "CHANGELOG.md").write_text(
        f"## [{__version__}] - 2026-12-20\n\n- Notes.\n", encoding="utf-8"
    )

    def run(*, tags: list[str]) -> FakeRuns:
        fake = FakeRuns(tags=tags)
        main = PUBLISH["main"]
        monkeypatch.setitem(main.__globals__, "subprocess", _Subprocess(fake))
        main()
        return fake

    return run


class _Subprocess:
    def __init__(self, run) -> None:
        self.run = run
        self.CompletedProcess = subprocess.CompletedProcess


def test_an_existing_tag_releases_nothing(release_run) -> None:
    fake = release_run(tags=[f"v{__version__}", f"v{__version__}-rc.1"])
    assert len(fake.commands) == 1


def test_a_new_version_is_built_once_and_published_with_its_notes(release_run) -> None:
    fake = release_run(tags=[f"v{__version__}-rc.1"])
    builds = [command for command in fake.commands if "scripts/build_release.py" in command]
    assert len(builds) == 1
    assert builds[0][builds[0].index("--source-commit") + 1] == "f" * 40
    deletes = [command for command in fake.commands if "DELETE" in command]
    assert deletes == [["gh", "api", "-X", "DELETE", "repos/owner/repo/releases/7"]]
    create = fake.commands[-1]
    assert create[:8] == [
        "gh", "release", "create", f"v{__version__}", "--target", "f" * 40, "--title",
        f"v{__version__}",
    ]  # fmt: skip
    assert [Path(name).name for name in create[10:]] == [
        "SHA256SUMS",
        "install.ps1",
        f"td-v{__version__}-windows-x86_64.zip",
    ]
    assert fake.notes == "- Notes.\n"
    assert fake.commands.index(builds[0]) < fake.commands.index(deletes[0])
