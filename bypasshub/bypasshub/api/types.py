from typing import TypedDict

lazy from ..types import SerializedError


class ConfigAPI(TypedDict):
    enable: bool
    ui: bool
    graceful_timeout: float
    key: bytes
    base_root: str
    ui_icon_url: str


class HTTPSerializedError(TypedDict):
    details: list[SerializedError]
