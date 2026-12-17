from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from fast_chat.dao.chat import ChatDAO
from fast_chat.dao.message import MessageDAO
from fast_chat.dao.user import UserDAO


async def _add_user(db_session: AsyncSession, full_name: str, email: str) -> int:
    created = await UserDAO(db_session).add(
        username=email,
        email=email,
        full_name=full_name,
        hashed_password="hash",
        telegram_unic_code=None,
        created_at=datetime(2025, 1, 1),
    )
    return created["id"]


async def test_get_chat_messages_returns_only_this_chat(
    db_session: AsyncSession,
) -> None:
    """Выборка сообщений чата возвращает только его сообщения по возрастанию id"""
    # Arrange
    user_one = await _add_user(db_session, "Alisson Becker", "alisson@example.com")
    user_two = await _add_user(db_session, "Thibaut Courtois", "courtois@example.com")
    de_gea = await _add_user(db_session, "David de Gea", "de.gea@example.com")
    chats = ChatDAO(db_session)
    chat_id = await chats.get_or_create_direct(user_one, user_two)
    other_chat_id = await chats.get_or_create_direct(user_one, de_gea)
    messages = MessageDAO(db_session)
    await messages.add(chat_id=chat_id, sender_id=user_one, body="1")
    await messages.add(chat_id=chat_id, sender_id=user_two, body="2")
    await messages.add(chat_id=other_chat_id, sender_id=user_one, body="x")

    # Act
    result = await messages.get_chat_messages(chat_id, limit=10)

    # Assert
    assert [m.body for m in result] == ["1", "2"]


async def test_error_add_message_to_unknown_chat(db_session: AsyncSession) -> None:
    """Ошибка БД отображается при добавлении невалидного сообщения."""
    # Act / Assert
    with pytest.raises(IntegrityError):
        await MessageDAO(db_session).add(chat_id=1, sender_id=1, body="no chat")


async def test_error_find_by_forbidden_field(db_session: AsyncSession) -> None:
    """Нельзя искать по колонке, если она не разрешена."""
    # Act / Assert
    with pytest.raises(ValueError, match="body"):
        await MessageDAO(db_session).find_one_or_none(body="secret")


async def test_add_idempotent_returns_existing_message_on_repeat(
    db_session: AsyncSession,
) -> None:
    """Повторная вставка с тем же client_msg_id возвращает исходное сообщение и False"""
    # Arrange
    user_one = await _add_user(db_session, "Alisson Becker", "alisson@example.com")
    user_two = await _add_user(db_session, "Thibaut Courtois", "courtois@example.com")
    chat_id = await ChatDAO(db_session).get_or_create_direct(user_one, user_two)
    messages = MessageDAO(db_session)
    client_msg_id = uuid4()

    # Act
    first, first_created = await messages.add_idempotent(
        chat_id, user_one, "a", client_msg_id
    )
    second, second_created = await messages.add_idempotent(
        chat_id, user_one, "b", client_msg_id
    )

    # Assert
    assert (first_created, second_created) == (True, False)
    assert second.id == first.id
    assert second.body == "a"


async def test_add_idempotent_without_client_msg_id_always_creates(
    db_session: AsyncSession,
) -> None:
    """Без client_msg_id каждая вставка создаёт новое сообщение"""
    # Arrange
    user_one = await _add_user(db_session, "Alisson Becker", "alisson@example.com")
    user_two = await _add_user(db_session, "Thibaut Courtois", "courtois@example.com")
    chat_id = await ChatDAO(db_session).get_or_create_direct(user_one, user_two)
    messages = MessageDAO(db_session)

    # Act
    first, _ = await messages.add_idempotent(chat_id, user_one, "a", None)
    second, second_created = await messages.add_idempotent(chat_id, user_one, "a", None)

    # Assert
    assert second_created is True
    assert second.id != first.id
