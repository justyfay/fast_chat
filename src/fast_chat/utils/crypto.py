from cryptography.fernet import Fernet, InvalidToken

from fast_chat.config import settings
from fast_chat.exceptions import MessageDecryptionError

_fernet = Fernet(settings.message_encryption_key.encode())


def encrypt(text: str) -> str:
    """Метод шифрует строку ключом сообщений (`MESSAGE_ENCRYPTION_KEY`), возвращает base64-строку."""
    return _fernet.encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    """
    Метод дешифрует base64-строку.
    Токен, который не расшифровывается (битый или зашифрован другим ключом), возвращает MessageDecryptionError.
    """
    try:
        return _fernet.decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise MessageDecryptionError from exc
