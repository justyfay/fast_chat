import uuid
from typing import NamedTuple

from fast_chat.constants import PaginationData
from fast_chat.dao.chat import ChatDAO
from fast_chat.dao.message import MessageDAO
from fast_chat.dao.user import UserDAO
from fast_chat.exceptions import PaginationConflict, UserNotFound
from fast_chat.schemas.message import MessageRead
from fast_chat.utils.crypto import decrypt, encrypt


class SendResult(NamedTuple):
    """Результат отправки: сообщение и признак, что оно создано (False - это повтор)."""

    message: MessageRead
    created: bool


class TelegramNotice(NamedTuple):
    """Уведомление в Telegram о сообщении, которое увидит офлайн-получатель."""

    chat_id: int
    message: str
    sender_name: str


class MessageService:
    """Отправка сообщений и история переписки. В БД тело сообщения хранится зашифрованным."""

    def __init__(self, messages: MessageDAO, chats: ChatDAO, users: UserDAO) -> None:
        """
        :param messages: DAO сообщений
        :param chats: DAO чатов
        :param users: DAO пользователей
        """
        self.messages = messages
        self.chats = chats
        self.users = users

    async def send(
        self,
        sender_id: int,
        recipient_id: int,
        body: str,
        client_msg_id: uuid.UUID | None = None,
    ) -> SendResult:
        """
        Сохраняет сообщение в личном чате двух собеседников и возвращает его в открытом виде.
        Чат создаётся при первом сообщении, а ушедший из него получатель возвращается в список.
        Повторная отправка с тем же `client_msg_id` ничего не создаёт и возвращает исходное
        сообщение (`created=False`): текст и получатель повтора игнорируются.

        :param sender_id: Идентификатор отправителя
        :param recipient_id: Идентификатор получателя
        :param body: Текст сообщения
        :param client_msg_id: Идентификатор сообщения от клиента, чтобы повтор не создавал дубль
        """
        if client_msg_id is not None:
            await self.users.lock_for_send(sender_id)
            stored = await self.messages.find_by_client_msg_id(sender_id, client_msg_id)
            if stored is not None:
                chat = await self.chats.find_one_or_none(id=stored.chat_id)
                first, second = map(int, chat["direct_key"].split(":"))
                return SendResult(
                    MessageRead(
                        id=stored.id,
                        sender_id=stored.sender_id,
                        recipient_id=second if first == sender_id else first,
                        body=decrypt(stored.body),
                        client_msg_id=stored.client_msg_id,
                    ),
                    False,
                )
        if not await self.users.find_one_or_none(id=recipient_id):
            raise UserNotFound
        chat_id = await self.chats.get_or_create_direct(sender_id, recipient_id)
        stored, created = await self.messages.add_idempotent(
            chat_id, sender_id, encrypt(body), client_msg_id
        )
        if created:
            await self.chats.add_member(chat_id, sender_id)
            await self.chats.add_member(chat_id, recipient_id)
        message = MessageRead(
            id=stored.id,
            sender_id=sender_id,
            recipient_id=recipient_id,
            body=body if created else decrypt(stored.body),
            client_msg_id=stored.client_msg_id,
        )
        return SendResult(message, created)

    async def get_telegram_notice(
        self, sender_name: str, recipient_id: int, body: str
    ) -> TelegramNotice | None:
        """
        Возвращает уведомление в TG, если у получателя привязан Telegram.
        Вызывается только для получателя без соединения, решение «онлайн/офлайн» принимает транспорт.

        :param sender_name: Имя отправителя для текста уведомления
        :param recipient_id: Идентификатор получателя
        :param body: Текст сообщения
        """
        recipient = await self.users.find_one_or_none(id=recipient_id)
        if recipient is None or recipient.get("telegram_unic_code") is None:
            return None
        return TelegramNotice(recipient["telegram_unic_code"], body, sender_name)

    async def get_history(
        self,
        user_id: int,
        partner_id: int,
        limit: int = PaginationData.DEFAULT_PAGE_SIZE,
        before_id: int | None = None,
        after_id: int | None = None,
    ) -> list[MessageRead]:
        """
        Возвращает переписку двух пользователей с расшифрованным текстом по возрастанию id.
        Без курсора это последние сообщения в соответствии с `limit`,
        `before_id` возвращает более старые, `after_id` более новые.

        :param user_id: Идентификатор текущего пользователя
        :param partner_id: Идентификатор собеседника
        :param limit: Количество отображаемых сообщений
        :param before_id: Вернуть сообщения старше этого id
        :param after_id: Вернуть сообщения новее этого id
        """
        if before_id is not None and after_id is not None:
            raise PaginationConflict
        chat_id = await self.chats.find_direct(user_id, partner_id)
        if chat_id is None:
            return []
        return [
            MessageRead(
                id=msg.id,
                sender_id=msg.sender_id,
                recipient_id=partner_id if msg.sender_id == user_id else user_id,
                body=decrypt(msg.body),
                client_msg_id=msg.client_msg_id,
            )
            for msg in await self.messages.get_chat_messages(
                chat_id, limit, before_id, after_id
            )
        ]
