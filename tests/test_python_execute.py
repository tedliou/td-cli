"""python.execute: Python run in the TouchDesigner Instance, as the Textport would run it."""

import builtins
import importlib.util
import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from td_cli.command_catalog import COMMAND_CATALOG, MAX_PYTHON_SOURCE_BYTES, CommandEffect
from td_cli.error_catalog import ERROR_CATALOG
from td_cli.operator_catalog import LOCKED_TOUCHDESIGNER_VERSION

spec = importlib.util.spec_from_file_location("td_agent_python", Path("agent/extension.py"))
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
AgentExt = module.AgentExt


@pytest.fixture(autouse=True)
def isolated_touchdesigner_runtime(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(builtins, "_td_cli_runtime_session_id", str(uuid.uuid4()))
    monkeypatch.setattr(
        builtins, "app", SimpleNamespace(build=LOCKED_TOUCHDESIGNER_VERSION), raising=False
    )
    monkeypatch.delattr(builtins, "_td_cli_agent_state", raising=False)


class FakeOwner:
    path = "/project1/td_agent"

    def __init__(self) -> None:
        self.id = id(self)
        self.values: dict[str, object] = {}

    def fetch(self, key, default=None, *, search=True):
        return self.values.get(key, default)

    def store(self, key, value) -> None:
        self.values[key] = value

    def op(self, name):
        files = {"operator_catalog": "operator-catalog.json", "agent_manifest": "manifest.json"}
        if name not in files:
            return None
        return SimpleNamespace(text=(Path("agent") / files[name]).read_text(encoding="utf-8"))


class Operator:
    def __init__(self, path: str) -> None:
        self.path = path
        self.name = path.rsplit("/", 1)[-1]
        self.comment = ""

    def __repr__(self) -> str:
        return f"type:baseCOMP path:{self.path}"


ROOT = Operator("/")
PROJECT = Operator("/project1")


def agent() -> object:
    instance = AgentExt(FakeOwner(), operator_lookup={"/": ROOT, "/project1": PROJECT}.get)
    instance.connection_id = "connection-1"
    PROJECT.comment = ""
    return instance


def run(instance, source: str, request_id: str = "request-1") -> dict:
    """Submit one validated python.execute through dispatch, as the Daemon would."""
    command = {
        "name": "python.execute",
        "input": COMMAND_CATALOG.validate_input("python.execute", {"source": source}),
    }
    event, _ = instance.dispatch(
        {
            "request_id": request_id,
            "instance_id": instance.instance_id,
            "connection_id": instance.connection_id,
            "execution_id": f"execution-{request_id}",
            "command": command,
        }
    )
    assert event == "execute"
    outcome = instance.execute_authorized(request_id, f"execution-{request_id}")
    # The Agent sends the outcome as JSON text; the Daemon restores the public result.
    outcome = json.loads(json.dumps(outcome))
    if outcome["result"] is not None:
        outcome["result"] = COMMAND_CATALOG.normalize_result(command, outcome["result"])
    return outcome


def test_a_final_expression_returns_its_json_value_and_print_is_captured() -> None:
    outcome = run(
        agent(),
        "names = [op('/project1').name, None]\nprint('built', len(names))\n"
        "{'names': names, 'me': me.path, 'build': app.build, 'missing': None}",
    )

    assert outcome["status"] == "succeeded"
    assert outcome["result"] == {
        "value_type": "json",
        "value": {
            "names": ["project1", None],
            "me": "/",
            "build": LOCKED_TOUCHDESIGNER_VERSION,
            "missing": None,
        },
        "value_repr": None,
        "value_truncated": False,
        "stdout": "built 2\n",
        "stderr": "",
        "stdout_truncated": False,
        "stderr_truncated": False,
    }


def test_a_value_json_cannot_carry_is_returned_as_its_repr() -> None:
    result = run(agent(), "op('/project1')")["result"]

    assert (result["value_type"], result["value"]) == ("repr", None)
    assert result["value_repr"] == "type:baseCOMP path:/project1"


def test_statements_without_a_final_expression_return_no_value_and_change_the_project() -> None:
    instance = agent()
    result = run(instance, "op('/project1').comment = 'set by python'")["result"]

    assert (result["value_type"], result["value"], result["value_repr"]) == ("none", None, None)
    assert PROJECT.comment == "set by python"


def test_an_exception_fails_with_its_traceback_and_keeps_earlier_effects() -> None:
    outcome = run(agent(), "print('before')\nop('/project1').comment = 'kept'\n1 / 0\n")

    assert outcome["status"] == "failed"
    assert outcome["result"] is None
    error = outcome["error"]
    assert error["code"] == "python_exception"
    assert error["details"]["exception_type"] == "ZeroDivisionError"
    assert error["details"]["traceback"].endswith(
        '  File "<td-cli>", line 3, in <module>\n    1 / 0\n    ~~^~~\n'
        "ZeroDivisionError: division by zero\n"
    )
    assert "extension.py" not in error["details"]["traceback"]
    assert error["details"]["stdout"] == "before\n"
    assert PROJECT.comment == "kept"


def test_a_syntax_error_runs_nothing() -> None:
    outcome = run(agent(), "op('/project1').comment = 'never'\nprint(\n")

    assert outcome["status"] == "failed"
    assert outcome["error"]["code"] == "python_syntax_error"
    assert outcome["error"]["details"]["exception_type"] == "SyntaxError"
    assert outcome["error"]["details"]["line"] == 2
    assert PROJECT.comment == ""


def test_system_exit_from_the_code_is_an_exception_outcome() -> None:
    outcome = run(agent(), "raise SystemExit(3)")

    assert (outcome["status"], outcome["error"]["code"]) == ("failed", "python_exception")
    assert outcome["error"]["details"]["exception_type"] == "SystemExit"


def test_every_run_starts_with_fresh_globals() -> None:
    instance = agent()
    assert run(instance, "kept = 1", "request-1")["status"] == "succeeded"

    outcome = run(instance, "kept", "request-2")

    assert outcome["error"]["details"]["exception_type"] == "NameError"


def test_large_output_is_cut_so_the_outcome_still_reports_success() -> None:
    instance = agent()
    outcome = run(instance, "print('\\x00' * 100_000)\n'é' * 100_000")

    assert outcome["status"] == "succeeded"
    result = outcome["result"]
    assert result["stdout_truncated"] is True
    assert len(json.dumps(result["stdout"])) - 2 <= instance.PYTHON_TEXT_LIMIT
    assert (result["value_type"], result["value_truncated"]) == ("repr", True)
    assert len(json.dumps(outcome).encode()) < instance.MAX_OUTCOME_BYTES


def test_the_command_is_a_bounded_unbatched_mutation_with_catalogued_errors() -> None:
    assert COMMAND_CATALOG.effect("python.execute") is CommandEffect.MUTATION
    assert "python.execute" not in COMMAND_CATALOG.batch_names
    assert "python.execute" not in COMMAND_CATALOG.frame_batch_names
    assert "python.execute" in AgentExt.CAPABILITIES
    assert {"python_syntax_error", "python_exception"} <= ERROR_CATALOG.codes
    limit = "x" * MAX_PYTHON_SOURCE_BYTES
    assert COMMAND_CATALOG.validate_input("python.execute", {"source": limit})
    for rejected in ({"source": limit + "x"}, {"source": ""}, {"code": "1"}):
        with pytest.raises(ValidationError):
            COMMAND_CATALOG.validate_input("python.execute", rejected)
