import os
from pathlib import Path
from typing import TYPE_CHECKING

from .types import ConfigAPI

if TYPE_CHECKING:
    from ..config import ConfigManager


class APIConfig:
    """API configuration namespace."""

    def __init__(self, manager: ConfigManager) -> None:
        self._manager = manager

    def _apply_env(self, config: ConfigAPI) -> None:
        """Applies environment variables to the configuration."""
        config["enable"] = bool(os.environ.get("ENABLE_API"))
        config["ui"] = bool(os.environ.get("ENABLE_API_UI"))

        api_key_path = Path("/run/secrets/api_key")
        if api_key_path.is_file() and (api_key := api_key_path.read_text()):
            config["key"] = api_key
        config["key"] = config["key"].encode()

    def _validate(self, config: ConfigAPI) -> None:
        """Validates and normalizes API configuration values.

        Raises:
            `SystemExit`: If validation fails with invalid values.
        """
        self._apply_env(config)

        if config["graceful_timeout"] <= 0:
            raise SystemExit(
                "'graceful_timeout' must be a positive number in config file"
            )
        if not config["base_root"].rstrip("/"):
            # The API cannot be mounted at the root
            # because it would shadow the static files
            raise SystemExit("The 'base_root' must not be empty or '/' in config file")

    @property
    def config(self) -> ConfigAPI:
        """The API configuration."""
        return self._manager._config["api"]
