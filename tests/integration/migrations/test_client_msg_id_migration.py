from alembic import command

from ...constants import MigrationTestData
from ...utils.migrate import run_sql


def _message_columns() -> set[str]:
    rows = run_sql(
        (
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'message'",
            (),
        )
    )
    return {row["column_name"] for row in rows}


def _message_constraints() -> set[str]:
    rows = run_sql(
        ("SELECT conname FROM pg_constraint WHERE conrelid = 'message'::regclass", ())
    )
    return {row["conname"] for row in rows}


def test_migration_adds_client_msg_id_with_unique_constraint(schema_at) -> None:
    """Миграция добавляет client_msg_id и уникальность пары (отправитель, client_msg_id)"""
    # Arrange
    config = schema_at(MigrationTestData.BEFORE_CLIENT_MSG_ID_REVISION)

    # Act
    command.upgrade(config, "head")

    # Assert
    assert "client_msg_id" in _message_columns()
    assert "uq_message_client_msg" in _message_constraints()


def test_downgrade_removes_client_msg_id(schema_at) -> None:
    """Откат убирает client_msg_id и ограничение, сообщения остаются"""
    # Arrange
    config = schema_at(MigrationTestData.BEFORE_CLIENT_MSG_ID_REVISION)
    command.upgrade(config, "head")
    run_sql(
        (MigrationTestData.USER_INSERT, ("alisson@example.com", "Alisson Becker")),
        ("INSERT INTO chat (type) VALUES ('direct')", ()),
        ("INSERT INTO message (chat_id, sender_id, body) VALUES (1, 1, 'x')", ()),
    )

    # Act
    command.downgrade(config, MigrationTestData.BEFORE_CLIENT_MSG_ID_REVISION)

    # Assert
    assert "client_msg_id" not in _message_columns()
    assert "uq_message_client_msg" not in _message_constraints()
    assert run_sql(("SELECT count(*) AS n FROM message", ()))[0]["n"] == 1
