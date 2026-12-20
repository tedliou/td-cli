import asyncio
import json
import logging
import socket
import threading
from pathlib import Path

import pytest
import socketio
import uvicorn
from aiohttp import ClientSession

from td_cli.daemon.transport import _cancel_and_wait, _run_cleanup_steps, create_transport_app
from td_cli.operator_catalog import LOCKED_TOUCHDESIGNER_VERSION

TOKEN = "b" * 64
INSTANCE_ID = "8cf81688-b9a4-4c39-9f92-31c77319c761"
REQUEST_ID = "018f47ec-7f3b-7a34-8f31-2ad70b6f6e2a"


@pytest.mark.asyncio
async def test_cleanup_runs_every_step_after_owned_task_failure() -> None:
    calls: list[str] = []

    async def failed_owner() -> None:
        raise RuntimeError("deadline failed")

    async def record(name: str) -> None:
        calls.append(name)

    owner = asyncio.create_task(failed_owner())
    await asyncio.sleep(0)

    with pytest.raises(RuntimeError, match="deadline failed"):
        await _run_cleanup_steps(
            [
                lambda: _cancel_and_wait(owner),
                lambda: record("lifecycle"),
                lambda: record("effect"),
                lambda: record("sender-one"),
                lambda: record("sender-two"),
            ]
        )

    assert calls == ["lifecycle", "effect", "sender-one", "sender-two"]


def unused_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def registration_payload() -> dict[str, object]:
    return {
        "instance_id": INSTANCE_ID,
        "protocol_versions": [4],
        "agent_version": "0.4.0",
        "td_build": LOCKED_TOUCHDESIGNER_VERSION,
        "capabilities": ["ops.get"],
    }


async def start_server(app) -> tuple[uvicorn.Server, threading.Thread, int]:
    port = unused_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            return server, thread, port
        await asyncio.sleep(0.01)
    raise RuntimeError("test server did not start")


def stop_server(server: uvicorn.Server, thread: threading.Thread) -> None:
    server.should_exit = True
    thread.join(timeout=5)


async def register(
    client: socketio.AsyncClient,
    port: int,
    *,
    synchronize: bool = True,
    payload: dict[str, object] | None = None,
) -> dict[str, object]:
    registered: asyncio.Future[dict[str, object]] = asyncio.get_running_loop().create_future()
    client.on("registered", lambda data: registered.set_result(data))
    await client.connect(f"http://127.0.0.1:{port}", auth={"token": TOKEN})
    await client.emit("register", payload or registration_payload())
    connection = await asyncio.wait_for(registered, 2)
    if synchronize:
        await client.emit("execution_sync", {**connection, "records": []})
    return connection


async def get_json(port: int, path: str) -> tuple[int, object]:
    async with ClientSession() as session:
        response = await session.get(
            f"http://127.0.0.1:{port}{path}",
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        return response.status, await response.json()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "incompatible_fields", [{"td_build": "2025.99999"}, {"protocol_versions": [3]}]
)
async def test_authentication_and_registration_fail_closed(
    tmp_path: Path, incompatible_fields
) -> None:
    server, thread, port = await start_server(create_transport_app(tmp_path, token=TOKEN))
    unauthenticated = socketio.AsyncClient(reconnection=False)
    incompatible = socketio.AsyncClient(reconnection=False)
    registration_error: asyncio.Future[dict[str, object]] = (
        asyncio.get_running_loop().create_future()
    )
    incompatible.on("registration_error", lambda data: registration_error.set_result(data))
    try:
        with pytest.raises(socketio.exceptions.ConnectionError):
            await unauthenticated.connect(f"http://127.0.0.1:{port}", auth={"token": "wrong"})
        await incompatible.connect(f"http://127.0.0.1:{port}", auth={"token": TOKEN})
        await incompatible.emit("register", {**registration_payload(), **incompatible_fields})
        assert (await asyncio.wait_for(registration_error, 2))["code"] == "protocol_incompatible"
    finally:
        if incompatible.connected:
            await incompatible.disconnect()
        stop_server(server, thread)


@pytest.mark.asyncio
async def test_registration_stays_synchronizing_until_agent_replay(tmp_path: Path) -> None:
    server, thread, port = await start_server(create_transport_app(tmp_path, token=TOKEN))
    client = socketio.AsyncClient(reconnection=False)
    try:
        connection = await register(client, port, synchronize=False)
        _, before = await get_json(port, "/v3/instances")
        assert before[0]["status"] == "synchronizing"
        await client.emit("execution_sync", {**connection, "records": []})
        for _ in range(50):
            _, after = await get_json(port, "/v3/instances")
            if after[0]["status"] == "online":
                break
            await asyncio.sleep(0.01)
        assert after[0]["status"] == "online"
    finally:
        if client.connected:
            await client.disconnect()
        stop_server(server, thread)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome_status", "outcome_result", "outcome_error"),
    [
        ("succeeded", {"path": "/secret-path"}, None),
        (
            "failed",
            None,
            {
                "code": "operator_not_found",
                "message": "operator_not_found",
                "details": {},
                "retryable": False,
            },
        ),
    ],
)
async def test_v4_dispatch_and_outcome_are_ordered_durable_and_redacted(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    outcome_status: str,
    outcome_result: object,
    outcome_error: object,
) -> None:
    caplog.set_level(logging.INFO)
    server, thread, port = await start_server(create_transport_app(tmp_path, token=TOKEN))
    client = socketio.AsyncClient(reconnection=False)
    dispatched: asyncio.Future[dict[str, object]] = asyncio.get_running_loop().create_future()
    recorded: asyncio.Future[dict[str, object]] = asyncio.get_running_loop().create_future()
    order = []
    client.on(
        "request_dispatch", lambda data: (order.append("dispatch"), dispatched.set_result(data))
    )
    client.on(
        "outcome_recorded", lambda data: (order.append("recorded"), recorded.set_result(data))
    )
    try:
        connection = await register(client, port)
        async with ClientSession() as session:
            response = await session.post(
                f"http://127.0.0.1:{port}/v3/requests",
                headers={"Authorization": f"Bearer {TOKEN}"},
                json={
                    "request_id": REQUEST_ID,
                    "instance_id": INSTANCE_ID,
                    "command": {"name": "ops.get", "input": {"operator_path": "/secret-path"}},
                },
            )
            assert response.status == 201
        dispatch = await asyncio.wait_for(dispatched, 2)
        assert dispatch["status"] == "dispatched"
        assert isinstance(dispatch["command"], str)
        assert json.loads(dispatch["command"])["input"]["operator_path"] == "/secret-path"
        assert dispatch["execution_id"]
        outcome = {
            **connection,
            "request_id": REQUEST_ID,
            "execution_id": dispatch["execution_id"],
            "status": outcome_status,
            "result": outcome_result,
            "error": outcome_error,
        }
        await client.emit(
            "request_outcome_chunk",
            {
                **connection,
                "request_id": REQUEST_ID,
                "execution_id": dispatch["execution_id"],
                "chunk_index": 0,
                "chunk_count": 1,
                "payload": json.dumps(outcome, separators=(",", ":"), sort_keys=True),
            },
        )
        acknowledgment = await asyncio.wait_for(recorded, 2)
        assert acknowledgment["execution_id"] == dispatch["execution_id"]
        assert order == ["dispatch", "recorded"]
        _, snapshot = await get_json(port, f"/v3/requests/{REQUEST_ID}")
        assert snapshot["status"] == outcome_status
        assert snapshot["result"] == outcome_result
        assert snapshot["error"] == outcome_error
        serialized = "\n".join(record.getMessage() for record in caplog.records)
        assert TOKEN not in serialized
        assert "/secret-path" not in serialized
        assert '"result"' not in serialized
    finally:
        if client.connected:
            await client.disconnect()
        stop_server(server, thread)


@pytest.mark.asyncio
async def test_reconnect_without_a_record_dispatches_the_request_again(tmp_path: Path) -> None:
    server, thread, port = await start_server(create_transport_app(tmp_path, token=TOKEN))
    first = socketio.AsyncClient(reconnection=False)
    dispatched: asyncio.Future[dict[str, object]] = asyncio.get_running_loop().create_future()
    first.on("request_dispatch", lambda data: dispatched.set_result(data))
    second = socketio.AsyncClient(reconnection=False)
    redispatched: asyncio.Future[dict[str, object]] = asyncio.get_running_loop().create_future()
    second.on("request_dispatch", lambda data: redispatched.set_result(data))
    try:
        await register(first, port)
        async with ClientSession() as session:
            response = await session.post(
                f"http://127.0.0.1:{port}/v3/requests",
                headers={"Authorization": f"Bearer {TOKEN}"},
                json={
                    "request_id": REQUEST_ID,
                    "instance_id": INSTANCE_ID,
                    "command": {"name": "ops.get", "input": {"operator_path": "/project1"}},
                },
            )
            assert response.status == 201
        dispatch = await asyncio.wait_for(dispatched, 2)
        await first.disconnect()  # before the Agent recorded the dispatch

        second_connection = await register(second, port)
        again = await asyncio.wait_for(redispatched, 2)
        assert again["request_id"] == REQUEST_ID
        assert again["connection_id"] == second_connection["connection_id"]
        assert again["execution_id"] != dispatch["execution_id"]
    finally:
        for client in (first, second):
            if client.connected:
                await client.disconnect()
        stop_server(server, thread)


@pytest.mark.asyncio
async def test_reconnect_reconciles_matching_retained_outcome(tmp_path: Path) -> None:
    server, thread, port = await start_server(create_transport_app(tmp_path, token=TOKEN))
    first = socketio.AsyncClient(reconnection=False)
    dispatched: asyncio.Future[dict[str, object]] = asyncio.get_running_loop().create_future()
    first.on("request_dispatch", lambda data: dispatched.set_result(data))
    second = socketio.AsyncClient(reconnection=False)
    recorded: asyncio.Future[dict[str, object]] = asyncio.get_running_loop().create_future()
    second.on("outcome_recorded", lambda data: recorded.set_result(data))
    try:
        await register(first, port)
        async with ClientSession() as session:
            response = await session.post(
                f"http://127.0.0.1:{port}/v3/requests",
                headers={"Authorization": f"Bearer {TOKEN}"},
                json={
                    "request_id": REQUEST_ID,
                    "instance_id": INSTANCE_ID,
                    "command": {"name": "ops.get", "input": {"operator_path": "/project1"}},
                },
            )
            assert response.status == 201
        dispatch = await asyncio.wait_for(dispatched, 2)
        await first.disconnect()
        for _ in range(50):
            _, instances = await get_json(port, "/v3/instances")
            if [item["status"] for item in instances] == ["offline"]:
                break
            await asyncio.sleep(0.01)
        assert [item["status"] for item in instances] == ["offline"]
        _, held = await get_json(port, f"/v3/requests/{REQUEST_ID}")
        assert held["status"] == "dispatched"

        second_connection = await register(second, port, synchronize=False)
        await second.emit(
            "execution_sync",
            {
                **second_connection,
                "records": [
                    {
                        "phase": "outcome",
                        "request_id": REQUEST_ID,
                        "execution_id": dispatch["execution_id"],
                        "status": "succeeded",
                        "result": {"path": "/project1"},
                        "error": None,
                    }
                ],
            },
        )
        await asyncio.wait_for(recorded, 2)
        _, succeeded = await get_json(port, f"/v3/requests/{REQUEST_ID}")
        assert succeeded["status"] == "succeeded"
    finally:
        for client in (first, second):
            if client.connected:
                await client.disconnect()
        stop_server(server, thread)


@pytest.mark.asyncio
async def test_reconnect_reassembles_bounded_outcome_chunks_before_synchronizing(
    tmp_path: Path,
) -> None:
    server, thread, port = await start_server(create_transport_app(tmp_path, token=TOKEN))
    first = socketio.AsyncClient(reconnection=False)
    second = socketio.AsyncClient(reconnection=False)
    dispatched: asyncio.Future[dict[str, object]] = asyncio.get_running_loop().create_future()
    recorded: asyncio.Future[dict[str, object]] = asyncio.get_running_loop().create_future()
    first.on("request_dispatch", lambda data: dispatched.set_result(data))
    second.on("outcome_recorded", lambda data: recorded.set_result(data))
    try:
        await register(first, port)
        async with ClientSession() as session:
            response = await session.post(
                f"http://127.0.0.1:{port}/v3/requests",
                headers={"Authorization": f"Bearer {TOKEN}"},
                json={
                    "request_id": REQUEST_ID,
                    "instance_id": INSTANCE_ID,
                    "command": {"name": "ops.get", "input": {"operator_path": "/project1"}},
                },
            )
            assert response.status == 201
        dispatch = await asyncio.wait_for(dispatched, 2)
        await first.disconnect()

        second_connection = await register(second, port, synchronize=False)
        outcome = {
            **second_connection,
            "request_id": REQUEST_ID,
            "execution_id": dispatch["execution_id"],
            "status": "succeeded",
            "result": {"payload": "x" * 70_000},
            "error": None,
        }
        encoded = json.dumps(outcome, separators=(",", ":"), sort_keys=True)
        size = 24 * 1024
        payloads = [encoded[offset : offset + size] for offset in range(0, len(encoded), size)]
        for index, payload in enumerate(payloads):
            await second.emit(
                "request_outcome_chunk",
                {
                    **second_connection,
                    "request_id": REQUEST_ID,
                    "execution_id": dispatch["execution_id"],
                    "chunk_index": index,
                    "chunk_count": len(payloads),
                    "payload": payload,
                },
            )
        await second.emit("execution_sync", {**second_connection, "records": []})

        await asyncio.wait_for(recorded, 2)
        _, succeeded = await get_json(port, f"/v3/requests/{REQUEST_ID}")
        assert succeeded["status"] == "succeeded"
        assert succeeded["result"] == {"payload": "x" * 70_000}
        _, instances = await get_json(port, "/v3/instances")
        assert instances[0]["status"] == "online"
    finally:
        for client in (first, second):
            if client.connected:
                await client.disconnect()
        stop_server(server, thread)


@pytest.mark.asyncio
async def test_replacement_disconnects_old_sender_before_new_generation_dispatch(
    tmp_path: Path,
) -> None:
    server, thread, port = await start_server(create_transport_app(tmp_path, token=TOKEN))
    first = socketio.AsyncClient(reconnection=False)
    second = socketio.AsyncClient(reconnection=False)
    dispatched: asyncio.Future[dict[str, object]] = asyncio.get_running_loop().create_future()
    second.on("request_dispatch", lambda data: dispatched.set_result(data))
    try:
        await register(first, port)
        await register(second, port)
        for _ in range(100):
            if not first.connected:
                break
            await asyncio.sleep(0.01)
        assert first.connected is False
        async with ClientSession() as session:
            response = await session.post(
                f"http://127.0.0.1:{port}/v3/requests",
                headers={"Authorization": f"Bearer {TOKEN}"},
                json={
                    "request_id": REQUEST_ID,
                    "instance_id": INSTANCE_ID,
                    "command": {"name": "ops.get", "input": {"operator_path": "/project1"}},
                },
            )
            assert response.status == 201
        assert (await asyncio.wait_for(dispatched, 2))["request_id"] == REQUEST_ID
    finally:
        for client in (first, second):
            if client.connected:
                await client.disconnect()
        stop_server(server, thread)


@pytest.mark.asyncio
async def test_draining_and_offline_states_control_admission(tmp_path: Path) -> None:
    server, thread, port = await start_server(
        create_transport_app(tmp_path, token=TOKEN, heartbeat_timeout=0.1, offline_retention=1.0)
    )
    client = socketio.AsyncClient(reconnection=False)
    heartbeat = asyncio.Event()
    client.on("heartbeat_recorded", lambda _: heartbeat.set())
    try:
        connection = await register(client, port)
        await client.emit("heartbeat", {**connection, "status": "draining"})
        await asyncio.wait_for(heartbeat.wait(), 2)
        async with ClientSession() as session:
            rejected = await session.post(
                f"http://127.0.0.1:{port}/v3/requests",
                headers={"Authorization": f"Bearer {TOKEN}"},
                json={
                    "request_id": REQUEST_ID,
                    "instance_id": INSTANCE_ID,
                    "command": {"name": "ops.get", "input": {"operator_path": "/project1"}},
                },
            )
            assert rejected.status == 409
            assert (await rejected.json())["detail"] == "instance_draining"
        for _ in range(100):
            if not client.connected:
                break
            await asyncio.sleep(0.01)
        assert client.connected is False
        _, offline = await get_json(port, "/v3/instances")
        assert offline[0]["status"] == "offline"
        await asyncio.sleep(1.1)
        _, expired = await get_json(port, "/v3/instances")
        assert expired == []
    finally:
        if client.connected:
            await client.disconnect()
        stop_server(server, thread)


@pytest.mark.asyncio
async def test_sender_failure_degrades_health_without_logging_payloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    original_emit = socketio.AsyncServer.emit

    async def fail_registered(self, event, *args, **kwargs):
        if event == "registered":
            raise RuntimeError("sender failed")
        return await original_emit(self, event, *args, **kwargs)

    monkeypatch.setattr(socketio.AsyncServer, "emit", fail_registered)
    caplog.set_level(logging.INFO, logger="td_cli.lifecycle")
    server, thread, port = await start_server(create_transport_app(tmp_path, token=TOKEN))
    client = socketio.AsyncClient(reconnection=False)
    try:
        await client.connect(f"http://127.0.0.1:{port}", auth={"token": TOKEN})
        await client.emit("register", registration_payload())
        for _ in range(100):
            _, health = await get_json(port, "/v3/health")
            if health["ready"] is False:
                break
            await asyncio.sleep(0.01)
        assert health["ready"] is False
        serialized = "\n".join(record.getMessage() for record in caplog.records)
        assert TOKEN not in serialized
        assert "/secret-path" not in serialized
        assert "result" not in serialized
    finally:
        if client.connected:
            await client.disconnect()
        stop_server(server, thread)


@pytest.mark.asyncio
async def test_sender_saturation_degrades_health_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_emit = socketio.AsyncServer.emit
    gate = asyncio.Event()

    async def block_heartbeat(self, event, *args, **kwargs):
        if event == "heartbeat_recorded":
            await gate.wait()
        return await original_emit(self, event, *args, **kwargs)

    monkeypatch.setattr(socketio.AsyncServer, "emit", block_heartbeat)
    server, thread, port = await start_server(
        create_transport_app(tmp_path, token=TOKEN, outbound_capacity=1)
    )
    client = socketio.AsyncClient(reconnection=False)
    try:
        connection = await register(client, port)
        for _ in range(8):
            await client.emit("heartbeat", connection)
        for _ in range(100):
            _, health = await get_json(port, "/v3/health")
            if health["ready"] is False:
                break
            await asyncio.sleep(0.01)
        assert health["ready"] is False
    finally:
        gate.set()
        if client.connected:
            await client.disconnect()
        stop_server(server, thread)


@pytest.mark.asyncio
async def test_instances_report_the_open_project_and_follow_heartbeats(tmp_path: Path) -> None:
    server, thread, port = await start_server(create_transport_app(tmp_path, token=TOKEN))
    client = socketio.AsyncClient(reconnection=False)
    heartbeat = asyncio.Event()
    client.on("heartbeat_recorded", lambda _: heartbeat.set())
    try:
        first = {"name": "HelloBloom.651", "folder": "E:/work"}
        connection = await register(
            client, port, payload={**registration_payload(), "project": first}
        )
        _, listed = await get_json(port, "/v3/instances")
        assert listed[0]["project"] == first

        saved_as = {"name": "HelloBloom.652", "folder": "E:/work"}
        await client.emit("heartbeat", {**connection, "status": "online", "project": saved_as})
        await asyncio.wait_for(heartbeat.wait(), 2)
        _, listed = await get_json(port, "/v3/instances")
        assert listed[0]["project"] == saved_as
    finally:
        if client.connected:
            await client.disconnect()
        stop_server(server, thread)


@pytest.mark.asyncio
async def test_instances_report_no_project_for_older_agents(tmp_path: Path) -> None:
    server, thread, port = await start_server(create_transport_app(tmp_path, token=TOKEN))
    client = socketio.AsyncClient(reconnection=False)
    try:
        await register(client, port, payload={**registration_payload(), "project": {"name": 7}})
        _, listed = await get_json(port, "/v3/instances")
        assert listed[0]["project"] is None
    finally:
        if client.connected:
            await client.disconnect()
        stop_server(server, thread)


@pytest.mark.asyncio
async def test_fatal_stop_answers_open_long_polls_before_the_server_stops(tmp_path: Path) -> None:
    stopped = threading.Event()
    app = create_transport_app(tmp_path, token=TOKEN, shutdown=stopped.set)
    server, thread, port = await start_server(app)
    client = socketio.AsyncClient(reconnection=False)
    dispatched: asyncio.Future[dict[str, object]] = asyncio.get_running_loop().create_future()
    client.on("request_dispatch", lambda data: dispatched.set_result(data))
    command = {"name": "ops.get", "input": {"operator_path": "/project1"}}
    try:
        await register(client, port)
        async with ClientSession(headers={"Authorization": f"Bearer {TOKEN}"}) as session:
            submitted = await session.post(
                f"http://127.0.0.1:{port}/v3/requests",
                json={"request_id": REQUEST_ID, "instance_id": INSTANCE_ID, "command": command},
            )
            assert submitted.status == 201
            await asyncio.wait_for(dispatched, 2)
            poll = asyncio.create_task(
                session.get(f"http://127.0.0.1:{port}/v3/requests/{REQUEST_ID}?wait_ms=20000")
            )
            store = app.other_asgi_app.state.request_store

            async def unavailable(*args: object, **kwargs: object) -> object:
                raise RuntimeError("store unavailable")

            # The failing store also keeps the controlled shutdown from settling the Request.
            store.create_or_get = unavailable
            store.find_by_statuses = unavailable
            await session.post(
                f"http://127.0.0.1:{port}/v3/requests",
                json={
                    "request_id": "018f47ec-7f3b-7a34-8f31-2ad70b6f6e2b",
                    "instance_id": INSTANCE_ID,
                    "command": command,
                },
            )
            answered = await asyncio.wait_for(poll, 5)
            assert answered.status == 200
            assert (await answered.json())["status"] == "dispatched"
        assert stopped.is_set()
    finally:
        if client.connected:
            await client.disconnect()
        stop_server(server, thread)
