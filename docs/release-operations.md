# Release operations

Merging is releasing, as in whetstone's
[repo setup](https://github.com/tedliou/whetstone/blob/main/docs/repo-setup.md). A release pull
request bumps the version and adds its `CHANGELOG.md` section. Once it is merged and `ci` passes on
`main`, the `release` job in `.github/workflows/ci.yml` publishes tag `vX.Y.Z` and its GitHub
Release. A merge that does not change the version releases nothing.

## The Agent Component is built on the owner's machine

`td-agent.tox` needs TouchDesigner, so it is built in the locked build
(`locked_touchdesigner_version` in `agent/manifest.json`) on the owner's Windows machine and
committed as `agent/artifact/td-agent.tox` with the `td-agent.tox.manifest.json` that
`agent/build_td.py` writes beside it. The CI job `agent-artifact` runs
`td-agent inspect-artifact` and fails when the committed artifact is stale: its manifest's
`source_revision` differs from the current Agent sources (any change to `agent/manifest.json` or a
file in its `required_files`, including the version bump), its `touchdesigner_version` is not the
locked build, or its `artifact_sha256` does not match the committed bytes.

After changing the Agent sources, rebuild in TouchDesigner. `td-agent build-instructions` prints
the Textport command for the current source revision:

```powershell
uv run td-agent build-instructions
uv run td-agent inspect-artifact
```

Commit both files. Verify the Agent in TouchDesigner as the change needs, and record that in the
pull request.

## Changing the locked TouchDesigner build

1. Set `locked_touchdesigner_version` in `agent/manifest.json` and the requirement line of the three
   READMEs.
2. In a disposable project of the new build, regenerate the catalog with
   `agent/probe_operator_catalog.py` (its docstring has the Textport line), and copy
   `agent/operator-catalog.json` to `src/td_cli/data/operator-catalog.json`.
3. Extend `td-agent upgrade-project` (`src/td_cli/agent_upgrade.py`) with the previous release's
   Agent, then rebuild and commit `td-agent.tox`.

## What the release job does

`scripts/publish_release.py` reads the version from `td_cli.__version__` (kept equal to
`pyproject.toml`). When tag `vX.Y.Z` exists it stops. Otherwise it builds every Release Artifact
once with `scripts/build_release.py` from the committed `td-agent.tox`, on Windows 2022 with
Python 3.11, the locked `uv.lock`, the PyInstaller specs and the Rust toolchain pinned in
`native/td/rust-toolchain.toml`. Then one `gh release create vX.Y.Z --target <commit>` creates the
tag and the Release with the CHANGELOG section as notes and these assets:

- `td-vX.Y.Z-windows-x86_64.zip`, `td-daemon-vX.Y.Z-windows-x86_64.zip`,
  `td-agent-cli-vX.Y.Z-windows-x86_64.zip`
- `td-agent-component-vX.Y.Z-td<build>.zip` with `td-agent.tox` and `manifest.json`
- `SHA256SUMS`, `install.ps1`, `uninstall.ps1`

`gh` uploads the assets to a draft and publishes it after all of them are up, which works with
the repository's immutable Releases. A rerun deletes a draft an interrupted run left for the tag.
A version with a hyphen is a prerelease. Published Releases and tags never change: fix a mistake
with a new version.

Install or upgrade, and uninstall:

```powershell
irm https://github.com/tedliou/td-cli/releases/latest/download/install.ps1 | iex
irm https://github.com/tedliou/td-cli/releases/latest/download/uninstall.ps1 | iex
```

For inspection-first use, download the script and `SHA256SUMS`, compare the digest, inspect it,
then run it. The executables are unsigned; checksum verification does not bypass PowerShell,
SmartScreen, or Defender policy.
