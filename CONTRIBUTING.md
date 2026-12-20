# Contributing to td-cli

## Specs and branches

Development uses [whetstone](https://github.com/tedliou/whetstone). A specification is a draft pull
request: its title and body state the observable outcome, constraints, public test seam, acceptance
criteria, and non-goals, and its tickets are rows in that body. Progress lives in commits with
`Refs: T<n>` trailers. External contributors may still open an issue to report a defect or propose a
change.

Changes to Protocol messages, Daemon request processing, TouchDesigner execution, persistence, or
release behavior need an agreed specification before implementation. Resolve design branches
against primary documentation and recorded project evidence.

One specification gets one branch and one pull request into `main`. Keep commits cohesive and do not
rewrite unrelated contributor work.

## Development workflow

Use Python 3.11 and the locked environment:

```powershell
uv sync --locked --python 3.11
```

For behavior changes, agree on the public test seam in the specification and use one red-to-green vertical
slice at a time. Prefer real in-process or local integration interfaces over mocks of project code.
Mock only true external dependencies, time, or failure injection that cannot be exercised safely.
Tests must assert observable behavior and survive internal refactoring.

Runtime reliability changes must follow
`.claude/skills/td-runtime-reliability/SKILL.md`. Preserve the Request and TouchDesigner Instance
invariants named there, and reserve locked TouchDesigner testing for facts that substitutes cannot
prove. Do not introduce automatic mutation retries, compatibility fallbacks, or alternate transports
without an approved specification.

Run the complete local gate before review. The tests run the release build of the native `td.exe`,
so the cargo steps come first:

```powershell
rustup set default-host x86_64-pc-windows-gnu
Push-Location native/td
cargo fmt --check
cargo clippy --release --all-targets --locked -- -D warnings
cargo test --release --locked
cargo build --release --locked --bins --examples
Pop-Location
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv lock --check
uv run python -m td_cli.agent_tool inspect-source agent
uv run td-agent inspect-artifact
git diff --check
```

`td-agent.tox` is built in the locked TouchDesigner and committed as `agent/artifact/td-agent.tox`
with its build manifest. Any change to `agent/manifest.json` or its required files, a version bump
included, needs a rebuild there; the `agent-artifact` CI job fails until it is committed.

Add focused packaging or locked-runtime checks when the specification changes those seams. CI should run each
test once; avoid a second invocation of files already included by the full suite.

## Documentation

`README.md` is the canonical English user and developer manual. `README.zh-TW.md` and
`README.zh-CN.md` are the Traditional Chinese and Simplified Chinese manuals. A user-visible change
updates all three in the same pull request while preserving reciprocal language links and the shared
ordered `doc-section` markers. Translate meaning and terminology; do not mechanically require equal
headings, line counts, or prose.

Mandatory agent execution policy belongs in `CLAUDE.md`. Human contribution policy belongs here.
Domain vocabulary belongs in `GLOSSARY.md`; durable architecture decisions belong in `docs/adr/` only
when a real decision needs a lasting rationale. TouchDesigner runtime acceptance is recorded in the
pull request that needs it: the exact build, artifact, commands, observations, and limitations.

## Pull requests

A pull request describes observable behavior and compatibility changes, lists verification evidence,
and discloses any TouchDesigner runtime work that was not executed. `main` accepts changes only
through pull requests, and the `ci` and `gate / gate` checks must pass. The gate reviews each pull
request and merges the ones it approves. Pull requests merge by squash, so the title is
a [Conventional Commits](https://www.conventionalcommits.org/) subject. Release publication is
described in [docs/release-operations.md](docs/release-operations.md); a pull request that does not
change the version publishes nothing.
