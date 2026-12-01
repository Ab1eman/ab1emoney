"""Коды ошибок API (общий файл, создан C0; владелец после волны 0 — B1).

Любая ошибка API отдаётся телом
    {"error": {"code": "<ErrorCode>", "message": "<по-русски для человека>", "details": {...}}}
и HTTP-статусом из ERROR_STATUS. Таблица со смыслом каждого кода — contract.md §5.3.
Здесь только объявления; обработчик исключений пишет B1 в budget/api/app.py.
"""
from enum import StrEnum


class ErrorCode(StrEnum):
    BAD_REQUEST = "bad_request"                    # тело не JSON / не тот формат
    VALIDATION_ERROR = "validation_error"          # поля не прошли проверку; details.fields
    AUTH_REQUIRED = "auth_required"                # нет входа (нет JWT / initData / PIN-куки)
    AUTH_INVALID = "auth_invalid"                  # подпись неверна / просрочена
    FORBIDDEN = "forbidden"                        # вход есть, но пользователь не в списке
    NOT_FOUND = "not_found"
    SHARE_NOT_FOUND = "share_not_found"            # ссылка должнику: нет, отозвана или истекла — не различаем
    RATE_LIMITED = "rate_limited"                  # слишком часто открывают публичную страницу
    INVALID_TOKEN = "invalid_token"                # токен бота не принят Телеграмом
    TELEGRAM_UNAVAILABLE = "telegram_unavailable"  # проверить токен не получилось: нет связи
    VERSION_CONFLICT = "version_conflict"          # PATCH с устаревшим version; details.current
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"  # тот же ключ, другое тело
    CATEGORY_IN_USE = "category_in_use"            # удаление занятой без move_to; details.usage
    SYSTEM_CATEGORY = "system_category"            # служебную категорию не удаляют
    GROUP_NOT_EMPTY = "group_not_empty"            # в группе есть категории
    DUPLICATE_FILE = "duplicate_file"              # эту выписку уже импортировали; details.import_id
    IMPORT_STATE = "import_state"                  # действие не подходит к статусу импорта
    UNSUPPORTED_FILE = "unsupported_file"          # не PDF Симбанка / не XLS Мбанка / не картинка
    FILE_TOO_LARGE = "file_too_large"
    IN_USE = "in_use"                              # нельзя удалить: на объект ссылаются
    RATE_UNAVAILABLE = "rate_unavailable"          # НБКР недоступен и нет ни одного курса
    NOT_IMPLEMENTED = "not_implemented"            # заглушка ещё не реализована (волна 2/3)
    INTERNAL = "internal"


ERROR_STATUS: dict[ErrorCode, int] = {
    ErrorCode.BAD_REQUEST: 400,
    ErrorCode.VALIDATION_ERROR: 422,
    ErrorCode.AUTH_REQUIRED: 401,
    ErrorCode.AUTH_INVALID: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.SHARE_NOT_FOUND: 404,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.INVALID_TOKEN: 422,
    ErrorCode.TELEGRAM_UNAVAILABLE: 503,
    ErrorCode.VERSION_CONFLICT: 409,
    ErrorCode.IDEMPOTENCY_CONFLICT: 409,
    ErrorCode.CATEGORY_IN_USE: 409,
    ErrorCode.SYSTEM_CATEGORY: 409,
    ErrorCode.GROUP_NOT_EMPTY: 409,
    ErrorCode.DUPLICATE_FILE: 409,
    ErrorCode.IMPORT_STATE: 409,
    ErrorCode.UNSUPPORTED_FILE: 415,
    ErrorCode.FILE_TOO_LARGE: 413,
    ErrorCode.IN_USE: 409,
    ErrorCode.RATE_UNAVAILABLE: 503,
    ErrorCode.NOT_IMPLEMENTED: 501,
    ErrorCode.INTERNAL: 500,
}


class ApiError(Exception):
    """Бросается сервисами; обработчик B1 превращает в ответ по ERROR_STATUS."""

    def __init__(self, code: ErrorCode, message: str, details: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
