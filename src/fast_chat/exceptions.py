from fastapi import HTTPException
from starlette import status


class FastChatException(HTTPException):
    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    detail: str = None
    headers: dict = None

    def __init__(self) -> None:
        super().__init__(
            status_code=self.status_code, detail=self.detail, headers=self.headers
        )


class UserAlreadyExists(FastChatException):
    status_code: int = status.HTTP_409_CONFLICT
    detail: str = "Пользователь с таким email-адресом уже существует."


class UserIncorrectCredentials(FastChatException):
    status_code: int = status.HTTP_404_NOT_FOUND
    detail: str = "Неверный email или пароль."


class UserPasswordsNotEqual(FastChatException):
    status_code: int = status.HTTP_400_BAD_REQUEST
    detail: str = "Введенные пароли не совпадают."


class CannotAddYourself(FastChatException):
    status_code: int = status.HTTP_400_BAD_REQUEST
    detail: str = "Нельзя добавить самого себя."


class UserNotFound(FastChatException):
    status_code: int = status.HTTP_404_NOT_FOUND
    detail: str = "Пользователь не найден."


class ConversationNotFound(FastChatException):
    status_code: int = status.HTTP_404_NOT_FOUND
    detail: str = "Беседа не найдена."


class PaginationConflict(FastChatException):
    status_code: int = status.HTTP_422_UNPROCESSABLE_ENTITY
    detail: str = "Параметры before_id и after_id нельзя использовать вместе."


class FailedDbSession(FastChatException):
    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    detail: str = "Не удалось получить объект сессии для работы с БД."


class MessageDecryptionError(FastChatException):
    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    detail: str = "Не удалось расшифровать сообщение. Обратитесь к администратору."


class TooManyRequests(FastChatException):
    status_code: int = status.HTTP_429_TOO_MANY_REQUESTS

    def __init__(self, retry_after: int) -> None:
        self.detail = f"Слишком много попыток. Повторите через {retry_after} с."
        self.headers = {"Retry-After": str(retry_after)}
        super().__init__()


class ServiceUnavailable(FastChatException):
    status_code: int = status.HTTP_503_SERVICE_UNAVAILABLE
    detail: str = "Сервис временно недоступен. Повторите позже."


class TokenNoFoundException(FastChatException):
    status_code: int = status.HTTP_401_UNAUTHORIZED
    detail: str = "Отсутствует токен пользователя."


class NoJwtException(FastChatException):
    status_code: int = status.HTTP_401_UNAUTHORIZED
    detail: str = "Невалидный токен."


class NoFoundUserException(FastChatException):
    status_code: int = status.HTTP_401_UNAUTHORIZED
    detail: str = "Не найден пользователь."


class TokenRevokedException(FastChatException):
    status_code: int = status.HTTP_401_UNAUTHORIZED
    detail: str = "Токен отозван или недействителен. Войдите заново."


class RefreshTokenInvalidException(FastChatException):
    status_code: int = status.HTTP_401_UNAUTHORIZED
    detail: str = "Сессия недействительна. Войдите заново."


class RefreshRetryException(FastChatException):
    status_code: int = status.HTTP_409_CONFLICT
    detail: str = "Сессия уже обновляется. Повторите запрос."


class TokenExpiredException(FastChatException):
    status_code: int = status.HTTP_401_UNAUTHORIZED
    detail: str = "Токен истек."
