import asyncio
from uuid import uuid4

import pytest
from async_asgi_testclient import TestClient
from asyncpg import Connection
from faker import Faker
from pytest_mock import MockerFixture
from sqlalchemy.exc import SQLAlchemyError

from fast_chat.routers.v1.ws import active_connections
from fast_chat.dao.message import MessageDAO

from ....constants import RoutersTestData
from ....utils.auth import UserData, register_payload
from ....utils.ws import receive_json


@pytest.fixture
def telegram_task(mocker: MockerFixture):
    return mocker.patch("fast_chat.routers.v1.ws.send_notification_to_telegram")


async def test_message_is_delivered_to_online_recipient_and_copied_to_sender(
    main_client: TestClient,
    other_client: TestClient,
    user_one: UserData,
    user_two: UserData,
    telegram_task,
    faker: Faker,
) -> None:
    """
    Обмен сообщениями между двумя пользователями:
    получатель получает сообщение, отправителю приходит копия
    """
    # Arrange
    body = faker.sentence()
    async with (
        main_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_one.id)
        ) as alisson_ws,
        other_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_two.id)
        ) as courtois_ws,
    ):
        # Act
        await alisson_ws.send_json(
            {"sender_id": user_one.id, "recipient_id": user_two.id, "body": body}
        )
        courtois_msg = await receive_json(courtois_ws)
        alisson_msg = await receive_json(alisson_ws)

    # Assert
    assert courtois_msg == alisson_msg
    assert courtois_msg["sender_id"] == user_one.id
    assert courtois_msg["recipient_id"] == user_two.id
    assert courtois_msg["body"] == body
    telegram_task.delay.assert_not_called()


async def test_message_reaches_all_open_tabs_of_both_users(
    main_client: TestClient,
    other_client: TestClient,
    user_one: UserData,
    user_two: UserData,
    telegram_task,
    faker: Faker,
) -> None:
    """
    У пользователя открыто две вкладки: сообщение собеседника приходит в обе,
    а отправителю его сообщение приходит копией во все его вкладки
    """
    # Arrange
    body = faker.sentence()
    reply_body = faker.sentence()
    async with (
        main_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_one.id)
        ) as alisson_tab_1,
        main_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_one.id)
        ) as alisson_tab_2,
        other_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_two.id)
        ) as courtois_ws,
    ):
        # Act
        await alisson_tab_1.send_json({"recipient_id": user_two.id, "body": body})
        courtois_msg = await receive_json(courtois_ws)
        copy_tab_1 = await receive_json(alisson_tab_1)
        copy_tab_2 = await receive_json(alisson_tab_2)
        await courtois_ws.send_json({"recipient_id": user_one.id, "body": reply_body})
        await receive_json(courtois_ws)
        reply_tab_1 = await receive_json(alisson_tab_1)
        reply_tab_2 = await receive_json(alisson_tab_2)

    # Assert
    assert copy_tab_1 == copy_tab_2 == courtois_msg
    assert courtois_msg["body"] == body
    assert reply_tab_1 == reply_tab_2
    assert reply_tab_1["body"] == reply_body


@pytest.mark.parametrize(
    "frame",
    [
        '{"recipient_id": 2, "body": "bad", "client_msg_id": "abc"}',
        '{"recipient_id": 2, "body": "bad", "client_msg_id": ""}',
        '{"recipient_id": 2}',
        '{"recipient_id": 2, "body": 123}',
        "[]",
        "{",
    ],
)
async def test_invalid_frame_returns_error_and_connection_still_works(
    frame: str,
    main_client: TestClient,
    other_client: TestClient,
    user_one: UserData,
    user_two: UserData,
    pg_conn: Connection,
    telegram_task,
) -> None:
    """
    Некорректный фрейм получает ошибку 422, соединение остаётся рабочим:
    следующий валидный фрейм доставляется получателю, а отправителю приходит его копия
    """
    # Arrange
    async with (
        main_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_one.id)
        ) as sender,
        other_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_two.id)
        ) as recipient,
    ):
        # Act
        await sender.send_text(frame)
        error = await receive_json(sender)
        await sender.send_json({"recipient_id": user_two.id, "body": "valid"})
        delivered = await receive_json(recipient)
        sender_copy = await receive_json(sender)

        # Assert
        assert error["type"] == "error"
        assert error["code"] == 422
        assert delivered == sender_copy
        assert delivered["body"] == "valid"
        assert await pg_conn.fetchval("SELECT count(*) FROM message") == 1


async def test_database_failure_rolls_back_and_socket_accepts_next_message(
    main_client: TestClient,
    other_client: TestClient,
    user_one: UserData,
    user_two: UserData,
    pg_conn: Connection,
    mocker: MockerFixture,
    telegram_task,
) -> None:
    """
    Сбой записи в БД откатывает транзакцию: отправитель получает ошибку 500,
    сообщение не сохраняется, а сокет принимает следующий фрейм
    """
    # Arrange
    original = MessageDAO.add_idempotent

    async def fail_after_insert(self, *args, **kwargs):
        await original(self, *args, **kwargs)
        raise SQLAlchemyError("simulated write failure")

    patched = mocker.patch.object(MessageDAO, "add_idempotent", fail_after_insert)
    async with (
        main_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_one.id)
        ) as sender,
        other_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_two.id)
        ) as recipient,
    ):
        # Act
        await sender.send_json({"recipient_id": user_two.id, "body": "failed"})
        error = await receive_json(sender)
        assert await pg_conn.fetchval("SELECT count(*) FROM message") == 0
        mocker.stop(patched)
        await sender.send_json({"recipient_id": user_two.id, "body": "valid"})
        delivered = await receive_json(recipient)
        sender_copy = await receive_json(sender)

        # Assert
        assert error["type"] == "error"
        assert error["code"] == 500
        assert delivered == sender_copy
        assert delivered["body"] == "valid"
        assert await pg_conn.fetchval("SELECT count(*) FROM message") == 1


async def test_message_is_saved_and_available_via_history(
    main_client: TestClient,
    user_one: UserData,
    user_two: UserData,
    telegram_task,
    faker: Faker,
) -> None:
    """Сообщение, отправленное через WebSocket, сохраняется и доступно в истории"""
    # Arrange
    body = faker.sentence()
    async with main_client.websocket_connect(
        RoutersTestData.WS_URL.format(user_id=user_one.id)
    ) as alisson_ws:
        # Act
        await alisson_ws.send_json(
            {"sender_id": user_one.id, "recipient_id": user_two.id, "body": body}
        )
        await receive_json(alisson_ws)

    # Assert
    history = (
        await main_client.get(RoutersTestData.MESSAGES_URL.format(user_id=user_two.id))
    ).json()
    assert [(m["sender_id"], m["body"]) for m in history] == [(user_one.id, body)]


async def test_message_body_is_encrypted_in_db(
    main_client: TestClient,
    pg_conn: Connection,
    user_one: UserData,
    user_two: UserData,
    telegram_task,
    faker: Faker,
) -> None:
    """Сообщение, отправленное через WebSocket, хранится в БД в зашифрованном виде"""
    # Arrange
    body = faker.sentence()
    async with main_client.websocket_connect(
        RoutersTestData.WS_URL.format(user_id=user_one.id)
    ) as alisson_ws:
        # Act
        await alisson_ws.send_json(
            {"sender_id": user_one.id, "recipient_id": user_two.id, "body": body}
        )
        await receive_json(alisson_ws)

    # Assert
    assert await pg_conn.fetchval("SELECT body FROM message") != body


async def test_offline_recipient_with_telegram_code_gets_notification(
    main_client: TestClient,
    other_client: TestClient,
    user_one: UserData,
    telegram_task,
    faker: Faker,
) -> None:
    """Оффлайн-получателю с Telegram-кодом отправляется уведомление в Telegram"""
    # Arrange
    body = faker.sentence()
    user_two = await other_client.post(
        RoutersTestData.REGISTER_URL,
        json=register_payload(
            email="courtois@example.com",
            full_name="Thibaut Courtois",
            telegram_unic_code="777",
        ),
    )
    user_two_id = user_two.json()["id"]

    async with main_client.websocket_connect(
        RoutersTestData.WS_URL.format(user_id=user_one.id)
    ) as alisson_ws:
        # Act
        await alisson_ws.send_json(
            {"sender_id": user_one.id, "recipient_id": user_two_id, "body": body}
        )
        await receive_json(alisson_ws)

    # Assert
    telegram_task.delay.assert_called_once_with(
        chat_id=777, message=body, sender_name="Alisson Becker"
    )


async def test_offline_recipient_without_telegram_code_gets_no_notification(
    main_client: TestClient,
    user_one: UserData,
    user_two: UserData,
    telegram_task,
    faker: Faker,
) -> None:
    """Оффлайн-получателю без Telegram-кода уведомление не отправляется"""
    # Arrange
    body = faker.sentence()
    async with main_client.websocket_connect(
        RoutersTestData.WS_URL.format(user_id=user_one.id)
    ) as alisson_ws:
        # Act
        await alisson_ws.send_json(
            {"sender_id": user_one.id, "recipient_id": user_two.id, "body": body}
        )
        await receive_json(alisson_ws)

    # Assert
    telegram_task.delay.assert_not_called()


async def test_connection_without_cookie_is_rejected(
    main_client: TestClient, user_one: UserData
) -> None:
    """Подключение к WebSocket без cookie отклоняется"""
    # Arrange
    anonymous_client = TestClient(main_client.application)

    # Act / Assert
    with pytest.raises(AssertionError):
        async with anonymous_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_one.id)
        ):
            pass


async def test_connection_with_invalid_token_is_rejected(
    main_client: TestClient, user_one: UserData
) -> None:
    """Подключение к WebSocket с невалидным токеном в cookie отклоняется"""
    # Arrange
    client = TestClient(main_client.application)

    # Act / Assert
    with pytest.raises(AssertionError):
        async with client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_one.id),
            cookies={"access_token": "not_a_jwt"},
        ):
            pass


async def test_connection_to_foreign_user_id_is_rejected(
    main_client: TestClient, user_one: UserData, user_two: UserData
) -> None:
    """Пользователь не может подключиться к WebSocket под чужим user_id"""
    # Act
    with pytest.raises(AssertionError):
        async with main_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_two.id)
        ):
            pass

    # Assert
    assert user_two.id not in active_connections


async def test_sender_id_from_payload_is_ignored(
    main_client: TestClient,
    other_client: TestClient,
    user_one: UserData,
    user_two: UserData,
    telegram_task,
    faker: Faker,
) -> None:
    """Отправитель определяется по токену, а sender_id из сообщения игнорируется"""
    # Arrange: user_one (Alisson) подключен под своим токеном,
    # но подписывается как user_two (Courtois)
    body = faker.sentence()
    async with main_client.websocket_connect(
        RoutersTestData.WS_URL.format(user_id=user_one.id)
    ) as alisson_ws:
        # Act
        await alisson_ws.send_json(
            {"sender_id": user_two.id, "recipient_id": user_one.id, "body": body}
        )
        message = await receive_json(alisson_ws)

    # Assert
    assert message["sender_id"] == user_one.id


async def test_spoofed_sender_id_is_not_saved_in_db(
    main_client: TestClient,
    pg_conn: Connection,
    user_one: UserData,
    user_two: UserData,
    telegram_task,
    faker: Faker,
) -> None:
    """Сообщение с подставным sender_id сохраняется в БД от имени настоящего отправителя"""
    # Arrange
    body = faker.sentence()
    async with main_client.websocket_connect(
        RoutersTestData.WS_URL.format(user_id=user_one.id)
    ) as user_one_ws:
        # Act
        await user_one_ws.send_json(
            {"sender_id": user_two.id, "recipient_id": user_two.id, "body": body}
        )
        await receive_json(user_one_ws)

    # Assert
    row = await pg_conn.fetchrow(
        "SELECT m.sender_id, c.direct_key FROM message m JOIN chat c ON c.id = m.chat_id"
    )
    assert (row["sender_id"], row["direct_key"]) == (
        user_one.id,
        f"{user_one.id}:{user_two.id}",
    )


async def test_message_without_sender_id_is_accepted(
    main_client: TestClient,
    user_one: UserData,
    user_two: UserData,
    telegram_task,
    faker: Faker,
) -> None:
    """Сообщение без поля sender_id принимается, отправитель определяется по токену"""
    # Arrange
    body = faker.sentence()
    async with main_client.websocket_connect(
        RoutersTestData.WS_URL.format(user_id=user_one.id)
    ) as user_one_ws:
        # Act
        await user_one_ws.send_json({"recipient_id": user_two.id, "body": body})
        message = await receive_json(user_one_ws)

    # Assert
    assert message["sender_id"] == user_one.id
    assert message["body"] == body


async def test_impersonated_user_does_not_receive_spoofed_message(
    main_client: TestClient,
    other_client: TestClient,
    user_one: UserData,
    user_two: UserData,
    telegram_task,
    faker: Faker,
) -> None:
    """Пользователь, чьё имя подставили в sender_id, не получает чужое сообщение"""
    # Arrange
    body = faker.sentence()
    async with (
        main_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_one.id)
        ) as user_one_ws,
        other_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_two.id)
        ) as user_two_ws,
    ):
        # Act
        await user_one_ws.send_json(
            {"sender_id": user_two.id, "recipient_id": user_one.id, "body": body}
        )
        await receive_json(user_one_ws)

        # Assert
        with pytest.raises(asyncio.TimeoutError):
            await receive_json(user_two_ws, timeout=0.5)


async def test_ack_is_sent_for_message_with_client_msg_id(
    main_client: TestClient,
    other_client: TestClient,
    user_one: UserData,
    user_two: UserData,
    telegram_task,
) -> None:
    """На сообщение с client_msg_id отправитель получает ack с серверным id сообщения"""
    # Arrange
    client_msg_id = str(uuid4())
    async with (
        main_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_one.id)
        ) as alisson_ws,
        other_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_two.id)
        ) as courtois_ws,
    ):
        # Act
        await alisson_ws.send_json(
            {
                "recipient_id": user_two.id,
                "body": "привет",
                "client_msg_id": client_msg_id,
            }
        )
        courtois_msg = await receive_json(courtois_ws)
        sender_copy = await receive_json(alisson_ws)
        ack = await receive_json(alisson_ws)

    # Assert
    assert courtois_msg["client_msg_id"] == client_msg_id
    assert ack == {
        "type": "ack",
        "client_msg_id": client_msg_id,
        "id": sender_copy["id"],
    }


async def test_no_ack_without_client_msg_id(
    main_client: TestClient,
    other_client: TestClient,
    user_one: UserData,
    user_two: UserData,
    telegram_task,
) -> None:
    """Старый клиент без client_msg_id получает только копию своего сообщения, без ack"""
    # Arrange
    async with (
        main_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_one.id)
        ) as alisson_ws,
        other_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_two.id)
        ) as courtois_ws,
    ):
        # Act
        await alisson_ws.send_json({"recipient_id": user_two.id, "body": "раз"})
        await receive_json(courtois_ws)
        first = await receive_json(alisson_ws)
        await alisson_ws.send_json({"recipient_id": user_two.id, "body": "два"})
        second = await receive_json(alisson_ws)

    # Assert
    assert "type" not in first
    assert second["body"] == "два"


async def test_repeated_frame_is_saved_once_and_acked_again(
    main_client: TestClient,
    other_client: TestClient,
    pg_conn: Connection,
    user_one: UserData,
    user_two: UserData,
    telegram_task,
) -> None:
    """Два одинаковых фрейма: одна запись, получатель получает сообщение один раз, ack приходит на оба фрейма с тем же id"""
    # Arrange
    client_msg_id = str(uuid4())
    frame = {
        "recipient_id": user_two.id,
        "body": "привет",
        "client_msg_id": client_msg_id,
    }
    async with (
        main_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_one.id)
        ) as alisson_ws,
        other_client.websocket_connect(
            RoutersTestData.WS_URL.format(user_id=user_two.id)
        ) as courtois_ws,
    ):
        # Act
        await alisson_ws.send_json(frame)
        await receive_json(courtois_ws)
        await receive_json(alisson_ws)
        first_ack = await receive_json(alisson_ws)
        await alisson_ws.send_json(frame)
        second_ack = await receive_json(alisson_ws)

        # Assert
        with pytest.raises(asyncio.TimeoutError):
            await receive_json(courtois_ws, timeout=0.5)
    assert first_ack == second_ack
    assert first_ack["type"] == "ack"
    assert await pg_conn.fetchval("SELECT count(*) FROM message") == 1
    telegram_task.delay.assert_not_called()
