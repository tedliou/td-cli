"""Merging is releasing: publish the pyproject version as tag vX.Y.Z and a GitHub Release.

CI's `release` job runs this on `main` after `ci` passes. It does nothing when the tag already
exists, so a merge that does not change the version releases nothing. Otherwise it builds every
Release Artifact once with scripts/build_release.py from the committed td-agent.tox, and creates
the tag on this commit and the Release, with the version's CHANGELOG.md section as its notes, in
one `gh release create`: gh uploads the assets to a draft and publishes it only after all are up,
which works with immutable Releases.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from td_cli import __version__
from td_cli.release import is_approved_release_version

OUTPUT = Path("release-dist")
# Each gh call finishes in seconds; the build in minutes. None may hang the release job.
GH_TIMEOUT_SECONDS = 120
UPLOAD_TIMEOUT_SECONDS = 900
BUILD_TIMEOUT_SECONDS = 3000


def changelog_section(changelog: str, version: str) -> str:
    """The body of the `## [version]` section of a Keep a Changelog file, without its heading.

    The section ends at the next version heading or at the link definitions closing the file.
    """
    lines: list[str] = []
    inside = False
    for line in changelog.splitlines():
        if inside and re.match(r"\[[^\]]+\]: ", line):
            break
        if line.startswith("## ["):
            if inside:
                break
            inside = line.startswith(f"## [{version}]")
            continue
        if inside:
            lines.append(line)
    return "\n".join(lines).strip()


def release_command(
    tag: str, target: str, notes: Path, assets: list[Path], *, prerelease: bool
) -> list[str]:
    command = ["gh", "release", "create", tag, "--target", target, "--title", tag]
    command += ["--notes-file", str(notes)]
    if prerelease:
        command += ["--prerelease", "--latest=false"]
    return command + [str(path) for path in assets]


def _gh(*args: str) -> str:
    return subprocess.run(
        ["gh", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=GH_TIMEOUT_SECONDS,
    ).stdout


def tag_exists(repository: str, tag: str) -> bool:
    refs = json.loads(_gh("api", f"repos/{repository}/git/matching-refs/tags/{tag}"))
    return any(ref["ref"] == f"refs/tags/{tag}" for ref in refs)


def delete_drafts(repository: str, tag: str) -> None:
    """Remove a draft an interrupted earlier run left for this tag; a draft was never public."""
    releases = json.loads(_gh("api", "--paginate", "--slurp", f"repos/{repository}/releases"))
    for page in releases:
        for release in page:
            if release["draft"] and release["tag_name"] == tag:
                _gh("api", "-X", "DELETE", f"repos/{repository}/releases/{release['id']}")
                print(f"release\tdraft-deleted\t{tag}\t{release['id']}")


def main() -> None:
    repository = os.environ["GITHUB_REPOSITORY"]
    target = os.environ["GITHUB_SHA"]
    version = __version__
    tag = f"v{version}"
    if not is_approved_release_version(version):
        raise SystemExit(f"{version} is not an approved Release Version")
    if tag_exists(repository, tag):
        print(f"release\texists\t{tag}")
        return
    notes = changelog_section(Path("CHANGELOG.md").read_text(encoding="utf-8"), version)
    if not notes:
        raise SystemExit(f"CHANGELOG.md has no section for {version}")
    epoch = subprocess.run(
        ["git", "show", "-s", "--format=%ct", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
        timeout=GH_TIMEOUT_SECONDS,
    ).stdout.strip()
    subprocess.run(
        [
            sys.executable,
            "scripts/build_release.py",
            "--output",
            str(OUTPUT),
            "--source-epoch",
            epoch,
            "--source-commit",
            target,
        ],
        check=True,
        timeout=BUILD_TIMEOUT_SECONDS,
    )
    assets = sorted(
        (path for path in OUTPUT.iterdir() if path.is_file()), key=lambda path: path.name
    )
    delete_drafts(repository, tag)
    with tempfile.TemporaryDirectory() as scratch:
        notes_file = Path(scratch) / "notes.md"
        notes_file.write_text(notes + "\n", encoding="utf-8")
        command = release_command(tag, target, notes_file, assets, prerelease="-" in version)
        subprocess.run(command, check=True, timeout=UPLOAD_TIMEOUT_SECONDS)
    print(f"release\tpublished\t{tag}")


if __name__ == "__main__":
    main()
