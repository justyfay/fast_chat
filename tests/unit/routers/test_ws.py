from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pytest_mock import MockerFixture
from starlette.websockets import WebSocketDisconnect

from fast_chat.routers.v1 import ws


@pytest.mark.parametrize("error", [WebSocketDisconnect(), RuntimeError("test failure")])
async def test_finished_handler_removes_its_connection(
    error: Exception, mocker: MockerFixture
) -> None:
    # Arrange
    connections = {}
    mocker.patch.object(ws, "active_connections", connections)
    socket = AsyncMock()
    socket.receive_json.side_effect = error

    # Act
    await ws.websocket_endpoint(socket, 1, SimpleNamespace(id=1), None)

    # Assert
    socket.accept.assert_awaited_once()
    assert connections == {}


async def test_closing_one_tab_keeps_other_tabs_registered(
    mocker: MockerFixture,
) -> None:
    # Arrange
    connections = {}
    mocker.patch.object(ws, "active_connections", connections)
    socket = AsyncMock()
    other_tab = AsyncMock()

    async def disconnect() -> None:
        connections[1].add(other_tab)
        raise WebSocketDisconnect()

    socket.receive_json.side_effect = disconnect

    # Act
    await ws.websocket_endpoint(socket, 1, SimpleNamespace(id=1), None)

    # Assert
    assert connections == {1: {other_tab}}
