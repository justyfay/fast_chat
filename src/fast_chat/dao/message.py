import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from fast_chat.logger import get_logger
from fast_chat.dao.base import BaseDAO
from fast_chat.database import Base
from fast_chat.models.message import Message

logger = get_logger()


class MessageDAO(BaseDAO):
    model: type[Base] = Message
    filterable_fields = frozenset({"id"})

    async def find_by_client_msg_id(
        self, sender_id: int, client_msg_id: uuid.UUID
    ) -> Message | None:
        return (
            await self.session.execute(
                select(Message).where(
                    Message.sender_id == sender_id,
                    Message.client_msg_id == client_msg_id,
                )
            )
        ).scalar_one_or_none()

    async def get_chat_messages(
        self,
        chat_id: int,
        limit: int,
        before_id: int | None = None,
        after_id: int | None = None,
    ) -> list[Message]:
        """
        Возвращает историю сообщений чата по возрастанию id:
        - без курсора: последние сообщения в соответствии с `limit`;
        - `before_id`: последние сообщения в соответствии с `limit`
        сообщений старше него (прокрутка истории назад);
        - `after_id`: последние сообщения в соответствии с `limit`
        сообщений новее него (догрузка пропущенного).
        `before_id` и `after_id` вместе не передаются, это проверяет сервис.

        :param chat_id: Идентификатор чата
        :param limit: Размер страницы
        :param before_id: Вернуть сообщения старше этого id
        :param after_id: Вернуть сообщения новее этого id
        """
        query = select(self.model).where(self.model.chat_id == chat_id)
        if after_id is not None:
            query = query.where(self.model.id > after_id).order_by(self.model.id)
        else:
            if before_id is not None:
                query = query.where(self.model.id < before_id)
            query = query.order_by(self.model.id.desc())
        rows = (await self.session.execute(query.limit(limit))).scalars().all()
        result = list(rows) if after_id is not None else list(reversed(rows))
        logger.debug(
            f"[message] get_chat_messages: chat_id={chat_id}, count={len(result)}"
        )
        return result

    async def add_idempotent(
        self,
        chat_id: int,
        sender_id: int,
        body: str,
        client_msg_id: uuid.UUID | None,
    ) -> tuple[Message, bool]:
        """
        Сохраняет сообщение. Если у отправителя уже есть сообщение с таким `client_msg_id`,
        возвращает его и False: дубль не создаётся, в том числе при одновременных запросах.

        :param chat_id: Идентификатор чата
        :param sender_id: Идентификатор отправителя
        :param body: Текст сообщения (уже зашифрованный)
        :param client_msg_id: Идентификатор сообщения от клиента; при None обычная вставка без проверки дублей
        """
        insert_stmt = pg_insert(Message).values(
            chat_id=chat_id,
            sender_id=sender_id,
            body=body,
            client_msg_id=client_msg_id,
        )
        if client_msg_id is None:
            # Без client_msg_id дубль не распознать, поэтому это обычная вставка
            created = (
                await self.session.execute(insert_stmt.returning(Message))
            ).scalar_one()
            return created, True
        stmt = insert_stmt.on_conflict_do_nothing(
            constraint="uq_message_client_msg"
        ).returning(Message)
        created = (await self.session.execute(stmt)).scalar_one_or_none()
        if created is not None:
            return created, True
        existing = (
            await self.session.execute(
                select(Message).where(
                    Message.sender_id == sender_id,
                    Message.client_msg_id == client_msg_id,
                )
            )
        ).scalar_one()
        logger.debug(
            f"[message] add_idempotent: дубль client_msg_id={client_msg_id}, id={existing.id}"
        )
        return existing, False
