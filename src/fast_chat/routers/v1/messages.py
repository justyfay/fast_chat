from fastapi import APIRouter, Depends, Query
from sqlalchemy import RowMapping

from fast_chat.constants import PaginationData
from fast_chat.dependencies.auth import get_current_user
from fast_chat.dependencies.services import get_message_service
from fast_chat.schemas.message import MessageCreate, MessageRead, MessageSent
from fast_chat.services.message import MessageService

msg_router = APIRouter(prefix="/messages", tags=["Сообщения"])


@msg_router.post(
    "/send",
    response_model=MessageSent,
    description="Отправка сообщения. Повтор с тем же `client_msg_id` не создаёт дубль и возвращает то же `id`.",
)
async def send_message(
    message: MessageCreate,
    current_user: RowMapping = Depends(get_current_user),
    service: MessageService = Depends(get_message_service),
):
    result = await service.send(
        current_user.id, message.recipient_id, message.body, message.client_msg_id
    )
    return result.message


@msg_router.get(
    "/{user_id}",
    response_model=list[MessageRead],
    description=(
        "Страница переписки по возрастанию id. Без курсора возвращает последние сообщения в соответствии с `limit`; "
        "`before_id` возвращает более старые, `after_id` более новые."
    ),
)
async def get_messages(
    user_id: int,
    limit: int = Query(
        PaginationData.DEFAULT_PAGE_SIZE, ge=1, le=PaginationData.MAX_PAGE_SIZE
    ),
    before_id: int | None = Query(None, ge=1),
    after_id: int | None = Query(None, ge=1),
    current_user: RowMapping = Depends(get_current_user),
    service: MessageService = Depends(get_message_service),
):
    return await service.get_history(
        current_user.id, user_id, limit, before_id, after_id
    )
