import re
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace

import pytest

from td_cli.operator_catalog import LOCKED_TOUCHDESIGNER_VERSION


def load_builder() -> dict[str, object]:
    return run_path(str(Path("agent/build_td.py")))


def test_locked_runtime_uses_touchdesigner_build_as_full_version() -> None:
    builder = load_builder()
    application = SimpleNamespace(version="099", build=LOCKED_TOUCHDESIGNER_VERSION)

    assert (
        builder["locked_touchdesigner_version"](application, LOCKED_TOUCHDESIGNER_VERSION)
        == LOCKED_TOUCHDESIGNER_VERSION
    )


def test_unlocked_runtime_is_rejected_with_observed_build() -> None:
    builder = load_builder()
    application = SimpleNamespace(version="099", build="1999.10000")

    with pytest.raises(
        RuntimeError,
        match=rf"locked TouchDesigner {re.escape(LOCKED_TOUCHDESIGNER_VERSION)} required; "
        r"got 1999\.10000",
    ):
        builder["locked_touchdesigner_version"](application, LOCKED_TOUCHDESIGNER_VERSION)


class PulseParameter:
    def __init__(self, callback) -> None:
        self.callback = callback

    def pulse(self) -> None:
        self.callback()


class AgentParameters:
    def __init__(self, agent) -> None:
        self.ext0object = None
        self.ext0name = ""
        self.ext0promote = False
        self.initextonstart = False
        self.reinitextensions = PulseParameter(lambda: initialize_extension(agent))


class GuardedRuntimeParameters:
    def __init__(self, agent) -> None:
        object.__setattr__(self, "agent", agent)
        object.__setattr__(self, "start", False)
        object.__setattr__(self, "create", False)
        object.__setattr__(self, "framestart", False)
        object.__setattr__(self, "active", False)

    def __setattr__(self, name: str, value: object) -> None:
        if name in {"start", "create", "framestart", "active"} and value:
            assert hasattr(self.agent.ext, "Agent"), f"{name} enabled before Agent extension"
        object.__setattr__(self, name, value)


class FakeExtension:
    def __init__(self, owner=None, project_info=None, app_info=None) -> None:
        self.owner = owner
        self.project_info = project_info
        self.app_info = app_info
        self.auth_table = None

    def refresh_auth(self, table) -> None:
        self.auth_table = table


class ExtensionModule:
    AgentExt = FakeExtension


def initialize_extension(agent) -> None:
    extension = FakeExtension(agent)
    agent.ext.Agent = extension
    agent.extensions = [extension]


class FakeAgentComponent:
    def __init__(self) -> None:
        self.ext = SimpleNamespace()
        self.extensions = []
        self.par = AgentParameters(self)


def test_builder_configures_inactive_runtime_without_initializing_extension() -> None:
    builder = load_builder()
    agent = FakeAgentComponent()
    heartbeat = SimpleNamespace(par=GuardedRuntimeParameters(agent))
    socket = SimpleNamespace(par=GuardedRuntimeParameters(agent))
    extension_dat = object()
    auth_table = object()

    builder["configure_agent_runtime"](
        agent=agent,
        extension_dat=extension_dat,
        heartbeat_dat=heartbeat,
        socket_dat=socket,
        auth_table=auth_table,
    )

    assert agent.par.ext0name == "Agent"
    assert agent.par.ext0promote is True
    assert agent.par.initextonstart is True
    assert not hasattr(agent, "Agent")
    assert not hasattr(agent.ext, "Agent")
    assert agent.extensions == []
    assert heartbeat.par.start is False
    assert heartbeat.par.create is False
    assert heartbeat.par.framestart is False
    assert socket.par.active is False


def test_extension_object_expression_instantiates_agent_extension() -> None:
    builder = load_builder()
    agent = FakeAgentComponent()
    heartbeat = SimpleNamespace(par=GuardedRuntimeParameters(agent))
    socket = SimpleNamespace(par=GuardedRuntimeParameters(agent))
    extension_dat = SimpleNamespace(module=ExtensionModule)

    builder["configure_agent_runtime"](
        agent=agent,
        extension_dat=extension_dat,
        heartbeat_dat=heartbeat,
        socket_dat=socket,
        auth_table=object(),
    )

    expression = agent.par.ext0object
    compiled = compile(expression, "<TouchDesigner Extension 1>", "eval")
    operators = {"./agent_extension": extension_dat}
    extension = eval(
        compiled,
        {
            "op": operators.__getitem__,
            "me": agent,
            "project": object(),
            "app": SimpleNamespace(build=LOCKED_TOUCHDESIGNER_VERSION),
        },
    )

    assert isinstance(extension, FakeExtension)
    assert extension.owner is agent
    assert extension.app_info.build == LOCKED_TOUCHDESIGNER_VERSION


class FakeConnector:
    def connect(self, _operator) -> None:
        pass


class FakeOperator:
    def appendCustomPage(self, name):
        return SimpleNamespace(appendStr=lambda name: [SimpleNamespace()])

    def __init__(self, name: str, parent=None) -> None:
        self.name = name
        self.parent = parent
        self.children = []
        self.text = ""
        self.par = SimpleNamespace()
        self.inputConnectors = [FakeConnector() for _ in range(4)]

    def create(self, operator_type, name: str):
        child = FakeOperator(name, self)
        if operator_type == "baseCOMP":
            child.ext = SimpleNamespace()
            child.extensions = []
            child.par = AgentParameters(child)
        elif operator_type == "socketioDAT":
            child.par = SimpleNamespace(
                active=False,
                url="",
                delay=0,
                callbacks=None,
                clamp=False,
                maxlines=0,
            )
            self.children.append(FakeOperator(f"{name}_callbacks", self))
        elif operator_type == "executeDAT":
            child.par = GuardedRuntimeParameters(self)
        elif operator_type == "tableDAT":
            child.rows = [[""]]
            child.clear = child.rows.clear
            child.appendRow = child.rows.append
        self.children.append(child)
        return child

    def op(self, name: str):
        return next((child for child in self.children if child.name == name), None)

    def destroy(self) -> None:
        self.parent.children.remove(self)

    def save(self, output: str) -> None:
        Path(output).write_bytes(b"derived")


def test_canonical_build_removes_unused_generated_socket_callbacks(tmp_path: Path) -> None:
    project = FakeOperator("project1")
    builder = run_path(
        str(Path("agent/build_td.py")),
        init_globals={
            "app": SimpleNamespace(build=LOCKED_TOUCHDESIGNER_VERSION),
            "op": lambda path: project if path == "/project1" else None,
            "baseCOMP": "baseCOMP",
            "textDAT": "textDAT",
            "executeDAT": "executeDAT",
            "tableDAT": "tableDAT",
            "socketioDAT": "socketioDAT",
        },
    )
    output = tmp_path / "td-agent.tox"

    evidence = builder["build"]("agent", output, "revision")

    assert project.op("td_agent").op("events_table").rows == [
        ["registered"],
        ["registration_error"],
        ["request_dispatch"],
        ["outcome_recorded"],
        ["record_release"],
        ["daemon_draining"],
    ]
    assert evidence["operators"] == [
        "agent_extension",
        "agent_manifest",
        "auth_table",
        "events_table",
        "heartbeat_execute",
        "operator_catalog",
        "socket_callbacks",
        "socketio1",
    ]
