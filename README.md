# td-cli

[English](README.md) | [正體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md)

<!-- doc-section: overview -->

Prototype of a local, authenticated control path between Codex and a
TouchDesigner Instance. The public `td` surface provides typed Operator and
Parameter control plus bounded project observation, binary export, batch
execution, project metadata, and event/error observation. Arbitrary Python runs
only through the explicit `python execute` Command, which runs it in the Instance
as the Textport would. There is no remote network control.

Cold process-service startup shares the visible `td --timeout` command budget (default 30 seconds), including readiness and Request waiting. `td-daemon start --timeout 30` sets its total startup budget. A launch timeout is an unknown outcome: inspect existing processes before opening again.

<!-- doc-section: requirements -->

## Requirements

- Windows x86-64
- TouchDesigner `2025.33550`, the one build td-cli supports
  (`locked_touchdesigner_version` in [`agent/manifest.json`](agent/manifest.json)); other
  builds, older ones included, are not supported

<!-- doc-section: install -->

## Install and first use

Install the latest stable Release from PowerShell. The installer verifies the
published checksums and adds the executables to your user `PATH`:

```powershell
irm https://github.com/tedliou/td-cli/releases/latest/download/install.ps1 | iex
```

Open a new PowerShell window, confirm the installation:

```powershell
td --version
```

Drag
`%LOCALAPPDATA%\Programs\touchdesigner-cli\current\td-agent.tox` into the
TouchDesigner project. Once the Agent Component is connected, list the
Instances, select an Online Instance, and create a supported Operator:

```powershell
td --json instances list
td --json --instance <selector> ops create /project1 constantTOP source
```

Each listed Instance reports the open project as `project: {"name", "folder"}`
(updated on the next heartbeat after a save-as or another `.toe` is opened), so
the right selector can be chosen without a `project metadata` call per Instance.
Agents older than this Release report `project: null`.

Use the same install command to upgrade to the latest stable Release, then
restart the Daemon. To uninstall the executables while preserving Daemon data
and TouchDesigner projects:

```powershell
irm https://github.com/tedliou/td-cli/releases/latest/download/uninstall.ps1 | iex
```

The Daemon starts quietly when an online `td` command first needs it; `--help`,
`--version`, and the offline `ops types` catalog do not start it. Drag the Agent
into an already-open project; you do not need to reopen TouchDesigner. The
Agent's Connection page reports `waiting_for_daemon`, `connecting`, `online`, or
an explicit authentication/registration error. Windows uses local
`Win32_Process.Create` so the Daemon and explicitly launched TD are independent
of the invoking terminal's job. No startup console window is shown.

To open a saved project explicitly, without tying it to the shell lifetime:

```powershell
td --json project open C:/work/design.toe --executable 'C:/Program Files/Derivative/TouchDesigner/bin/TouchDesigner.exe'
td --json ops types choptoDAT
td-agent install-skill
```

`project open` returns an OS PID, not an online Agent guarantee, and never closes
an existing Instance. `install-skill` installs the bundled, versioned `td-cli`
skill to `$CODEX_HOME/skills/td-cli` (default `~/.codex/skills/td-cli`). Existing
files require explicit `--replace`; `--destination` selects another skill folder.
The skill links task-specific Derivative theory and actual CLI help. Its package
is included in `td-agent.exe`; no separate network download is needed.

Saving uses the existing live `project save <current-path> --expected-sha256
<disk-hash>` command. A successful result includes the on-disk digest; closing TD
is not required. A rejected disk precondition remains `project_file_changed`,
not `protocol_incompatible`. Keep the Request ID when a save times out, inspect
its outcome and disk state before making another mutation. An executable upgrade
still does not replace the Agent embedded in a saved project.

<!-- doc-section: license -->

## License

td-cli's original code is licensed under the [MIT License](LICENSE).
[Third-party notices](THIRD_PARTY_NOTICES.md) preserve dependency licenses,
copyright notices, and source links. These documents accompany all four Release
Artifacts and Python packages. TouchDesigner remains subject to Derivative's license.


<!-- doc-section: development -->

## Development

Python 3.11, [uv](https://docs.astral.sh/uv/), and [rustup](https://rustup.rs/) are required. `td` is
the native Rust client in `native/td`; `native/td/rust-toolchain.toml` pins its toolchain, and the tests run
the release build of `td.exe`, so build it before `pytest`.

```powershell
rustup set default-host x86_64-pc-windows-gnu
Push-Location native/td
cargo fmt --check
cargo clippy --release --all-targets --locked -- -D warnings
cargo test --release --locked
cargo build --release --locked --bins --examples
Pop-Location
uv sync --locked --python 3.11
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv lock --check
uv run python -m td_cli.agent_tool inspect-source agent
uv run td-agent inspect-artifact
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the complete contribution workflow. Changes to the
Protocol, Daemon runtime, RequestStore, Agent scheduler, or locked TouchDesigner acceptance must
follow the [td-runtime-reliability skill](.claude/skills/td-runtime-reliability/SKILL.md).

<!-- doc-section: daemon -->

## Daemon

The Daemon is one authenticated background process per Windows user. It binds
only to `127.0.0.1:9982` and stores state under
`%LOCALAPPDATA%\touchdesigner-cli`. `td-daemon start` returns after the
background process is ready and does not leave a console window open.

```powershell
uv run td-daemon start
uv run td-daemon status --json
uv run td-daemon stop
uv run td-daemon serve
```

The fixed layout contains `state\daemon.db`, `state\auth.token`,
`logs\daemon.log`, and the non-authoritative `run\daemon.json` while running.
Deleting `state\auth.token` while the Daemon is stopped performs manual token
recovery; every Agent Component must reconnect afterward.

Protocol v4 is the only runtime protocol; there is no v3 alias or fallback. A
Request moves from `queued` to `dispatched` before a terminal outcome;
`dispatched` means the Agent has it and may be running it. The Daemon persists
before dispatch, permits one dispatched Request per Instance in FIFO order, and
isolates every reconnect with a new Connection ID. After a disconnect, a
dispatched Request waits for the Instance to register again: a retained outcome
completes it, an unfinished execution record keeps it in flight, and no record
puts it back at the head of the queue, because the Agent records a dispatch in
the same callback that runs it. If the Instance does not return within 30
seconds, or the Daemon restarts, the Request becomes `unknown`; td-cli never
automatically retries it, though the same retained execution outcome may later
refine it to `succeeded` or `failed`.

A failing `--json` command prints one error envelope with `code`, `message`,
`details` and `retryable`, plus the Request ID and status when a Request exists.
Codes come from one closed vocabulary in
[`src/td_cli/error_catalog.py`](src/td_cli/error_catalog.py). `retryable` is
`true` only when the code proves the Command never started under a transient
condition: `instance_busy`, `instance_offline`, `instance_draining`,
`instance_synchronizing`, `daemon_shutdown` and `execution_capacity_full`. Only
then can the same Command be submitted as a new Request without duplicating a
side effect. `wait_timeout`, `daemon_unavailable` and every `unknown` outcome
are `false` because the Request may exist or still be running; query it with
`td requests get <request-id>` instead. A code this CLI does not recognize is
reported as `protocol_incompatible` with the Request ID and status preserved.
When the fields of a Command or `commands execute` plan fail validation before
submission, the `--json` envelope's `invalid_arguments` details list up to eight
`validation_errors` and report `validation_errors_truncated`. Each error has a
`location`, the error `type`, and a `message` that states the violated rule or
limit. The location is relative to the Command, so input fields start with
`input` (for example `["input","menu_names"]`); inside a plan it starts with
`commands` and the zero-based Command index. A rule that spans several fields
reports the object that contains them, such as `["input"]`. Messages are built
from the schema and never echo rejected values; unexpected field names appear in
the location, truncated to 64 characters. Unreadable files, a byte order mark,
an oversized plan, or a single-Command document or `--names-json`/`--labels-json`
option that is not valid JSON keep `details` empty.

Every Command subcommand's `--help` describes its options with their bounds and
defaults. `td commands schema` lists the Command names without a Daemon, and
`td commands schema <name>` prints that Command's `effect`, whether it is
`batchable`, and its input JSON Schema, which is the shape `--input`,
`batch execute` (1-16 read-only Commands) and `commands execute` plans
(1-256 Commands) expect. In Git Bash, set `MSYS_NO_PATHCONV=1`, or a leading
`/project1` is rewritten into a Windows path and rejected.

`batch execute` reports every read in order: `results[i]` is `{"ok":true,"result":{...}}`
or `{"ok":false,"error":{"code":...}}`, and `failed_count` counts the failed reads. The
Request still succeeds when some reads fail, so check `failed_count` instead of the Request
status. A Daemon rejects a batch with `command_unsupported` before dispatch when the Agent does
not report reads this way.

<!-- doc-section: agent-component -->

## Agent Component

Reviewable files under `agent/` are canonical. `td-agent.tox` is built from them
inside the locked TouchDesigner and committed as `agent/artifact/td-agent.tox`,
beside the `td-agent.tox.manifest.json` the build writes. Releases ship that file.

```powershell
uv run td-agent inspect-source agent
uv run td-agent build-instructions
uv run td-agent inspect-artifact
```

`build-instructions` prints the Textport command that builds the artifact for the
current source revision. `inspect-artifact` ties the artifact to that revision, the
locked TouchDesigner build, and the required DAT/operator topology; CI runs it and
fails while the committed artifact is stale. See
[docs/release-operations.md](docs/release-operations.md).

The Agent checks bounded outcome capacity, records the dispatch, and runs the
Command in the `request_dispatch` callback, only for a dispatch carrying its
current Connection ID. It retains every recorded `succeeded`, `failed`, or
`unknown` outcome until the Daemon records it. Retention is limited to 64 records, 256 KiB per canonical outcome, and 16
MiB total. Outcomes above the locked SocketIO DAT's proven single-event envelope
are sent as ordered, identity-checked 24 KiB chunks and are reassembled before
the public result is committed. Heartbeat and drain timers use TouchDesigner's independent
`TDResources` time reference. A dispatched Command runs directly in its SocketIO DAT
callback, on the main thread at frame start, so all TouchDesigner object access remains on
the main thread. Extension initialization uses the official SocketIO Reset
parameter, and clears the transient auth DAT after connection. Power Off mode is
not supported.

<!-- doc-section: offline-upgrade -->

## Upgrade the embedded Agent

`td-agent upgrade-project` is the fixed offline upgrade entry point, independent
of runtime Protocol. It replaces an approved canonical Agent, 0.3.1 to 1.0.0 as
recorded in `src/td_cli/agent_upgrade.py`, with this release's Agent. Those Agents
were locked to TouchDesigner 2025.32050, so a project last saved by that build is
accepted; the upgraded project is opened in the locked build. An identical Agent
is a no-op. Arbitrary historical or future versions are not implied. Save your work and close **all TouchDesigner
processes** first: the command refuses active processes and never closes them.
Use the new CLI bundle and its trusted artifact and manifest:

```powershell
$bundle = "$env:LOCALAPPDATA/Programs/touchdesigner-cli/current"
$project = (Resolve-Path ./MyProject.toe).Path
$sha = (Get-FileHash $project -Algorithm SHA256).Hash.ToLower()
& "$bundle/td-agent.exe" upgrade-project $project --artifact "$bundle/td-agent.tox" --manifest "$bundle/manifest.json" --tools-dir "C:/Program Files/Derivative/TouchDesigner/bin" --expected-sha256 $sha --timeout 90
```

The command uses locked vendor tools in scratch space, identifies the known
Agent, verifies every unrelated project file, creates a unique verified backup,
and atomically replaces the project. Unknown or modified Agents, ambiguous
matches, external linkage, unsupported builds, changed inputs and failed round
trips are rejected. Disabled external-TOX paths remain inert metadata.
Exclusive ownership of the closed project is required throughout. Pre-replacement
failure preserves the original; backups remain available for review.

Start the upgraded daemon before reopening the project and rediscovering the
Instance selector. Protocol rejection disables the connection until the next
Agent initialization; it does not retry incompatible protocols. Historical 0.3.1
tools lack this entry point: use the new `td-agent` for the first migration.
Future releases retain the command and explicitly extend the tested migration matrix.

<!-- doc-section: operator-control -->

## Basic network control

List the Instances, select an Online Instance, and use an explicit Selector
whenever more than one is available. Protocol v4 can create cataloged built-in
Operators, inspect and configure their Parameters, and edit same-family wiring:

```powershell
td --json instances list
td --json --instance <selector> ops create /project1 constantTOP source --node-x -200
td --json --instance <selector> ops create /project1 constantTOP replacement --node-x -200 --node-y 150
td --json --instance <selector> ops create /project1 nullTOP output
td --json --instance <selector> parameters set /project1/source colorr --number 0.25
td --json --instance <selector> parameters list /project1/source
td --json --instance <selector> ops connect /project1/source /project1/output
td --json --instance <selector> ops rename /project1/output renamed_output
td --json --instance <selector> ops connect /project1/replacement /project1/renamed_output --replace
td --json --instance <selector> ops disconnect /project1/replacement /project1/renamed_output
td --json --instance <selector> ops children /project1 --op-type constantTOP
td --json --instance <selector> ops inspect /project1/source --max-items 100
td --json --instance <selector> parameters get /project1/source colorr
```

Wiring requires the connector families to match. A COMP's regular connector
carries the family of the In or Out Operator behind it, so a TOP can feed a
component whose input is an In TOP, and the component's Out TOP output can feed
a TOP. COMP-to-COMP wiring follows the same rule: an Out TOP connector cannot
feed an In CHOP connector, and a COMP connector without an In or Out Operator
is rejected with `operator_family_mismatch` (before 0.10 such COMP pairs were
accepted because both ends were COMPs).

`parameters list` describes every Parameter. Options narrow it:
`--include-values` attaches each value in the `parameters get` shape (`mode`,
`value`, `value_type`, `source`, `unsupported_reason`; a value that cannot be read
reports `value_type: "unknown"` with `unsupported_reason: "value_unavailable"`),
`--non-default-only` lists only Parameters TouchDesigner does not report as default
(it implies values), `--names a,b` lists only those Parameters (an unknown name fails
with `parameter_not_found`), and `--no-menu-options` reports `menu_names` and
`menu_labels` as `null` and echoes `include_menu_options: false`. Results stay bounded and fail with `result_too_large`
instead of truncating:

```powershell
td --json --instance <selector> parameters list /project1/select1 --non-default-only --no-menu-options
td --json --instance <selector> parameters list /project1/select1 --names channames,renamefrom --include-values
```

`project snapshot` lists a subtree breadth-first as `path`, `type`, and `depth`
(`--max-depth` up to 8, `--max-operators` up to 1000) and fails with
`result_too_large` when the subtree is larger. `--paginate` instead returns one
page with `next_cursor`; pass it to `--cursor` with the same root and
`--max-depth` until `next_cursor` is `null` (every snapshot reports it; a complete
result has `null`). TouchDesigner has no network revision
counter, so pages are not one consistent view: a cursor whose next Operator moved
or disappeared fails with `snapshot_cursor_stale` (start again), but other edits
between pages are not detected. `--include-connections` adds each Operator's
output `connections` (`target_path`, `output_index`, `input_index`). For Parameter
values use `parameters list --non-default-only`:

```powershell
td --json --instance <selector> project snapshot /project1 --paginate --include-connections
td --json --instance <selector> project snapshot /project1 --cursor <next_cursor> --include-connections
```

`ops.inspect` is a passive, batchable Operator Family Inspection for CHOP, DAT,
TOP, SOP, POP, MAT, and COMP. Its `family` discriminator selects a strict typed
`details` object; common cached memory, cook timing, Display, and Render
metadata is returned alongside it. Variable-length CHOP channel and SOP
attribute/group names are bounded by `--max-items` (default 100, maximum 1000)
and overflow fails without truncation. It never downloads pixels, geometry, POP
buffers, DAT content, or arbitrary Python objects and never explicitly cooks an
Operator. Existing dedicated Commands remain the content and mutation seams.
For a COMP, `details` summarizes its interface: `child_count` (direct children;
list them with `ops children`), `inputs` and `outputs` as `{index, operator,
family}` naming the In or Out Operator behind each regular connector,
`hierarchy_inputs`/`hierarchy_outputs` counts, and `custom_pages` as `{name,
parameters}` with parameter names only. Connectors, pages, and their parameter
names together count against `--max-items`. Agents older than this Release
reject COMPs with `operator_family_unsupported`.

Use `ops state set /project1/geo/shape --display --render` to enable SOP geometry flags; `--no-display` and `--no-render` clear them. `ops state get` reads both flags back. Display selects viewer content; Render selects geometry for rendering. The Geometry COMP and Render TOP must also be configured. These flags do not themselves stop cooking or free memory.

<!-- doc-section: parameter-control -->

Parameter inspection is style-driven and distinguishes booleans, integers,
numbers, strings, menus, single-OP references, bounded ordered Multi-OP
references, Pulse, Sequence headers, and opaque Python values. OP writes accept
only exact canonical paths (or `null`); Multi-OP writes accept at most 256 exact
paths. Python values are reported as explicitly unsupported without serializing
the object. Disabled, read-only, hidden/obsolete, mismatched, and clamped writes
are rejected before success is reported.

```powershell
td --json --instance <selector> parameters set /project1/target Targetop --operator /project1/source
td --json --instance <selector> parameters set /project1/target Targets --operators-json '["/project1/a","/project1/b"]'
td --json --instance <selector> parameters set /project1/target Gain --bind-source-operator /project1/source --bind-parameter Gain
td --json --instance <selector> parameters sequence-get /project1/target Items
td --json --instance <selector> parameters sequence-replace /project1/target Items --blocks-json '[{"name":"first","parameters":[{"parameter":"value","mode":"constant","value":1.5}]}]'
```

Bind sources are generated solely from a typed Operator/Parameter identity.
Export mode accepts a typed CHOP Operator/channel identity only when that exact
export already exists in TouchDesigner; Protocol v4 does not synthesize CHOP
export tables or emulate an export with an expression. Sequence replacement is
bounded to 128 blocks and 256 Parameters per block, reads back the complete
ordered state, and restores the prior block count, order, names, modes, values,
and sources if any mutation is rejected.

Sequence reads list each actual Parameter once, including built-in compound groups such as Constant CHOP name/value. Use that ordered shape for replacement.

Create a new native custom parameter page on a COMP with `parameters page-create`. Definitions support 1–32 scalar `float`, `toggle`, or `menu` controls. Names start with an uppercase ASCII letter followed by lowercase letters/digits (maximum 32 characters). Floats use finite minimum/maximum/default values and hard clamps; menus have 1–256 unique names and matching labels. Existing pages or parameter names are rejected without replacement. The result includes verified descriptors and values; inspect/edit later with `parameters list/get/set`. Failed creation removes only the new page; a failed rollback or unknown outcome requires inspection before further mutation.

The ASCII-escaped input JSON plus one serialized target path per parameter is limited to 16,384 bytes to reserve space for result metadata.

```powershell
td --json --instance <selector> parameters page-create --input-file controls.json
td --json --instance <selector> parameters list /project1/controls
```

```json
{"operator_path":"/project1/controls","page":"Controls","parameters":[{"name":"Gyrox","label":"Gyro X","kind":"float","default":0,"minimum":-1,"maximum":1},{"name":"Manual","label":"Manual","kind":"toggle","default":true},{"name":"Source","label":"Source","kind":"menu","default":"manual","menu_names":["manual","device"],"menu_labels":["Manual","Device"]}]}
```

Replace the options of an existing custom `Menu` parameter with `parameters menu-set` (Command `parameters.menu.set`). It takes 1–256 unique non-empty names and the same number of non-empty labels (maximum 128 characters each; `len(json.dumps(names + labels, ensure_ascii=True))` must not exceed 65,536, so quotes, separators, and escapes count and a non-ASCII character counts 6 bytes, or 12 outside the Basic Multilingual Plane) and a required `--preserve` policy: `index` keeps the selected position, `name` keeps the selected name. The menu default follows the same policy; a default that names no current option is left unchanged. A default that was never assigned reports the first option; when the policy moves it, it is assigned explicitly, and because TouchDesigner cannot make it implicit again, any failure after the write of that default has been attempted (including a rejected write of the default itself, which TouchDesigner may have applied) reports `parameter_rollback_failed` even though the menu reads back as before. Only custom, constant-mode `Menu` parameters whose options are not driven by a `menuSource` are accepted; built-in, `menuSource`, and expression/export/bind parameters fail with `parameter_menu_not_writable`, other styles (including StrMenu) with `parameter_type_unsupported`, and a selection or default the policy cannot map with `parameter_value_invalid`, all before any change. The result reports the new names and labels plus the value, index, and default before and after. A rejected write is rolled back and verified (`parameter_write_rejected`); `parameter_rollback_failed` or `parameter_outcome_unknown` require inspection before the next mutation. The Command is a mutation, so it can appear in `commands execute` plans but not in `batch execute`. Pass large menus with `--input-file`, because long `--names-json`/`--labels-json` values can exceed the Windows command-line limit. `parameters list` returns every option of every menu, so an Operator with several menus near the budget can exceed the result limit; that read fails with `result_too_large` and changes nothing. `parameters list --no-menu-options` still lists the descriptors, and `parameters get` reads one value.

```powershell
td --json --instance <selector> parameters menu-set /project1/controls Source --names-json '["manual","device","replay"]' --labels-json '["Manual","Device","Replay"]' --preserve index
td --json --instance <selector> parameters menu-set --input-file source-menu.json
```

```json
{"operator_path":"/project1/controls","parameter":"Source","preserve":"index","menu_names":["manual","device","replay"],"menu_labels":["Manual","Device","Replay"],"before":{"value":"device","index":1,"default":"manual"},"after":{"value":"device","index":1,"default":"manual"}}
```

<!-- doc-section: regular-connections -->

Inspect every regular input and output connector before changing a graph. The
inventory is bounded and fails rather than returning a truncated topology:

```powershell
td --json --instance <selector> ops connections /project1/source --max-connections 256
```

<!-- doc-section: hierarchy-connections -->

COMP Hierarchy Connections are a separate top-to-bottom connector model for
compatible Object COMPs or compatible Panel COMPs. Inventory is bounded and
reports the runtime hierarchy kind, every input, every output, and every exact
endpoint. Connect rejects cross-kind, non-COMP, cyclic, missing, or occupied
endpoints before mutation. `--replace` snapshots the prior input and restores
it if the requested replacement cannot be verified:

```powershell
td --json --instance <selector> ops hierarchy connections /project1/geo1 --max-connections 256
td --json --instance <selector> ops hierarchy connect /project1/geo1 /project1/geo2
td --json --instance <selector> ops hierarchy disconnect /project1/geo1 /project1/geo2
```

Hierarchy reads are batchable; hierarchy mutations are not. The root, Agent
Component, its ancestors, and descendants are protected. Distinct occupied,
incompatible-kind, cycle, mutation-failed, rollback-failed, and
uncertain-outcome errors preserve honest state.

<!-- doc-section: structural-mutations -->

Structural mutations use exact paths and names. They reject the root, the
Agent Component and its ancestors, automatic TouchDesigner names, collisions,
and oversized subtrees. Destruction requires explicit opt-in for non-empty or
connected Operators, including COMP Hierarchy Connections. Copy reports
boundary wires that are not replicated and marks hierarchy edges explicitly.
Move is a verified copy-then-destroy operation, changes Operator identity, and
requires explicit opt-in before detaching boundary wires:

```powershell
td --json --instance <selector> ops copy /project1/source /project1/group copied
td --json --instance <selector> ops move /project1/source /project1/group moved --allow-connected
td --json --instance <selector> ops destroy /project1/group/moved --recursive --allow-connected
```

All three mutations default to a maximum affected subtree of 256 Operators
(`--max-operators`, maximum 1000). `ops copy --include-docked` is required to
copy externally docked Operators. Copy and move verify the exact result and
remove the created copy on failure; a distinct rollback or uncertain-outcome
error is returned when the requested final state cannot be proven. Neither
operation promises to rewrite DAT string literals, external systems, or every
path-bearing expression/reference.

Larger subtrees, such as a component installed with `ops tox import --inventory
summary`, need `--inventory summary` on destroy, copy, or move (`--max-operators`
up to 10000). The result then carries `operator_count`, `type_counts`, and
`inventory_sha256` (the SHA-256 of the canonical JSON, sorted keys with no
whitespace and ASCII, of `{path, op_type}` rows sorted by `path`, each path
relative to the parent of the destroyed Operator or of the new copy). Only boundary
connections are listed: destroy's `detached_connections` omits wires inside the
subtree. More than 512 boundary connections fail with `result_too_large` before
anything changes. Each command needs an Agent advertising
`ops.destroy:inventory_summary`, `ops.copy:inventory_summary`, or
`ops.move:inventory_summary`:

```powershell
td --json --instance <selector> ops destroy /project1/projection/kantanMapper --recursive --allow-connected --inventory summary --max-operators 5000
```

<!-- doc-section: trusted-tox-import -->

Trusted TOX Import accepts one existing absolute local `.tox` beneath an
explicit allowlist root. The caller must pass `--trusted`: a TOX is executable
TouchDesigner project content and may run callbacks while loading. td-cli does
not sandbox it and cannot undo filesystem, network, process, or other
out-of-graph side effects. It does bound and verify the destination Operator
graph, rejects external TOX linkage and VFS content, and never saves the
project:

```powershell
td --json --instance <selector> ops tox import /project1/imports C:\approved\asset.tox C:\approved asset --trusted
```

Collisions are rejected unless `--replace` is supplied. Replacement first
creates an in-memory backup and independently restores and compares it in an
isolated temporary namespace. Only then may it remove the old destination. A
failed commit restores and verifies that backup; cleanup, disappearance, and
unprovable identity failures use distinct rollback or uncertain-outcome
errors. Files default to a 64 MiB maximum and inventories to 256 Operators
(maximum 1000); every bound fails rather than truncates.

External TOX linkage means a COMP whose `externaltox` or `subcompname` is
non-empty, is driven by an expression, export, or bind, or keeps an expression
or bind source; any of these could load another file later. `enableexternaltox`
alone is TouchDesigner's default and has no effect without a path, so it is
accepted; imported parameters are never cleared or rewritten. Linkage and VFS
are checked across the whole loaded TOX, including a wrapper discarded by
`--root-child`. A `tox_verification_failed` error names the failed check in
`details.check` (`operator_limit`, `operator_type`, `operator_name`,
`external_tox`, `vfs`, `load_shape`, `root_child`, or `inspection`) and what
was checked in `details.subject`: `source` (the TOX; `relative_path` is
relative to its loaded root, `.` for the root), `destination` (the existing
target of `--replace`), or `installed` (the new copy). It adds the Operator's
`op_type`, the offending `parameter` and its `mode`, or the `limit`, when they
apply. Parameter values and expressions are never returned.

Official Palette TOX files wrap the component together with an `icon`
Operator. `--root-child NAME` installs only the named direct child COMP of the
loaded root, as a Palette drag does. `--max-operators` bounds the whole loaded
TOX, including the wrapper and siblings that `--root-child` discards (4080 for
kantanMapper, whose installed component has 4077), and an `operator_limit`
failure reports that bound. Components above 1000 Operators need
`--inventory summary` (maximum 10000 Operators). It returns `type_counts` and
`inventory_sha256` in place of the full `inventory`: the SHA-256 of the
canonical JSON (sorted keys, no whitespace, ASCII) of the rows that `full`
would return, each with `relative_path`, `name`, `op_type`, and `family`,
sorted by `relative_path`, with the root named by the target name. The import
is still verified against the complete inventory. The Daemon admits either
option only when the Instance's Agent advertises `ops.tox.import:root_child`
or `ops.tox.import:inventory_summary`; otherwise it returns
`command_unsupported` before dispatch, including for a queued Request whose
Agent reconnects without the capability:

```powershell
$palette = "C:\Program Files\Derivative\TouchDesigner\Samples\Palette"
td --json --instance <selector> ops tox import /project1/projection "$palette\Mapping\kantanMapper.tox" $palette kantanMapper --trusted --root-child kantanMapper --inventory summary --max-operators 5000
```

One import instantiates TOX content more than once: it loads the file into a
staging namespace and then copies the verified component to the destination
(and `--replace` also restores a backup of the old target). Callbacks can
therefore run more than once. Components that read or write files, such as
kantanMapper's `Project` file in the project folder, may repeat those effects,
and td-cli does not roll them back.

<!-- doc-section: operator-state -->

Common Operator state has its own read and atomic partial-update Commands. The
locked common subset is node position, size, RGB color, comment, and the
Bypass, Lock, Viewer, and Expose flags. Every requested field is read back;
TouchDesigner clamping or rejection rolls the whole patch back. Root and Agent
Component protection is identical to structural mutation:

```powershell
td --json --instance <selector> ops state get /project1/source
td --json --instance <selector> ops state set /project1/source --node-x -100 --node-width 140 --color 0.1 0.2 0.3 --comment "source" --bypass --no-expose
```

The update accepts at most a 4096-character comment, coordinates from -32768
through 32767, positive dimensions up to 32767, and finite RGB components from
0 through 1. Family-specific Display, Render, and Allow Cooking semantics,
transient selection/current-viewer state, storage, arbitrary attributes, and
Python objects are not exposed by these Commands. Distinct unavailable,
failed, rollback-failed, and uncertain-outcome errors preserve honest state.

<!-- doc-section: dat-content -->

Text DAT and Table DAT contents use separate typed Commands. Text reads and
whole-content replacement preserve Unicode and empty text. Table reads return
the total dimensions plus an explicit bounded rectangular window; replacement
sets the complete table (including dimensions), while patch updates an exact
rectangle without resizing:

```powershell
td --json --instance <selector> dat text get /project1/notes
td --json --instance <selector> dat text set /project1/notes "繁體內容"
td --json --instance <selector> dat table get /project1/grid --row-offset 0 --column-offset 0 --row-count 16 --column-count 16
td --json --instance <selector> dat table replace /project1/grid '[["name","value"],["alpha",""]]'
td --json --instance <selector> dat table patch /project1/grid '[["updated"]]' --row-offset 1 --column-offset 1
```

Text reads accept any DAT with text content (`isText`), including the callbacks
of Execute-family and Script DATs, and report its `op_type`; text writes require
`textDAT`, and table writes require `tableDAT`. Bounded table
reads accept any DAT with table-formatted data (`isTable`), including CHOP to DAT
for reading actual CHOP output values. Reads use normal dependency cooking, without
forcing cooks. Mutation rejects a
non-empty File parameter or enabled Sync File mode, root and Agent Component
protected paths, non-rectangular/non-string cells, and patches outside current
dimensions. Content is limited to 32 KiB of UTF-8, with at most 256 rows, 256
columns, 4096 cells, and 16 KiB per cell. Reads fail instead of truncating when
their explicit byte limit is exceeded. To read a larger text, pass
`dat text get --offset N` (UTF-8 bytes): each call returns at most `--max-bytes`
bytes of whole characters with `offset`, `next_offset` (`null` at the end),
`total_utf8_bytes`, and the `text_sha256` of the complete text, which changes if
the text was edited between chunks. An offset inside a character fails with
`invalid_arguments`. Every mutation reads back the exact
complete content and dimensions, then restores and verifies the entire prior
DAT on failure; distinct unavailable, non-writable, rollback-failed, and
uncertain-outcome errors preserve honest state. These Commands never execute
DATs, import modules, evaluate content, or accept filesystem paths.

CHOP channel values are read directly, without a temporary CHOP to DAT:

```powershell
td --json --instance <selector> chop values get /project1/noise1 --channels tx,ty
td --json --instance <selector> chop values get /project1/noise1 --sample-offset 0 --sample-count 64
```

Without a sample range the result holds the current value of each channel plus
the current `frame`; with `--sample-offset` and `--sample-count` (always given
together) each channel holds that window of samples plus `sample_rate` and
`total_samples`. `channels` lists the returned channels in order. `--channels` selects channels by exact name; an unknown name fails
with `chop_channel_not_found`. NaN and infinite samples become `null`, counted in
`non_finite_count`. At most 4096 values are returned per call; a larger request
fails with `result_too_large` instead of truncating.

<!-- doc-section: python-execute -->

## Run Python in the Instance

`python execute` runs Python source in the TouchDesigner Instance, as the
Textport would:

```powershell
td --json --instance <selector> python execute --code "[c.name for c in op('/project1').children]"
td --json --instance <selector> python execute --file .\inspect.py
Get-Content .\inspect.py -Raw | td --json --instance <selector> python execute --file -
```

The Agent runs the source, at most 32 KiB of UTF-8, on the main thread inside the
dispatch callback. Each run starts with fresh globals: the `td` module's names,
`td` itself, `op`, `project`, `app`, and `me` as the root COMP `/`. Nothing
persists between runs. The result holds the captured `stdout` and `stderr`. When
the last statement is an expression, its value comes back as `value` with
`value_type` `json` when JSON can carry it, otherwise as `value_repr` with
`value_type` `repr`; without one, `value_type` is `none`. Each of these texts is
cut at 32 KiB of JSON-escaped text and reports `stdout_truncated`,
`stderr_truncated` or `value_truncated`.

Source that does not compile fails with `python_syntax_error`, with its `line`
and `offset`, and runs nothing. An exception fails with `python_exception`, its
`exception_type`, `traceback`, and the output written before it. Nothing is
rolled back: whatever the code changed before it raised stays changed. Without
`--json`, `td` prints the traceback to stderr before the code. The Command is a
mutation, so it is never part of `batch execute` or a Frame Batch, and after a
timeout you query the Request instead of submitting the code again. It holds
TouchDesigner's main thread while it runs; beyond the Daemon's 8-second execution
lease the connection is treated as lost, and the Request waits for the Instance
to return and may end `unknown`.

Prefer a typed Command when one covers the task: it validates its input, reports
an exact error code, and rolls a failed mutation back. Use `python execute` for
what the typed Commands do not cover.

<!-- doc-section: project-save -->
## Save the current project

`project.save` writes the existing current local `.toe` only. First inspect
`project metadata`, exclude other writers, then compute the disk digest:

```powershell
$projectPath = 'E:\artwork\Artwork.toe'
$digest = (Get-FileHash -LiteralPath $projectPath -Algorithm SHA256).Hash.ToLowerInvariant()
td --json --instance <selector> project save $projectPath --expected-sha256 $digest
```

The path and SHA-256 must match at preflight. This is not an atomic lock against
other processes. Files are bounded to 64 MiB; linked/reparse paths are rejected.
The command returns the actual disk path, byte count and SHA-256. It does not
save external TOX files or choose a new project name. A post-save verification
failure is `project_save_outcome_unknown`; inspect the retained Request and disk
before deciding what to do. Never automatically repeat an uncertain save.

Protocol v4 preserves boolean, integer and null Command values as JSON text at
the SocketIO boundary. Upgrade the CLI, Daemon and embedded Agent together;
v2/v3 registrations are rejected in both directions. Editable `StrMenu`
parameters such as Select CHOP `channames` accept arbitrary strings; ordinary
`Menu` parameters still require an advertised menu name.

<!-- doc-section: operator-catalog -->

The catalog of the locked TouchDesigner build classifies every built-in type of
all seven Operator families: supported by default; conditional, for side-effect
or environment-dependent types that require `ops create --allow-conditional`; or
unsupported, until their non-default creation requirements can be proven and
implemented with a typed adapter. `td ops types` lists them offline. Custom,
third-party, and other-build OP types are outside this inventory and are rejected
as unknown. The machine-readable details and failure evidence are in
[`agent/operator-catalog.json`](agent/operator-catalog.json), which a probe
regenerates whenever the locked build changes.

Create and rename reject collisions instead of accepting TouchDesigner's
automatic naming. Connect rejects occupied inputs unless `--replace` is
explicit; disconnect always names the exact source/output and target/input.
Network mutations are not allowed inside `batch.execute`, while read-only
`parameters.list` is batchable.

## Ordered command runs

`td --json --instance <selector> --timeout 120 commands execute --input-file plan.json`
accepts `{"commands":[{"name":"ops.get","input":{"operator_path":"/project1"}}]}`.
Use existing typed Command payloads for up to 256 reads or mutations (1 MiB
input maximum). The Daemon validates the entire plan before any Request is submitted.
One CLI process submits independent Requests in order, stopping at the first
non-success. This is not atomic; completed changes remain. The timeout bounds
the entire run. JSONL progress always includes zero-based indexes and Request
IDs before submission, followed by complete terminal snapshots. Save this
output and query the recorded Request after interruption or unknown outcome;
do not blindly rerun the plan. Nested `batch.execute` is unsupported.

With `--frame-batch`, consecutive Commands that may share a TouchDesigner frame
(fast reads and bounded mutations; scans, exports, trusted imports, `batch.execute`,
and `plan.execute` never join one)
travel as one `plan.execute` Request, a Frame Batch of at most 256 Commands and
65,536 bytes of compact, ASCII-escaped Command JSON. The Agent runs them in order
inside one dispatch callback, stops at the first failure, and stops between two
Commands once 8 ms have passed; the next Frame Batch starts at the first Command
that did not run. Other Commands still run as one Request each. JSONL: one
`submitting` per Request (`index` of its first Command, `count` for a Frame
Batch), one `completed` per executed Command with its `index`, the Frame Batch
`request_id`, and its `result`, then `stopped` or `finished`. When a whole Frame
Batch is `unknown`, `stopped` points at its first Command and any Command of it
may have run. It needs an Agent that advertises `plan.execute`; the Daemon rejects
it with `command_unsupported` for an older one. Without the option the output is unchanged.

The 0.11.0 upgrade accepts the exact canonical 0.10.0 Agent in addition to the existing verified sources (including 0.7.0, 0.7.1, 0.8.0, and 0.9.0), preserving its Connectionstate definition. The Agent read surface adds per-item `batch execute` results, Instance `project` identity, COMP interface summaries in `ops inspect`, Execute-family and byte-offset `dat text get`, `chop values get`, `parameters list` value and filter options, paginated `project snapshot`, and `--inventory summary` for `ops destroy`/`copy`/`move`. `td` now ships as an onedir bundle and starts in about 0.4 seconds. The new options need a 0.11.0 Agent; the CLI and Daemon reject them with `command_unsupported` for an older embedded Agent.

1.0.0 is a breaking release that cuts Command latency end to end. `td` is now a native single `td.exe` written in Rust: with a running Daemon, `td --version` and `td --json instances list` take about 10 ms instead of about 1.5 seconds. The version folder no longer contains `td-runtime\`, and uninstall removes a leftover one; `td-daemon` and `td-agent` ship as onedir bundles with their `td-daemon-runtime\` and `td-agent-runtime\` folders. `td` waits for a Request with a long poll. Protocol v4 has the Agent record and run a Command in the callback that receives it, so a TouchDesigner round trip at 60 fps drops from about 62 ms to about one frame (17 ms). `commands execute --frame-batch` runs consecutive Commands in one frame: 256 `ops.create` plus 256 `parameters.set` drop from about 10.8 seconds to about 2.5 seconds. The Daemon validates Command and plan fields and reports the same `invalid_arguments` details. `td` passes arguments as typed: `~`, `$VAR`, `%VAR%`, and wildcards are no longer expanded, and non-standard JSON such as `NaN` is rejected. Request snapshots no longer show `accepted` or `running`. The Daemon accepts only a v4 Agent, so run `td-agent upgrade-project` on each project that embeds an older Agent; the upgrade now also accepts the exact canonical 0.11.0 Agent.
