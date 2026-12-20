---
name: td-cli
description: Inspect and edit live TouchDesigner projects through td-cli, including operator graphs, parameters, signals, and saving.
---

Use the installed `td` CLI as the control interface. TouchDesigner owns its GUI,
timeline and project lifetime; a CLI Request is a bounded operation on an existing
Instance, not a license to close or replace that Instance.

Discover the installed interface with `td --version`, `td --help`, and the relevant
subcommand's `--help`. For operator names and support, use `td ops types --help`
and its catalog queries. Read the actual graph/parameters before editing it.
An operator type's existence in TouchDesigner does not imply td-cli supports every
operation on it. Use exact absolute operator paths, and select an Instance when
more than one is online. In Git Bash, set `MSYS_NO_PATHCONV=1` so `/project1` is
not rewritten into a Windows path.

- For starting, selecting, reconnecting, upgrading or saving, read
  [sessions.md](references/sessions.md).
- For graph design, cooking, parameter modes or checking live signals, read
  [touchdesigner.md](references/touchdesigner.md). Follow its official-document
  links only for the concept the current task needs.

`td --json --timeout 10 instances list` starts the per-user Daemon when needed.
Use `--instance <selector>` before the subcommand. Keep queries and mutations
bounded; a timeout only ends the wait. Retain the Request ID and inspect it using
`td requests get <id>` before deciding another action. Do not repeat a mutation
whose outcome is unknown.

Each Command subcommand's `--help` states its option limits. `td commands schema`
lists Command names, and `td commands schema <name>` prints that Command's input
JSON Schema (field names, bounds, defaults) for `--input`, batches and plans.

`batch execute` runs 1-16 read-only Commands in one Request. Each `results[i]` is ok/result or
ok/error; check `failed_count`, because the Request succeeds even when some reads fail. For many typed mutations, use
`commands execute --input-file plan.json` with `{"commands":[{"name":"ops.create",
"input":{...}}]}` (1-256 Commands, 1 MiB). It runs independent Requests in order,
stops on the first non-success, and emits flushed JSONL with each zero-based
index and Request ID. The global `--timeout` bounds the whole run. Earlier
changes remain after failure; query the recorded Request before preparing a
new plan. Do not rerun the original plan after an unknown outcome.

Prefer the typed Commands: they validate input, report exact error codes, and roll
a failed mutation back. When none covers the task (a TouchDesigner API the CLI does
not expose, a computed query over many Operators, a one-off fix-up), `td python
execute --code "<source>"` or `--file script.py` runs Python in the Instance as the
Textport would, with `op`, `me` (the root COMP), `project`, `app` and the `td`
module's names; the value of a final expression is returned. Read before writing,
keep each run short (it holds TouchDesigner's main thread), and never resubmit one
whose outcome is unknown. A `python_exception` keeps whatever the code changed
before it raised; nothing is rolled back.

Preserve the user's design and unsaved work. Verify the requested graph/value
and save result, not merely a successful submission. Improve this skill from a
reproduced usage failure: correct the smallest relevant reference rather than
adding a new universal workflow. Its interface examples target td-cli 1.1.0;
installed help is authoritative when versions differ.
