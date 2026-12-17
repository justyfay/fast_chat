from sqlalchemy import select

from fast_chat.logger import get_logger
from fast_chat.dao.base import BaseDAO
from fast_chat.database import Base
from fast_chat.models.user import User

logger = get_logger()


class UserDAO(BaseDAO):
    model: type[Base] = User
    filterable_fields = frozenset({"id", "username", "email"})

    async def lock_for_send(self, user_id: int) -> None:
        """Сериализует отправки пользователя до конца транзакции, не блокируя внешние ключи."""
        await self.session.execute(
            select(User.id).where(User.id == user_id).with_for_update(key_share=True)
        )
