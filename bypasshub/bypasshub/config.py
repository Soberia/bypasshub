import os
import tomllib
import logging
from grp import getgrnam
from pathlib import Path
from typing import ClassVar, Any, Literal, overload
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import types
from .api.config import APIConfig
from .core.config import CoreConfig


class ConfigManager:
    """The configuration manager."""

    __instance: ClassVar[ConfigManager | None] = None

    def __new__(cls) -> ConfigManager:
        if cls.__instance is None:
            cls.__instance = super().__new__(cls)
        return cls.__instance

    def __init__(self) -> None:
        if hasattr(self, "_config"):
            return

        self._config: types.Config = {}
        self._core_config = CoreConfig(self)
        self._api_config = APIConfig(self)
        self._load()

    @overload
    def __getitem__(self, key: Literal["main"]) -> types._ConfigMain: ...
    @overload
    def __getitem__(self, key: Literal["log"]) -> types._ConfigLog: ...
    @overload
    def __getitem__(self, key: Literal["database"]) -> types._ConfigDatabase: ...
    @overload
    def __getitem__(self, key: Literal["core"]) -> types.ConfigCore: ...
    @overload
    def __getitem__(self, key: Literal["api"]) -> types.ConfigAPI: ...
    def __getitem__(self, key: str) -> Any:
        return self._config[key]

    def __contains__(self, key: str) -> bool:
        return key in self._config

    def _validate(self, config: types.Config) -> None:
        """Validates and normalizes the configuration values.

        Raises:
            `SystemExit`: If validation fails with invalid values.
        """
        config_main = config["main"]
        error_message = lambda key: f"'{key}' must be a positive number in config file"

        if config_main["request_timeout"] <= 0:
            raise SystemExit(error_message("request_timeout"))

        try:
            ZoneInfo(config_main["timezone"])
        except ZoneInfoNotFoundError, ValueError:
            raise SystemExit(
                "'timezone' is not a valid IANA timezone name in config file"
            )

        config_log = config["log"]
        valid_levels = logging.getLevelNamesMapping().keys()
        for key in ("storage_level", "console_level"):
            if config_log[key].upper() not in valid_levels:
                raise SystemExit(f"'{key}' is not a valid log level in config file")

        if config_log["storage_size"] <= 0:
            raise SystemExit(error_message("storage_size"))
        elif config_log["storage_rotation_size"] < 0:
            raise SystemExit(error_message("storage_rotation_size"))
        elif (
            config_log["storage_size"] > 0
            and config_log["storage_rotation_size"] > config_log["storage_size"]
        ):
            raise SystemExit(
                "'storage_rotation_size' must not be bigger than 'storage_size' "
                "in config file"
            )

        if config["database"]["minimum_pool_size"] <= 0:
            raise SystemExit(error_message("minimum_pool_size"))

        self._core_config._validate(config["core"])
        self._api_config._validate(config["api"])

    def _load(self) -> None:
        """Loads the configuration file."""
        config = tomllib.loads(
            (
                Path(__file__).parent.with_name("config.toml")
                if (path := os.environ.get("CONFIG_PATH")) is None
                else Path(path)
            ).read_text()
        )

        self._validate(config)
        self._config = config

        if not (data_path := Path(self._config["main"]["data_path"])).exists():
            data_path.mkdir(mode=0o750, parents=True, exist_ok=True)
        if not (temp_path := Path(self._config["main"]["temp_path"])).exists():
            temp_path.mkdir(mode=0o750, parents=True, exist_ok=True)
            os.chown(temp_path, uid=-1, gid=getgrnam("users").gr_gid)


config = ConfigManager()
