from typing import Final
from http import HTTPStatus
from collections.abc import Sequence

from .constants import XrayService, OpenConnectService
from ..errors import BaseError

SQLITE_CONSTRAINT_FOREIGNKEY: Final[int] = 787
SQLITE_CONSTRAINT_PRIMARYKEY: Final[int] = 1555
SQLITE_CONSTRAINT_UNIQUE: Final[int] = 2067
UNIX_SOCKET_FAILURE: Final[tuple[OSError, ...]] = (
    BlockingIOError,
    FileNotFoundError,
    ConnectionRefusedError,
)


class InvalidUsernameError(BaseError):
    """Username is not valid."""

    def __init__(self, username: str = "", **kwargs) -> None:
        super().__init__(
            f"Username {username and f"'{username}' "}is not valid",
            1000,
            http_code=HTTPStatus.BAD_REQUEST,
            **kwargs,
        )


class InvalidCredentialsError(BaseError):
    """User credentials is not valid."""

    def __init__(self, **kwargs) -> None:
        super().__init__(
            "User credentials is not valid",
            1001,
            http_code=HTTPStatus.BAD_REQUEST,
            **kwargs,
        )


class UserExistError(BaseError):
    """User already exists."""

    def __init__(self, username: str = "", **kwargs) -> None:
        super().__init__(
            f"User {username and f"'{username}' "}already exists",
            1002,
            http_code=HTTPStatus.BAD_REQUEST,
            **kwargs,
        )


class UserNotExistError(BaseError):
    """User does not exist."""

    def __init__(self, username: str = "", **kwargs) -> None:
        super().__init__(
            f"User {username and f"'{username}' "}does not exist",
            1003,
            http_code=HTTPStatus.BAD_REQUEST,
            **kwargs,
        )


class UUIDOverlapError(BaseError):
    """Cannot create the user due to overlapped UUIDs."""

    def __init__(self, **kwargs) -> None:
        super().__init__(
            "Cannot create the user due to overlapped UUIDs",
            1004,
            http_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            **kwargs,
        )


class UsersCapacityError(BaseError):
    """Cannot create the user due to capacity limit."""

    def __init__(self, **kwargs) -> None:
        super().__init__(
            "Cannot create the user due to capacity limit",
            1005,
            http_code=HTTPStatus.BAD_REQUEST,
            **kwargs,
        )


class ActiveUsersCapacityError(UsersCapacityError):
    """Cannot create the user due to capacity limit."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.code = 1006


class NoActivePlanError(BaseError):
    """User does not have an active plan."""

    def __init__(self, username: str = "", **kwargs) -> None:
        super().__init__(
            f"User {username and f"'{username}' "}does not have an active plan",
            1007,
            http_code=HTTPStatus.BAD_REQUEST,
            **kwargs,
        )


class NoTrafficLimitError(BaseError):
    """Cannot add extra traffic for the user with unlimited traffic plan."""

    def __init__(self, username: str = "", **kwargs) -> None:
        super().__init__(
            f"Cannot add extra traffic {username and f"for the user '{username}' "}"
            "when plan has no traffic limit",
            1008,
            http_code=HTTPStatus.BAD_REQUEST,
            **kwargs,
        )


class XrayTimeoutError(BaseError):
    """Failed to communicate with `Xray-core` service."""

    ALIAS = XrayService.ALIAS

    def __init__(self, **kwargs) -> None:
        super().__init__(
            f"Failed to communicate with '{self.ALIAS}' proxy server",
            1100,
            http_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            **kwargs,
        )


class OpenConnectTimeoutError(BaseError):
    """Failed to communicate with `OpenConnect` service."""

    ALIAS = OpenConnectService.ALIAS

    def __init__(self, **kwargs) -> None:
        super().__init__(
            f"Failed to communicate with '{self.ALIAS}' VPN server",
            1101,
            http_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            **kwargs,
        )


class SynchronizationError(BaseError):
    """Failed to reflect the changes to the related services."""

    GROUP_MESSAGE = "User Synchronization Task Group"

    def __init__(
        self,
        message: str | None = None,
        *,
        cause: Sequence[Exception] | Exception | None = None,
        **kwargs,
    ) -> None:
        super().__init__(
            message or "Failed to reflect the changes to the related services",
            1102,
            http_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            cause=self.create_exception_group(self.GROUP_MESSAGE, cause),
            **kwargs,
        )


class StateSynchronizerTimeout(BaseError):
    """Failed to communicate with process state synchronizer server."""

    def __init__(self, **kwargs) -> None:
        super().__init__(
            "Failed to communicate with process state synchronizer server",
            1103,
            http_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            **kwargs,
        )


class CloudflareDNSError(BaseError):
    """Failed to setup Cloudflare DNS records."""

    def __init__(
        self,
        message: str = "Failed to setup Cloudflare DNS records",
        *,
        payload: dict | None = None,
        **kwargs,
    ) -> None:
        super().__init__(
            message,
            1104,
            http_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            payload={"critical": False, **(payload or {})},
            **kwargs,
        )
