import builtins
import hashlib
import importlib.util
import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from td_cli.command_catalog import (
    COMMAND_CATALOG,
    MAX_DAT_CONTENT_BYTES,
    MAX_INSPECTION_STRING_BYTES,
    MAX_MULTI_OP_PATHS,
    MAX_SEQUENCE_BLOCKS,
    MAX_SEQUENCE_PARAMETERS,
    MAX_TABLE_CELL_BYTES,
    MAX_TABLE_CELLS,
    MAX_TABLE_COLUMNS,
    MAX_TABLE_ROWS,
    MAX_TOX_FILE_BYTES,
    OPERATOR_STATE_FIELDS,
    SetOperatorStateInput,
)
from td_cli.operator_catalog import LOCKED_TOUCHDESIGNER_VERSION

spec = importlib.util.spec_from_file_location("td_agent_extension", Path("agent/extension.py"))
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
AgentExt = module.AgentExt
OperatorControl = module.OperatorControl
OperatorCatalog = module.OperatorCatalog
RUNTIME_OPERATOR_CATALOG = OperatorCatalog(
    json.loads(Path("agent/operator-catalog.json").read_text(encoding="utf-8"))
)


def make_control(operator_lookup):
    return OperatorControl(operator_lookup, RUNTIME_OPERATOR_CATALOG)


def execute_v2(agent, request_id, command, execution_id="execution-1"):
    dispatched = {
        "request_id": request_id,
        "instance_id": agent.instance_id,
        "connection_id": agent.connection_id,
        "execution_id": execution_id,
        "command": command,
    }
    event, _ = agent.dispatch(dispatched)
    assert event == "execute"
    return agent.execute_authorized(request_id, execution_id)


def test_operator_state_fields_match_between_canonical_and_agent_contracts() -> None:
    model_fields = tuple(
        field for field in SetOperatorStateInput.model_fields if field != "operator_path"
    )
    agent_fields = tuple(field for field, _, _ in OperatorControl.STATE_FIELDS)

    assert model_fields == OPERATOR_STATE_FIELDS
    assert agent_fields == OPERATOR_STATE_FIELDS


def test_dat_bounds_match_between_canonical_and_agent_contracts() -> None:
    assert OperatorControl.MAX_DAT_CONTENT_BYTES == MAX_DAT_CONTENT_BYTES
    assert OperatorControl.MAX_INSPECTION_STRING_BYTES == MAX_INSPECTION_STRING_BYTES
    assert OperatorControl.MAX_TABLE_ROWS == MAX_TABLE_ROWS
    assert OperatorControl.MAX_TABLE_COLUMNS == MAX_TABLE_COLUMNS
    assert OperatorControl.MAX_TABLE_CELLS == MAX_TABLE_CELLS
    assert OperatorControl.MAX_TABLE_CELL_BYTES == MAX_TABLE_CELL_BYTES


def test_parameter_bounds_match_between_canonical_and_agent_contracts() -> None:
    assert OperatorControl.MAX_MULTI_OP_PATHS == MAX_MULTI_OP_PATHS
    assert OperatorControl.MAX_SEQUENCE_BLOCKS == MAX_SEQUENCE_BLOCKS
    assert OperatorControl.MAX_SEQUENCE_PARAMETERS == MAX_SEQUENCE_PARAMETERS
    assert OperatorControl.MAX_TOX_FILE_BYTES == MAX_TOX_FILE_BYTES


def test_agent_effect_contract_matches_canonical_command_catalog() -> None:
    manifest = json.loads(Path("agent/manifest.json").read_text(encoding="utf-8"))
    expected = {
        name for name in COMMAND_CATALOG.names if COMMAND_CATALOG.effect(name) == "read_only"
    }
    assert set(manifest["read_only_commands"]) == expected


@pytest.fixture(autouse=True)
def isolated_touchdesigner_runtime():
    original_session = builtins._td_cli_runtime_session_id
    original_state = getattr(builtins, "_td_cli_agent_state", None)
    original_app = getattr(builtins, "app", None)
    builtins._td_cli_runtime_session_id = str(uuid.uuid4())
    builtins.app = SimpleNamespace(build=LOCKED_TOUCHDESIGNER_VERSION)
    if hasattr(builtins, "_td_cli_agent_state"):
        del builtins._td_cli_agent_state
    try:
        yield
    finally:
        builtins._td_cli_runtime_session_id = original_session
        if original_state is None:
            if hasattr(builtins, "_td_cli_agent_state"):
                del builtins._td_cli_agent_state
        else:
            builtins._td_cli_agent_state = original_state
        if original_app is None:
            if hasattr(builtins, "app"):
                del builtins.app
        else:
            builtins.app = original_app


class FakeOwner:
    def __init__(self) -> None:
        self.values: dict[str, object] = {}
        self.path = "/project1/td_agent"
        self.id = id(self)

    def fetch(self, key: str, default: object = None, *, search=True) -> object:
        return self.values.get(key, default)

    def store(self, key: str, value: object) -> None:
        self.values[key] = value

    def op(self, name: str):
        if name == "operator_catalog":
            return SimpleNamespace(
                text=Path("agent/operator-catalog.json").read_text(encoding="utf-8")
            )
        if name == "agent_manifest":
            return SimpleNamespace(text=Path("agent/manifest.json").read_text(encoding="utf-8"))
        return None


class FakeAuthTable:
    def __init__(self) -> None:
        self.rows = []

    def clear(self) -> None:
        self.rows.clear()

    def appendRow(self, row) -> None:
        self.rows.append(list(row))


class RuntimeOwner(FakeOwner):
    def __init__(self) -> None:
        super().__init__()
        self.auth = FakeAuthTable()
        self.reset_count = 0
        self.scheduler_starts = 0
        self.socket = SimpleNamespace(
            par=SimpleNamespace(
                active=False,
                reset=SimpleNamespace(pulse=self._pulse_reset),
            )
        )

    def _pulse_reset(self) -> None:
        self.reset_count += 1

    def op(self, name: str):
        if name == "heartbeat_execute":
            return SimpleNamespace(module=SimpleNamespace(startScheduler=self._start_scheduler))
        if name == "auth_table":
            return self.auth
        if name == "socketio1":
            return self.socket
        return super().op(name)

    def _start_scheduler(self):
        self.scheduler_starts += 1


def test_missing_token_recovers_in_same_runtime_when_daemon_is_installed(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    owner = RuntimeOwner()
    agent = AgentExt(owner)
    identity = agent.instance_id
    agent.onInitTD()
    assert agent.runtime_active
    assert not owner.socket.par.active
    assert owner.scheduler_starts == 1
    token = tmp_path / "touchdesigner-cli" / "state" / "auth.token"
    token.parent.mkdir(parents=True)
    token.write_text("a" * 64, encoding="ascii")
    agent.maintain_connection()
    assert owner.socket.par.active
    assert agent.instance_id == identity
    assert owner.reset_count == 1


def test_runtime_initialization_fails_closed_for_malformed_auth_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = tmp_path / "touchdesigner-cli" / "state" / "auth.token"
    token.parent.mkdir(parents=True)
    token.write_text("malformed", encoding="ascii")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    owner = RuntimeOwner()
    agent = AgentExt(owner)

    with pytest.raises(RuntimeError, match="auth.token is malformed"):
        agent.onInitTD()

    assert agent.runtime_active is False
    assert owner.socket.par.active is False
    assert owner.auth.rows == []
    assert owner.reset_count == 0


def test_runtime_initialization_resets_official_socket_and_destroy_clears_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = tmp_path / "touchdesigner-cli" / "state" / "auth.token"
    token.parent.mkdir(parents=True)
    token.write_text("a" * 64, encoding="ascii")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    owner = RuntimeOwner()
    agent = AgentExt(owner)

    agent.onInitTD()

    assert agent.runtime_active is True
    assert owner.socket.par.active is True
    assert owner.reset_count == 1
    assert owner.auth.rows == [["token", "a" * 64]]

    agent.onDestroyTD()

    assert agent.runtime_active is False
    assert owner.socket.par.active is False
    assert owner.auth.rows == []


class FakeParameter:
    def __init__(self, value=None, *, mode="constant", read_only=False, pulseable=False) -> None:
        self.val = value
        self.expr = value if mode == "expression" else ""
        self.mode = mode
        self.readOnly = read_only
        self.isPulse = pulseable
        self.isPython = False
        self.isSequence = False
        self.isOP = False
        self.isMenu = False
        self.isToggle = type(value) is bool
        self.isInt = type(value) is int
        self.isFloat = type(value) is float
        self.isNumber = type(value) in {int, float}
        self.isString = type(value) is str
        self.style = "Pulse" if pulseable else type(value).__name__
        self.enable = True
        self.hidden = False
        self.pulses = 0

    def eval(self):
        return self.val

    def pulse(self) -> None:
        self.pulses += 1


class FakeConnector:
    def __init__(self, owner, index: int, *, is_input: bool) -> None:
        self.owner = owner
        self.index = index
        self.isInput = is_input
        self.isOutput = not is_input
        self.connections = []
        self.description = f"connector {index}"

    def connect(self, target) -> None:
        if self.isInput:
            self.connections.clear()
            self.connections.append(FakeConnector(target.owner, target.index, is_input=False))
            return
        self.connections.append(target)
        target.connections.append(FakeConnector(self.owner, self.index, is_input=False))

    def disconnect(self) -> None:
        self.connections.clear()


class FakeHierarchyConnector:
    def __init__(self, owner, index: int, *, is_input: bool) -> None:
        self.owner = owner
        self.index = index
        self.isInput = is_input
        self.isOutput = not is_input
        self.connections = []
        self.description = f"hierarchy connector {index}"

    def connect(self, target) -> None:
        if self.isInput:
            target.connect(self)
            return
        if target.connections:
            target.disconnect()
        self.connections.append(target)
        target.connections.append(self)

    def disconnect(self) -> None:
        for connection in list(self.connections):
            if self in connection.connections:
                connection.connections.remove(self)
        self.connections.clear()


class FakeOperator:
    def __init__(
        self,
        path: str,
        *,
        op_type="base",
        family="COMP",
        inputs: int = 0,
        outputs: int = 0,
        hierarchy_kind: str | None = None,
    ) -> None:
        self.path = path
        self.name = path.rsplit("/", 1)[-1]
        self.OPType = op_type
        self.family = family
        self.children = []
        self.docked = []
        self.par = SimpleNamespace(
            externaltox=FakeDatParameter(""),
            enableexternaltox=FakeDatParameter(False),
            savebackup=FakeDatParameter(False),
            subcompname=FakeDatParameter(""),
            relpath=FakeDatParameter("inherit"),
        )
        self.nodeX = 0
        self.nodeY = 0
        self.nodeWidth = 130
        self.nodeHeight = 90
        self.color = (0.67, 0.67, 0.67)
        self.comment = ""
        self.bypass = False
        self.lock = False
        self.viewer = False
        self.expose = True
        self.display = False
        self.render = False
        self.inputConnectors = [
            FakeConnector(self, index, is_input=True) for index in range(inputs)
        ]
        self.outputConnectors = [
            FakeConnector(self, index, is_input=False) for index in range(outputs)
        ]
        self.isObject = hierarchy_kind == "object"
        self.isPanel = hierarchy_kind == "panel"
        hierarchy_connectors = 1 if hierarchy_kind is not None else 0
        self.inputCOMPConnectors = [
            FakeHierarchyConnector(self, index, is_input=True)
            for index in range(hierarchy_connectors)
        ]
        self.outputCOMPConnectors = [
            FakeHierarchyConnector(self, index, is_input=False)
            for index in range(hierarchy_connectors)
        ]
        self.destroyed = False

    def parent(self):
        parent_path = self.path.rsplit("/", 1)[0] or "/"
        return SimpleNamespace(path=parent_path)

    def create(self, op_type: str, name: str):
        created = FakeOperator(f"{self.path}/{name}", op_type=op_type, family="TOP", outputs=1)
        if op_type != "constantTOP":
            created.inputConnectors = [FakeConnector(created, 0, is_input=True)]
        self.children.append(created)
        return created

    def saveByteArray(self, *_):
        return bytearray(b"TD-BINARY")

    error_text = "sample error"

    def errors(self, recurse=False):
        assert recurse is True
        return self.error_text

    def destroy(self) -> None:
        self.destroyed = True
        for child in self.children:
            child.destroy()


class FakeDatParameter:
    def __init__(self, value) -> None:
        self.value = value

    def eval(self):
        return self.value


class FakeCell:
    def __init__(self, table, row: int, column: int) -> None:
        self.table = table
        self.row = row
        self.column = column

    @property
    def val(self):
        return self.table._rows[self.row][self.column]

    @val.setter
    def val(self, value):
        self.table._rows[self.row][self.column] = str(value)


class FakeTextDat(FakeOperator):
    def __init__(self, path: str, text: str = "", *, file="", syncfile=False) -> None:
        super().__init__(path, op_type="textDAT", family="DAT")
        self.isTable = False
        self.isText = True
        self.text = text
        self.par = SimpleNamespace(file=FakeDatParameter(file), syncfile=FakeDatParameter(syncfile))


class FakeTableDat(FakeOperator):
    def __init__(self, path: str, rows=None, *, file="", syncfile=False) -> None:
        super().__init__(path, op_type="tableDAT", family="DAT")
        self.isTable = True
        self.isText = False
        self._rows = [list(row) for row in (rows or [])]
        self.par = SimpleNamespace(file=FakeDatParameter(file), syncfile=FakeDatParameter(syncfile))

    @property
    def numRows(self):
        return len(self._rows)

    @property
    def numCols(self):
        return len(self._rows[0]) if self._rows else 0

    def __getitem__(self, indexes):
        row, column = indexes
        return FakeCell(self, row, column)

    def clear(self):
        self._rows = []

    def setSize(self, rows: int, columns: int):
        self._rows = [["" for _ in range(columns)] for _ in range(rows)]


def test_operator_control_is_the_touchdesigner_graph_interface() -> None:
    root = FakeOperator("/project1")
    control = make_control({root.path: root}.get)

    assert control.execute({"name": "ops.get", "input": {"operator_path": root.path}}) == {
        "path": "/project1",
        "name": "project1",
        "op_type": "base",
        "family": "COMP",
    }
    with pytest.raises(module.AgentCommandError, match="operator_not_found"):
        control.execute({"name": "ops.get", "input": {"operator_path": "/missing"}})


class FakeToxGraphOperator:
    next_id = 10_000

    def __init__(self, name: str, parent=None, *, op_type="baseCOMP", family="COMP") -> None:
        self._name = name
        self._parent = parent
        self.OPType = op_type
        self.family = family
        self.children = []
        self.par = SimpleNamespace()
        self.vfs = []
        self.id = FakeToxGraphOperator.next_id
        self.fail_copy_name = None
        FakeToxGraphOperator.next_id += 1
        if parent is not None:
            parent.children.append(self)

    @property
    def name(self):
        return self._name

    @name.setter
    def name(self, value):
        if self._parent is not None and any(
            child is not self and child.name == value for child in self._parent.children
        ):
            raise RuntimeError("duplicate name")
        self._name = value

    @property
    def path(self):
        if self._parent is None:
            return "/" + self.name
        return str(self._parent.path).rstrip("/") + "/" + self.name

    def parent(self):
        return self._parent

    def create(self, op_type, name):
        assert op_type == "baseCOMP"
        return FakeToxGraphOperator(name, self)

    def loadTox(self, _path, *, unwired, pattern):
        assert unwired is True and pattern is None
        root = FakeToxGraphOperator("source_root", self)
        FakeToxGraphOperator("nested", root)
        return root

    def saveByteArray(self):
        def row(operator):
            return {
                "name": operator.name,
                "op_type": operator.OPType,
                "family": operator.family,
                "children": [row(child) for child in operator.children],
            }

        return bytearray(json.dumps(row(self)).encode("utf-8"))

    def loadByteArray(self, data, *, unwired, pattern):
        assert unwired is True and pattern is None

        def restore(payload, parent):
            operator = FakeToxGraphOperator(
                payload["name"], parent, op_type=payload["op_type"], family=payload["family"]
            )
            for name, value in payload.get("par", {}).items():
                if isinstance(value, dict):
                    parameter = FakeDatParameter(value["value"])
                    for attribute in ("mode", "expr", "bindExpr"):
                        if attribute in value:
                            setattr(parameter, attribute, value[attribute])
                else:
                    parameter = FakeDatParameter(value)
                setattr(operator.par, name, parameter)
            operator.vfs = list(payload.get("vfs", []))
            for child in payload["children"]:
                restore(child, operator)
            return operator

        if bytes(data) == b"trusted-tox":
            root = FakeToxGraphOperator("source_root", self)
            FakeToxGraphOperator("nested", root)
            return root
        return restore(json.loads(bytes(data).decode("utf-8")), self)

    def copy(self, source, *, name, includeDocked):
        assert includeDocked is False
        if self.fail_copy_name == name:
            raise RuntimeError("injected copy failure")
        copied = FakeToxGraphOperator(name, self, op_type=source.OPType, family=source.family)
        for child in source.children:
            copied.copy(child, name=child.name, includeDocked=False)
        return copied

    def destroy(self):
        if self._parent is not None:
            self._parent.children.remove(self)
        self._parent = None


def test_trusted_tox_import_stages_verifies_and_installs_one_bounded_root(tmp_path: Path) -> None:
    project = FakeToxGraphOperator("project1")
    imports = FakeToxGraphOperator("imports", project)

    def lookup(path):
        queue = [project]
        while queue:
            operator = queue.pop(0)
            if str(operator.path) == path:
                return operator
            queue.extend(operator.children)
        return None

    tox = tmp_path / "asset.tox"
    tox.write_bytes(b"trusted-tox")
    result = make_control(lookup).execute(
        {
            "name": "ops.tox.import",
            "input": {
                "parent_path": "/project1/imports",
                "tox_path": str(tox),
                "allowlist_root": str(tmp_path),
                "target_name": "asset",
                "trusted": 1,
                "replace": False,
                "max_file_bytes": 1024,
                "max_operators": 20,
            },
        }
    )

    assert result["path"] == "/project1/imports/asset"
    assert result["operator_count"] == 2
    assert result["trusted"] is True
    assert result["replaced"] is False
    assert result["rollback_performed"] is False
    assert result["sha256"] == "5141a53e76767f869b88ee3e6c38818dcd46c09bd14f8362e2c78d6dc16ab7c5"
    assert [child.name for child in imports.children] == ["asset"]


def test_tox_import_rejects_missing_trust_before_touchdesigner_mutation(tmp_path: Path) -> None:
    tox = tmp_path / "asset.tox"
    tox.write_bytes(b"trusted-tox")
    control = make_control(lambda _path: None)

    with pytest.raises(module.AgentCommandError, match="tox_trust_required"):
        control.execute(
            {
                "name": "ops.tox.import",
                "input": {
                    "parent_path": "/project1/imports",
                    "tox_path": str(tox),
                    "allowlist_root": str(tmp_path),
                    "target_name": "asset",
                    "trusted": False,
                    "replace": False,
                    "max_file_bytes": 1024,
                    "max_operators": 20,
                },
            }
        )


def test_trusted_tox_import_verifies_backup_before_replacing_destination(tmp_path: Path) -> None:
    project = FakeToxGraphOperator("project1")
    imports = FakeToxGraphOperator("imports", project)
    old = FakeToxGraphOperator("asset", imports)
    FakeToxGraphOperator("old_child", old)

    def lookup(path):
        queue = [project]
        while queue:
            operator = queue.pop(0)
            if str(operator.path) == path:
                return operator
            queue.extend(operator.children)
        return None

    tox = tmp_path / "asset.tox"
    tox.write_bytes(b"trusted-tox")
    result = make_control(lookup).execute(
        {
            "name": "ops.tox.import",
            "input": {
                "parent_path": "/project1/imports",
                "tox_path": str(tox),
                "allowlist_root": str(tmp_path),
                "target_name": "asset",
                "trusted": True,
                "replace": True,
                "max_file_bytes": 1024,
                "max_operators": 20,
            },
        }
    )

    assert result["replaced"] is True
    assert [child.name for child in imports.children] == ["asset"]
    assert [child.name for child in imports.children[0].children] == ["nested"]


def test_trusted_tox_import_restores_verified_backup_when_commit_fails(tmp_path: Path) -> None:
    project = FakeToxGraphOperator("project1")
    imports = FakeToxGraphOperator("imports", project)
    old = FakeToxGraphOperator("asset", imports)
    FakeToxGraphOperator("old_child", old)
    imports.fail_copy_name = "asset"

    def lookup(path):
        queue = [project]
        while queue:
            operator = queue.pop(0)
            if str(operator.path) == path:
                return operator
            queue.extend(operator.children)
        return None

    tox = tmp_path / "asset.tox"
    tox.write_bytes(b"trusted-tox")
    with pytest.raises(module.AgentCommandError, match="tox_commit_failed"):
        make_control(lookup).execute(
            {
                "name": "ops.tox.import",
                "input": {
                    "parent_path": "/project1/imports",
                    "tox_path": str(tox),
                    "allowlist_root": str(tmp_path),
                    "target_name": "asset",
                    "trusted": True,
                    "replace": True,
                    "max_file_bytes": 1024,
                    "max_operators": 20,
                },
            }
        )

    restored = lookup("/project1/imports/asset")
    assert restored is not None
    assert [child.name for child in restored.children] == ["old_child"]
    assert [child.name for child in imports.children] == ["asset"]


def test_trusted_tox_import_rejects_oversized_files_before_graph_mutation(tmp_path: Path) -> None:
    tox = tmp_path / "asset.tox"
    tox.write_bytes(b"too-large")
    control = make_control(lambda _path: None)

    with pytest.raises(module.AgentCommandError, match="tox_file_too_large"):
        control.execute(
            {
                "name": "ops.tox.import",
                "input": {
                    "parent_path": "/project1/imports",
                    "tox_path": str(tox),
                    "allowlist_root": str(tmp_path),
                    "target_name": "asset",
                    "trusted": True,
                    "replace": False,
                    "max_file_bytes": 1,
                    "max_operators": 20,
                },
            }
        )


def test_trusted_tox_import_rejects_existing_destination_without_staging(tmp_path: Path) -> None:
    project = FakeToxGraphOperator("project1")
    imports = FakeToxGraphOperator("imports", project)
    existing = FakeToxGraphOperator("asset", imports)

    def lookup(path):
        return {
            str(project.path): project,
            str(imports.path): imports,
            str(existing.path): existing,
        }.get(path)

    tox = tmp_path / "asset.tox"
    tox.write_bytes(b"trusted-tox")
    with pytest.raises(module.AgentCommandError, match="tox_destination_exists"):
        make_control(lookup).execute(
            {
                "name": "ops.tox.import",
                "input": {
                    "parent_path": "/project1/imports",
                    "tox_path": str(tox),
                    "allowlist_root": str(tmp_path),
                    "target_name": "asset",
                    "trusted": True,
                    "replace": False,
                    "max_file_bytes": 1024,
                    "max_operators": 20,
                },
            }
        )

    assert imports.children == [existing]


def test_trusted_tox_import_fails_instead_of_truncating_subtree_inventory(tmp_path: Path) -> None:
    project = FakeToxGraphOperator("project1")
    imports = FakeToxGraphOperator("imports", project)

    def lookup(path):
        queue = [project]
        while queue:
            operator = queue.pop(0)
            if str(operator.path) == path:
                return operator
            queue.extend(operator.children)
        return None

    tox = tmp_path / "asset.tox"
    tox.write_bytes(b"trusted-tox")
    with pytest.raises(module.AgentCommandError, match="tox_verification_failed"):
        make_control(lookup).execute(
            {
                "name": "ops.tox.import",
                "input": {
                    "parent_path": "/project1/imports",
                    "tox_path": str(tox),
                    "allowlist_root": str(tmp_path),
                    "target_name": "asset",
                    "trusted": True,
                    "replace": False,
                    "max_file_bytes": 1024,
                    "max_operators": 1,
                },
            }
        )

    assert imports.children == []


def test_trusted_tox_inventory_accepts_locked_conditional_executable_types() -> None:
    root = FakeToxGraphOperator("trusted")
    executable = FakeToxGraphOperator("callback", root, op_type="executeDAT", family="DAT")
    operators = {str(root.path): root, str(executable.path): executable}

    manifest = make_control(operators.get)._tox_manifest(root, 2)

    assert [row["op_type"] for row in manifest] == ["baseCOMP", "executeDAT"]


def test_tox_backup_manifest_includes_critical_comp_linkage_state() -> None:
    root = FakeToxGraphOperator("linked")
    root.par.externaltox = FakeDatParameter("source.tox")
    root.par.enableexternaltox = FakeDatParameter(True)
    root.par.savebackup = FakeDatParameter(True)
    root.par.subcompname = FakeDatParameter("inside")
    root.par.relpath = FakeDatParameter("externaltox")

    manifest = make_control({str(root.path): root}.get)._tox_manifest(root, 1, include_linkage=True)

    assert manifest[0]["linkage"] == {
        "externaltox": "source.tox",
        "enableexternaltox": True,
        "savebackup": True,
        "subcompname": "inside",
        "relpath": "externaltox",
    }


def test_tox_import_reports_unknown_when_final_snapshot_replaces_destination(
    tmp_path: Path, monkeypatch
) -> None:
    project = FakeToxGraphOperator("project1")
    imports = FakeToxGraphOperator("imports", project)

    def lookup(path):
        queue = [project]
        while queue:
            operator = queue.pop(0)
            if str(operator.path) == path:
                return operator
            queue.extend(operator.children)
        return None

    control = make_control(lookup)
    original = control._require_tox_snapshot

    def replace_after_snapshot(operator, maximum, subject="source"):
        original(operator, maximum, subject)
        if str(operator.path) == "/project1/imports/asset":
            operator.destroy()
            FakeToxGraphOperator("asset", imports)

    monkeypatch.setattr(control, "_require_tox_snapshot", replace_after_snapshot)
    tox = tmp_path / "asset.tox"
    tox.write_bytes(b"trusted-tox")

    with pytest.raises(module.AgentCommandError, match="tox_import_outcome_unknown"):
        control.execute(
            {
                "name": "ops.tox.import",
                "input": {
                    "parent_path": "/project1/imports",
                    "tox_path": str(tox),
                    "allowlist_root": str(tmp_path),
                    "target_name": "asset",
                    "trusted": True,
                    "replace": False,
                    "max_file_bytes": 1024,
                    "max_operators": 20,
                },
            }
        )


def tox_tree(name, *children, op_type="baseCOMP", family="COMP", par=None, vfs=()):
    return {
        "name": name,
        "op_type": op_type,
        "family": family,
        "children": list(children),
        "par": par or {},
        "vfs": list(vfs),
    }


def tox_import_fixture(tmp_path: Path, tree):
    project = FakeToxGraphOperator("project1")
    imports = FakeToxGraphOperator("imports", project)

    def lookup(path):
        queue = [project]
        while queue:
            operator = queue.pop(0)
            if str(operator.path) == path:
                return operator
            queue.extend(operator.children)
        return None

    tox = tmp_path / "asset.tox"
    tox.write_bytes(json.dumps(tree).encode("utf-8"))
    payload = {
        "parent_path": "/project1/imports",
        "tox_path": str(tox),
        "allowlist_root": str(tmp_path),
        "target_name": "asset",
        "trusted": True,
        "replace": False,
        "max_file_bytes": 1 << 20,
        "max_operators": 1000,
        "inventory": "full",
    }
    return make_control(lookup), imports, payload


def palette_tree():
    """Shape of an official Palette TOX: a wrapper with an icon and a same-named component."""
    inactive_linkage = {"externaltox": "", "enableexternaltox": True, "subcompname": ""}
    inner = tox_tree(
        "projectorBlend",
        tox_tree(
            "docsHelper",
            tox_tree("parexec1", op_type="parameterexecuteDAT", family="DAT"),
            op_type="containerCOMP",
            par=inactive_linkage,
        ),
        tox_tree("out1", op_type="outTOP", family="TOP"),
        par=inactive_linkage,
    )
    return tox_tree(
        "projectorBlend",
        tox_tree("icon", op_type="opviewerTOP", family="TOP"),
        inner,
        par={"externaltox": "", "enableexternaltox": False, "subcompname": ""},
    )


def test_tox_import_accepts_default_enableexternaltox_without_an_external_path(
    tmp_path: Path,
) -> None:
    control, imports, payload = tox_import_fixture(tmp_path, palette_tree())

    result = control.execute({"name": "ops.tox.import", "input": payload})

    assert result["operator_count"] == 6
    assert [child.name for child in imports.children] == ["asset"]


@pytest.mark.parametrize(
    "tree,details",
    [
        (
            tox_tree("root", tox_tree("linked", par={"externaltox": "C:/assets/linked.tox"})),
            {
                "check": "external_tox",
                "relative_path": "linked",
                "op_type": "baseCOMP",
                "parameter": "externaltox",
                "mode": "constant",
            },
        ),
        (
            tox_tree("root", tox_tree("linked", par={"subcompname": "inside"})),
            {
                "check": "external_tox",
                "relative_path": "linked",
                "op_type": "baseCOMP",
                "parameter": "subcompname",
                "mode": "constant",
            },
        ),
        (
            tox_tree(
                "root",
                tox_tree(
                    "linked",
                    par={
                        "externaltox": {
                            "value": "",
                            "mode": "ParMode.EXPRESSION",
                            "expr": "op('x').par.file",
                        }
                    },
                ),
            ),
            {
                "check": "external_tox",
                "relative_path": "linked",
                "op_type": "baseCOMP",
                "parameter": "externaltox",
                "mode": "expression",
            },
        ),
        (
            tox_tree(
                "root",
                tox_tree("linked", par={"subcompname": {"value": "", "mode": "ParMode.BIND"}}),
            ),
            {
                "check": "external_tox",
                "relative_path": "linked",
                "op_type": "baseCOMP",
                "parameter": "subcompname",
                "mode": "bind",
            },
        ),
        (
            tox_tree(
                "root",
                tox_tree(
                    "linked",
                    par={
                        "externaltox": {
                            "value": "",
                            "mode": "ParMode.CONSTANT",
                            "expr": "project.folder + '/x.tox'",
                        }
                    },
                ),
            ),
            {
                "check": "external_tox",
                "relative_path": "linked",
                "op_type": "baseCOMP",
                "parameter": "externaltox",
                "mode": "constant",
            },
        ),
        (
            tox_tree("root", tox_tree("packed", vfs=["font.ttf"])),
            {"check": "vfs", "relative_path": "packed", "op_type": "baseCOMP"},
        ),
        (
            tox_tree("root", tox_tree("web", op_type="webDAT", family="DAT")),
            {"check": "operator_type", "relative_path": "web", "op_type": "webDAT"},
        ),
        (
            tox_tree("root", tox_tree("bad-name", op_type="nullTOP", family="TOP")),
            {"check": "operator_name", "relative_path": "bad-name", "op_type": "nullTOP"},
        ),
    ],
)
def test_tox_verification_failure_names_the_check_and_operator(
    tmp_path: Path, tree, details
) -> None:
    control, imports, payload = tox_import_fixture(tmp_path, tree)

    with pytest.raises(module.AgentCommandError, match="tox_verification_failed") as raised:
        control.execute({"name": "ops.tox.import", "input": payload})

    assert raised.value.details == {"subject": "source", **details}
    assert imports.children == []


def test_tox_operator_limit_failure_reports_the_bound(tmp_path: Path) -> None:
    control, imports, payload = tox_import_fixture(tmp_path, palette_tree())
    payload["max_operators"] = 3

    with pytest.raises(module.AgentCommandError, match="tox_verification_failed") as raised:
        control.execute({"name": "ops.tox.import", "input": payload})

    assert raised.value.details == {"check": "operator_limit", "subject": "source", "limit": 3}
    assert imports.children == []


def test_tox_snapshot_uses_the_callers_operator_bound(tmp_path: Path) -> None:
    nulls = [tox_tree(f"n{index}", op_type="nullTOP", family="TOP") for index in range(1200)]
    control, imports, payload = tox_import_fixture(tmp_path, tox_tree("root", *nulls))
    payload["max_operators"] = 1201
    payload["inventory"] = "summary"

    result = control.execute({"name": "ops.tox.import", "input": payload})

    assert result["operator_count"] == 1201
    assert [child.name for child in imports.children] == ["asset"]


def test_tox_import_root_child_installs_the_component_like_a_palette_drag(
    tmp_path: Path,
) -> None:
    control, imports, payload = tox_import_fixture(tmp_path, palette_tree())
    payload["root_child"] = "projectorBlend"
    payload["target_name"] = "projectorBlend"

    result = control.execute({"name": "ops.tox.import", "input": payload})

    assert result["path"] == "/project1/imports/projectorBlend"
    assert result["root_child"] == "projectorBlend"
    assert result["operator_count"] == 4
    assert [row["relative_path"] for row in result["inventory"]] == [
        ".",
        "docsHelper",
        "docsHelper/parexec1",
        "out1",
    ]
    [installed] = imports.children
    assert [child.name for child in installed.children] == ["docsHelper", "out1"]


@pytest.mark.parametrize("child", ["missing", "icon"])
def test_tox_import_root_child_must_name_a_direct_child_comp(tmp_path: Path, child: str) -> None:
    control, imports, payload = tox_import_fixture(tmp_path, palette_tree())
    payload["root_child"] = child

    with pytest.raises(module.AgentCommandError, match="tox_verification_failed") as raised:
        control.execute({"name": "ops.tox.import", "input": payload})

    assert raised.value.details == {
        "check": "root_child",
        "subject": "source",
        "relative_path": child,
    }
    assert imports.children == []


def test_tox_import_summary_inventory_reports_digest_and_type_counts(tmp_path: Path) -> None:
    control, _imports, payload = tox_import_fixture(tmp_path, palette_tree())
    full = control.execute({"name": "ops.tox.import", "input": payload})
    control, _imports, payload = tox_import_fixture(tmp_path, palette_tree())
    payload["inventory"] = "summary"

    summary = control.execute({"name": "ops.tox.import", "input": payload})

    assert "inventory" not in summary
    assert summary["operator_count"] == full["operator_count"] == 6
    canonical = json.dumps(
        full["inventory"], ensure_ascii=True, separators=(",", ":"), sort_keys=True
    )
    assert summary["inventory_sha256"] == hashlib.sha256(canonical.encode("ascii")).hexdigest()
    assert summary["type_counts"] == {
        "baseCOMP": 2,
        "containerCOMP": 1,
        "opviewerTOP": 1,
        "outTOP": 1,
        "parameterexecuteDAT": 1,
    }


def test_root_child_import_still_rejects_linkage_on_the_discarded_wrapper(tmp_path: Path) -> None:
    tree = palette_tree()
    tree["par"]["externaltox"] = "C:/elsewhere/wrapper.tox"
    control, imports, payload = tox_import_fixture(tmp_path, tree)
    payload["root_child"] = "projectorBlend"

    with pytest.raises(module.AgentCommandError, match="tox_verification_failed") as raised:
        control.execute({"name": "ops.tox.import", "input": payload})

    assert raised.value.details == {
        "check": "external_tox",
        "subject": "source",
        "relative_path": ".",
        "op_type": "baseCOMP",
        "parameter": "externaltox",
        "mode": "constant",
    }
    assert imports.children == []


def test_root_child_failures_are_reported_relative_to_the_tox_root(tmp_path: Path) -> None:
    tree = palette_tree()
    tree["children"][1]["children"].append(tox_tree("web", op_type="webDAT", family="DAT"))
    control, imports, payload = tox_import_fixture(tmp_path, tree)
    payload["root_child"] = "projectorBlend"

    with pytest.raises(module.AgentCommandError, match="tox_verification_failed") as raised:
        control.execute({"name": "ops.tox.import", "input": payload})

    assert raised.value.details == {
        "check": "operator_type",
        "subject": "source",
        "relative_path": "projectorBlend/web",
        "op_type": "webDAT",
    }
    assert imports.children == []


def test_snapshot_traversal_errors_are_verification_failures(tmp_path: Path, monkeypatch) -> None:
    control, imports, payload = tox_import_fixture(tmp_path, palette_tree())
    original = control._bounded_subtree
    calls = []

    def fail_second_traversal(root, maximum):
        calls.append(root)
        if len(calls) == 2:
            raise RuntimeError("traversal failed")
        return original(root, maximum)

    monkeypatch.setattr(control, "_bounded_subtree", fail_second_traversal)

    with pytest.raises(module.AgentCommandError, match="tox_verification_failed") as raised:
        control.execute({"name": "ops.tox.import", "input": payload})

    assert raised.value.details == {"check": "inspection", "subject": "source"}
    assert imports.children == []


def test_replacing_an_unverifiable_destination_names_the_destination(tmp_path: Path) -> None:
    control, imports, payload = tox_import_fixture(tmp_path, palette_tree())
    old = FakeToxGraphOperator("asset", imports)
    FakeToxGraphOperator("web", old, op_type="webDAT", family="DAT")
    payload["replace"] = True

    with pytest.raises(module.AgentCommandError, match="tox_verification_failed") as raised:
        control.execute({"name": "ops.tox.import", "input": payload})

    assert raised.value.details == {
        "check": "operator_type",
        "subject": "destination",
        "relative_path": "web",
        "op_type": "webDAT",
    }
    assert [child.name for child in imports.children] == ["asset"]
    assert [child.name for child in old.children] == ["web"]


def test_root_child_replacement_installs_the_component_over_the_old_one(tmp_path: Path) -> None:
    control, imports, payload = tox_import_fixture(tmp_path, palette_tree())
    old = FakeToxGraphOperator("projectorBlend", imports)
    FakeToxGraphOperator("old_child", old)
    payload.update(root_child="projectorBlend", target_name="projectorBlend", replace=True)

    result = control.execute({"name": "ops.tox.import", "input": payload})

    assert result["replaced"] is True
    assert result["root_child"] == "projectorBlend"
    [installed] = imports.children
    assert [child.name for child in installed.children] == ["docsHelper", "out1"]


def test_root_child_replacement_restores_the_old_component_when_commit_fails(
    tmp_path: Path,
) -> None:
    control, imports, payload = tox_import_fixture(tmp_path, palette_tree())
    old = FakeToxGraphOperator("projectorBlend", imports)
    FakeToxGraphOperator("old_child", old)
    imports.fail_copy_name = "projectorBlend"
    payload.update(root_child="projectorBlend", target_name="projectorBlend", replace=True)

    with pytest.raises(module.AgentCommandError, match="tox_commit_failed"):
        control.execute({"name": "ops.tox.import", "input": payload})

    [restored] = imports.children
    assert restored.name == "projectorBlend"
    assert [child.name for child in restored.children] == ["old_child"]


def test_agent_outcome_carries_tox_verification_details() -> None:
    error = module.AgentCommandError("tox_verification_failed", {"check": "vfs"})

    assert AgentExt._outcome_error(error.code, error.details) == {
        "code": "tox_verification_failed",
        "message": "tox_verification_failed",
        "details": {"check": "vfs"},
        "retryable": False,
    }


class FakeAttribute:
    def __init__(self, name: str, size: int, value_type=float) -> None:
        self.name = name
        self.size = size
        self.type = value_type
        self.isArray = False
        self.arraySize = 0
        self.numMatRows = 0
        self.numMatCols = 0


def inspection_operator(path: str, family: str):
    operator = FakeOperator(path, op_type=f"sample{family}", family=family)
    operator.cpuMemory = 100
    operator.gpuMemory = 200
    operator.cpuCookTime = 1.25
    operator.gpuCookTime = 2.5
    operator.cookedThisFrame = True
    operator.cookedPreviousFrame = False
    operator.display = True
    operator.render = False
    return operator


def test_family_inspection_returns_discriminated_results_for_all_six_families() -> None:
    chop = inspection_operator("/project1/chop", "CHOP")
    chop.numChans, chop.numSamples, chop.rate = 2, 60, 60.0
    chop.start, chop.end, chop.isTimeSlice, chop.export = 0.0, 59.0, False, True
    chop.exportChanges = 3
    chop.chans = lambda: [SimpleNamespace(name="tx"), SimpleNamespace(name="ty")]

    dat = inspection_operator("/project1/dat", "DAT")
    dat.isTable, dat.isText, dat.isEditable = True, False, True
    dat.numRows, dat.numCols, dat.export, dat.editingFile = 3, 2, False, None

    top = inspection_operator("/project1/top", "TOP")
    top.width, top.height, top.depth = 1920, 1080, 1
    top.aspect, top.pixelFormat, top.pixelFormatName = 16 / 9, "8-bit fixed (RGBA)", "rgba8fixed"
    top.aspectWidth, top.aspectHeight, top.curPass, top.newestSliceWOffset = (
        16.0,
        9.0,
        0,
        0.25,
    )

    sop = inspection_operator("/project1/sop", "SOP")
    sop.numPoints, sop.numPrims, sop.numVertices = 8, 6, 24
    sop.min, sop.max, sop.center, sop.size = (-0.5,) * 3, (0.5,) * 3, (0.0,) * 3, (1.0,) * 3
    sop.pointAttribs = [FakeAttribute("P", 3)]
    sop.vertexAttribs = [FakeAttribute("uv", 3)]
    sop.primAttribs = []
    sop.pointGroups, sop.primGroups = {"selected": object()}, {}
    sop.template, sop.compare = False, False

    pop = inspection_operator("/project1/pop", "POP")
    pop.dimension = [8]
    pop.maxVertsPerLineStrip = 0
    pop_count_calls = []

    def allocated_count(kind, value):
        def count(**kwargs):
            pop_count_calls.append((kind, kwargs))
            return value

        return count

    pop.numPoints = allocated_count("points", 8)
    pop.numPrims = allocated_count("primitives", 6)
    pop.numVerts = allocated_count("vertices", 24)
    pop.template, pop.compare = False, False

    mat = inspection_operator("/project1/mat", "MAT")
    operators = {item.path: item for item in (chop, dat, top, sop, pop, mat)}
    control = make_control(operators.get)
    results = {
        family: control.execute(
            {"name": "ops.inspect", "input": {"operator_path": operator.path, "max_items": 8}}
        )
        for family, operator in zip(("CHOP", "DAT", "TOP", "SOP", "POP", "MAT"), operators.values())
    }

    assert results["CHOP"]["details"]["channel_names"] == ["tx", "ty"]
    assert results["DAT"]["details"]["dat_kind"] == "table"
    assert results["TOP"]["details"]["resolution"] == {"width": 1920, "height": 1080, "depth": 1}
    assert results["TOP"]["details"]["newest_slice_w_offset"] == 0.25
    assert results["SOP"]["details"]["attributes"]["point"][0]["name"] == "P"
    assert results["POP"]["details"]["allocated"] == {"points": 8, "primitives": 6, "vertices": 24}
    assert pop_count_calls == [
        ("points", {"max": True}),
        ("primitives", {"max": True}),
        ("vertices", {"max": True}),
    ]
    assert results["MAT"]["details"] == {}
    assert all(result["family"] == family for family, result in results.items())
    assert all(result["snapshot"] == "passive" for result in results.values())
    assert all(
        result["memory"] == {"cpu_bytes": 100, "gpu_bytes": 200} for result in results.values()
    )


def test_comp_inspection_summarizes_connectors_children_and_custom_pages() -> None:
    comp = inspection_operator("/project1/muse_input", "COMP")
    in_top = FakeOperator("/project1/muse_input/in1", op_type="inTOP", family="TOP")
    out_chop = FakeOperator("/project1/muse_input/out1", op_type="outCHOP", family="CHOP")
    comp.children = [in_top, out_chop, FakeOperator("/project1/muse_input/osc")]
    comp.inputConnectors = [SimpleNamespace(index=0, inOP=in_top, isInput=True)]
    comp.outputConnectors = [SimpleNamespace(index=0, outOP=out_chop, isInput=False)]
    comp.inputCOMPConnectors = [SimpleNamespace(index=0)]
    comp.outputCOMPConnectors = []
    comp.customPages = [
        SimpleNamespace(name="Controls", pars=[SimpleNamespace(name="Speed")]),
    ]
    control = make_control({comp.path: comp}.get)

    result = control.execute(
        {"name": "ops.inspect", "input": {"operator_path": comp.path, "max_items": 8}}
    )

    assert result["family"] == "COMP"
    assert result["details"] == {
        "child_count": 3,
        "inputs": [{"index": 0, "operator": "in1", "family": "TOP"}],
        "outputs": [{"index": 0, "operator": "out1", "family": "CHOP"}],
        "hierarchy_inputs": 1,
        "hierarchy_outputs": 0,
        "custom_pages": [{"name": "Controls", "parameters": ["Speed"]}],
    }
    with pytest.raises(module.AgentCommandError, match="result_too_large"):
        control.execute(
            {"name": "ops.inspect", "input": {"operator_path": comp.path, "max_items": 3}}
        )


def test_family_inspection_rejects_unsupported_unavailable_and_overflow() -> None:
    comp = inspection_operator("/project1/comp", "UNKNOWN")
    chop = inspection_operator("/project1/chop", "CHOP")
    chop.numChans, chop.numSamples, chop.rate = 2, 1, 60.0
    chop.start, chop.end, chop.isTimeSlice, chop.export = 0.0, 0.0, False, False
    chop.exportChanges = 0
    chop.chans = lambda: [SimpleNamespace(name="a"), SimpleNamespace(name="b")]
    broken = inspection_operator("/project1/broken", "TOP")
    control = make_control({item.path: item for item in (comp, chop, broken)}.get)

    with pytest.raises(module.AgentCommandError, match="operator_family_unsupported"):
        control.execute(
            {"name": "ops.inspect", "input": {"operator_path": comp.path, "max_items": 8}}
        )
    with pytest.raises(module.AgentCommandError, match="result_too_large"):
        control.execute(
            {"name": "ops.inspect", "input": {"operator_path": chop.path, "max_items": 1}}
        )
    with pytest.raises(module.AgentCommandError, match="family_inspection_unavailable"):
        control.execute(
            {"name": "ops.inspect", "input": {"operator_path": broken.path, "max_items": 8}}
        )


def test_family_inspection_bounds_each_string_and_pop_dimension() -> None:
    chop = inspection_operator("/project1/chop", "CHOP")
    chop.numChans, chop.numSamples, chop.rate = 1, 1, 60.0
    chop.start, chop.end, chop.isTimeSlice, chop.export = 0.0, 0.0, False, False
    chop.exportChanges = 0
    chop.chans = lambda: [SimpleNamespace(name="x" * (MAX_INSPECTION_STRING_BYTES + 1))]

    pop = inspection_operator("/project1/pop", "POP")
    pop.dimension = [1, 2]
    control = make_control({chop.path: chop, pop.path: pop}.get)

    with pytest.raises(module.AgentCommandError, match="result_too_large"):
        control.execute(
            {"name": "ops.inspect", "input": {"operator_path": chop.path, "max_items": 1}}
        )
    with pytest.raises(module.AgentCommandError, match="result_too_large"):
        control.execute(
            {"name": "ops.inspect", "input": {"operator_path": pop.path, "max_items": 1}}
        )


def test_family_inspection_detects_operator_disappearance_during_read() -> None:
    operator = inspection_operator("/project1/top", "TOP")
    operator.width, operator.height, operator.depth = 1, 1, 1
    operator.aspect, operator.aspectWidth, operator.aspectHeight = 1.0, 1.0, 1.0
    operator.pixelFormat, operator.pixelFormatName = "8-bit fixed (RGBA)", "rgba8fixed"
    operator.curPass, operator.newestSliceWOffset = 0, 0
    calls = 0

    def lookup(_path):
        nonlocal calls
        calls += 1
        return operator if calls == 1 else None

    with pytest.raises(module.AgentCommandError, match="family_inspection_outcome_unknown"):
        make_control(lookup).execute(
            {"name": "ops.inspect", "input": {"operator_path": operator.path, "max_items": 8}}
        )


def test_family_inspection_uses_touchdesigner_passive_lookup() -> None:
    operator = inspection_operator("/project1/mat", "MAT")
    calls = []
    control = OperatorControl(
        {operator.path: operator}.get,
        RUNTIME_OPERATOR_CATALOG,
        passive_lookup=lambda value: calls.append(value) or value,
    )

    control.execute(
        {"name": "ops.inspect", "input": {"operator_path": operator.path, "max_items": 8}}
    )

    assert calls == [operator]


def test_operator_state_get_returns_only_the_locked_common_state_contract() -> None:
    operator = FakeOperator("/project1/source", family="TOP")
    operator.nodeX = -10
    operator.nodeY = 20
    operator.nodeWidth = 140
    operator.nodeHeight = 80
    operator.color = (0.1, 0.2, 0.3)
    operator.comment = "source node"
    operator.bypass = True
    operator.viewer = True

    assert make_control({operator.path: operator}.get).execute(
        {"name": "ops.state.get", "input": {"operator_path": operator.path}}
    ) == {
        "operator_path": "/project1/source",
        "state": {
            "node_x": -10,
            "node_y": 20,
            "node_width": 140,
            "node_height": 80,
            "color": {"red": 0.1, "green": 0.2, "blue": 0.3},
            "comment": "source node",
            "bypass": True,
            "lock": False,
            "viewer": True,
            "expose": True,
            "display": False,
            "render": False,
        },
    }


def test_operator_state_commands_distinguish_temporarily_unavailable_state() -> None:
    class UnavailableStateOperator(FakeOperator):
        @property
        def color(self):
            raise RuntimeError("state is temporarily unavailable")

        @color.setter
        def color(self, value):
            del value

    operator = UnavailableStateOperator("/project1/source", family="TOP")
    control = make_control({operator.path: operator}.get)

    with pytest.raises(module.AgentCommandError, match="operator_state_unavailable"):
        control.execute({"name": "ops.state.get", "input": {"operator_path": operator.path}})
    with pytest.raises(module.AgentCommandError, match="operator_state_unavailable"):
        control.execute(
            {
                "name": "ops.state.set",
                "input": {"operator_path": operator.path, "comment": "safe patch"},
            }
        )


def test_operator_state_set_applies_and_returns_the_exact_verified_patch() -> None:
    operator = FakeOperator("/project1/source", family="TOP")
    control = make_control({operator.path: operator}.get)

    result = control.execute(
        {
            "name": "ops.state.set",
            "input": {
                "operator_path": operator.path,
                "node_x": -10,
                "node_y": 20,
                "node_width": 140,
                "node_height": 80,
                "color": {"red": 0.1, "green": 0.2, "blue": 0.3},
                "comment": "source node",
                "bypass": True,
                "lock": True,
                "viewer": True,
                "expose": False,
            },
        }
    )

    assert result == {
        "operator_path": "/project1/source",
        "applied_fields": [
            "node_x",
            "node_y",
            "node_width",
            "node_height",
            "color",
            "comment",
            "bypass",
            "viewer",
            "expose",
            "lock",
        ],
        "state": {
            "node_x": -10,
            "node_y": 20,
            "node_width": 140,
            "node_height": 80,
            "color": {"red": 0.1, "green": 0.2, "blue": 0.3},
            "comment": "source node",
            "bypass": True,
            "lock": True,
            "viewer": True,
            "expose": False,
            "display": False,
            "render": False,
        },
    }


def test_operator_state_set_rolls_back_the_whole_patch_when_touchdesigner_clamps() -> None:
    class WidthClampingOperator(FakeOperator):
        @property
        def nodeWidth(self):
            return self._node_width

        @nodeWidth.setter
        def nodeWidth(self, value):
            self._node_width = max(54, value)

    operator = WidthClampingOperator("/project1/source", family="TOP")
    control = make_control({operator.path: operator}.get)

    with pytest.raises(module.AgentCommandError, match="operator_state_failed"):
        control.execute(
            {
                "name": "ops.state.set",
                "input": {
                    "operator_path": operator.path,
                    "node_x": 123,
                    "node_width": 1,
                },
            }
        )

    assert operator.nodeX == 0
    assert operator.nodeWidth == 130


def test_operator_state_set_reports_a_distinct_rollback_failure() -> None:
    class RollbackRejectingOperator(FakeOperator):
        reject_comment = False

        @property
        def comment(self):
            return self._comment

        @comment.setter
        def comment(self, value):
            if self.reject_comment:
                raise RuntimeError("comment write rejected")
            self._comment = value

    operator = RollbackRejectingOperator("/project1/source", family="TOP")
    operator.reject_comment = True

    with pytest.raises(module.AgentCommandError, match="operator_state_rollback_failed"):
        make_control({operator.path: operator}.get).execute(
            {
                "name": "ops.state.set",
                "input": {
                    "operator_path": operator.path,
                    "node_x": 123,
                    "comment": "cannot apply",
                },
            }
        )


def test_operator_state_set_reports_unknown_when_the_operator_disappears() -> None:
    class DisappearingOperator(FakeOperator):
        disappear_on_node_x = False

        @property
        def nodeX(self):
            return self._node_x

        @nodeX.setter
        def nodeX(self, value):
            if self.disappear_on_node_x:
                self.destroyed = True
                raise RuntimeError("operator disappeared")
            self._node_x = value

    operator = DisappearingOperator("/project1/source", family="TOP")
    operator.disappear_on_node_x = True
    lookup = lambda path: operator if path == operator.path and not operator.destroyed else None

    with pytest.raises(module.AgentCommandError, match="operator_state_outcome_unknown"):
        make_control(lookup).execute(
            {
                "name": "ops.state.set",
                "input": {"operator_path": operator.path, "node_x": 123},
            }
        )


@pytest.mark.parametrize(
    "path", ["/", "/project1", "/project1/td_agent", "/project1/td_agent/internal"]
)
def test_operator_state_set_protects_root_and_the_whole_agent_component_tree(path: str) -> None:
    operator = FakeOperator(path)
    control = OperatorControl(
        lambda candidate: operator if candidate == path else None,
        RUNTIME_OPERATOR_CATALOG,
        protected_path="/project1/td_agent",
    )

    with pytest.raises(module.AgentCommandError, match="operator_mutation_forbidden"):
        control.execute(
            {
                "name": "ops.state.set",
                "input": {"operator_path": path, "comment": "forbidden"},
            }
        )


def test_text_dat_get_is_lossless_bounded_and_exactly_typed() -> None:
    text_dat = FakeTextDat("/project1/notes", "繁體\n")
    result = make_control({text_dat.path: text_dat}.get).execute(
        {"name": "dat.text.get", "input": {"operator_path": text_dat.path, "max_bytes": 32}}
    )

    assert result == {
        "operator_path": text_dat.path,
        "op_type": "textDAT",
        "dat_kind": "text",
        "text": "繁體\n",
        "utf8_bytes": 7,
    }

    with pytest.raises(module.AgentCommandError, match="result_too_large"):
        make_control({text_dat.path: text_dat}.get).execute(
            {"name": "dat.text.get", "input": {"operator_path": text_dat.path, "max_bytes": 6}}
        )
    wrong = FakeTableDat("/project1/not_text", [["a"]])
    with pytest.raises(module.AgentCommandError, match="dat_type_mismatch"):
        make_control({wrong.path: wrong}.get).execute(
            {"name": "dat.text.get", "input": {"operator_path": wrong.path, "max_bytes": 32}}
        )


def test_text_get_reads_callbacks_of_execute_family_dats_but_set_stays_text_dat_only() -> None:
    callbacks = FakeTextDat("/project1/active1/chopexec1", "def onOffToOn(channel):\n")
    callbacks.OPType = "chopexecuteDAT"
    control = make_control({callbacks.path: callbacks}.get)

    result = control.execute(
        {"name": "dat.text.get", "input": {"operator_path": callbacks.path, "max_bytes": 64}}
    )
    assert result["op_type"] == "chopexecuteDAT"
    assert result["text"] == "def onOffToOn(channel):\n"
    with pytest.raises(module.AgentCommandError, match="dat_type_mismatch"):
        control.execute(
            {"name": "dat.text.set", "input": {"operator_path": callbacks.path, "text": "x"}}
        )


def test_text_dat_set_verifies_and_rolls_back_the_complete_content() -> None:
    class CorrectingTextDat(FakeTextDat):
        correct = False

        @property
        def text(self):
            return self._text

        @text.setter
        def text(self, value):
            self._text = value.upper() if self.correct and value != "before" else value

    text_dat = CorrectingTextDat("/project1/notes", "before")
    text_dat.correct = True

    with pytest.raises(module.AgentCommandError, match="text_dat_write_failed"):
        make_control({text_dat.path: text_dat}.get).execute(
            {"name": "dat.text.set", "input": {"operator_path": text_dat.path, "text": "after"}}
        )
    assert text_dat.text == "before"


@pytest.mark.parametrize("file,syncfile", [("notes.txt", False), ("", True)])
def test_text_dat_set_rejects_external_file_modes(file: str, syncfile: bool) -> None:
    text_dat = FakeTextDat("/project1/notes", "before", file=file, syncfile=syncfile)
    with pytest.raises(module.AgentCommandError, match="dat_content_not_writable"):
        make_control({text_dat.path: text_dat}.get).execute(
            {"name": "dat.text.set", "input": {"operator_path": text_dat.path, "text": "after"}}
        )
    assert text_dat.text == "before"


def test_text_dat_set_reports_distinct_rollback_and_unknown_outcomes() -> None:
    class RollbackRejectingTextDat(FakeTextDat):
        @property
        def text(self):
            return self._text

        @text.setter
        def text(self, value):
            if getattr(self, "reject_before", False) and value == "before":
                raise RuntimeError("rollback rejected")
            self._text = str(value).upper() if getattr(self, "correct", False) else value

    rollback = RollbackRejectingTextDat("/project1/rollback", "before")
    rollback.correct = True
    rollback.reject_before = True
    with pytest.raises(module.AgentCommandError, match="text_dat_rollback_failed"):
        make_control({rollback.path: rollback}.get).execute(
            {"name": "dat.text.set", "input": {"operator_path": rollback.path, "text": "after"}}
        )

    class DisappearingTextDat(FakeTextDat):
        @property
        def text(self):
            return self._text

        @text.setter
        def text(self, value):
            self._text = str(value).upper() if getattr(self, "correct", False) else value

    disappearing = DisappearingTextDat("/project1/disappearing", "before")
    disappearing.correct = True
    alive = True

    def lookup(path):
        nonlocal alive
        if path != disappearing.path or not alive:
            return None
        alive = False
        return disappearing

    with pytest.raises(module.AgentCommandError, match="text_dat_outcome_unknown"):
        make_control(lookup).execute(
            {
                "name": "dat.text.set",
                "input": {"operator_path": disappearing.path, "text": "after"},
            }
        )


def test_table_dat_get_returns_an_explicit_bounded_window_and_dimensions() -> None:
    table = FakeTableDat("/project1/grid", [["a", "b", "c"], ["甲", "", "丙"]])
    result = make_control({table.path: table}.get).execute(
        {
            "name": "dat.table.get",
            "input": {
                "operator_path": table.path,
                "row_offset": 1,
                "column_offset": 1,
                "row_count": 4,
                "column_count": 4,
                "max_bytes": 32,
            },
        }
    )

    assert result == {
        "operator_path": table.path,
        "dat_kind": "table",
        "total_rows": 2,
        "total_columns": 3,
        "row_offset": 1,
        "column_offset": 1,
        "rows": [["", "丙"]],
        "utf8_bytes": 3,
    }

    oversized_cell = FakeTableDat("/project1/large", [["x" * (MAX_TABLE_CELL_BYTES + 1)]])
    with pytest.raises(module.AgentCommandError, match="result_too_large"):
        make_control({oversized_cell.path: oversized_cell}.get).execute(
            {
                "name": "dat.table.get",
                "input": {
                    "operator_path": oversized_cell.path,
                    "row_offset": 0,
                    "column_offset": 0,
                    "row_count": 1,
                    "column_count": 1,
                    "max_bytes": MAX_DAT_CONTENT_BYTES,
                },
            }
        )


def test_derived_table_read_is_bounded_but_writes_remain_rejected() -> None:
    table = FakeTableDat("/project1/readback", [["alpha", "0.75"], ["beta", "0.25"]])
    table.OPType = "choptoDAT"
    control = make_control({table.path: table}.get)
    result = control.execute(
        {
            "name": "dat.table.get",
            "input": {
                "operator_path": table.path,
                "row_offset": 0,
                "column_offset": 0,
                "row_count": 1,
                "column_count": 2,
                "max_bytes": 32,
            },
        }
    )
    assert result["rows"] == [["alpha", "0.75"]]
    assert result["total_rows"] == 2
    with pytest.raises(module.AgentCommandError, match="dat_type_mismatch"):
        control.execute(
            {
                "name": "dat.table.replace",
                "input": {
                    "operator_path": table.path,
                    "rows": [["overwritten"]],
                },
            }
        )
    table.isTable = False
    with pytest.raises(module.AgentCommandError, match="dat_type_mismatch"):
        control.execute({"name": "dat.table.get", "input": {"operator_path": table.path}})


def test_table_dat_replace_and_patch_return_exact_verified_complete_state() -> None:
    table = FakeTableDat("/project1/grid", [["old"]])
    control = make_control({table.path: table}.get)

    replaced = control.execute(
        {
            "name": "dat.table.replace",
            "input": {"operator_path": table.path, "rows": [["a", "b"], ["c", "d"]]},
        }
    )
    patched = control.execute(
        {
            "name": "dat.table.patch",
            "input": {
                "operator_path": table.path,
                "row_offset": 0,
                "column_offset": 1,
                "rows": [["甲"], [""]],
            },
        }
    )

    assert replaced["rows"] == [["a", "b"], ["c", "d"]]
    assert patched["rows"] == [["a", "甲"], ["c", ""]]
    assert patched["total_rows"] == 2
    assert patched["total_columns"] == 2

    cleared = control.execute(
        {
            "name": "dat.table.replace",
            "input": {"operator_path": table.path, "rows": []},
        }
    )
    assert cleared["rows"] == []
    assert cleared["total_rows"] == 0
    assert cleared["total_columns"] == 0


@pytest.mark.parametrize(
    "path", ["/", "/project1", "/project1/td_agent", "/project1/td_agent/internal"]
)
def test_dat_mutations_protect_root_and_the_whole_agent_component_tree(path: str) -> None:
    text_dat = FakeTextDat(path, "before")
    control = OperatorControl(
        lambda candidate: text_dat if candidate == path else None,
        RUNTIME_OPERATOR_CATALOG,
        protected_path="/project1/td_agent",
    )
    with pytest.raises(module.AgentCommandError, match="operator_mutation_forbidden"):
        control.execute({"name": "dat.text.set", "input": {"operator_path": path, "text": "after"}})


def test_table_dat_mutations_reject_external_file_modes() -> None:
    table = FakeTableDat("/project1/grid", [["before"]], file="grid.csv", syncfile=True)
    with pytest.raises(module.AgentCommandError, match="dat_content_not_writable"):
        make_control({table.path: table}.get).execute(
            {
                "name": "dat.table.replace",
                "input": {"operator_path": table.path, "rows": [["after"]]},
            }
        )
    assert table._rows == [["before"]]


@pytest.mark.parametrize("mode", ["locked", "replicated", "cloned"])
def test_dat_mutations_reject_read_only_and_generated_modes(mode: str) -> None:
    table = FakeTableDat("/project1/generated/grid", [["before"]])
    if mode == "locked":
        table.lock = True
    elif mode == "replicated":
        table.replicator = object()
    else:
        clone_parent = SimpleNamespace(
            par=SimpleNamespace(clone=FakeDatParameter("/project1/template")),
            parent=lambda: None,
        )
        table.parent = lambda: clone_parent
    with pytest.raises(module.AgentCommandError, match="dat_content_not_writable"):
        make_control({table.path: table}.get).execute(
            {
                "name": "dat.table.replace",
                "input": {"operator_path": table.path, "rows": [["after"]]},
            }
        )
    assert table._rows == [["before"]]


def test_dat_mutation_reports_unknown_if_operator_disappears_during_rollback() -> None:
    class VanishingRollbackTextDat(FakeTextDat):
        @property
        def text(self):
            return self._text

        @text.setter
        def text(self, value):
            if getattr(self, "restoring", False) and value == "before":
                self.alive = False
                raise RuntimeError("operator vanished")
            self._text = str(value).upper() if getattr(self, "correct", False) else value

    text = VanishingRollbackTextDat("/project1/notes", "before")
    text.alive = True
    text.correct = True
    text.restoring = True
    lookup = lambda path: text if path == text.path and text.alive else None
    with pytest.raises(module.AgentCommandError, match="text_dat_outcome_unknown"):
        make_control(lookup).execute(
            {"name": "dat.text.set", "input": {"operator_path": text.path, "text": "after"}}
        )


def test_dat_mutations_reject_unbounded_prior_content_before_writing() -> None:
    text = FakeTextDat("/project1/notes", "x" * (MAX_DAT_CONTENT_BYTES + 1))
    with pytest.raises(module.AgentCommandError, match="dat_content_too_large"):
        make_control({text.path: text}.get).execute(
            {"name": "dat.text.set", "input": {"operator_path": text.path, "text": "small"}}
        )
    assert len(text.text) == MAX_DAT_CONTENT_BYTES + 1

    table = FakeTableDat("/project1/grid", [[""] for _ in range(MAX_TABLE_ROWS + 1)])
    with pytest.raises(module.AgentCommandError, match="dat_content_too_large"):
        make_control({table.path: table}.get).execute(
            {
                "name": "dat.table.replace",
                "input": {"operator_path": table.path, "rows": [["small"]]},
            }
        )
    assert table.numRows == MAX_TABLE_ROWS + 1


def test_table_dat_patch_rejects_resize_and_replace_rolls_back_all_dimensions() -> None:
    class CorrectingTableDat(FakeTableDat):
        correct = False

        def __getitem__(self, indexes):
            cell = super().__getitem__(indexes)
            if not self.correct:
                return cell

            class CorrectingCell:
                @property
                def val(self):
                    return cell.val

                @val.setter
                def val(self, value):
                    value = str(value)
                    cell.val = value.upper() if value not in {"old", "state"} else value

            return CorrectingCell()

    table = CorrectingTableDat("/project1/grid", [["old", "state"]])
    control = make_control({table.path: table}.get)
    with pytest.raises(module.AgentCommandError, match="table_dat_patch_out_of_bounds"):
        control.execute(
            {
                "name": "dat.table.patch",
                "input": {
                    "operator_path": table.path,
                    "row_offset": 1,
                    "column_offset": 0,
                    "rows": [["x"]],
                },
            }
        )

    table.correct = True
    with pytest.raises(module.AgentCommandError, match="table_dat_write_failed"):
        control.execute(
            {
                "name": "dat.table.replace",
                "input": {"operator_path": table.path, "rows": [["new"], ["rows"]]},
            }
        )
    assert table._rows == [["old", "state"]]


def test_connections_inventory_reports_every_regular_connector_and_exact_endpoint() -> None:
    source = FakeOperator("/project1/source", family="TOP", outputs=2)
    target = FakeOperator("/project1/target", family="TOP", inputs=2)
    source.outputConnectors[1].connect(target.inputConnectors[0])
    operators = {item.path: item for item in (source, target)}

    result = make_control(operators.get).execute(
        {
            "name": "ops.connections",
            "input": {"operator_path": source.path, "max_connections": 8},
        }
    )

    assert result == {
        "operator_path": "/project1/source",
        "inputs": [],
        "outputs": [
            {"output_index": 0, "description": "connector 0", "connections": []},
            {
                "output_index": 1,
                "description": "connector 1",
                "connections": [{"target_path": "/project1/target", "input_index": 0}],
            },
        ],
        "connection_count": 1,
    }

    target_result = make_control(operators.get).execute(
        {
            "name": "ops.connections",
            "input": {"operator_path": target.path, "max_connections": 8},
        }
    )
    assert target_result["inputs"] == [
        {
            "input_index": 0,
            "description": "connector 0",
            "connection": {"source_path": "/project1/source", "output_index": 1},
        },
        {"input_index": 1, "description": "connector 1", "connection": None},
    ]


def test_connections_inventory_rejects_an_overflow_instead_of_truncating() -> None:
    source = FakeOperator("/project1/source", family="TOP", outputs=1)
    targets = [FakeOperator(f"/project1/target{i}", family="TOP", inputs=1) for i in range(2)]
    for target in targets:
        source.outputConnectors[0].connect(target.inputConnectors[0])

    with pytest.raises(module.AgentCommandError, match="result_too_large"):
        make_control({source.path: source}.get).execute(
            {
                "name": "ops.connections",
                "input": {"operator_path": source.path, "max_connections": 1},
            }
        )


def test_hierarchy_connections_inventory_is_typed_bounded_and_distinct() -> None:
    parent = FakeOperator("/project1/parent", hierarchy_kind="object")
    first = FakeOperator("/project1/first", hierarchy_kind="object")
    second = FakeOperator("/project1/second", hierarchy_kind="object")
    parent.outputCOMPConnectors[0].connect(first.inputCOMPConnectors[0])
    parent.outputCOMPConnectors[0].connect(second.inputCOMPConnectors[0])
    operators = {operator.path: operator for operator in (parent, first, second)}
    control = make_control(operators.get)

    result = control.execute(
        {
            "name": "ops.hierarchy.connections",
            "input": {"operator_path": parent.path, "max_connections": 2},
        }
    )

    assert result == {
        "operator_path": "/project1/parent",
        "hierarchy_kind": "object",
        "inputs": [
            {
                "input_index": 0,
                "description": "hierarchy connector 0",
                "connection": None,
            }
        ],
        "outputs": [
            {
                "output_index": 0,
                "description": "hierarchy connector 0",
                "connections": [
                    {"target_path": "/project1/first", "input_index": 0},
                    {"target_path": "/project1/second", "input_index": 0},
                ],
            }
        ],
        "connection_count": 2,
    }

    with pytest.raises(module.AgentCommandError, match="result_too_large"):
        control.execute(
            {
                "name": "ops.hierarchy.connections",
                "input": {"operator_path": parent.path, "max_connections": 1},
            }
        )


def test_hierarchy_connect_requires_compatible_comps_and_verifies_no_op() -> None:
    parent = FakeOperator("/project1/parent", hierarchy_kind="object")
    child = FakeOperator("/project1/child", hierarchy_kind="object")
    panel = FakeOperator("/project1/panel", hierarchy_kind="panel")
    dat = FakeOperator("/project1/dat", family="DAT")
    nested = FakeOperator("/project1/group/nested", hierarchy_kind="object")
    operators = {operator.path: operator for operator in (parent, child, panel, dat, nested)}
    control = make_control(operators.get)
    payload = {
        "source_path": parent.path,
        "target_path": child.path,
        "output_index": 0,
        "input_index": 0,
        "replace": False,
    }

    connected = control.execute({"name": "ops.hierarchy.connect", "input": payload})
    assert connected == {
        "source_path": parent.path,
        "target_path": child.path,
        "output_index": 0,
        "input_index": 0,
        "connected": True,
        "replaced": False,
        "previous_connection": None,
    }
    assert control.execute({"name": "ops.hierarchy.connect", "input": payload}) == {
        "source_path": parent.path,
        "target_path": child.path,
        "output_index": 0,
        "input_index": 0,
        "connected": True,
        "replaced": False,
        "previous_connection": {
            "source_path": "/project1/parent",
            "output_index": 0,
        },
    }

    for source, target, error in (
        (parent, panel, "hierarchy_kind_mismatch"),
        (dat, child, "hierarchy_comp_required"),
        (
            nested,
            child,
            "hierarchy_parent_mismatch",
        ),
    ):
        with pytest.raises(module.AgentCommandError, match=error):
            control.execute(
                {
                    "name": "ops.hierarchy.connect",
                    "input": {**payload, "source_path": source.path, "target_path": target.path},
                }
            )


@pytest.mark.parametrize(
    ("source_path", "target_path"),
    [
        ("/", "/project1/child"),
        ("/project1", "/project1/child"),
        ("/project1/td_agent", "/project1/child"),
        ("/project1/td_agent/internal", "/project1/child"),
    ],
)
def test_hierarchy_mutation_protects_root_and_agent_tree(source_path, target_path) -> None:
    source = FakeOperator(source_path, hierarchy_kind="object")
    target = FakeOperator(target_path, hierarchy_kind="object")
    operators = {operator.path: operator for operator in (source, target)}
    control = OperatorControl(
        operators.get, RUNTIME_OPERATOR_CATALOG, protected_path="/project1/td_agent"
    )

    with pytest.raises(module.AgentCommandError, match="operator_mutation_forbidden"):
        control.execute(
            {
                "name": "ops.hierarchy.connect",
                "input": {
                    "source_path": source.path,
                    "target_path": target.path,
                    "output_index": 0,
                    "input_index": 0,
                    "replace": False,
                },
            }
        )


def test_hierarchy_replace_restores_exact_prior_connection_after_failure() -> None:
    first = FakeOperator("/project1/first", hierarchy_kind="object")
    second = FakeOperator("/project1/second", hierarchy_kind="object")
    child = FakeOperator("/project1/child", hierarchy_kind="object")
    operators = {operator.path: operator for operator in (first, second, child)}
    control = make_control(operators.get)
    first.outputCOMPConnectors[0].connect(child.inputCOMPConnectors[0])
    original_connect = second.outputCOMPConnectors[0].connect

    def reject_new_connection(target) -> None:
        target.disconnect()
        raise RuntimeError("rejected")

    second.outputCOMPConnectors[0].connect = reject_new_connection
    with pytest.raises(module.AgentCommandError, match="hierarchy_connector_replace_failed"):
        control.execute(
            {
                "name": "ops.hierarchy.connect",
                "input": {
                    "source_path": second.path,
                    "target_path": child.path,
                    "output_index": 0,
                    "input_index": 0,
                    "replace": True,
                },
            }
        )
    assert child.inputCOMPConnectors[0].connections[0].owner is first
    assert first.outputCOMPConnectors[0].connections[0].owner is child
    second.outputCOMPConnectors[0].connect = original_connect


def test_hierarchy_connect_rejects_cycles_before_mutation() -> None:
    parent = FakeOperator("/project1/parent", hierarchy_kind="object")
    child = FakeOperator("/project1/child", hierarchy_kind="object")
    parent.outputCOMPConnectors[0].connect(child.inputCOMPConnectors[0])
    operators = {operator.path: operator for operator in (parent, child)}
    control = make_control(operators.get)

    with pytest.raises(module.AgentCommandError, match="hierarchy_cycle"):
        control.execute(
            {
                "name": "ops.hierarchy.connect",
                "input": {
                    "source_path": child.path,
                    "target_path": parent.path,
                    "output_index": 0,
                    "input_index": 0,
                    "replace": False,
                },
            }
        )
    assert child.inputCOMPConnectors[0].connections[0].owner is parent
    assert parent.inputCOMPConnectors[0].connections == []


def test_hierarchy_replace_distinguishes_rollback_failure_and_unknown_outcome() -> None:
    first = FakeOperator("/project1/first", hierarchy_kind="object")
    second = FakeOperator("/project1/second", hierarchy_kind="object")
    child = FakeOperator("/project1/child", hierarchy_kind="object")
    operators = {operator.path: operator for operator in (first, second, child)}
    control = make_control(operators.get)
    first.outputCOMPConnectors[0].connect(child.inputCOMPConnectors[0])
    first.outputCOMPConnectors[0].connect = lambda _: (_ for _ in ()).throw(
        RuntimeError("rollback rejected")
    )

    def reject_replacement(target) -> None:
        target.disconnect()
        raise RuntimeError("replacement rejected")

    second.outputCOMPConnectors[0].connect = reject_replacement
    payload = {
        "source_path": second.path,
        "target_path": child.path,
        "output_index": 0,
        "input_index": 0,
        "replace": True,
    }
    with pytest.raises(
        module.AgentCommandError, match="hierarchy_connector_replace_rollback_failed"
    ):
        control.execute({"name": "ops.hierarchy.connect", "input": payload})

    first.outputCOMPConnectors[0].connect = FakeHierarchyConnector.connect.__get__(
        first.outputCOMPConnectors[0], FakeHierarchyConnector
    )
    first.outputCOMPConnectors[0].connect(child.inputCOMPConnectors[0])

    def disappear_during_replacement(target) -> None:
        target.disconnect()
        operators.pop(child.path)
        raise RuntimeError("target disappeared")

    second.outputCOMPConnectors[0].connect = disappear_during_replacement
    with pytest.raises(module.AgentCommandError, match="hierarchy_connector_outcome_unknown"):
        control.execute({"name": "ops.hierarchy.connect", "input": payload})


def test_hierarchy_success_readback_rechecks_live_endpoint_identity() -> None:
    source = FakeOperator("/project1/source", hierarchy_kind="object")
    target = FakeOperator("/project1/target", hierarchy_kind="object")
    operators = {operator.path: operator for operator in (source, target)}
    control = make_control(operators.get)
    source_connect = source.outputCOMPConnectors[0].connect

    def connect_then_remove_target(target_connector) -> None:
        source_connect(target_connector)
        operators.pop(target.path)

    source.outputCOMPConnectors[0].connect = connect_then_remove_target
    payload = {
        "source_path": source.path,
        "target_path": target.path,
        "output_index": 0,
        "input_index": 0,
        "replace": False,
    }
    with pytest.raises(module.AgentCommandError, match="hierarchy_connector_outcome_unknown"):
        control.execute({"name": "ops.hierarchy.connect", "input": payload})

    operators[target.path] = target
    source.outputCOMPConnectors[0].connect = source_connect
    target.inputCOMPConnectors[0].disconnect()
    source_connect(target.inputCOMPConnectors[0])
    target_disconnect = target.inputCOMPConnectors[0].disconnect

    def disconnect_then_remove_source() -> None:
        target_disconnect()
        operators.pop(source.path)

    target.inputCOMPConnectors[0].disconnect = disconnect_then_remove_source
    disconnect_payload = {key: value for key, value in payload.items() if key != "replace"}
    with pytest.raises(module.AgentCommandError, match="hierarchy_connector_outcome_unknown"):
        control.execute({"name": "ops.hierarchy.disconnect", "input": disconnect_payload})


def test_hierarchy_replace_reports_unknown_when_prior_source_disappears() -> None:
    first = FakeOperator("/project1/first", hierarchy_kind="object")
    second = FakeOperator("/project1/second", hierarchy_kind="object")
    child = FakeOperator("/project1/child", hierarchy_kind="object")
    operators = {operator.path: operator for operator in (first, second, child)}
    control = make_control(operators.get)
    first.outputCOMPConnectors[0].connect(child.inputCOMPConnectors[0])

    def reject_and_remove_prior(target) -> None:
        target.disconnect()
        operators.pop(first.path)
        raise RuntimeError("replacement rejected")

    second.outputCOMPConnectors[0].connect = reject_and_remove_prior
    with pytest.raises(module.AgentCommandError, match="hierarchy_connector_outcome_unknown"):
        control.execute(
            {
                "name": "ops.hierarchy.connect",
                "input": {
                    "source_path": second.path,
                    "target_path": child.path,
                    "output_index": 0,
                    "input_index": 0,
                    "replace": True,
                },
            }
        )


def test_hierarchy_disconnect_is_exact_and_structural_guards_include_hierarchy_edges() -> None:
    group = FakeOperator("/project1/group", hierarchy_kind="object")
    child = FakeOperator("/project1/child", hierarchy_kind="object")
    group.outputCOMPConnectors[0].connect(child.inputCOMPConnectors[0])
    operators = {operator.path: operator for operator in (group, child)}
    control = make_control(operators.get)

    with pytest.raises(module.AgentCommandError, match="operator_connected"):
        control.execute(
            {
                "name": "ops.destroy",
                "input": {
                    "operator_path": group.path,
                    "recursive": False,
                    "allow_connected": False,
                    "max_operators": 4,
                },
            }
        )

    disconnected = control.execute(
        {
            "name": "ops.hierarchy.disconnect",
            "input": {
                "source_path": group.path,
                "target_path": child.path,
                "output_index": 0,
                "input_index": 0,
            },
        }
    )
    assert disconnected["disconnected"] is True
    assert group.outputCOMPConnectors[0].connections == []
    assert child.inputCOMPConnectors[0].connections == []


def test_destroy_requires_explicit_subtree_and_connection_authorization() -> None:
    root = FakeOperator("/project1/group")
    child = FakeOperator("/project1/group/child", family="TOP", outputs=1)
    target = FakeOperator("/project1/group/target", family="TOP", inputs=1)
    child.outputConnectors[0].connect(target.inputConnectors[0])
    root.children = [child, target]
    operators = {item.path: item for item in (root, child, target)}
    lookup = lambda path: (
        operators.get(path)
        if operators.get(path) is not None and not operators[path].destroyed
        else None
    )
    control = OperatorControl(lookup, RUNTIME_OPERATOR_CATALOG, protected_path="/project1/td_agent")

    with pytest.raises(module.AgentCommandError, match="operator_not_empty"):
        control.execute(
            {
                "name": "ops.destroy",
                "input": {
                    "operator_path": root.path,
                    "recursive": False,
                    "allow_connected": False,
                    "max_operators": 10,
                },
            }
        )
    with pytest.raises(module.AgentCommandError, match="operator_connected"):
        control.execute(
            {
                "name": "ops.destroy",
                "input": {
                    "operator_path": root.path,
                    "recursive": True,
                    "allow_connected": False,
                    "max_operators": 10,
                },
            }
        )

    assert control.execute(
        {
            "name": "ops.destroy",
            "input": {
                "operator_path": root.path,
                "recursive": True,
                "allow_connected": True,
                "max_operators": 10,
            },
        }
    ) == {
        "operator_path": "/project1/group",
        "operator_count": 3,
        "detached_connections": [
            {
                "source_path": "/project1/group/child",
                "output_index": 0,
                "target_path": "/project1/group/target",
                "input_index": 0,
            }
        ],
        "destroyed": True,
    }


def _wired_group():
    root = FakeOperator("/project1/group")
    child = FakeOperator("/project1/group/child", op_type="noiseTOP", family="TOP", outputs=1)
    target = FakeOperator("/project1/group/target", op_type="nullTOP", family="TOP", inputs=1)
    outside = FakeOperator("/project1/outside", family="TOP", inputs=1)
    child.outputConnectors[0].connect(target.inputConnectors[0])
    child.outputConnectors[0].connect(outside.inputConnectors[0])
    root.children = [child, target]
    operators = {item.path: item for item in (root, child, target, outside)}
    lookup = lambda path: (
        operators.get(path)
        if operators.get(path) is not None and not operators[path].destroyed
        else None
    )
    control = OperatorControl(lookup, RUNTIME_OPERATOR_CATALOG, protected_path="/project1/td_agent")
    return control, lookup


def _summary_destroy(control):
    return control.execute(
        {
            "name": "ops.destroy",
            "input": {
                "operator_path": "/project1/group",
                "recursive": True,
                "allow_connected": True,
                "max_operators": 10,
                "inventory": "summary",
            },
        }
    )


def test_summary_destroy_reports_a_digest_and_only_boundary_connections() -> None:
    control, lookup = _wired_group()
    result = _summary_destroy(control)
    inventory = [
        {"path": "group", "op_type": "base"},
        {"path": "group/child", "op_type": "noiseTOP"},
        {"path": "group/target", "op_type": "nullTOP"},
    ]
    canonical = json.dumps(inventory, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
    assert result == {
        "operator_path": "/project1/group",
        "operator_count": 3,
        "inventory_sha256": hashlib.sha256(canonical.encode("ascii")).hexdigest(),
        "type_counts": {"base": 1, "noiseTOP": 1, "nullTOP": 1},
        "detached_connections": [
            {
                "source_path": "/project1/group/child",
                "output_index": 0,
                "target_path": "/project1/outside",
                "input_index": 0,
            }
        ],
        "destroyed": True,
    }
    assert lookup("/project1/group") is None


def test_summary_destroy_fails_before_mutation_when_boundary_connections_overflow() -> None:
    control, lookup = _wired_group()
    control.MAX_SUMMARY_BOUNDARY_CONNECTIONS = 0
    with pytest.raises(module.AgentCommandError, match="result_too_large"):
        _summary_destroy(control)
    assert lookup("/project1/group") is not None


@pytest.mark.parametrize("path", ["/", "/project1", "/project1/td_agent"])
def test_destroy_protects_root_agent_component_and_its_ancestors(path: str) -> None:
    operator = FakeOperator(path)
    control = OperatorControl(
        lambda candidate: operator if candidate == path else None,
        RUNTIME_OPERATOR_CATALOG,
        protected_path="/project1/td_agent",
    )

    with pytest.raises(module.AgentCommandError, match="operator_mutation_forbidden"):
        control.execute(
            {
                "name": "ops.destroy",
                "input": {
                    "operator_path": path,
                    "recursive": True,
                    "allow_connected": True,
                    "max_operators": 10,
                },
            }
        )


def test_copy_uses_an_exact_name_and_reports_unreplicated_boundary_connections() -> None:
    source = FakeOperator("/project1/source", op_type="constant", family="TOP", outputs=1)
    downstream = FakeOperator("/project1/downstream", family="TOP", inputs=1)
    target_parent = FakeOperator("/project1/group")
    source.outputConnectors[0].connect(downstream.inputConnectors[0])
    operators = {item.path: item for item in (source, downstream, target_parent)}

    def copy(source_operator, *, name, includeDocked):
        assert includeDocked is False
        created = FakeOperator(
            f"{target_parent.path}/{name}",
            op_type=source_operator.OPType,
            family=source_operator.family,
            outputs=len(source_operator.outputConnectors),
        )
        operators[created.path] = created
        target_parent.children.append(created)
        return created

    target_parent.copy = copy
    lookup = lambda path: (
        operators.get(path)
        if operators.get(path) is not None and not operators[path].destroyed
        else None
    )
    control = OperatorControl(lookup, RUNTIME_OPERATOR_CATALOG, protected_path="/project1/td_agent")

    assert control.execute(
        {
            "name": "ops.copy",
            "input": {
                "source_path": source.path,
                "target_parent_path": target_parent.path,
                "new_name": "copy",
                "node_x": 10,
                "node_y": 20,
                "include_docked": False,
                "max_operators": 10,
            },
        }
    ) == {
        "source_path": "/project1/source",
        "path": "/project1/group/copy",
        "name": "copy",
        "op_type": "constant",
        "family": "TOP",
        "operator_count": 1,
        "include_docked": False,
        "unreplicated_connections": [
            {
                "source_path": "/project1/source",
                "output_index": 0,
                "target_path": "/project1/downstream",
                "input_index": 0,
            }
        ],
    }
    assert operators["/project1/group/copy"].nodeX == 10
    assert operators["/project1/group/copy"].nodeY == 20


def test_copy_rolls_back_a_child_created_before_touchdesigner_raises() -> None:
    source = FakeOperator("/project1/source", family="TOP")
    target_parent = FakeOperator("/project1/group")
    operators = {item.path: item for item in (source, target_parent)}

    def copy(*_, **__):
        partial = FakeOperator("/project1/group/copy", family="TOP")
        operators[partial.path] = partial
        target_parent.children.append(partial)
        raise RuntimeError("TouchDesigner raised after creating the copy")

    target_parent.copy = copy
    lookup = lambda path: (
        operators.get(path)
        if operators.get(path) is not None and not operators[path].destroyed
        else None
    )

    with pytest.raises(module.AgentCommandError, match="operator_copy_failed"):
        OperatorControl(
            lookup, RUNTIME_OPERATOR_CATALOG, protected_path="/project1/td_agent"
        ).execute(
            {
                "name": "ops.copy",
                "input": {
                    "source_path": source.path,
                    "target_parent_path": target_parent.path,
                    "new_name": "copy",
                    "node_x": None,
                    "node_y": None,
                    "include_docked": False,
                    "max_operators": 10,
                },
            }
        )

    assert lookup("/project1/group/copy") is None


def test_copy_rejects_unverified_placement_and_rolls_back() -> None:
    source = FakeOperator("/project1/source", family="TOP")
    target_parent = FakeOperator("/project1/group")
    operators = {item.path: item for item in (source, target_parent)}

    class PlacementIgnoringOperator(FakeOperator):
        @property
        def nodeX(self):
            return 0

        @nodeX.setter
        def nodeX(self, value):
            del value

    def copy(source_operator, *, name, includeDocked):
        del includeDocked
        created = PlacementIgnoringOperator(
            f"{target_parent.path}/{name}",
            op_type=source_operator.OPType,
            family=source_operator.family,
        )
        operators[created.path] = created
        target_parent.children.append(created)
        return created

    target_parent.copy = copy
    lookup = lambda path: (
        operators.get(path)
        if operators.get(path) is not None and not operators[path].destroyed
        else None
    )

    with pytest.raises(module.AgentCommandError, match="operator_copy_failed"):
        OperatorControl(
            lookup, RUNTIME_OPERATOR_CATALOG, protected_path="/project1/td_agent"
        ).execute(
            {
                "name": "ops.copy",
                "input": {
                    "source_path": source.path,
                    "target_parent_path": target_parent.path,
                    "new_name": "copy",
                    "node_x": 10,
                    "node_y": None,
                    "include_docked": False,
                    "max_operators": 10,
                },
            }
        )

    assert lookup("/project1/group/copy") is None


def test_copy_requires_explicit_authorization_for_externally_docked_operators() -> None:
    source = FakeOperator("/project1/source", family="TOP")
    source.docked = [FakeOperator("/project1/source_callbacks", family="DAT")]
    target_parent = FakeOperator("/project1/group")
    operators = {item.path: item for item in (source, target_parent)}

    def copy(source_operator, *, name, includeDocked):
        assert includeDocked is True
        created = FakeOperator(
            f"{target_parent.path}/{name}",
            op_type=source_operator.OPType,
            family=source_operator.family,
        )
        operators[created.path] = created
        target_parent.children.append(created)
        return created

    target_parent.copy = copy
    control = OperatorControl(
        operators.get, RUNTIME_OPERATOR_CATALOG, protected_path="/project1/td_agent"
    )
    payload = {
        "source_path": source.path,
        "target_parent_path": target_parent.path,
        "new_name": "copy",
        "node_x": None,
        "node_y": None,
        "include_docked": False,
        "max_operators": 10,
    }

    with pytest.raises(module.AgentCommandError, match="operator_docked"):
        control.execute({"name": "ops.copy", "input": payload})

    payload["include_docked"] = True
    assert control.execute({"name": "ops.copy", "input": payload})["path"] == (
        "/project1/group/copy"
    )


def test_move_copies_then_destroys_and_reports_detached_boundary_connections() -> None:
    source = FakeOperator("/project1/source", op_type="constant", family="TOP", outputs=1)
    downstream = FakeOperator("/project1/downstream", family="TOP", inputs=1)
    target_parent = FakeOperator("/project1/group")
    source.outputConnectors[0].connect(downstream.inputConnectors[0])
    operators = {item.path: item for item in (source, downstream, target_parent)}

    def copy(source_operator, *, name, includeDocked):
        assert includeDocked is False
        created = FakeOperator(
            f"{target_parent.path}/{name}",
            op_type=source_operator.OPType,
            family=source_operator.family,
            outputs=len(source_operator.outputConnectors),
        )
        operators[created.path] = created
        target_parent.children.append(created)
        return created

    target_parent.copy = copy
    lookup = lambda path: (
        operators.get(path)
        if operators.get(path) is not None and not operators[path].destroyed
        else None
    )
    control = OperatorControl(lookup, RUNTIME_OPERATOR_CATALOG, protected_path="/project1/td_agent")
    payload = {
        "source_path": source.path,
        "target_parent_path": target_parent.path,
        "new_name": "moved",
        "node_x": None,
        "node_y": None,
        "allow_connected": False,
        "max_operators": 10,
    }

    with pytest.raises(module.AgentCommandError, match="operator_connected"):
        control.execute({"name": "ops.move", "input": payload})

    result = control.execute({"name": "ops.move", "input": {**payload, "allow_connected": True}})
    assert result == {
        "old_path": "/project1/source",
        "path": "/project1/group/moved",
        "name": "moved",
        "op_type": "constant",
        "family": "TOP",
        "operator_count": 1,
        "detached_connections": [
            {
                "source_path": "/project1/source",
                "output_index": 0,
                "target_path": "/project1/downstream",
                "input_index": 0,
            }
        ],
        "identity_preserved": False,
        "moved": True,
    }
    assert lookup("/project1/source") is None
    assert lookup("/project1/group/moved") is not None


def test_summary_move_reports_the_new_location_digest() -> None:
    source = FakeOperator("/project1/source", op_type="constant", family="TOP")
    target_parent = FakeOperator("/project1/group")
    operators = {item.path: item for item in (source, target_parent)}

    def copy(source_operator, *, name, includeDocked):
        created = FakeOperator(
            f"{target_parent.path}/{name}", op_type=source_operator.OPType, family="TOP"
        )
        operators[created.path] = created
        target_parent.children.append(created)
        return created

    target_parent.copy = copy
    lookup = lambda path: (
        operators.get(path)
        if operators.get(path) is not None and not operators[path].destroyed
        else None
    )
    control = OperatorControl(lookup, RUNTIME_OPERATOR_CATALOG, protected_path="/project1/td_agent")
    result = control.execute(
        {
            "name": "ops.move",
            "input": {
                "source_path": source.path,
                "target_parent_path": target_parent.path,
                "new_name": "moved",
                "allow_connected": False,
                "max_operators": 10,
                "inventory": "summary",
            },
        }
    )
    canonical = '[{"op_type":"constant","path":"moved"}]'
    assert result["inventory_sha256"] == hashlib.sha256(canonical.encode("ascii")).hexdigest()
    assert result["type_counts"] == {"constant": 1}
    assert result["detached_connections"] == []
    assert result["moved"] is True


def test_copy_rolls_back_an_inexact_touchdesigner_result() -> None:
    source = FakeOperator("/project1/source", family="TOP")
    target_parent = FakeOperator("/project1/group")
    operators = {item.path: item for item in (source, target_parent)}

    def copy(source_operator, *, name, includeDocked):
        created = FakeOperator(
            f"{target_parent.path}/{name}1",
            op_type=source_operator.OPType,
            family=source_operator.family,
        )
        operators[created.path] = created
        target_parent.children.append(created)
        return created

    target_parent.copy = copy
    lookup = lambda path: (
        operators.get(path)
        if operators.get(path) is not None and not operators[path].destroyed
        else None
    )
    control = OperatorControl(lookup, RUNTIME_OPERATOR_CATALOG)

    with pytest.raises(module.AgentCommandError, match="operator_copy_failed"):
        control.execute(
            {
                "name": "ops.copy",
                "input": {
                    "source_path": source.path,
                    "target_parent_path": target_parent.path,
                    "new_name": "copy",
                    "node_x": None,
                    "node_y": None,
                    "include_docked": False,
                    "max_operators": 10,
                },
            }
        )
    assert lookup("/project1/group/copy1") is None


def test_move_rolls_back_the_copy_when_source_deletion_fails() -> None:
    source = FakeOperator("/project1/source", family="TOP")
    target_parent = FakeOperator("/project1/group")
    operators = {item.path: item for item in (source, target_parent)}

    def copy(source_operator, *, name, includeDocked):
        created = FakeOperator(
            f"{target_parent.path}/{name}",
            op_type=source_operator.OPType,
            family=source_operator.family,
        )
        operators[created.path] = created
        target_parent.children.append(created)
        return created

    def fail_destroy():
        raise RuntimeError("destroy failed")

    target_parent.copy = copy
    source.destroy = fail_destroy
    lookup = lambda path: (
        operators.get(path)
        if operators.get(path) is not None and not operators[path].destroyed
        else None
    )
    control = OperatorControl(lookup, RUNTIME_OPERATOR_CATALOG)

    with pytest.raises(module.AgentCommandError, match="operator_move_failed"):
        control.execute(
            {
                "name": "ops.move",
                "input": {
                    "source_path": source.path,
                    "target_parent_path": target_parent.path,
                    "new_name": "moved",
                    "node_x": None,
                    "node_y": None,
                    "allow_connected": False,
                    "max_operators": 10,
                },
            }
        )
    assert lookup("/project1/source") is source
    assert lookup("/project1/group/moved") is None


def test_extension_reload_preserves_instance_identity_and_execution_records() -> None:
    owner = FakeOwner()
    first = AgentExt(owner)
    first.execution_records["request"] = {"phase": "reserved"}

    reloaded = AgentExt(owner)
    assert reloaded.instance_id == first.instance_id
    assert reloaded.execution_records == {"request": {"phase": "reserved"}}


def test_heartbeat_scheduler_generation_invalidates_stale_ticks() -> None:
    agent = AgentExt(FakeOwner())

    first = agent.start_heartbeat()
    second = agent.start_heartbeat()

    assert isinstance(first, str)
    assert first != second
    assert not agent.heartbeat_active(first)
    assert agent.heartbeat_active(second)
    agent.stop_heartbeat()
    assert not agent.heartbeat_active(second)


def test_stale_socket_close_does_not_invalidate_new_connection_generation() -> None:
    agent = AgentExt(FakeOwner())
    first = agent.begin_socket_generation()
    second = agent.begin_socket_generation()
    agent.connection_id = "new-connection"
    heartbeat = agent.start_heartbeat()

    assert first != second
    assert agent.end_socket_generation() is False
    assert agent.connection_id == "new-connection"
    assert agent.heartbeat_active(heartbeat)
    assert agent.end_socket_generation() is True
    assert agent.connection_id is None
    assert not agent.heartbeat_active(heartbeat)


def test_connection_rebind_updates_retained_envelopes_but_not_execution_identity() -> None:
    agent = AgentExt(FakeOwner())
    agent.execution_records["request"] = {
        "request_id": "request",
        "instance_id": agent.instance_id,
        "connection_id": "old-connection",
        "execution_id": "execution-1",
        "phase": "outcome",
        "outcome": {
            "request_id": "request",
            "instance_id": agent.instance_id,
            "connection_id": "old-connection",
            "execution_id": "execution-1",
            "status": "succeeded",
            "result": {},
            "error": None,
        },
    }

    agent.rebind_connection("new-connection")

    record = agent.execution_records["request"]
    assert agent.connection_id == "new-connection"
    assert record["connection_id"] == "new-connection"
    assert record["outcome"]["connection_id"] == "new-connection"
    assert record["execution_id"] == "execution-1"
    assert record["outcome"]["execution_id"] == "execution-1"


def test_extension_rejects_missing_touchdesigner_build() -> None:
    del builtins.app
    with pytest.raises(RuntimeError, match="app build"):
        AgentExt(FakeOwner())


def test_new_touchdesigner_runtime_session_creates_new_instance_identity() -> None:
    owner = FakeOwner()
    first = AgentExt(owner)
    original_session = builtins._td_cli_runtime_session_id
    try:
        builtins._td_cli_runtime_session_id = "new-runtime-session"
        restarted = AgentExt(owner)
        assert restarted.instance_id != first.instance_id
        assert restarted.execution_records == {}
    finally:
        builtins._td_cli_runtime_session_id = original_session


def test_replacing_agent_component_in_same_runtime_preserves_identity_and_records() -> None:
    first = AgentExt(FakeOwner())
    first.execution_records["request"] = {"phase": "reserved"}

    replacement = AgentExt(FakeOwner())
    assert replacement.instance_id == first.instance_id
    assert replacement.execution_records == {"request": {"phase": "reserved"}}


def test_sideloaded_agent_connection_generations_do_not_stop_each_other():
    first = AgentExt(FakeOwner())
    second = AgentExt(FakeOwner())
    first.begin_socket_generation()
    second.begin_socket_generation()
    second.rebind_connection("second-connection")
    generation = second.start_heartbeat()
    assert first.end_socket_generation() is True
    assert second.connection_id == "second-connection"
    assert second.heartbeat_active(generation)
    assert second.end_socket_generation() is True


def test_copied_connection_storage_is_reset_for_the_new_operator():
    import copy

    first_owner = FakeOwner()
    first = AgentExt(first_owner)
    first.begin_socket_generation()
    second_owner = FakeOwner()
    second_owner.values = copy.deepcopy(first_owner.values)
    second = AgentExt(second_owner)
    second.begin_socket_generation()
    second.rebind_connection("copied-connection")
    generation = second.start_heartbeat()
    assert second.end_socket_generation() is True
    assert second.connection_id is None
    assert not second.heartbeat_active(generation)


def test_phase_2_runtime_state_is_migrated_without_changing_instance_identity() -> None:
    instance_id = str(uuid.uuid4())
    builtins._td_cli_agent_state = {
        "runtime_session_id": builtins._td_cli_runtime_session_id,
        "instance_id": instance_id,
        "pending_results": {},
        "seen_commands": {},
    }

    upgraded = AgentExt(FakeOwner())
    upgraded._record_event("command.succeeded", "request-1")

    assert upgraded.instance_id == instance_id
    assert upgraded.events == [{"id": 1, "kind": "command.succeeded", "request_id": "request-1"}]


def test_agent_advertises_and_executes_all_typed_commands() -> None:
    root = FakeOperator("/project1")
    child_b = FakeOperator("/project1/z", op_type="null")
    child_a = FakeOperator("/project1/a", op_type="base")
    root.children = [child_b, child_a]
    root.par.display = FakeParameter(True)
    root.par.reset = FakeParameter(pulseable=True)
    operators = {item.path: item for item in (root, child_a, child_b)}
    agent = AgentExt(FakeOwner(), operator_lookup=operators.get)

    assert agent.registration_payload()["td_build"] == LOCKED_TOUCHDESIGNER_VERSION
    assert set(agent.registration_payload()["capabilities"]) == set(COMMAND_CATALOG.capabilities)
    assert agent.execute_command({"name": "ops.get", "input": {"operator_path": "/project1"}}) == {
        "path": "/project1",
        "name": "project1",
        "op_type": "base",
        "family": "COMP",
    }
    assert agent.execute_command(
        {"name": "ops.children", "input": {"operator_path": "/project1", "op_type": None}}
    ) == [
        {"path": "/project1/a", "name": "a", "op_type": "base", "family": "COMP"},
        {"path": "/project1/z", "name": "z", "op_type": "null", "family": "COMP"},
    ]
    assert (
        agent.execute_command(
            {
                "name": "parameters.set",
                "input": {
                    "operator_path": "/project1",
                    "parameter": "display",
                    "mode": "constant",
                    "value": False,
                },
            }
        )["value"]
        is False
    )
    assert (
        agent.execute_command(
            {
                "name": "parameters.get",
                "input": {"operator_path": "/project1", "parameter": "display"},
            }
        )["value_type"]
        == "boolean"
    )
    assert agent.execute_command(
        {
            "name": "parameters.pulse",
            "input": {"operator_path": "/project1", "parameter": "reset"},
        }
    ) == {"operator_path": "/project1", "parameter": "reset", "pulsed": True}
    assert root.par.reset.pulses == 1


def test_agent_creates_and_connects_a_bounded_basic_network() -> None:
    parent = FakeOperator("/project1")
    operators = {parent.path: parent}

    def lookup(path: str):
        for child in parent.children:
            operators[child.path] = child
        return operators.get(path)

    agent = AgentExt(FakeOwner(), operator_lookup=lookup)
    created = agent.execute_command(
        {
            "name": "ops.create",
            "input": {
                "parent_path": "/project1",
                "op_type": "constantTOP",
                "name": "source",
                "node_x": -100,
                "node_y": 25,
            },
        }
    )
    agent.execute_command(
        {
            "name": "ops.create",
            "input": {
                "parent_path": "/project1",
                "op_type": "nullTOP",
                "name": "output",
                "node_x": 100,
                "node_y": 25,
            },
        }
    )
    connected = agent.execute_command(
        {
            "name": "ops.connect",
            "input": {
                "source_path": "/project1/source",
                "target_path": "/project1/output",
                "output_index": 0,
                "input_index": 0,
            },
        }
    )

    assert created == {
        "path": "/project1/source",
        "name": "source",
        "op_type": "constantTOP",
        "family": "TOP",
        "catalog_status": "supported",
    }
    assert operators["/project1/source"].nodeX == -100
    assert operators["/project1/source"].nodeY == 25
    assert connected == {
        "source_path": "/project1/source",
        "target_path": "/project1/output",
        "output_index": 0,
        "input_index": 0,
        "connected": True,
        "replaced": False,
        "previous_connection": None,
    }
    connection = operators["/project1/output"].inputConnectors[0].connections[0]
    assert (connection.owner.path, connection.index, connection.isOutput) == (
        "/project1/source",
        0,
        True,
    )

    with pytest.raises(module.AgentCommandError, match="operator_already_exists"):
        agent.execute_command(
            {
                "name": "ops.create",
                "input": {
                    "parent_path": "/project1",
                    "op_type": "constantTOP",
                    "name": "source",
                    "node_x": 0,
                    "node_y": 0,
                },
            }
        )

    with pytest.raises(module.AgentCommandError, match="connector_occupied"):
        agent.execute_command(
            {
                "name": "ops.connect",
                "input": {
                    "source_path": "/project1/source",
                    "target_path": "/project1/output",
                    "output_index": 0,
                    "input_index": 0,
                },
            }
        )


def test_agent_create_enforces_embedded_operator_catalog() -> None:
    parent = FakeOperator("/project1")

    def lookup(path: str):
        return next(
            (item for item in [parent, *parent.children] if item.path == path),
            None,
        )

    agent = AgentExt(FakeOwner(), operator_lookup=lookup)
    conditional = {
        "parent_path": parent.path,
        "op_type": "videodeviceinTOP",
        "name": "camera",
        "node_x": 0,
        "node_y": 0,
        "allow_conditional": False,
    }
    with pytest.raises(module.AgentCommandError, match="operator_type_conditional"):
        agent.execute_command({"name": "ops.create", "input": conditional})

    created = agent.execute_command(
        {"name": "ops.create", "input": {**conditional, "allow_conditional": True}}
    )
    assert created["catalog_status"] == "conditional"

    with pytest.raises(module.AgentCommandError, match="operator_type_unsupported"):
        agent.execute_command(
            {
                "name": "ops.create",
                "input": {
                    **conditional,
                    "op_type": "futureTOP",
                    "name": "future",
                    "allow_conditional": True,
                },
            }
        )


def test_operator_control_renames_exactly_and_rejects_collision() -> None:
    class RenameOperator(FakeOperator):
        def __init__(self, path: str) -> None:
            self._name = path.rsplit("/", 1)[-1]
            super().__init__(path)

        @property
        def name(self):
            return self._name

        @name.setter
        def name(self, value):
            self._name = value
            self.path = self.path.rsplit("/", 1)[0] + "/" + value

    operator = RenameOperator("/project1/source")
    occupied = RenameOperator("/project1/occupied")

    def lookup(path: str):
        return next((item for item in (operator, occupied) if item.path == path), None)

    control = make_control(lookup)
    assert control.execute(
        {"name": "ops.rename", "input": {"operator_path": operator.path, "new_name": "renamed"}}
    ) == {
        "old_path": "/project1/source",
        "path": "/project1/renamed",
        "old_name": "source",
        "name": "renamed",
        "renamed": True,
    }

    with pytest.raises(module.AgentCommandError, match="operator_already_exists"):
        control.execute(
            {
                "name": "ops.rename",
                "input": {"operator_path": operator.path, "new_name": "occupied"},
            }
        )


def test_rename_failure_rolls_back_or_reports_uncertain_state() -> None:
    class CorrectingOperator:
        family = "TOP"
        OPType = "nullTOP"

        def __init__(self, *, rollback_fails: bool) -> None:
            self.path = "/project1/source"
            self._name = "source"
            self.rollback_fails = rollback_fails

        @property
        def name(self):
            return self._name

        @name.setter
        def name(self, value):
            if value == "source" and self.rollback_fails:
                raise RuntimeError("rollback rejected")
            actual = value if value == "source" else value + "1"
            self._name = actual
            self.path = "/project1/" + actual

    restored = CorrectingOperator(rollback_fails=False)
    with pytest.raises(module.AgentCommandError, match="operator_rename_failed"):
        make_control(lambda _: restored).execute(
            {
                "name": "ops.rename",
                "input": {"operator_path": restored.path, "new_name": "renamed"},
            }
        )
    assert (restored.path, restored.name) == ("/project1/source", "source")

    uncertain = CorrectingOperator(rollback_fails=True)
    with pytest.raises(module.AgentCommandError, match="operator_rename_rollback_failed"):
        make_control(lambda _: uncertain).execute(
            {
                "name": "ops.rename",
                "input": {"operator_path": uncertain.path, "new_name": "renamed"},
            }
        )


def test_operator_control_disconnects_exactly_and_replaces_input_connection() -> None:
    first = FakeOperator("/project1/first", family="TOP", outputs=1)
    second = FakeOperator("/project1/second", family="TOP", outputs=1)
    target = FakeOperator("/project1/target", family="TOP", inputs=1)
    operators = {item.path: item for item in (first, second, target)}
    control = make_control(operators.get)
    first.outputConnectors[0].connect(target.inputConnectors[0])

    with pytest.raises(module.AgentCommandError, match="connection_not_found"):
        control.execute(
            {
                "name": "ops.disconnect",
                "input": {
                    "source_path": second.path,
                    "target_path": target.path,
                    "output_index": 0,
                    "input_index": 0,
                },
            }
        )

    assert (
        control.execute(
            {
                "name": "ops.disconnect",
                "input": {
                    "source_path": first.path,
                    "target_path": target.path,
                    "output_index": 0,
                    "input_index": 0,
                },
            }
        )["disconnected"]
        is True
    )
    assert target.inputConnectors[0].connections == []

    first.outputConnectors[0].connect(target.inputConnectors[0])
    replaced = control.execute(
        {
            "name": "ops.connect",
            "input": {
                "source_path": second.path,
                "target_path": target.path,
                "output_index": 0,
                "input_index": 0,
                "replace": True,
            },
        }
    )
    assert replaced["replaced"] is True
    assert replaced["previous_connection"] == {
        "source_path": first.path,
        "output_index": 0,
    }
    connection = target.inputConnectors[0].connections[0]
    assert (connection.owner.path, connection.index) == (second.path, 0)


def test_replace_failure_restores_previous_connection_or_reports_uncertain_state() -> None:
    first = FakeOperator("/project1/first", family="TOP", outputs=1)
    second = FakeOperator("/project1/second", family="TOP", outputs=1)
    target = FakeOperator("/project1/target", family="TOP", inputs=1)
    operators = {item.path: item for item in (first, second, target)}
    control = make_control(operators.get)
    connector = target.inputConnectors[0]
    first.outputConnectors[0].connect(connector)
    input_connect = connector.connect

    def reject_second(source_connector) -> None:
        if source_connector.owner is second:
            connector.connections.clear()
            raise RuntimeError("replace rejected")
        input_connect(source_connector)

    connector.connect = reject_second
    payload = {
        "source_path": second.path,
        "target_path": target.path,
        "output_index": 0,
        "input_index": 0,
        "replace": True,
    }
    with pytest.raises(module.AgentCommandError, match="connector_replace_failed"):
        control.execute({"name": "ops.connect", "input": payload})
    assert connector.connections[0].owner is first

    first.outputConnectors[0].connect(connector)
    connector.connect = lambda _: (_ for _ in ()).throw(RuntimeError("all connects rejected"))
    with pytest.raises(module.AgentCommandError, match="connector_replace_rollback_failed"):
        control.execute({"name": "ops.connect", "input": payload})
    assert connector.connections == []


def test_network_mutation_failures_roll_back_partial_changes() -> None:
    parent = FakeOperator("/project1")

    class FailingCreated:
        path = "/project1/failing"
        name = "failing"
        family = "TOP"
        OPType = "constantTOP"
        destroyed = False

        @property
        def nodeX(self):
            return 0

        @nodeX.setter
        def nodeX(self, value):
            del value
            raise RuntimeError("position rejected")

        def destroy(self) -> None:
            self.destroyed = True

    partial = FailingCreated()
    parent.create = lambda op_type, name: partial
    operators = {parent.path: parent}
    agent = AgentExt(FakeOwner(), operator_lookup=operators.get)

    with pytest.raises(module.AgentCommandError, match="operator_create_failed"):
        agent.execute_command(
            {
                "name": "ops.create",
                "input": {
                    "parent_path": "/project1",
                    "op_type": "constantTOP",
                    "name": "failing",
                    "node_x": 1,
                    "node_y": 2,
                },
            }
        )
    assert partial.destroyed is True

    source = FakeOperator("/project1/source", family="TOP", outputs=1)
    target = FakeOperator("/project1/target", family="TOP", inputs=1)

    def connect_with_wrong_wrapper(target_connector) -> None:
        wrong_owner = FakeOperator("/project1/wrong", family="TOP")
        target_connector.connections.append(FakeConnector(wrong_owner, 0, is_input=False))

    source.outputConnectors[0].connect = connect_with_wrong_wrapper
    operators.update({source.path: source, target.path: target})

    with pytest.raises(module.AgentCommandError, match="connector_connect_failed"):
        agent.execute_command(
            {
                "name": "ops.connect",
                "input": {
                    "source_path": source.path,
                    "target_path": target.path,
                    "output_index": 0,
                    "input_index": 0,
                },
            }
        )
    assert target.inputConnectors[0].connections == []


def test_outcome_omits_optional_nulls_from_locked_socketio_payload() -> None:
    agent = AgentExt(FakeOwner())
    agent.connection_id = "connection-1"
    agent.execute_command = lambda _: {
        "required": True,
        "optional": None,
        "nested": {"value": None, "items": [1, None, 2]},
    }

    payload = execute_v2(agent, "wire-safe", {"name": "ops.get", "input": {}})

    assert payload["result"] == {
        "required": True,
        "nested": {"items": [1, {"__td_cli_null__": True}, 2]},
    }


def test_agent_retains_invalid_expression_as_typed_failed_outcome() -> None:
    root = FakeOperator("/project1")
    root.par.display = FakeParameter(True)
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)
    agent.connection_id = "connection-1"

    invalid = execute_v2(
        agent,
        "invalid-expression",
        {
            "name": "parameters.set",
            "input": {
                "operator_path": "/project1",
                "parameter": "display",
                "mode": "expression",
                "value": ")",
            },
        },
    )
    assert invalid["status"] == "failed"
    assert invalid["error"]["code"] == "expression_invalid"


def test_parameter_list_reports_runtime_names_types_and_expression_capabilities() -> None:
    root = FakeOperator("/project1")

    def parameter(name: str, style: str, **values):
        item = FakeParameter(values.pop("value", None), mode=values.pop("mode", "constant"))
        defaults = {
            "name": name,
            "label": name.title(),
            "style": style,
            "page": SimpleNamespace(name="Test"),
            "hidden": False,
            "isPulse": False,
            "isMenu": False,
            "isNumber": False,
            "isFloat": False,
            "isInt": False,
            "isOP": False,
            "isPython": False,
            "isSequence": False,
            "isString": False,
            "isToggle": False,
            "menuNames": [],
            "menuLabels": [],
        }
        for key, value in {**defaults, **values}.items():
            setattr(item, key, value)
        return item

    gain = parameter("gain", "Float", value=0.5, isNumber=True, isFloat=True)
    gain.expr = "me.time.seconds"
    menu = parameter(
        "operation",
        "Menu",
        isMenu=True,
        menuNames=["add", "multiply"],
        menuLabels=["Add", "Multiply"],
    )
    empty_menu = parameter("empty", "Menu", isMenu=True, menuNames=None, menuLabels=None)
    python_value = parameter("payload", "Python", isPython=True)
    multi_operator = parameter("targets", "OP", value=[root], isOP=True)
    pulse = parameter("reset", "Pulse", isPulse=True)
    hidden = parameter("legacy", "Int", isInt=True, hidden=True)
    custom = parameter("Customvalue", "Str", isString=True, mode="expression")
    custom.expr = "'hello'"
    root.builtinPars = [gain, menu, empty_menu, python_value, multi_operator, pulse, hidden]
    root.customPars = [custom]

    result = make_control(lambda _: root).execute(
        {"name": "parameters.list", "input": {"operator_path": root.path}}
    )
    items = {item["name"]: item for item in result["parameters"]}
    assert result["operator_path"] == root.path
    assert items["gain"]["value_kind"] == "number"
    assert items["gain"]["expression"] == {
        "supported": True,
        "source": "me.time.seconds",
    }
    assert items["operation"]["menu_names"] == ["add", "multiply"]
    assert items["operation"]["menu_labels"] == ["Add", "Multiply"]
    assert items["operation"]["expression"]["source"] is None
    assert items["empty"]["menu_names"] == []
    assert items["empty"]["menu_labels"] == []
    assert items["payload"]["constant_supported"] is False
    assert items["payload"]["expression_supported"] is False
    assert items["targets"]["value_kind"] == "operator"
    assert items["targets"]["constant_supported"] is True
    assert items["reset"]["pulse_supported"] is True
    assert items["legacy"]["hidden"] is True
    assert items["Customvalue"]["custom"] is True
    assert items["Customvalue"]["mode"] == "expression"

    batch = make_control(lambda _: root)
    batch.preflight({"name": "parameters.list", "input": {"operator_path": root.path}})


def _listed_parameters_root():
    root = FakeOperator("/project1")
    gain = FakeParameter(0.5)
    gain.name, gain.label, gain.isDefault = "gain", "Gain", False
    gain.page = SimpleNamespace(name="Test")
    width = FakeParameter(8)
    width.name, width.label, width.isDefault = "width", "Width", True
    width.page = SimpleNamespace(name="Test")
    operation = FakeParameter("add")
    operation.name, operation.label, operation.isDefault = "operation", "Operation", True
    operation.page = SimpleNamespace(name="Test")
    operation.isMenu, operation.isString = True, False
    operation.menuNames, operation.menuLabels = ["add", "multiply"], ["Add", "Multiply"]
    root.builtinPars = [gain, width, operation]
    root.customPars = []
    return root


def test_parameter_list_attaches_values_selects_names_and_omits_menu_options() -> None:
    root = _listed_parameters_root()
    result = make_control(lambda _: root).execute(
        {
            "name": "parameters.list",
            "input": {
                "operator_path": root.path,
                "names": ["operation", "gain"],
                "include_values": True,
                "include_menu_options": False,
            },
        }
    )
    items = {item["name"]: item for item in result["parameters"]}
    assert sorted(items) == ["gain", "operation"]
    assert items["gain"]["value"] == {
        "mode": "constant",
        "value": 0.5,
        "value_type": "number",
        "source": None,
        "unsupported_reason": None,
    }
    assert items["operation"]["value"]["value"] == "add"
    assert items["operation"]["menu_names"] is None
    assert items["operation"]["menu_labels"] is None


def test_parameter_list_reports_only_non_default_parameters_with_values() -> None:
    root = _listed_parameters_root()
    result = make_control(lambda _: root).execute(
        {
            "name": "parameters.list",
            "input": {"operator_path": root.path, "non_default_only": True},
        }
    )
    assert [item["name"] for item in result["parameters"]] == ["gain"]
    assert result["parameters"][0]["value"]["value"] == 0.5

    # A default expression (isDefault) stays out; a driven parameter that is not default is listed.
    width, operation = root.builtinPars[1], root.builtinPars[2]
    width.mode, width.expr = "expression", "me.time.rate"
    operation.mode, operation.expr, operation.isDefault = "expression", "'add'", False
    driven = make_control(lambda _: root).execute(
        {
            "name": "parameters.list",
            "input": {"operator_path": root.path, "non_default_only": True},
        }
    )
    assert [item["name"] for item in driven["parameters"]] == ["gain", "operation"]


def test_parameter_list_rejects_unknown_selected_names() -> None:
    root = _listed_parameters_root()
    with pytest.raises(module.AgentCommandError, match="parameter_not_found"):
        make_control(lambda _: root).execute(
            {
                "name": "parameters.list",
                "input": {"operator_path": root.path, "names": ["gain", "missing"]},
            }
        )


@pytest.mark.parametrize("mode", ["export", "bind"])
def test_parameter_get_reports_non_constant_runtime_modes(mode: str) -> None:
    root = FakeOperator("/project1")
    root.par.driven = FakeParameter(2.5, mode=mode)
    result = make_control(lambda _: root).execute(
        {
            "name": "parameters.get",
            "input": {"operator_path": root.path, "parameter": "driven"},
        }
    )
    assert result["mode"] == mode
    assert result["value"] == 2.5


def test_parameter_descriptor_rejects_disabled_obsolete_and_opaque_writes() -> None:
    root = FakeOperator("/project1")
    disabled = FakeParameter(1)
    disabled.name = "Disabled"
    disabled.enable = False
    disabled.hidden = False
    disabled.readOnly = False
    disabled.isPython = False
    disabled.isSequence = False
    disabled.isOP = False
    disabled.isPulse = False
    disabled.isMenu = False
    disabled.isToggle = False
    disabled.isInt = True
    disabled.isFloat = False
    disabled.isNumber = True
    disabled.isString = False
    disabled.style = "Int"
    root.par.Disabled = disabled

    control = make_control({root.path: root}.get)
    with pytest.raises(module.AgentCommandError, match="parameter_disabled"):
        control.execute(
            {
                "name": "parameters.set",
                "input": {
                    "operator_path": root.path,
                    "parameter": "Disabled",
                    "mode": "constant",
                    "value": 2,
                },
            }
        )
    assert disabled.val == 1

    opaque = FakeParameter(object())
    opaque.isPython = True
    opaque.style = "Python"
    root.par.Opaque = opaque
    inspected = control.execute(
        {
            "name": "parameters.get",
            "input": {"operator_path": root.path, "parameter": "Opaque"},
        }
    )
    assert inspected["value"] is None
    assert inspected["value_type"] == "python"
    assert inspected["unsupported_reason"] == "opaque_or_structural"


def test_parameter_operator_values_use_exact_canonical_paths() -> None:
    root = FakeOperator("/project1")
    target = FakeOperator("/project1/target")
    parameter = FakeParameter(None)
    parameter.style = "OP"
    parameter.isOP = True
    parameter.evalOPs = lambda: [] if parameter.val is None else [parameter.val]
    root.par.Target = parameter
    control = make_control({root.path: root, target.path: target}.get)

    result = control.execute(
        {
            "name": "parameters.set",
            "input": {
                "operator_path": root.path,
                "parameter": "Target",
                "mode": "constant",
                "value": target.path,
            },
        }
    )
    assert result["value"] == target.path
    assert result["value_type"] == "operator"

    with pytest.raises(module.AgentCommandError, match="parameter_source_not_found"):
        control.execute(
            {
                "name": "parameters.set",
                "input": {
                    "operator_path": root.path,
                    "parameter": "Target",
                    "mode": "constant",
                    "value": "/project1/missing",
                },
            }
        )


def test_parameter_sequence_replace_reads_back_complete_ordered_blocks() -> None:
    root = FakeOperator("/project1")

    def scalar(name: str, value: float):
        parameter = FakeParameter(value)
        parameter.name = name
        parameter.isSamePar = lambda other, item=parameter: other is item
        setattr(root.par, name, parameter)
        return parameter

    class Block:
        def __init__(self, index: int, value: float) -> None:
            self.index = index
            self.value_par = scalar(f"Items{index}value", value)
            self.namePar = scalar(f"Items{index}blockname", f"block-{index}")
            self.par = {
                "value": self.value_par,
                "blockname": self.namePar,
            }

        @property
        def name(self):
            return self.namePar.val

        @name.setter
        def name(self, value):
            self.namePar.val = value

        def __iter__(self):
            return iter(((self.value_par,), (self.namePar,)))

    class Sequence:
        name = "Items"
        blockSize = 2
        maxBlocks = 8
        owner = root

        def __init__(self) -> None:
            self.blocks = [Block(0, 1.0), Block(1, 2.0)]

        @property
        def numBlocks(self):
            return len(self.blocks)

        @numBlocks.setter
        def numBlocks(self, value):
            assert value == len(self.blocks)

    sequence = Sequence()
    root.seq = {"Items": sequence}
    control = make_control({root.path: root}.get)

    result = control.execute(
        {
            "name": "parameters.sequence.replace",
            "input": {
                "operator_path": root.path,
                "sequence": "Items",
                "blocks": [
                    {
                        "name": "first",
                        "parameters": [{"parameter": "value", "mode": "constant", "value": 10.0}],
                    },
                    {
                        "name": "second",
                        "parameters": [{"parameter": "value", "mode": "constant", "value": 20.0}],
                    },
                ],
            },
        }
    )
    assert [block["name"] for block in result["blocks"]] == ["first", "second"]
    assert [block["parameters"][0]["value"] for block in result["blocks"]] == [10.0, 20.0]
    with pytest.raises(module.AgentCommandError, match="parameter_sequence_too_large"):
        control.execute(
            {
                "name": "parameters.sequence.get",
                "input": {
                    "operator_path": root.path,
                    "sequence": "Items",
                    "max_blocks": 1,
                    "max_parameters": 256,
                },
            }
        )

    sequence.blocks[1].value_par.enable = False
    before = [(block.name, block.value_par.val) for block in sequence.blocks]
    with pytest.raises(module.AgentCommandError, match="parameter_disabled"):
        control.execute(
            {
                "name": "parameters.sequence.replace",
                "input": {
                    "operator_path": root.path,
                    "sequence": "Items",
                    "blocks": [
                        {
                            "name": "mutated-first",
                            "parameters": [
                                {"parameter": "value", "mode": "constant", "value": 1.0}
                            ],
                        },
                        {
                            "name": "invalid-second",
                            "parameters": [
                                {"parameter": "value", "mode": "constant", "value": 2.0}
                            ],
                        },
                    ],
                },
            }
        )
    assert [(block.name, block.value_par.val) for block in sequence.blocks] == before


def test_native_sequence_duplicate_groups_preserve_unique_parameter_order() -> None:
    root = FakeOperator("/project1")
    name = FakeParameter("chan1")
    name.name = "const0name"
    value = FakeParameter(1.0)
    value.name = "const0value"
    root.par.const0name = name
    root.par.const0value = value

    class Block:
        index = 0
        namePar = None

        def __init__(self):
            self.par = {"name": name, "value": value}

        def __iter__(self):
            # Locked Constant CHOP returns its compound group twice.
            return iter(((name, value), (name, value)))

    class Sequence:
        blockSize = 1
        maxBlocks = None
        owner = root
        numBlocks = 1

        def __init__(self):
            self.blocks = [Block()]

    sequence = Sequence()
    sequence.name = "const"
    root.seq = {"const": sequence}
    control = make_control({root.path: root}.get)
    expected = [
        {
            "name": None,
            "parameters": [
                {"parameter": "name", "mode": "constant", "value": "chan1"},
                {"parameter": "value", "mode": "constant", "value": 1.0},
            ],
        }
    ]
    result = control.execute(
        {
            "name": "parameters.sequence.get",
            "input": {
                "operator_path": root.path,
                "sequence": "const",
                "max_parameters": 2,
            },
        }
    )
    assert result["blocks"] == expected
    expected[0]["parameters"][1]["value"] = 3.0
    result = control.execute(
        {
            "name": "parameters.sequence.replace",
            "input": {
                "operator_path": root.path,
                "sequence": "const",
                "blocks": expected,
            },
        }
    )
    assert result["blocks"] == expected
    assert value.val == 3.0


def test_parameter_reads_enforce_sequence_and_multi_operator_bounds() -> None:
    root = FakeOperator("/project1")
    targets = FakeParameter(None)
    targets.style = "TOPMulti"
    targets.isOP = True
    targets.evalOPs = lambda: [FakeOperator(f"/project1/item{index}") for index in range(257)]
    root.par.Targets = targets
    control = make_control({root.path: root}.get)

    with pytest.raises(module.AgentCommandError, match="parameter_value_too_large"):
        control.execute(
            {
                "name": "parameters.get",
                "input": {"operator_path": root.path, "parameter": "Targets"},
            }
        )


def test_parameter_rollback_verifies_complete_public_value() -> None:
    root = FakeOperator("/project1")

    class ClampedParameter(FakeParameter):
        @property
        def val(self):
            return self._value

        @val.setter
        def val(self, value):
            self._value = min(float(value), 1.0)
            self.mode = "constant"

    parameter = ClampedParameter(0.25)
    root.par.Gain = parameter
    control = make_control({root.path: root}.get)
    with pytest.raises(module.AgentCommandError, match="parameter_write_rejected"):
        control.execute(
            {
                "name": "parameters.set",
                "input": {
                    "operator_path": root.path,
                    "parameter": "Gain",
                    "mode": "constant",
                    "value": 2.0,
                },
            }
        )
    assert parameter.val == 0.25


def test_bind_write_normalizes_socketio_omitted_nullable_source_fields() -> None:
    target = FakeOperator("/project1/target")
    source = FakeOperator("/project1/source")
    master = FakeParameter(0.5)
    master.name = "Master"
    master.owner = source
    source.par.Master = master

    class BoundParameter(FakeParameter):
        bindMaster = None

        @property
        def bindExpr(self):
            return getattr(self, "_bind_expr", "")

        @bindExpr.setter
        def bindExpr(self, value):
            self._bind_expr = value
            self.mode = "bind"
            self.bindMaster = master

    bound = BoundParameter(0.25)
    target.par.Gain = bound
    control = make_control({target.path: target, source.path: source}.get)
    result = control.execute(
        {
            "name": "parameters.set",
            "input": {
                "operator_path": target.path,
                "parameter": "Gain",
                "mode": "bind",
                "source": {
                    "kind": "bind_parameter",
                    "operator_path": source.path,
                    "parameter": "Master",
                },
            },
        }
    )
    assert result["mode"] == "bind"
    assert result["source"] == {
        "kind": "bind_parameter",
        "operator_path": source.path,
        "channel": None,
        "parameter": "Master",
    }


def test_phase_3_observation_binary_metadata_and_events_are_bounded() -> None:
    root = FakeOperator("/", family="COMP")
    project1 = FakeOperator("/project1", family="COMP")
    root.children = [project1]
    metadata = SimpleNamespace(
        name="Sample.toe",
        folder="E:/td-cli",
        saveVersion="099",
        saveBuild=LOCKED_TOUCHDESIGNER_VERSION,
        saveTime="2026-08-09",
        saveOSName="Windows",
        saveOSVersion="11",
    )
    agent = AgentExt(
        FakeOwner(), operator_lookup={"/": root, "/project1": project1}.get, project_info=metadata
    )

    snapshot = agent.execute_command(
        {
            "name": "project.snapshot",
            "input": {"operator_path": "/", "max_depth": 1, "max_operators": 2},
        }
    )
    assert [item["path"] for item in snapshot["operators"]] == ["/", "/project1"]
    exported = agent.execute_command(
        {
            "name": "binary.export",
            "input": {"operator_path": "/project1", "format": "tox", "max_bytes": 100},
        }
    )
    assert exported["data_base64"] == "VEQtQklOQVJZ"
    assert agent.execute_command({"name": "project.metadata", "input": {}})["name"] == "Sample.toe"

    agent._record_event("command.succeeded", "request-1")
    observed = agent.execute_command(
        {"name": "events.read", "input": {"after": 0, "limit": 1, "include_errors": True}}
    )
    assert observed == {
        "events": [{"id": 1, "kind": "command.succeeded", "request_id": "request-1"}],
        "errors": "sample error",
        "errors_truncated": False,
        "next_after": 1,
    }


def test_strmenu_accepts_channel_patterns_while_menu_rejects_unknown_members():
    operator = FakeOperator("/project1/select1")
    parameter = FakeParameter("*")
    parameter.style = "StrMenu"
    parameter.isMenu = True
    parameter.menuNames = ["alpha", "beta"]
    operator.par.channames = parameter
    control = make_control({operator.path: operator}.get)
    command = {
        "name": "parameters.set",
        "input": {
            "operator_path": operator.path,
            "parameter": "channames",
            "mode": "constant",
            "value": "alpha beta gamma*",
        },
    }
    assert control.execute(command)["value"] == "alpha beta gamma*"
    parameter.style = "Menu"
    with pytest.raises(module.AgentCommandError, match="parameter_value_invalid"):
        control.execute(command)


def test_current_project_save_checks_disk_version_and_returns_verified_file(tmp_path):
    import hashlib

    path = tmp_path / "work.toe"
    path.write_bytes(b"before")
    calls = []

    def save(filename, *, saveExternalToxs):
        calls.append((filename, saveExternalToxs))
        path.write_bytes(b"saved project")
        return True

    project = SimpleNamespace(name=path.name, folder=str(tmp_path), save=save)
    agent = AgentExt(FakeOwner(), project_info=project)
    command = {
        "name": "project.save",
        "input": {
            "expected_path": str(path),
            "expected_sha256": hashlib.sha256(b"before").hexdigest(),
        },
    }
    COMMAND_CATALOG.validate_input(command["name"], command["input"])
    assert agent.execute_command(command) == {
        "path": str(path),
        "size_bytes": 13,
        "sha256": hashlib.sha256(b"saved project").hexdigest(),
    }
    assert calls == [(str(path), False)]
    with pytest.raises(module.AgentCommandError, match="project_file_changed"):
        agent.execute_command(command)
    assert len(calls) == 1


@pytest.mark.parametrize("failure", ["false", "exception", "missing"])
def test_current_project_save_does_not_retry_an_unverifiable_save(tmp_path, failure):
    import hashlib

    path = tmp_path / "work.toe"
    path.write_bytes(b"before")
    calls = []

    def save(filename, *, saveExternalToxs):
        calls.append(filename)
        if failure == "exception":
            raise OSError("write failed")
        if failure == "missing":
            path.unlink()
        return failure != "false"

    agent = AgentExt(
        FakeOwner(), project_info=SimpleNamespace(name=path.name, folder=str(tmp_path), save=save)
    )
    with pytest.raises(module.AgentCommandError, match="project_save_outcome_unknown"):
        agent.execute_command(
            {
                "name": "project.save",
                "input": {
                    "expected_path": str(path),
                    "expected_sha256": hashlib.sha256(b"before").hexdigest(),
                },
            }
        )
    assert len(calls) == 1


def test_agent_rejects_mutation_batch_before_any_mutation() -> None:
    root = FakeOperator("/project1")
    root.par.display = FakeParameter(True)
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)

    with pytest.raises(module.AgentCommandError, match="command_unsupported"):
        agent.execute_command(
            {
                "name": "batch.execute",
                "input": {
                    "commands": [
                        {
                            "name": "parameters.set",
                            "input": {
                                "operator_path": "/project1",
                                "parameter": "display",
                                "mode": "constant",
                                "value": False,
                            },
                        }
                    ]
                },
            }
        )
    assert root.par.display.val is True


def test_batch_reports_each_read_and_keeps_successes_when_one_fails() -> None:
    root = FakeOperator("/project1")
    agent = AgentExt(
        FakeOwner(), operator_lookup=lambda path: root if path == "/project1" else None
    )

    result = agent.execute_command(
        {
            "name": "batch.execute",
            "input": {
                "commands": [
                    {"name": "ops.get", "input": {"operator_path": "/project1"}},
                    {"name": "ops.get", "input": {"operator_path": "/project1/missing"}},
                ]
            },
        }
    )

    assert result["failed_count"] == 1
    first, second = result["results"]
    assert first["ok"] is True
    assert first["result"]["path"] == "/project1"
    assert second == {
        "ok": False,
        "error": {
            "code": "operator_not_found",
            "message": "operator_not_found",
            "details": {},
            "retryable": False,
        },
    }


def test_snapshot_is_deterministic_breadth_first_and_enforces_operator_cap() -> None:
    root = FakeOperator("/project1")
    child_b = FakeOperator("/project1/b")
    child_a = FakeOperator("/project1/a")
    grandchild = FakeOperator("/project1/a/z")
    child_a.children = [grandchild]
    root.children = [child_b, child_a]
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)

    result = agent.execute_command(
        {
            "name": "project.snapshot",
            "input": {"operator_path": "/project1", "max_depth": 2, "max_operators": 4},
        }
    )
    assert [(item["path"], item["depth"]) for item in result["operators"]] == [
        ("/project1", 0),
        ("/project1/a", 1),
        ("/project1/b", 1),
        ("/project1/a/z", 2),
    ]
    with pytest.raises(module.AgentCommandError, match="result_too_large"):
        agent.execute_command(
            {
                "name": "project.snapshot",
                "input": {"operator_path": "/project1", "max_depth": 2, "max_operators": 3},
            }
        )


def _snapshot_page(agent, **options):
    return agent.execute_command(
        {
            "name": "project.snapshot",
            "input": {"operator_path": "/project1", "max_depth": 2, "max_operators": 2, **options},
        }
    )


def test_snapshot_pages_continue_from_a_cursor_until_the_end() -> None:
    root = FakeOperator("/project1")
    child_b = FakeOperator("/project1/b")
    child_a = FakeOperator("/project1/a")
    child_a.children = [FakeOperator("/project1/a/z")]
    root.children = [child_b, child_a]
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)

    first = _snapshot_page(agent, paginate=True)
    assert [item["path"] for item in first["operators"]] == ["/project1", "/project1/a"]
    second = _snapshot_page(agent, cursor=first["next_cursor"])
    assert [item["path"] for item in second["operators"]] == ["/project1/b", "/project1/a/z"]
    assert second["next_cursor"] is None


def test_snapshot_cursor_fails_when_the_network_changed_under_it() -> None:
    root = FakeOperator("/project1")
    child_b = FakeOperator("/project1/b")
    child_a = FakeOperator("/project1/a")
    root.children = [child_b, child_a, FakeOperator("/project1/c")]
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)

    first = _snapshot_page(agent, paginate=True)
    root.children = [child_a, FakeOperator("/project1/c")]
    with pytest.raises(module.AgentCommandError, match="snapshot_cursor_stale"):
        _snapshot_page(agent, cursor=first["next_cursor"])
    with pytest.raises(module.AgentCommandError, match="invalid_arguments"):
        _snapshot_page(agent, cursor="not-a-cursor")
    with pytest.raises(module.AgentCommandError, match="invalid_arguments"):
        _snapshot_page(agent, cursor=first["next_cursor"], max_depth=1)


def test_snapshot_reports_each_operator_output_connection() -> None:
    root = FakeOperator("/project1")
    source = FakeOperator("/project1/source", family="TOP", outputs=1)
    target = FakeOperator("/project1/target", family="TOP", inputs=1)
    source.outputConnectors[0].connect(target.inputConnectors[0])
    root.children = [source, target]
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)

    result = _snapshot_page(agent, max_operators=3, include_connections=True)
    rows = {item["path"]: item for item in result["operators"]}
    assert rows["/project1/source"]["connections"] == [
        {"target_path": "/project1/target", "output_index": 0, "input_index": 0}
    ]
    assert rows["/project1/target"]["connections"] == []
    assert result["next_cursor"] is None


def test_binary_export_enforces_family_and_raw_byte_cap() -> None:
    comp = FakeOperator("/project1/component", family="COMP")
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: comp)

    with pytest.raises(module.AgentCommandError, match="command_unsupported"):
        agent.execute_command(
            {
                "name": "binary.export",
                "input": {"operator_path": comp.path, "format": "png", "max_bytes": 100},
            }
        )
    with pytest.raises(module.AgentCommandError, match="result_too_large"):
        agent.execute_command(
            {
                "name": "binary.export",
                "input": {"operator_path": comp.path, "format": "tox", "max_bytes": 1},
            }
        )


def test_event_ring_retains_1000_and_reads_at_most_requested_200() -> None:
    root = FakeOperator("/")
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)
    for index in range(1001):
        agent._record_event("command.succeeded", f"request-{index}")

    result = agent.execute_command(
        {"name": "events.read", "input": {"after": 0, "limit": 200, "include_errors": False}}
    )

    assert len(agent.events) == 1000
    assert len(result["events"]) == 200
    assert result["events"][0]["id"] == 2
    assert result["next_after"] == 201


# Recorded from locked TouchDesigner 2025.32050: OP.errors(recurse=True) is one str in which a
# single error may span several lines, so the text is only bounded, never split into messages.
LOCKED_RECURSIVE_ERRORS = (
    "/project1/bad_expr:  Error: NameError: name 'undefined_name_xyz' is not defined \n"
    ", line 1, in <module>\n"
    "Context:(Parameter: const0value) (/project1/bad_expr)\n"
    "/project1/bad_scriptdat:  Error: Cannot find function named: onCook (/project1/bad_scriptdat)"
)


def _read_errors(error_text: str, *, include_errors: bool = True) -> dict:
    root = FakeOperator("/")
    root.error_text = error_text
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)
    return agent.execute_command(
        {"name": "events.read", "input": {"after": 0, "limit": 1, "include_errors": include_errors}}
    )


def test_events_read_preserves_touchdesigner_error_text() -> None:
    result = _read_errors(LOCKED_RECURSIVE_ERRORS)

    assert result["errors"] == LOCKED_RECURSIVE_ERRORS
    assert result["errors_truncated"] is False


def test_events_read_truncates_error_text_at_a_utf8_boundary() -> None:
    limit = AgentExt.MAX_ERROR_TEXT_BYTES
    result = _read_errors("a" + "錯" * limit)

    encoded = result["errors"].encode("utf-8")
    assert result["errors_truncated"] is True
    assert limit - 3 < len(encoded) <= limit
    assert result["errors"] == ("a" + "錯" * limit)[: len(result["errors"])]

    exact = _read_errors("e" * limit)
    assert exact["errors"] == "e" * limit
    assert exact["errors_truncated"] is False


def test_events_read_omits_errors_when_not_requested() -> None:
    result = _read_errors(LOCKED_RECURSIVE_ERRORS, include_errors=False)

    assert result["errors"] == ""
    assert result["errors_truncated"] is False


def test_execution_retains_internal_and_oversized_outcomes() -> None:
    root = FakeOperator("/project1")
    lookup_fails = {"value": True}

    def lookup(_):
        if lookup_fails["value"]:
            raise RuntimeError("boom")
        return root

    agent = AgentExt(FakeOwner(), operator_lookup=lookup)
    agent.connection_id = "connection-1"
    result = execute_v2(
        agent,
        "internal",
        {"name": "ops.get", "input": {"operator_path": "/project1"}},
    )
    assert (result["status"], result["error"]["code"]) == ("failed", "internal_error")

    lookup_fails["value"] = False
    agent.MAX_OUTCOME_BYTES = 1
    result = execute_v2(
        agent,
        "oversized",
        {"name": "ops.get", "input": {"operator_path": "/project1"}},
        execution_id="execution-2",
    )
    assert (result["status"], result["error"]["code"]) == ("failed", "result_too_large")
    assert [(item["request_id"], item["code"]) for item in agent.events] == [
        ("internal", "internal_error"),
        ("oversized", "result_too_large"),
    ]


def test_large_outcome_is_split_into_bounded_ordered_socket_events() -> None:
    agent = AgentExt(FakeOwner())
    agent.connection_id = "connection-1"
    outcome = {
        **agent.heartbeat_payload(),
        "request_id": "request-1",
        "execution_id": "execution-1",
        "status": "succeeded",
        "result": {"payload": "x" * (agent.OUTCOME_CHUNK_BYTES * 2)},
        "error": None,
    }

    chunks = agent.outcome_chunks(outcome)

    assert len(chunks) == 3
    assert [chunk["chunk_index"] for chunk in chunks] == [0, 1, 2]
    assert all(chunk["chunk_count"] == 3 for chunk in chunks)
    assert all(
        len(chunk["payload"].encode("utf-8")) <= agent.OUTCOME_CHUNK_BYTES for chunk in chunks
    )
    assert json.loads("".join(chunk["payload"] for chunk in chunks)) == outcome


def dispatch_message(agent, request_id, execution_id="execution-1", **changes):
    return {
        "request_id": request_id,
        "instance_id": agent.instance_id,
        "connection_id": agent.connection_id,
        "execution_id": execution_id,
        "command": {"name": "ops.get", "input": {"operator_path": "/project1"}},
        **changes,
    }


def test_protocol_v4_records_the_dispatch_before_executing_it_once() -> None:
    agent = AgentExt(FakeOwner())
    agent.connection_id = "connection-1"
    executions = []
    agent.execute_command = lambda command: executions.append(command) or {"path": "/project1"}
    dispatched = dispatch_message(agent, "request-v4")

    event, envelope = agent.dispatch(dispatched)
    assert event == "execute"
    assert envelope["request_id"] == "request-v4"
    record = agent.execution_records["request-v4"]
    assert (record["phase"], record["execution_id"]) == ("authorized", "execution-1")
    assert executions == []

    outcome = agent.execute_authorized("request-v4", "execution-1")
    assert executions == [dispatched["command"]]
    assert outcome["status"] == "succeeded"
    assert agent.dispatch(dispatched) == ("request_outcome", outcome)
    assert executions == [dispatched["command"]]


@pytest.mark.parametrize(
    "changes",
    [{"connection_id": "connection-old"}, {"instance_id": "other"}, {"execution_id": ""}],
)
def test_dispatch_from_another_connection_is_rejected_without_a_record(changes) -> None:
    agent = AgentExt(FakeOwner())
    agent.connection_id = "connection-1"

    event, rejected = agent.dispatch(dispatch_message(agent, "request-stale", **changes))

    assert event == "request_rejected"
    assert rejected["code"] == "request_identity_invalid"
    assert agent.execution_records == {}


def test_draining_agent_rejects_a_dispatch_before_recording_it() -> None:
    agent = AgentExt(FakeOwner())
    agent.connection_id = "connection-1"
    agent.begin_draining()

    event, rejected = agent.dispatch(dispatch_message(agent, "request-late"))

    assert (event, rejected["code"]) == ("request_rejected", "instance_draining")
    assert agent.execution_records == {}


def test_redelivered_dispatch_executes_nothing_and_a_changed_one_conflicts() -> None:
    agent = AgentExt(FakeOwner())
    agent.connection_id = "connection-1"
    assert agent.dispatch(dispatch_message(agent, "request-1"))[0] == "execute"

    assert agent.dispatch(dispatch_message(agent, "request-1")) == (None, None)
    event, rejected = agent.dispatch(
        dispatch_message(agent, "request-1", execution_id="execution-2")
    )
    assert event == "request_rejected"
    assert rejected["code"] == "request_id_conflict"
    event, rejected = agent.dispatch(dispatch_message(agent, "request-2"))
    assert event == "request_rejected"
    assert rejected["code"] == "request_identity_invalid"


def test_generic_mutation_exception_is_retained_as_unknown() -> None:
    root = FakeOperator("/project1")
    root.par.display = FakeParameter(True)
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)
    agent.connection_id = "connection-1"
    agent.execute_command = lambda _: (_ for _ in ()).throw(RuntimeError("boom"))
    dispatched = {
        "request_id": "mutation-v2",
        "instance_id": agent.instance_id,
        "connection_id": agent.connection_id,
        "command": {
            "name": "parameters.set",
            "input": {
                "operator_path": "/project1",
                "parameter": "display",
                "mode": "constant",
                "value": False,
            },
        },
    }

    assert agent.dispatch({**dispatched, "execution_id": "execution-1"})[0] == "execute"
    outcome = agent.execute_authorized("mutation-v2", "execution-1")

    assert outcome["status"] == "unknown"
    assert outcome["error"]["code"] == "request_outcome_unknown"
    assert agent.replay_records() == [outcome]


def test_record_capacity_is_bounded_before_execution() -> None:
    agent = AgentExt(FakeOwner())
    agent.connection_id = "connection-1"
    for index in range(agent.MAX_EXECUTION_RECORDS):
        event, _ = agent.dispatch(
            dispatch_message(agent, f"request-{index}", execution_id=f"execution-{index}")
        )
        assert event == "execute"

    event, rejected = agent.dispatch(dispatch_message(agent, "overflow", execution_id="x"))
    assert event == "request_rejected"
    assert rejected["code"] == "execution_capacity_full"
    assert "overflow" not in agent.execution_records


def test_acknowledgment_keeps_records_and_aggregate_bytes_bounded_over_soak() -> None:
    agent = AgentExt(FakeOwner())
    agent.connection_id = "connection-1"
    agent.execute_command = lambda _: {"path": "/project1"}
    for index in range(1000):
        request_id = f"soak-{index}"
        outcome = execute_v2(
            agent,
            request_id,
            {"name": "ops.get", "input": {"operator_path": "/project1"}},
            execution_id=f"execution-{index}",
        )
        assert agent.acknowledge_outcome(request_id, outcome["execution_id"]) is True
        assert agent.retention_snapshot() == {"record_count": 0, "outcome_bytes": 0}


def comp_with_connector_families(path: str, *, input_family=None, output_family=None):
    """A COMP whose regular connectors are backed by In/Out Operators of the given families."""
    comp = FakeOperator(
        path,
        family="COMP",
        inputs=int(input_family is not None),
        outputs=int(output_family is not None),
    )
    if input_family is not None:
        comp.inputConnectors[0].inOP = FakeOperator(f"{path}/in1", family=input_family)
    if output_family is not None:
        comp.outputConnectors[0].outOP = FakeOperator(f"{path}/out1", family=output_family)
    return comp


def test_connect_uses_the_family_of_a_comp_connectors_in_and_out_operators() -> None:
    video = FakeOperator("/project1/video", family="TOP", outputs=1)
    blend = comp_with_connector_families("/project1/blend", input_family="TOP", output_family="TOP")
    screen = FakeOperator("/project1/screen", family="TOP", inputs=1)
    analysis = comp_with_connector_families("/project1/analysis", input_family="CHOP")
    operators = {item.path: item for item in (video, blend, screen, analysis)}
    control = make_control(operators.get)

    def connect(source, target):
        return control.execute(
            {
                "name": "ops.connect",
                "input": {
                    "source_path": source.path,
                    "target_path": target.path,
                    "output_index": 0,
                    "input_index": 0,
                },
            }
        )

    assert connect(video, blend)["connected"] is True
    assert connect(blend, screen)["connected"] is True
    with pytest.raises(module.AgentCommandError, match="operator_family_mismatch"):
        connect(video, analysis)
    assert analysis.inputConnectors[0].connections == []


def test_comp_to_comp_wiring_requires_matching_in_and_out_operator_families() -> None:
    image_out = comp_with_connector_families("/project1/image", output_family="TOP")
    signal_in = comp_with_connector_families("/project1/signal", input_family="CHOP")
    image_in = comp_with_connector_families("/project1/blend", input_family="TOP")
    bare = FakeOperator("/project1/bare", family="COMP", inputs=1)
    operators = {item.path: item for item in (image_out, signal_in, image_in, bare)}
    control = make_control(operators.get)

    def connect(source, target):
        return control.execute(
            {
                "name": "ops.connect",
                "input": {
                    "source_path": source.path,
                    "target_path": target.path,
                    "output_index": 0,
                    "input_index": 0,
                },
            }
        )

    with pytest.raises(module.AgentCommandError, match="operator_family_mismatch"):
        connect(image_out, signal_in)
    with pytest.raises(module.AgentCommandError, match="operator_family_mismatch"):
        connect(image_out, bare)
    assert signal_in.inputConnectors[0].connections == []
    assert bare.inputConnectors[0].connections == []
    assert connect(image_out, image_in)["connected"] is True


def test_disconnect_accepts_a_top_feeding_a_comp_in_top() -> None:
    video = FakeOperator("/project1/video", family="TOP", outputs=1)
    blend = comp_with_connector_families("/project1/blend", input_family="TOP")
    operators = {item.path: item for item in (video, blend)}
    control = make_control(operators.get)
    video.outputConnectors[0].connect(blend.inputConnectors[0])

    result = control.execute(
        {
            "name": "ops.disconnect",
            "input": {
                "source_path": video.path,
                "target_path": blend.path,
                "output_index": 0,
                "input_index": 0,
            },
        }
    )

    assert result["disconnected"] is True
    assert blend.inputConnectors[0].connections == []


def test_agent_reports_its_open_project_on_register_and_heartbeat() -> None:
    project = SimpleNamespace(name="HelloBloom.651", folder="E:/work")
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: None, project_info=project)

    assert agent.registration_payload()["project"] == {
        "name": "HelloBloom.651",
        "folder": "E:/work",
    }
    project.name = "HelloBloom.652"
    assert agent.heartbeat_report()["project"] == {"name": "HelloBloom.652", "folder": "E:/work"}
    assert "project" not in agent.heartbeat_payload()


def test_agent_reports_no_project_when_touchdesigner_has_none() -> None:
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: None, project_info=None)
    agent.project_info = None

    assert agent.registration_payload()["project"] is None


def test_text_get_with_offset_reads_large_text_in_whole_character_chunks() -> None:
    text = "ab" + "繁" * 3 + "z"  # 2 + 9 + 1 = 12 UTF-8 bytes
    text_dat = FakeTextDat("/project1/config", text)
    control = make_control({text_dat.path: text_dat}.get)

    def read(offset, max_bytes):
        return control.execute(
            {
                "name": "dat.text.get",
                "input": {"operator_path": text_dat.path, "max_bytes": max_bytes, "offset": offset},
            }
        )

    first = read(0, 4)
    assert (first["text"], first["offset"], first["next_offset"]) == ("ab", 0, 2)
    assert first["total_utf8_bytes"] == 12
    assert first["text_sha256"] == hashlib.sha256(text.encode("utf-8")).hexdigest()
    second = read(2, 6)
    assert (second["text"], second["next_offset"]) == ("繁繁", 8)
    last = read(8, 32)
    assert (last["text"], last["next_offset"]) == ("繁z", None)
    assert "".join(chunk["text"] for chunk in (first, second, last)) == text
    with pytest.raises(module.AgentCommandError, match="invalid_arguments"):
        read(3, 32)
    with pytest.raises(module.AgentCommandError, match="result_too_large"):
        read(2, 2)


class FakeChannel:
    def __init__(self, name: str, samples: list[float]) -> None:
        self.name = name
        self._samples = samples

    def eval(self):
        return self._samples[-1]

    def __getitem__(self, index: int) -> float:
        return self._samples[index]


def chop_with(path: str, channels: dict[str, list[float]]):
    chop = FakeOperator(path, op_type="selectCHOP", family="CHOP")
    chop.chans = lambda: [FakeChannel(name, samples) for name, samples in channels.items()]
    chop.numSamples = len(next(iter(channels.values())))
    chop.rate = 60.0
    return chop


def test_chop_values_reads_current_values_without_mutating(monkeypatch) -> None:
    monkeypatch.setattr(builtins, "absTime", SimpleNamespace(frame=1234), raising=False)
    chop = chop_with("/project1/osc", {"tx": [0.0, 0.12], "ty": [1.0, float("nan")]})
    control = make_control({chop.path: chop}.get)

    result = control.execute({"name": "chop.values.get", "input": {"operator_path": chop.path}})

    assert result == {
        "operator_path": chop.path,
        "frame": 1234,
        "channels": ["tx", "ty"],
        "values": {"tx": 0.12, "ty": None},
        "non_finite_count": 1,
    }


def test_chop_values_reads_a_bounded_sample_range_of_selected_channels() -> None:
    chop = chop_with("/project1/osc", {"tx": [0.0, 0.5, 1.0], "ty": [2.0, 3.0, 4.0]})
    control = make_control({chop.path: chop}.get)

    result = control.execute(
        {
            "name": "chop.values.get",
            "input": {
                "operator_path": chop.path,
                "channels": ["ty"],
                "sample_offset": 1,
                "sample_count": 2,
            },
        }
    )

    assert result["values"] == {"ty": [3.0, 4.0]}
    assert (result["sample_offset"], result["sample_rate"], result["total_samples"]) == (1, 60.0, 3)
    with pytest.raises(module.AgentCommandError, match="chop_channel_not_found"):
        control.execute(
            {"name": "chop.values.get", "input": {"operator_path": chop.path, "channels": ["tz"]}}
        )
    not_chop = FakeOperator("/project1/top", family="TOP")
    with pytest.raises(module.AgentCommandError, match="operator_family_unsupported"):
        make_control({not_chop.path: not_chop}.get).execute(
            {"name": "chop.values.get", "input": {"operator_path": not_chop.path}}
        )


def frame_batch(*commands):
    return {"name": "plan.execute", "input": {"commands": list(commands)}}


def set_display(value):
    return {
        "name": "parameters.set",
        "input": {
            "operator_path": "/project1",
            "parameter": "display",
            "mode": "constant",
            "value": value,
        },
    }


def test_frame_batch_runs_in_the_dispatch_callback_and_stops_at_the_first_failure() -> None:
    root = FakeOperator("/project1")
    root.par.display = FakeParameter(True)
    agent = AgentExt(
        FakeOwner(), operator_lookup=lambda path: root if path == "/project1" else None
    )
    agent.connection_id = "connection-1"

    outcome = execute_v2(
        agent,
        "request-1",
        frame_batch(
            set_display(False),
            {"name": "ops.get", "input": {"operator_path": "/project1/missing"}},
            set_display(True),
        ),
    )

    assert outcome["status"] == "succeeded"
    result = outcome["result"]
    assert result["executed_count"] == 2
    assert result["stopped_reason"] == "failed"
    assert [item["ok"] for item in result["results"]] == [True, False]
    assert result["results"][1]["error"]["code"] == "operator_not_found"
    assert root.par.display.val is False  # the earlier change stays; the third never ran


def slow_agent(root, seconds_per_command):
    """An Agent whose clock advances by `seconds_per_command` each time a Command looks up its Operator."""
    now = [0.0]

    def lookup(_path):
        now[0] += seconds_per_command
        return root

    agent = AgentExt(FakeOwner(), operator_lookup=lookup)
    agent.connection_id = "connection-1"
    agent.clock = lambda: now[0]
    return agent


def test_frame_batch_stops_between_commands_once_the_frame_budget_is_spent() -> None:
    root = FakeOperator("/project1")
    root.par.display = FakeParameter(True)
    agent = slow_agent(root, 0.005)

    outcome = execute_v2(
        agent,
        "request-1",
        frame_batch(set_display(False), set_display(True), set_display(False)),
    )

    result = outcome["result"]
    assert (result["executed_count"], result["stopped_reason"]) == (2, "frame_budget")
    assert root.par.display.val is True  # the third Command never ran


def test_frame_batch_reports_completion_when_only_the_last_command_runs_over_budget() -> None:
    root = FakeOperator("/project1")
    root.par.display = FakeParameter(True)
    agent = slow_agent(root, 0.005)

    result = agent.execute_command(frame_batch(set_display(False), set_display(True)))

    assert (result["executed_count"], result["stopped_reason"]) == (2, "completed")


def test_frame_batch_always_runs_its_first_command_and_reports_completion() -> None:
    root = FakeOperator("/project1")
    agent = slow_agent(root, 5.0)

    result = agent.execute_command(
        frame_batch({"name": "ops.get", "input": {"operator_path": "/project1"}})
    )

    assert (result["executed_count"], result["stopped_reason"]) == (1, "completed")
    assert result["results"][0]["result"]["path"] == "/project1"


def test_frame_batch_replays_its_outcome_without_running_again() -> None:
    root = FakeOperator("/project1")
    root.par.display = FakeParameter(True)
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)
    agent.connection_id = "connection-1"
    command = frame_batch(set_display(False))

    outcome = execute_v2(agent, "request-1", command)
    root.par.display.val = True
    dispatched = {
        "request_id": "request-1",
        "instance_id": agent.instance_id,
        "connection_id": agent.connection_id,
        "execution_id": "execution-1",
        "command": command,
    }

    assert agent.dispatch(dispatched) == ("request_outcome", outcome)
    assert root.par.display.val is True  # the resent dispatch did not set it again


def test_frame_batch_drops_results_that_would_overflow_the_outcome() -> None:
    root = FakeOperator("/project1")
    root.par.notes = FakeParameter("x" * (AgentExt.MAX_OUTCOME_BYTES // 2))
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)
    agent.connection_id = "connection-1"
    read = {"name": "parameters.get", "input": {"operator_path": "/project1", "parameter": "notes"}}

    outcome = execute_v2(agent, "request-1", frame_batch(read, read, read))

    assert outcome["status"] == "succeeded"
    result = outcome["result"]
    assert result["results_omitted"] is True
    assert result["executed_count"] == 3
    assert result["results"] == [{"ok": True}] * 3


def test_frame_batch_keeps_a_report_just_under_the_limit_inside_the_outcome() -> None:
    root = FakeOperator("/project1")
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)
    agent.connection_id = "connection-1"
    read = {"name": "parameters.get", "input": {"operator_path": "/project1", "parameter": "notes"}}
    root.par.notes = FakeParameter("")
    empty = len(json.dumps(agent.execute_command(frame_batch(read)), separators=(",", ":")))
    root.par.notes = FakeParameter("x" * (AgentExt.MAX_OUTCOME_BYTES - empty - 16))

    outcome = execute_v2(agent, "request-1", frame_batch(read))

    assert outcome["status"] == "succeeded"
    assert outcome["result"]["results_omitted"] is True


def test_frame_batch_reports_a_mutation_that_raised_as_unknown_and_stops() -> None:
    root = FakeOperator("/project1")
    root.par.display = FakeParameter(True)
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)
    calls = []
    original = agent.execute_command

    def execute(command):
        if command["name"] == "parameters.set":
            calls.append(command)
            raise RuntimeError("td error")
        return original(command)

    agent.execute_command = execute
    result = original(frame_batch(set_display(False), set_display(True)))

    assert len(calls) == 1
    assert result["stopped_reason"] == "failed"
    assert result["results"][0]["error"]["code"] == "request_outcome_unknown"


def test_frame_batch_rejects_a_command_outside_the_frame_batch_classes() -> None:
    root = FakeOperator("/project1")
    root.par.display = FakeParameter(True)
    agent = AgentExt(FakeOwner(), operator_lookup=lambda _: root)

    with pytest.raises(module.AgentCommandError, match="command_unsupported"):
        agent.execute_command(
            frame_batch(
                set_display(False),
                {"name": "project.save", "input": {}},
            )
        )
    assert root.par.display.val is True


def test_agent_frame_batch_contract_matches_canonical_command_catalog() -> None:
    manifest = json.loads(Path("agent/manifest.json").read_text(encoding="utf-8"))
    assert manifest["frame_batch_commands"] == list(COMMAND_CATALOG.frame_batch_names)
    assert "plan.execute" in AgentExt.CAPABILITIES
