from json import JSONDecodeError
from typing import Any
from uuid import UUID

from fastapi import APIRouter, WebSocket, WebSocketException, Depends, status
from sqlalchemy import RowMapping
from sqlalchemy.exc import SQLAlchemyError
from pydantic import ValidationError
from starlette.websockets import WebSocketDisconnect

from fast_chat.dependencies.auth import get_ws_user
from fast_chat.exceptions import FastChatException
from fast_chat.schemas.message import MessageCreate

from fast_chat.logger import get_logger
from fast_chat.dependencies.services import ConnectionServices, get_connection_services
from fast_chat.tasks.tasks import send_notification_to_telegram

logger = get_logger()
ws_router = APIRouter(prefix="/ws", tags=["Сокеты"])
# user_id -> сокеты всех открытых вкладок пользователя
active_connections: dict[int, set[WebSocket]] = {}


def register_connection(user_id: int, websocket: WebSocket) -> None:
    """Добавляет сокет вкладки к подключениям пользователя."""
    active_connections.setdefault(user_id, set()).add(websocket)


def unregister_connection(user_id: int, websocket: WebSocket) -> None:
    """Убирает сокет одной вкладки, остальные вкладки пользователя остаются на связи."""
    sockets = active_connections.get(user_id)
    if sockets is None:
        return
    sockets.discard(websocket)
    if not sockets:
        del active_connections[user_id]


async def send_to_user(user_id: int, payload: dict[str, Any]) -> None:
    """Отправляет фрейм во все вкладки пользователя. Сломанная вкладка не мешает остальным."""
    for websocket in list(active_connections.get(user_id, ())):
        try:
            await websocket.send_json(payload)
        except Exception:  # noqa
            logger.warning(
                f"Не удалось отправить фрейм во вкладку пользователя '{user_id}', вкладка убрана."
            )
            unregister_connection(user_id, websocket)


async def send_ack(websocket: WebSocket, client_msg_id: UUID, message_id: int) -> None:
    """Подтверждает отправителю, что сообщение с его `client_msg_id` сохранено под серверным id."""
    await websocket.send_json(
        {"type": "ack", "client_msg_id": str(client_msg_id), "id": message_id}
    )


@ws_router.websocket("/{user_id}")
async def websocket_endpoint(
    websocket: WebSocket,
    user_id: int,
    current_user: RowMapping = Depends(get_ws_user),
    services: ConnectionServices = Depends(get_connection_services),
):
    if user_id != current_user.id:
        raise WebSocketException(code=status.WS_1008_POLICY_VIOLATION)

    await websocket.accept()
    sender_id = current_user.id
    register_connection(user_id, websocket)
    logger.debug(f"Активные подключения: {list(active_connections.keys())}")

    try:
        while True:
            try:
                payload = MessageCreate.model_validate(await websocket.receive_json())
            except (JSONDecodeError, ValidationError):
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": 422,
                        "detail": "Некорректный формат сообщения.",
                    }
                )
                continue
            recipient_id = payload.recipient_id
            client_msg_id = payload.client_msg_id
            try:
                async with services.message_service() as message_service:
                    sent = await message_service.send(
                        sender_id, recipient_id, payload.body, client_msg_id
                    )
                validated_msg = sent.message
                logger.debug(
                    f"Получено сообщение от: '{sender_id}', id={validated_msg.id}."
                )

            except FastChatException as exc:
                await websocket.send_json(
                    {"type": "error", "code": exc.status_code, "detail": exc.detail}
                )
                continue
            except SQLAlchemyError:
                logger.error("Ошибка сохранения сообщения в БД.")
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": 500,
                        "detail": "Не удалось сохранить сообщение.",
                    }
                )
                continue

            if not sent.created:
                # Повтор уже сохранённого сообщения: получателю не доставляем, отправителю повторяем ack
                await send_ack(websocket, client_msg_id, validated_msg.id)
                continue

            if recipient_id in active_connections:
                await send_to_user(recipient_id, validated_msg.model_dump(mode="json"))
                logger.debug(
                    f"Сообщение id={validated_msg.id} отправлено пользователю: '{recipient_id}'",
                )

            else:
                async with services.user_service() as user_service:
                    recipient_user: RowMapping = await user_service.get_by_id(
                        recipient_id
                    )

                if recipient_user.telegram_unic_code is not None:
                    logger.debug(
                        f"Пользователь '{recipient_user.id}' оффлайн. Отправляем сообщение в Телеграм.",
                    )
                    send_notification_to_telegram.delay(
                        chat_id=recipient_user.telegram_unic_code,
                        message=validated_msg.body,
                        sender_name=current_user.full_name,
                    )

            await send_to_user(sender_id, validated_msg.model_dump(mode="json"))

            if client_msg_id:
                await send_ack(websocket, client_msg_id, validated_msg.id)

    except WebSocketDisconnect:
        logger.debug(f"User: '{user_id}' отключился от веб-сокета.")
    except Exception:  # noqa
        logger.exception("Неизвестная ошибка в подключении по веб-сокету.")
    finally:
        unregister_connection(user_id, websocket)
