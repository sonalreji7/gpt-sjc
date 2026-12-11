"""Typed application errors.

Handlers in ``app.main`` translate these into HTTP responses with safe,
non-leaking messages. Internal detail (file paths, provider errors) is
logged server-side, never returned to clients.
"""

from __future__ import annotations


class AppError(Exception):
    """Base class for expected, user-facing errors."""

    status_code: int = 500
    message: str = "An unexpected error occurred."

    def __init__(self, message: str | None = None) -> None:
        if message is not None:
            self.message = message
        super().__init__(self.message)


class ValidationError(AppError):
    status_code = 422
    message = "The submitted data is invalid."


class NotFoundError(AppError):
    status_code = 404
    message = "The requested resource was not found."


class ConflictError(AppError):
    status_code = 409
    message = "The request conflicts with the current state."


class FileTooLargeError(AppError):
    status_code = 413
    message = "The uploaded file exceeds the maximum allowed size."


class UnsupportedMediaTypeError(AppError):
    status_code = 415
    message = "The uploaded file type is not supported."


class IngestionError(AppError):
    """Document processing failed (parse, chunk, embed, or store)."""

    status_code = 422
    message = "The document could not be processed."
