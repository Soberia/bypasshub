from typing import Any
from http import HTTPStatus
from collections.abc import Sequence

from .log import _BaseFormatter
from .types import SerializedError


class BaseError(Exception):
    """The base exception that can be inherited by the other exceptions.

    Attributes:
        `message`:
            The error message.
        `code`:
            The error code.
        `http_code`:
            The HTTP error code that would be used for the RESTful API.
        `cause`:
            The exception that will be stored as `__cause__` attribute.
            `ValueError` will be raised if value is not an exception.
        `payload`:
            The serializable value that could be stored for any use case.
        `expose_payload`:
            Whether the `payload` attribute should be included in the
            serialized version of the exception.
    """

    def __init__(
        self,
        message: str,
        code: int,
        *,
        http_code: HTTPStatus | None = None,
        cause: BaseException | None = None,
        payload: Any = None,
        expose_payload: bool = True,
    ) -> None:
        self.message = message
        self.code = code
        self.http_code = http_code
        self.payload = payload
        self.expose_payload = expose_payload
        if cause:
            if not isinstance(cause, Exception):
                raise ValueError(
                    "The 'cause' parameter must be instance of the 'Exception' class"
                )
            self.__cause__ = cause

    def __str__(self, *, indent: int = 0) -> str:
        parts = [self.message]
        if indent == 0:
            parts.insert(0, f"[{self.__class__.__name__}] ")

        if isinstance(self.payload, dict):
            if payload_str := " ".join(
                f"{k}={_BaseFormatter._format_value(v)}"
                for k, v in self.payload.items()
            ):
                parts.append(f" | {payload_str}")
        elif self.payload is not None:
            parts.append(f" | payload={self.payload!r}")

        if cause := self.__cause__:
            stack = [(cause, 1)]
            while stack:
                exception, extra_indent = stack.pop(0)
                indentation = indent + extra_indent

                if isinstance(exception, ExceptionGroup):
                    message = exception.message
                    stack[0:0] = [
                        (exception, extra_indent + 1)
                        for exception in exception.exceptions
                    ]
                elif isinstance(exception, BaseError):
                    message = exception.__str__(indent=indentation)
                else:
                    message = str(exception) or repr(exception)

                parts.append(
                    "\n{}↳ [{}] {}".format(
                        "  " * indentation, exception.__class__.__name__, message
                    )
                )

        return "".join(parts)

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(message={self.message!r}, code={self.code})"

    def _serialize_exception(
        self, exception: Exception, _group: str | None = None
    ) -> SerializedError | list[SerializedError]:
        if isinstance(exception, ExceptionGroup):
            group = exception.message
            errors = [
                self._serialize_exception(exec, group) for exec in exception.exceptions
            ]
            return errors[0] if len(errors) == 1 else errors

        serialized = {
            "type": exception.__class__.__name__,
            "message": exception.message
            if isinstance(exception, BaseError)
            else str(exception),
        }
        if _group:
            serialized["group"] = _group
        if isinstance(exception, BaseError):
            serialized["code"] = exception.code
            if exception.__cause__:
                cause = self._serialize_exception(exception.__cause__)
                serialized["cause"] = cause if type(cause) is list else [cause]
            if exception.payload is not None and exception.expose_payload:
                serialized["payload"] = exception.payload

        return serialized

    def serialize(self) -> list[SerializedError]:
        """Returns the serializable version of the exception."""
        serialized = self._serialize_exception(self)
        return serialized if type(serialized) is list else [serialized]

    @staticmethod
    def create_exception_group(
        message: str, exceptions: Sequence[Exception] | Exception | None
    ) -> ExceptionGroup | None:
        """Wraps the given exceptions inside of an `ExceptionGroup`."""
        if exceptions:
            if isinstance(exceptions, Exception):
                if isinstance(exceptions, ExceptionGroup):
                    return exceptions
                exceptions = (exceptions,)
            return ExceptionGroup(message, exceptions)


class UnexpectedError(BaseError):
    """Unexpected error happened."""

    def __init__(self, message: str = "Unexpected error happened", **kwargs) -> None:
        super().__init__(
            message, 0, http_code=HTTPStatus.INTERNAL_SERVER_ERROR, **kwargs
        )

    def serialize(self) -> list[SerializedError]:
        if self.__cause__:
            for exception in (
                self.__cause__.exceptions
                if isinstance(self.__cause__, ExceptionGroup)
                else [self.__cause__]
            ):
                if not isinstance(exception, BaseError):
                    return super().serialize()

            # All the exceptions are subclass of the ``BaseError``.
            # Therefore, using them directly instead of wrapping
            # them inside of ``UnexpectedError``.
            serialized = self._serialize_exception(self.__cause__)
            return serialized if type(serialized) is list else [serialized]

        return super().serialize()


class AlreadyRunningError(BaseError):
    """The task is already running."""

    def __init__(self, message: str = "The task is already running", **kwargs) -> None:
        super().__init__(message, 1, http_code=HTTPStatus.CONFLICT, **kwargs)
