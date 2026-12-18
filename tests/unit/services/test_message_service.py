from uuid import uuid4

from faker import Faker

import pytest

from fast_chat.exceptions import PaginationConflict, UserNotFound
from fast_chat.services.chat import ChatService
from fast_chat.services.message import MessageService, TelegramNotice
from fast_chat.utils.crypto import decrypt

from ...utils.fakes import FakeMessageDAO, FakeUserDAO

ALISSON, COURTOIS = 1, 2


async def test_send_stores_encrypted_body_and_returns_plain(
    faker: Faker, message_service: MessageService, messages_dao: FakeMessageDAO
) -> None:
    """Сообщение хранится зашифрованным, а отправителю возвращается в открытом виде с id."""
    # Arrange
    body = faker.sentence()

    # Act
    sent = (await message_service.send(ALISSON, COURTOIS, body)).message

    # Assert
    assert (sent.sender_id, sent.recipient_id, sent.body) == (ALISSON, COURTOIS, body)
    stored = messages_dao.rows[0]
    assert sent.id == stored.id
    assert stored.body != body
    assert decrypt(stored.body) == body


async def test_history_returns_decrypted_dialog_only(
    message_service: MessageService,
) -> None:
    """История содержит расшифрованную переписку двух пользователей и не содержит чужих сообщений."""
    # Arrange
    await message_service.send(ALISSON, COURTOIS, "hello")
    await message_service.send(COURTOIS, ALISSON, "hi")
    await message_service.send(ALISSON, 3, "other")

    # Act
    history = await message_service.get_history(ALISSON, COURTOIS)

    # Assert
    assert [m.body for m in history] == ["hello", "hi"]


async def test_telegram_notice_only_for_recipient_with_linked_telegram(
    message_service: MessageService, users_dao: FakeUserDAO
) -> None:
    """Уведомление TG получает только получатель с привязанным Telegram."""
    # Arrange
    linked = await users_dao.add(
        full_name="Linked", email="linked@example.com", telegram_unic_code=555
    )

    # Act
    notice = await message_service.get_telegram_notice(
        "Alisson Becker", linked["id"], "привет"
    )
    unlinked = await message_service.get_telegram_notice(
        "Alisson Becker", COURTOIS, "привет"
    )
    unknown = await message_service.get_telegram_notice("Alisson Becker", 99, "привет")

    # Assert
    assert notice == TelegramNotice(555, "привет", "Alisson Becker")
    assert unlinked is None
    assert unknown is None


async def test_error_send_to_unknown_user(
    message_service: MessageService, messages_dao: FakeMessageDAO
) -> None:
    """Сообщение несуществующему пользователю не сохраняется."""
    # Act / Assert
    with pytest.raises(UserNotFound):
        await message_service.send(ALISSON, 99, "привет")
    assert messages_dao.rows == []


async def test_first_message_creates_chat_visible_to_both(
    message_service: MessageService, chat_service: ChatService
) -> None:
    """Первое сообщение создаёт личный чат, который виден обоим участникам."""
    # Act
    await message_service.send(ALISSON, COURTOIS, "привет")

    # Assert
    assert [p["id"] for p in await chat_service.get_partners(ALISSON)] == [COURTOIS]
    assert [p["id"] for p in await chat_service.get_partners(COURTOIS)] == [ALISSON]


async def test_new_message_returns_removed_chat_to_list(
    message_service: MessageService, chat_service: ChatService
) -> None:
    """Новое сообщение возвращает в список чат, который получатель ранее убрал."""
    # Arrange
    await message_service.send(ALISSON, COURTOIS, "Hello!")
    await chat_service.delete(COURTOIS, ALISSON)

    # Act
    await message_service.send(ALISSON, COURTOIS, "You are here?")

    # Assert
    assert [p["id"] for p in await chat_service.get_partners(COURTOIS)] == [ALISSON]


async def test_history_of_pair_without_chat_is_empty(
    message_service: MessageService,
) -> None:
    """У пользователей без общего чата история пуста."""
    # Act / Assert
    assert await message_service.get_history(ALISSON, COURTOIS) == []


async def test_repeated_client_msg_id_returns_original_without_duplicate(
    message_service: MessageService, messages_dao: FakeMessageDAO
) -> None:
    """Повторная отправка с тем же client_msg_id не создаёт дубль и возвращает исходное сообщение"""
    # Arrange
    client_msg_id = uuid4()
    first = await message_service.send(ALISSON, COURTOIS, "hello", client_msg_id)

    # Act
    second = await message_service.send(ALISSON, COURTOIS, "hello", client_msg_id)

    # Assert
    assert (first.created, second.created) == (True, False)
    assert second.message == first.message
    assert len(messages_dao.rows) == 1


async def test_same_client_msg_id_from_different_senders_is_not_a_duplicate(
    message_service: MessageService, messages_dao: FakeMessageDAO
) -> None:
    """Один и тот же client_msg_id у разных отправителей считается разными сообщениями"""
    # Arrange
    client_msg_id = uuid4()

    # Act
    first = await message_service.send(ALISSON, COURTOIS, "one", client_msg_id)
    second = await message_service.send(COURTOIS, ALISSON, "two", client_msg_id)

    # Assert
    assert (first.created, second.created) == (True, True)
    assert len(messages_dao.rows) == 2


async def test_messages_without_client_msg_id_are_never_duplicates(
    message_service: MessageService, messages_dao: FakeMessageDAO
) -> None:
    """Сообщения без client_msg_id (старые клиенты) сохраняются всегда"""
    # Act
    await message_service.send(ALISSON, COURTOIS, "hello")
    await message_service.send(ALISSON, COURTOIS, "hello")

    # Assert
    assert len(messages_dao.rows) == 2


@pytest.fixture
async def ten_messages(message_service: MessageService) -> None:
    """Десяти сообщениям в чате присваиваются id 1-10."""
    for i in range(10):
        await message_service.send(ALISSON, COURTOIS, f"m{i}")


@pytest.mark.parametrize(
    ("params", "expected_ids"),
    [
        pytest.param({"limit": 3}, [8, 9, 10], id="last-page"),
        pytest.param({"limit": 3, "before_id": 8}, [5, 6, 7], id="before"),
        pytest.param({"limit": 3, "before_id": 3}, [1, 2], id="before-short-page"),
        pytest.param({"limit": 3, "after_id": 5}, [6, 7, 8], id="after"),
        pytest.param({"limit": 3, "after_id": 9}, [10], id="after-short-page"),
        pytest.param({"limit": 3, "after_id": 99}, [], id="after-last"),
    ],
)
@pytest.mark.usefixtures("ten_messages")
async def test_history_pages_by_cursor(
    params: dict, expected_ids: list[int], message_service: MessageService
) -> None:
    """Страница истории: последние сообщения, старше before_id и новее after_id, по возрастанию id"""
    # Act
    page = await message_service.get_history(ALISSON, COURTOIS, **params)

    # Assert
    assert [m.id for m in page] == expected_ids


async def test_error_history_with_both_cursors(
    message_service: MessageService,
) -> None:
    """before_id вместе с after_id использовать нельзя"""
    # Act / Assert
    with pytest.raises(PaginationConflict):
        await message_service.get_history(ALISSON, COURTOIS, 10, 5, 3)
