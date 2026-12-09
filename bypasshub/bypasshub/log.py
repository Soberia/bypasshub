import os
import sys
import threading
import logging
import logging.config
from copy import copy
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Literal, ClassVar, Any

import click

from .config import config


class _BaseFormatter(logging.Formatter):
    """Custom log formatter that appends structured context fields to messages.

    Structured metadata can be logged with a message by passing a dictionary
    under the `context` key inside the standard `extra` argument.
    """

    @staticmethod
    def _format_value(value: Any) -> str:
        if isinstance(value, BaseException):
            return repr(value)
        elif isinstance(value, list):
            return f"[{','.join(_BaseFormatter._format_value(item) for item in value)}]"
        elif isinstance(value, dict):
            return f"{{{
                ','.join(
                    f'{key}:{_BaseFormatter._format_value(_value)}'
                    for key, _value in value.items()
                )
            }}}"

        value_str = str(value)
        return f'"{value_str}"' if " " in value_str else value_str

    def format(self, record: logging.LogRecord) -> str:
        message = super().format(record)
        context = getattr(record, "context", None)

        if context and isinstance(context, dict):
            return f"{message} | {
                ' '.join(
                    f'{key}={self._format_value(value)}'
                    for key, value in context.items()
                )
            }"

        return message


class _ColourizedFormatter(_BaseFormatter):
    """Custom log formatter to colorize the log levels."""

    level_name_colors = {
        logging.DEBUG: lambda level_name: click.style(str(level_name), fg="cyan"),
        logging.INFO: lambda level_name: click.style(str(level_name), fg="green"),
        logging.WARNING: lambda level_name: click.style(str(level_name), fg="yellow"),
        logging.ERROR: lambda level_name: click.style(str(level_name), fg="red"),
        logging.CRITICAL: lambda level_name: click.style(
            str(level_name), fg="bright_red"
        ),
    }

    def __init__(
        self,
        fmt: str | None = None,
        datefmt: str | None = None,
        style: Literal["%", "{", "$"] = "%",
        use_colors: bool | None = None,
    ) -> None:
        self.use_colors = use_colors if use_colors is not None else sys.stdout.isatty()
        super().__init__(fmt=fmt, datefmt=datefmt, style=style)

    def color_level_name(self, level_name: str, level_no: int) -> str:
        return self.level_name_colors.get(level_no, lambda level_name: str(level_name))(
            level_name
        )

    def formatMessage(self, record: logging.LogRecord) -> str:
        _record = copy(record)
        level_name = (
            self.color_level_name(_record.levelname, _record.levelno)
            if self.use_colors
            else _record.levelname
        )
        separator = " " * (8 - len(_record.levelname))
        _record.__dict__["levelprefix"] = f"{level_name}:{separator}"

        return super().formatMessage(_record)


class _StorageFormatter(_BaseFormatter):
    """Custom log formatter to use the configured timezone and control the traceback."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._traceback = True

    def formatException(self, *args) -> str:
        return super().formatException(*args) if self._traceback else ""

    def converter(self, timestamp):
        return datetime.fromtimestamp(
            timestamp, tz=ZoneInfo(config["main"]["timezone"])
        ).timetuple()


class _ConsoleFormatter(_ColourizedFormatter):
    """Custom log formatter to control the traceback."""

    def __init__(
        self,
        fmt: str | None = None,
        datefmt: str | None = logging.Formatter.default_time_format,
        trim_level: bool = True,
        *args,
        **kwargs,
    ) -> None:
        super().__init__(fmt=fmt, datefmt=datefmt, *args, **kwargs)
        self._trim_level = trim_level

    def formatException(self, *args) -> str:
        return (
            super().formatException(*args) if config["log"]["console_traceback"] else ""
        )

    def formatMessage(self, record: logging.LogRecord) -> str:
        if self._trim_level:
            # Preventing the padding space to be added
            # to the log level by the inherited method
            levelname = record.levelname
            if self.use_colors:
                levelname = self.color_level_name(levelname, record.levelno)
                if "color_message" in record.__dict__:
                    record.msg = record.__dict__["color_message"]
                    record.__dict__["message"] = record.getMessage()

            record.__dict__["levelprefix"] = levelname
            return _BaseFormatter.formatMessage(self, record)

        return super().formatMessage(record)


class _CappedFileHandler(logging.handlers.RotatingFileHandler):
    """
    Custom handler that truncates in place on rollover instead of creating backups.
    """

    def doRollover(self) -> None:
        if self.stream:
            self.stream.close()
            self.stream = None

        os.truncate(self.baseFilename, 0)
        if not self.delay:
            self.stream = self._open()


class LogManager:
    """The log manager that configures and manages logging."""

    __instance: ClassVar[LogManager | None] = None

    def __new__(cls) -> LogManager:
        if cls.__instance is None:
            cls.__instance = super().__new__(cls)
        return cls.__instance

    def __init__(self) -> None:
        if hasattr(self, "_config"):
            return

        level_map = logging.getLevelNamesMapping()
        config_log = config["log"]
        storage_bytes = config_log["storage_size"] * 1024 * 1024
        rotation_bytes = config_log["storage_rotation_size"] * 1024 * 1024
        storage_log_level = level_map[config_log["storage_level"].upper()]
        console_log_level = level_map[config_log["console_level"].upper()]
        self._log_dir = Path(config_log["path"])

        self._config = {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {
                "console": {
                    "()": _ConsoleFormatter,
                    "format": "%(asctime)s [%(levelprefix)s] [%(name)s] %(message)s",
                },
                "storage": {
                    "()": _StorageFormatter,
                    "format": "%(asctime)s | %(process)d | %(levelname)s | %(name)s --> %(message)s",
                },
            },
            "handlers": {
                "console": {
                    "class": "logging.StreamHandler",
                    "formatter": "console",
                    "level": console_log_level,
                    "stream": "ext://sys.stdout",
                },
                f"storage_{__package__}": {
                    "class": "logging.handlers.RotatingFileHandler",
                    "formatter": "storage",
                    "level": storage_log_level,
                    "filename": self._log_dir.joinpath(f"{__package__}.log"),
                    "mode": "a",
                    "maxBytes": rotation_bytes,
                    "backupCount": storage_bytes // rotation_bytes
                    if rotation_bytes > 0
                    else 0,
                },
                "storage_granian": {
                    "()": _CappedFileHandler,
                    "formatter": "storage",
                    "level": storage_log_level,
                    "filename": self._log_dir.joinpath("granian.log"),
                    "mode": "a",
                    "maxBytes": rotation_bytes,
                },
                "storage_granian_access": {
                    "()": _CappedFileHandler,
                    "formatter": "storage",
                    "level": storage_log_level,
                    "filename": self._log_dir.joinpath("granian_access.log"),
                    "mode": "a",
                    "maxBytes": rotation_bytes,
                },
            },
            "loggers": {
                __package__: {
                    "handlers": ["console", f"storage_{__package__}"],
                    "level": logging.DEBUG,
                },
                "_granian": {
                    "handlers": ["storage_granian"],
                    "level": logging.DEBUG,
                },
                "granian.access": {
                    "handlers": ["storage_granian_access"],
                    "level": logging.DEBUG,
                },
            },
        }

        self._setup()

    def _setup(self) -> None:
        """Configures the logger."""
        if config["log"]["store"]:
            if not self._log_dir.exists():
                self._log_dir.mkdir(parents=True, exist_ok=True)
        else:
            # Preventing the logs to be stored on the disk
            for handler in list(self._config["handlers"].keys()):
                if handler.startswith("storage"):
                    del self._config["handlers"][handler]
            for logger in self._config["loggers"].values():
                for handler in (handlers := logger["handlers"]):
                    if handler.startswith("storage"):
                        handlers.remove(handler)

        # Attaching custom exception handler for logging the
        # uncaught exceptions in the main and derived threads.
        # NOTE: Handler also should be attached on AsyncIO's event
        #       loop on it's creation for handling uncaught exceptions
        #       in asynchronous tasks.
        sys.excepthook = threading.excepthook = uncaught_exception_handler

        logging.config.dictConfig(self._config)

    def modify_console_logger(self, enable: bool) -> None:
        """Modifies the console handler for the third-party loggers."""
        for handler in logging.getLogger(__package__).handlers:
            if handler.get_name() == "console":
                for logger_name in self._config["loggers"].keys():
                    if logger_name != __package__:
                        logger = logging.getLogger(logger_name)
                        if enable:
                            logger.addHandler(handler)
                        else:
                            logger.removeHandler(handler)
                break

    def modify_handler(
        self,
        handler: Literal["console", "storage"],
        *,
        level: int | str | None = None,
        traceback: bool | None = None,
        console_timestamp: bool | None = None,
    ) -> None:
        """Modifies the specified handler.

        Args:
            `level`: The log level.
            `traceback`: Whether to show the traceback.
            `console_timestamp`: Whether to print timestamps for the console handler.
        """
        for logger in self._config["loggers"]:
            for _handler in logging.getLogger(logger).handlers:
                if _handler.get_name().startswith(handler):
                    if handler == "console":
                        if traceback is not None:
                            config["log"]["stdout_traceback"] = traceback
                        if console_timestamp is not None:
                            format = self._config["formatters"]["console"]["format"]
                            if console_timestamp is False:
                                format = (
                                    format.replace("%(asctime)s", "")
                                    .replace("[%(levelprefix)s]", "%(levelprefix)s")
                                    .strip()
                                )

                            _handler.setFormatter(
                                _ConsoleFormatter(format, trim_level=console_timestamp)
                            )
                    elif traceback is not None:
                        _handler.formatter._traceback = traceback

                    if level is not None:
                        _handler.setLevel(level)

                    break

    @property
    def config(self) -> dict[str, Any]:
        """The logging configuration in the `logging.config.dictConfig` schema."""
        return self._config


def uncaught_exception_handler(*args) -> None:
    """Logs the unhandled exceptions."""
    logger = logging.getLogger(__package__)
    exc_type = exc_value = exc_traceback = None
    if len(args) == 1:
        # When passed to the `threading.excepthook`
        exc_type = args[0].exc_type
        exc_value = args[0].exc_value
        exc_traceback = args[0].exc_traceback
    elif len(args) == 2:
        # When passed to the `asyncio.loop.set_exception_handler`
        exc = args[1].get("exception", args[1]["message"])
        exc_type = exc.__class__
        exc_value = exc
        exc_traceback = exc.__traceback__
    elif len(args) == 3:
        # When passed to the `sys.excepthook`
        exc_type, exc_value, exc_traceback = args

    if issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
        # Avoiding traceback on `KeyboardInterrupt` and `SystemExit`.
        # To show the traceback, next line could be uncommented.
        # sys.__excepthook__(exc_type, exc_value, exc_traceback)
        if isinstance(exc_value, SystemExit) and exc_value.code == os.EX_OK:
            return
        logger.warning("Application arbitrary killed by the user")
    else:
        logger.critical(exc_value, exc_info=(exc_type, exc_value, exc_traceback))
