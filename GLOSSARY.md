# TouchDesigner CLI Control

This context describes the runtime identities and control messages used to operate a local TouchDesigner session through td-cli.

## Language

**TouchDesigner Instance**:
A single live TouchDesigner process and runtime session. It is not the `.toe` project loaded by that process.
_Avoid_: TD project instance, project instance

**Agent Component**:
The self-contained `td-agent.tox` component loaded into a TouchDesigner project.
_Avoid_: sidecar, agent process

**Daemon**:
The single per-user background runtime that authenticates local clients, retains Requests, and routes Commands to TouchDesigner Instances.
_Avoid_: Windows Service, per-instance sidecar

**Instance ID**:
The UUID that identifies a TouchDesigner Instance for the lifetime of its current runtime session.
_Avoid_: PID, project ID

**Connection ID**:
An identifier issued by the daemon for one successfully registered connection generation of a TouchDesigner Instance. It distinguishes current traffic from messages arriving through an older connection.
_Avoid_: Instance ID, socket ID, session ID

**Selector**:
A short prefix that uniquely identifies a retained TouchDesigner Instance for convenient CLI selection. It remains associated with that Instance while the daemon retains its registration.
_Avoid_: short ID, instance name

**Online Instance**:
A registered TouchDesigner Instance whose Agent Component currently has a live, healthy connection to the daemon and can accept Commands.
_Avoid_: connected project, active project

**Offline Instance**:
A recently disconnected or unresponsive TouchDesigner Instance whose registration is temporarily retained for observation but cannot accept Commands.
_Avoid_: disconnected project, stale instance

**Draining Instance**:
A TouchDesigner Instance preparing to shut down that may finish its current Request but cannot accept another one.
_Avoid_: closing project, shutting-down connection

**Command**:
A typed TouchDesigner operation routed by the daemon to exactly one TouchDesigner Instance.
_Avoid_: script, arbitrary Python

**Python Execution**:
The `python.execute` Command: caller-supplied Python source that the Agent runs on the TouchDesigner main thread with Textport-like globals, returning captured output and the value of a final expression. It is trusted code, not a sandbox: it can do anything TouchDesigner's Python can, and an exception outcome keeps every change made before the raise, because nothing is rolled back.
_Avoid_: script Command, sandboxed Python, safe eval

**Operator Path**:
The canonical absolute TouchDesigner path of an Operator. Public Commands do not accept relative paths, shortcuts, patterns, or traversal segments.
_Avoid_: relative OP path, OP shortcut

**Regular Connection**:
A left-to-right data wire between regular Operator input and output connectors. It is distinct from a COMP Hierarchy Connection.
_Avoid_: hierarchy wire, parent connection

**COMP Hierarchy Connection**:
A top-to-bottom parent/child connection between compatible Object COMPs or compatible Panel COMPs. It is not a Regular Connection and never connects across the Object and Panel hierarchy kinds.
_Avoid_: regular wire, COMP data connection

**Operator Family Inspection**:
A bounded, read-only snapshot of the latest cached CHOP, DAT, TOP, SOP, POP, MAT, or COMP family metadata for one Operator. It does not force a cook, return family content, or replace common Operator state, Parameter, connection, or DAT content Commands.
_Avoid_: Operator dump, arbitrary attribute inspection, family content preview

**Trusted TOX Import**:
A bounded mutation that imports one caller-trusted local TOX as executable
TouchDesigner project content beneath an exact parent Operator Path. It can
recover the destination Operator graph after a failed replacement, but it does
not sandbox the TOX or undo filesystem, network, process, or other out-of-graph
side effects.
_Avoid_: safe TOX import, sandboxed TOX, atomic external rollback

**Parameter Value**:
A typed boolean, integer, number, string, one canonical Operator Path (or null),
or a bounded ordered list of canonical Operator Paths, read from or written to
one Operator Parameter. Expression source text is mode-specific. Export and
Bind use typed source identities rather than Parameter Values. It is not an
arbitrary Python object.
_Avoid_: untyped value, serialized object

**Request**:
A submission of one Command carrying a Request ID whose result remains queryable after a client timeout.
_Avoid_: command invocation

**Command Plan**:
An ordered list of Commands that `commands execute` runs against one Instance, stopping at the first failure. It is not atomic: earlier changes stay after a later failure.
_Avoid_: script, transaction

**Frame Batch**:
A consecutive part of a Command Plan sent as one `plan.execute` Request. The Agent runs its Commands in order inside one dispatch callback, stops at the first failure or once 8 ms have passed, and reports one outcome listing each executed Command's result.
_Avoid_: batch (that is the read-only `batch.execute`), transaction

**Long Poll**:
A Request query that asks the Daemon to answer only once the Request reaches a terminal status or the requested wait, at most 25 seconds, runs out. It replaces repeated short queries; the answer is always the current snapshot.
_Avoid_: push, subscription

**Protocol Version**:
The version of the wire messages and JSON schemas shared by the daemon and Agent Component. Protocol v3 carries the typed Command as canonical JSON text across SocketIO DAT so booleans and numbers retain their types. Protocol v4 keeps that encoding and transport, but the Agent records and executes a Command in the same `request_dispatch` callback, so a normal Request needs only a dispatch and an outcome message. It does not imply that the pre-1.0 CLI surface has a SemVer stability guarantee. Offline Agent upgrades are independent of this runtime Protocol.
_Avoid_: CLI version, Release version

**Dispatched Request**:
A Request the daemon has sent to its TouchDesigner Instance. Under Protocol v4 it may already be executing; the daemon cannot observe when execution starts.
_Avoid_: running request, accepted request

**Unknown Request**:
A dispatched Request whose completion cannot be determined: its TouchDesigner Instance did not return within the offline retention, or the daemon restarted while it was dispatched. It remains queryable, a later retained outcome can still resolve it, and it must not be dispatched automatically again.
_Avoid_: failed request, lost command

**Release**:
A single versioned distribution containing the three executable tools and the Agent Component. CI publishes it when a merge to `main` carries a version whose tag does not exist yet.
_Avoid_: CLI-only release, agent-only release

**Release Artifact**:
One of the four independently downloadable ZIP archives in a Release: one archive for each executable tool and one for the Agent Component.
_Avoid_: release bundle, installer

**Bootstrap Installer**:
The PowerShell script distributed with a Release that installs or upgrades all Release Artifacts for the current Windows user through one command.
_Avoid_: Release Artifact, system installer, package manager
