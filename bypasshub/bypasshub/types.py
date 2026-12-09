from typing import TypedDict, NotRequired, Any

from .api.types import ConfigAPI
from .core.types import ConfigCore, PlanHistory, User, UserReservedPlan


class _ConfigMain(TypedDict):
    request_timeout: float
    timezone: str
    data_path: str
    temp_path: str


class _ConfigLog(TypedDict):
    store: bool
    console_traceback: bool
    console_level: str
    storage_level: str
    storage_size: int
    storage_rotation_size: int
    path: str


class _ConfigDatabase(TypedDict):
    backup_interval: int
    maximum_backups: int
    minimum_pool_size: int


class Config(TypedDict):
    main: _ConfigMain
    log: _ConfigLog
    database: _ConfigDatabase
    core: ConfigCore
    api: ConfigAPI


class DatabaseSchema(TypedDict):
    users: list[User]
    reserved_plans: list[UserReservedPlan]
    history: list[PlanHistory]


class SerializedError(TypedDict):
    type: str
    message: str
    group: NotRequired[str]
    code: NotRequired[int]
    cause: NotRequired[list[SerializedError]]
    payload: NotRequired[Any]


class DataUnits(TypedDict):
    B: str
    kB: str
    MB: str
    GB: str
    TB: str
    PB: str


class TimeUnits(TypedDict):
    s: str
    m: str
    h: str
    d: str
    M: str
    Y: str
