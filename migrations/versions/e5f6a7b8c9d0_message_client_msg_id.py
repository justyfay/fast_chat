"""message.client_msg_id for idempotent sending

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-11-04 00:00:00.000000

Колонка необязательная: у старых сообщений и у клиентов, которые её не передают, она пустая.
Пустые значения в уникальном ограничении не конфликтуют, поэтому дубли отсекаются
только у сообщений с `client_msg_id`.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "e5f6a7b8c9d0"
down_revision: Union[str, None] = "d4e5f6a7b8c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "message",
        sa.Column("client_msg_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_unique_constraint(
        "uq_message_client_msg", "message", ["sender_id", "client_msg_id"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_message_client_msg", "message", type_="unique")
    op.drop_column("message", "client_msg_id")
