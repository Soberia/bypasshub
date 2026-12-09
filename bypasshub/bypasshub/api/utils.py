import logging
from http import HTTPStatus

from pydantic import ValidationError
from pydantic_core import PydanticCustomError, InitErrorDetails
from fastapi.responses import PlainTextResponse
from fastapi.exceptions import RequestValidationError

logger = logging.getLogger(__name__)


def value_error_converter(error: ValueError) -> RequestValidationError:
    """Converts `ValueError` to `RequestValidationError`."""
    return RequestValidationError(
        errors=(
            ValidationError.from_exception_data(
                "ValueError",
                [
                    InitErrorDetails(
                        type=PydanticCustomError(
                            "value_error", str(error).replace("_", "-")
                        ),
                    )
                ],
            )
        ).errors()
    )


async def http_not_found() -> PlainTextResponse:
    """Returns the default HTTP 404 error response."""
    return PlainTextResponse(content="404 Not Found", status_code=HTTPStatus.NOT_FOUND)
