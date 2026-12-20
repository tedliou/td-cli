# Changelog

All notable changes to td-cli are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and td-cli uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). Each version's section becomes the notes
of its GitHub Release. Releases before 1.1.0 are described on their GitHub Release pages.

## [Unreleased]

## [1.1.0] - 2026-12-20

### Added

- `td python execute --code <source>` and `td python execute --file <path.py>` (or `-` for stdin)
  submit the `python.execute` Command: Python source of at most 32 KiB that the Agent runs on the
  TouchDesigner main thread, as the Textport would, with `op`, `me` (the root COMP), `project`,
  `app`, `td` and the rest of the `td` module's names. Captured stdout and stderr come back, and
  the value of a final expression is returned as JSON, or as its `repr` when JSON cannot carry it.
  A syntax error fails with `python_syntax_error` and runs nothing; an exception fails with
  `python_exception` and its traceback, and keeps whatever the code did before it raised. The
  Command is a mutation and is never batched. The bundled skill says when to prefer the typed
  Commands.
- `td-agent upgrade-project` migrates a closed project from Agent 1.0.0 to 1.1.0, including a
  project last saved by TouchDesigner 2025.32050.

### Changed

- The supported TouchDesigner build is named once, as `locked_touchdesigner_version` in
  `agent/manifest.json`; the build, probe, packaging and the Daemon read it from there or from the
  operator catalog probed in that build. The catalog file is now `agent/operator-catalog.json`.
  Only that one build is supported.
- Merging is releasing. The `td-agent.tox` built in the locked TouchDesigner is committed under
  `agent/artifact/` with its build manifest, CI fails when it is stale, and CI's `release` job
  publishes a new version from `main` with one `gh release create`. The manual staging and
  publishing workflows are removed, and the Agent Component ZIP no longer carries
  `verification.json`.

[Unreleased]: https://github.com/tedliou/td-cli/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/tedliou/td-cli/compare/v1.0.0...v1.1.0
