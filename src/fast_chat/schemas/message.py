from uuid import UUID

from pydantic import Field, BaseModel


class MessageRead(BaseModel):
    id: int = Field(..., description="Уникальный идентификатор сообщения")
    sender_id: int = Field(..., description="ID отправителя сообщения")
    recipient_id: int = Field(..., description="ID получателя сообщения")
    body: str = Field(..., description="Содержимое сообщения")
    client_msg_id: UUID | None = Field(
        None, description="Идентификатор сообщения от клиента (для защиты от дублей)"
    )


class MessageCreate(BaseModel):
    recipient_id: int = Field(..., description="ID получателя сообщения")
    body: str = Field(..., description="Содержимое сообщения")
    client_msg_id: UUID | None = Field(
        None,
        description="Идентификатор сообщения от клиента: повторная отправка с тем же значением не создаёт дубль",
    )


class MessageSent(MessageCreate):
    id: int = Field(..., description="Идентификатор сообщения на сервере")
