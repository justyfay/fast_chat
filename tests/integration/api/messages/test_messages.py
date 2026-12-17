import asyncio
import time
from uuid import uuid4

import pytest
from async_asgi_testclient import TestClient
from asyncpg import Connection
from faker import Faker
from fastapi import status

from fast_chat.utils.crypto import decrypt
from ....constants import PaginationTestData, RoutersTestData
from ....utils.auth import UserData


async def test_send_message_saves_encrypted_body(
    main_client: TestClient,
    pg_conn: Connection,
    user_one: UserData,
    user_two: UserData,
    faker: Faker,
) -> None:
    """Отправленное сообщение сохраняется в БД в зашифрованном виде"""
    # Arrange
    payload = {"recipient_id": user_two.id, "body": faker.sentence()}

    # Act
    resp = await main_client.post(RoutersTestData.MESSAGES_SEND_URL, json=payload)

    # Assert
    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()
    assert {k: body[k] for k in payload} == payload
    assert body["client_msg_id"] is None
    row = await pg_conn.fetchrow(
        "SELECT m.*, c.direct_key FROM message m JOIN chat c ON c.id = m.chat_id"
    )
    assert row["sender_id"] == user_one.id
    assert row["direct_key"] == f"{user_one.id}:{user_two.id}"
    assert row["body"] != payload["body"]
    assert decrypt(row["body"]) == payload["body"]


async def test_get_messages_returns_dialog_in_order_for_both_sides(
    main_client: TestClient,
    other_client: TestClient,
    user_one: UserData,
    user_two: UserData,
) -> None:
    """История диалога возвращается в хронологическом порядке,
    который одинаков для обоих участников"""
    # Arrange
    await main_client.post(
        RoutersTestData.MESSAGES_SEND_URL,
        json={"recipient_id": user_two.id, "body": "one"},
    )
    await other_client.post(
        RoutersTestData.MESSAGES_SEND_URL,
        json={"recipient_id": user_one.id, "body": "two"},
    )
    await main_client.post(
        RoutersTestData.MESSAGES_SEND_URL,
        json={"recipient_id": user_two.id, "body": "three"},
    )

    # Act
    user_one_view = await main_client.get(
        RoutersTestData.MESSAGES_URL.format(user_id=user_two.id)
    )
    user_two_view = await other_client.get(
        RoutersTestData.MESSAGES_URL.format(user_id=user_one.id)
    )

    # Assert
    assert user_one_view.status_code == status.HTTP_200_OK
    assert [(m["sender_id"], m["body"]) for m in user_one_view.json()] == [
        (user_one.id, "one"),
        (user_two.id, "two"),
        (user_one.id, "three"),
    ]
    assert user_one_view.json() == user_two_view.json()


async def test_get_messages_does_not_include_other_dialogs(
    main_client: TestClient,
    other_client: TestClient,
    user_one: UserData,
    user_two: UserData,
    faker: Faker,
) -> None:
    """История диалога не включает сообщения других диалогов"""
    # Arrange
    await main_client.post(
        RoutersTestData.MESSAGES_SEND_URL,
        json={"recipient_id": user_two.id, "body": faker.sentence()},
    )

    # Act
    resp = await main_client.get(RoutersTestData.MESSAGES_URL.format(user_id=999999))

    # Assert
    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == []


async def test_get_messages_returns_all_fields(
    main_client: TestClient, user_one: UserData, user_two: UserData, faker: Faker
) -> None:
    """История диалога содержит id, отправителя, получателя и текст сообщения"""
    # Arrange
    body = faker.sentence()
    await main_client.post(
        RoutersTestData.MESSAGES_SEND_URL,
        json={"recipient_id": user_two.id, "body": body},
    )

    # Act
    resp = await main_client.get(
        RoutersTestData.MESSAGES_URL.format(user_id=user_two.id)
    )

    # Assert
    assert resp.json() == [
        {
            "id": resp.json()[0]["id"],
            "sender_id": user_one.id,
            "recipient_id": user_two.id,
            "body": body,
            "client_msg_id": None,
        }
    ]


async def test_messages_without_cookie_redirect_to_login(
    main_client: TestClient,
) -> None:
    """Неавторизованный запрос истории сообщений перенаправляет на страницу входа"""
    # Act
    resp = await main_client.get(
        RoutersTestData.MESSAGES_URL.format(user_id=1), allow_redirects=False
    )

    # Assert
    assert resp.status_code == status.HTTP_307_TEMPORARY_REDIRECT
    assert resp.headers["location"] == RoutersTestData.LOGIN_PAGE_URL


async def test_error_send_message_to_unknown_user(
    main_client: TestClient, pg_conn: Connection, user_one: UserData
) -> None:
    """Сообщение несуществующему пользователю возвращает 404 и ничего не сохраняет"""
    # Act
    resp = await main_client.post(
        RoutersTestData.MESSAGES_SEND_URL,
        json={"recipient_id": 999999, "body": "привет"},
    )

    # Assert
    assert resp.status_code == status.HTTP_404_NOT_FOUND
    assert await pg_conn.fetchval("SELECT count(*) FROM message") == 0


async def _fill_chat(
    client: TestClient, pg_conn: Connection, recipient: UserData, total: int
) -> list[int]:
    """Создаёт чат и заполняет его в соответствии с `total`."""
    await client.post(
        RoutersTestData.MESSAGES_SEND_URL,
        json={"recipient_id": recipient.id, "body": "первое"},
    )
    await pg_conn.execute(
        "INSERT INTO message (chat_id, sender_id, body) "
        "SELECT m.chat_id, m.sender_id, m.body FROM message m, generate_series(1, $1) LIMIT $1",
        total - 1,
    )
    rows = await pg_conn.fetch("SELECT id FROM message ORDER BY id")
    return [row["id"] for row in rows]


async def test_history_returns_last_page_by_default(
    main_client: TestClient, pg_conn: Connection, user_one: UserData, user_two: UserData
) -> None:
    """Без параметров история возвращает последние 50 сообщений по возрастанию id"""
    # Arrange
    ids = await _fill_chat(main_client, pg_conn, user_two, total=60)

    # Act
    resp = await main_client.get(
        RoutersTestData.MESSAGES_URL.format(user_id=user_two.id)
    )

    # Assert
    assert [m["id"] for m in resp.json()] == ids[-PaginationTestData.DEFAULT_SIZE :]


async def test_history_walks_back_with_before_id(
    main_client: TestClient, pg_conn: Connection, user_one: UserData, user_two: UserData
) -> None:
    """Страницы по before_id вместе покрывают всю историю без повторов и пропусков"""
    # Arrange
    ids = await _fill_chat(main_client, pg_conn, user_two, total=60)
    url = RoutersTestData.MESSAGES_URL.format(user_id=user_two.id)

    # Act
    first = (await main_client.get(url)).json()
    second = (
        await main_client.get(url, query_string={"before_id": first[0]["id"]})
    ).json()

    # Assert
    assert [m["id"] for m in second + first] == ids
    assert len(second) == 10


async def test_history_catches_up_with_after_id(
    main_client: TestClient, pg_conn: Connection, user_one: UserData, user_two: UserData
) -> None:
    """after_id возвращает сообщения новее него по возрастанию id."""
    # Arrange
    ids = await _fill_chat(main_client, pg_conn, user_two, total=20)

    # Act
    resp = await main_client.get(
        RoutersTestData.MESSAGES_URL.format(user_id=user_two.id),
        query_string={"after_id": ids[14], "limit": 3},
    )

    # Assert
    assert [m["id"] for m in resp.json()] == ids[15:18]


@pytest.mark.parametrize(
    "query",
    [
        pytest.param({"limit": 0}, id="limit-zero"),
        pytest.param({"limit": PaginationTestData.MAX_SIZE + 1}, id="limit-too-big"),
        pytest.param({"before_id": 0}, id="before-id-zero"),
        pytest.param({"after_id": 0}, id="after-id-zero"),
        pytest.param({"before_id": 5, "after_id": 3}, id="both-cursors"),
    ],
)
async def test_validation_error_history_with_bad_params(
    query: dict, main_client: TestClient, user_one: UserData, user_two: UserData
) -> None:
    """Недопустимые параметры страницы истории дают 422"""
    # Act
    resp = await main_client.get(
        RoutersTestData.MESSAGES_URL.format(user_id=user_two.id), query_string=query
    )

    # Assert
    assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY


async def test_history_of_10000_messages_is_fast_and_uses_index(
    main_client: TestClient, pg_conn: Connection, user_one: UserData, user_two: UserData
) -> None:
    """Страница истории чата с 10 000 сообщений отдаётся быстрее 100 мс и читается по индексу"""
    # Arrange
    await _fill_chat(main_client, pg_conn, user_two, total=10_000)
    await pg_conn.execute("ANALYZE message")
    url = RoutersTestData.MESSAGES_URL.format(user_id=user_two.id)
    await main_client.get(url)  # прогрев: первое обращение медленнее

    # Act
    started = time.perf_counter()
    resp = await main_client.get(url)
    elapsed = time.perf_counter() - started

    # Assert
    assert len(resp.json()) == PaginationTestData.DEFAULT_SIZE
    assert elapsed < PaginationTestData.MAX_RESPONSE_SECONDS
    plan = "\n".join(
        row[0]
        for row in await pg_conn.fetch(
            "EXPLAIN SELECT * FROM message WHERE chat_id = 1 ORDER BY id DESC LIMIT 50"
        )
    )
    assert "Seq Scan" not in plan


async def test_repeated_client_msg_id_does_not_create_duplicate(
    main_client: TestClient, pg_conn: Connection, user_one: UserData, user_two: UserData
) -> None:
    """Повторная отправка с тем же client_msg_id возвращает тот же id и не создаёт второе сообщение"""
    # Arrange
    payload = {
        "recipient_id": user_two.id,
        "body": "привет",
        "client_msg_id": str(uuid4()),
    }

    # Act
    first = await main_client.post(RoutersTestData.MESSAGES_SEND_URL, json=payload)
    second = await main_client.post(RoutersTestData.MESSAGES_SEND_URL, json=payload)

    # Assert
    assert second.status_code == status.HTTP_200_OK
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["client_msg_id"] == payload["client_msg_id"]
    assert await pg_conn.fetchval("SELECT count(*) FROM message") == 1


async def test_parallel_send_with_same_client_msg_id_creates_one_message(
    main_client: TestClient, pg_conn: Connection, user_one: UserData, user_two: UserData
) -> None:
    """Два одновременных запроса с одним client_msg_id создают ровно одно сообщение"""
    # Arrange
    payload = {
        "recipient_id": user_two.id,
        "body": "привет",
        "client_msg_id": str(uuid4()),
    }

    # Act
    responses = await asyncio.gather(
        main_client.post(RoutersTestData.MESSAGES_SEND_URL, json=payload),
        main_client.post(RoutersTestData.MESSAGES_SEND_URL, json=payload),
    )

    # Assert
    assert {resp.status_code for resp in responses} == {status.HTTP_200_OK}
    assert len({resp.json()["id"] for resp in responses}) == 1
    assert await pg_conn.fetchval("SELECT count(*) FROM message") == 1


async def test_same_client_msg_id_from_two_users_creates_two_messages(
    main_client: TestClient,
    other_client: TestClient,
    pg_conn: Connection,
    user_one: UserData,
    user_two: UserData,
) -> None:
    """Одинаковый client_msg_id у разных отправителей не считается дублем"""
    # Arrange
    client_msg_id = str(uuid4())

    # Act
    await main_client.post(
        RoutersTestData.MESSAGES_SEND_URL,
        json={
            "recipient_id": user_two.id,
            "body": "один",
            "client_msg_id": client_msg_id,
        },
    )
    await other_client.post(
        RoutersTestData.MESSAGES_SEND_URL,
        json={
            "recipient_id": user_one.id,
            "body": "два",
            "client_msg_id": client_msg_id,
        },
    )

    # Assert
    assert await pg_conn.fetchval("SELECT count(*) FROM message") == 2


async def test_validation_error_send_with_invalid_client_msg_id(
    main_client: TestClient, user_one: UserData, user_two: UserData
) -> None:
    """Некорректный client_msg_id отдает 422"""
    # Act
    resp = await main_client.post(
        RoutersTestData.MESSAGES_SEND_URL,
        json={"recipient_id": user_two.id, "body": "привет", "client_msg_id": "abc"},
    )

    # Assert
    assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY


@pytest.mark.parametrize("recipient_id", [1, 2, 999999])
async def test_repeat_preserves_original_recipient_and_hidden_chat(
    recipient_id: int,
    main_client: TestClient,
    pg_conn: Connection,
    user_one: UserData,
    user_two: UserData,
) -> None:
    # Arrange
    payload = {
        "recipient_id": user_two.id,
        "body": "original",
        "client_msg_id": str(uuid4()),
    }
    first = await main_client.post(RoutersTestData.MESSAGES_SEND_URL, json=payload)
    await pg_conn.execute("DELETE FROM chat_member WHERE user_id = $1", user_two.id)

    # Act
    repeated = await main_client.post(
        RoutersTestData.MESSAGES_SEND_URL,
        json={**payload, "recipient_id": recipient_id, "body": "changed"},
    )

    # Assert
    assert first.status_code == repeated.status_code == 200
    assert repeated.json() == first.json()
    assert await pg_conn.fetchval("SELECT count(*) FROM chat") == 1
    assert await pg_conn.fetchval("SELECT count(*) FROM message") == 1
    assert (
        await pg_conn.fetchval(
            "SELECT count(*) FROM chat_member WHERE user_id = $1", user_two.id
        )
        == 0
    )


async def test_parallel_repeat_with_different_recipients_creates_only_original_chat(
    main_client: TestClient,
    pg_conn: Connection,
    user_one: UserData,
    user_two: UserData,
) -> None:
    # Arrange
    payload = {"body": "original", "client_msg_id": str(uuid4())}

    # Act
    responses = await asyncio.wait_for(
        asyncio.gather(
            *(
                main_client.post(
                    RoutersTestData.MESSAGES_SEND_URL,
                    json={**payload, "recipient_id": recipient_id},
                )
                for recipient_id in (user_one.id, user_two.id)
            )
        ),
        timeout=10,
    )

    # Assert
    assert all(response.status_code == 200 for response in responses)
    assert responses[0].json() == responses[1].json()
    assert await pg_conn.fetchval("SELECT count(*) FROM chat") == 1
    assert await pg_conn.fetchval("SELECT count(*) FROM message") == 1
