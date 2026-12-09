import asyncio
import logging
import sqlite3
import functools
import threading
from os import PathLike
from pathlib import Path
from types import MethodType
from contextlib import suppress
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Self, ClassVar, Final
from collections import deque
from collections.abc import Callable

import orjson

from .config import config
from .cleanup import Cleanup
from .types import DatabaseSchema
from .utils import current_time, convert_size

DEFAULT_NAME: Final[str] = "index"

logger = logging.getLogger(__name__)


class Database:
    """The interface to manage the database.

    Args:
        `name`: The name of the database.

    Returns:
        The database connection object that can be used
        to interact with the database.
    """

    __slots__ = ("connection",)

    _backup_task: ClassVar[asyncio.Task | None] = None
    _database_dir: ClassVar[Path] | None = None
    _backup_dir: ClassVar[Path] | None = None

    def __new__(cls, name: str = DEFAULT_NAME) -> sqlite3.Connection:
        if cls._database_dir is None:
            cls._database_dir = Path(config["main"]["data_path"]) / "database"
            cls._backup_dir = cls._database_dir / "backup"

            if not cls._database_dir.exists():
                cls._database_dir.mkdir(parents=True, exist_ok=True)

        database = super().__new__(cls)
        database.__init__(name)
        return database.connection

    def __init__(self, name: str = DEFAULT_NAME) -> None:
        self.connection = sqlite3.connect(
            self._database_dir / f"{name}.db",
            isolation_level=None,
            check_same_thread=False,
            detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
        )
        self.connection.row_factory = sqlite3.Row

        # It's not possible to enable the following pragmas within a transaction
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA foreign_keys=ON")

    @staticmethod
    def size(connection: sqlite3.Connection) -> int:
        """Returns the database size in bytes."""
        result = connection.execute(
            """
            SELECT page_count * page_size as size
            FROM pragma_page_count(), pragma_page_size()
            """
        ).fetchone()

        return result["size" if type(result) is dict else 0]

    @classmethod
    def dump(
        cls, name: str = DEFAULT_NAME, path: PathLike | None = None
    ) -> DatabaseSchema:
        """Returns the current state of the database as a dictionary.

        Args:
            `name`: The name of the database.
            `path`: The location to store the dump file as `JSON`.
        """
        connection = cls(name)
        try:
            datetime_columns = {
                "users": {
                    "user_creation_date",
                    "user_latest_activity_date",
                    "plan_start_date",
                },
                "reserved_plans": {"plan_reserved_date"},
                "history": {"date", "plan_start_date"},
            }
            output = {}
            for table in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall():
                table_name = table["name"]
                quoted_table_name = table_name.replace('"', '""')
                columns = connection.execute(
                    f'PRAGMA table_info("{quoted_table_name}")'
                ).fetchall()
                select_columns = ", ".join(
                    f'"{column["name"]}" AS "{column["name"]} [DATETIME]"'
                    if column["name"] in datetime_columns.get(table_name, ())
                    else f'"{column["name"]}"'
                    for column in columns
                )
                output[table_name] = [
                    dict(row)
                    for row in connection.execute(
                        f'SELECT {select_columns} FROM "{quoted_table_name}"'
                    ).fetchall()
                ]
        finally:
            connection.close()

        if path:
            with open(path, "wb") as file:
                file.write(orjson.dumps(output, option=orjson.OPT_INDENT_2))

        return output

    @classmethod
    def backup(cls, name: str = DEFAULT_NAME, suffix: str | None = None) -> None:
        """Creates a backup of the database.

        Args:
            `name`:
                The name of the database.
            `suffix`:
                The backup file name suffix.
                If omitted, `%timestamp%` will be used.

        Raises:
            `FileExistsError`:
                When a backup file with the same name already exists.
        """
        if not suffix:
            suffix = current_time().strftime(r".%Y%m%d%H%M%S")

        if not cls._backup_dir.exists():
            cls._backup_dir.mkdir(parents=True, exist_ok=True)

        backup_name = f"{name}{suffix}.db.bak"
        backup_path = cls._backup_dir / backup_name
        if backup_path.exists():
            raise FileExistsError(f"Backup file '{backup_name}' already exists")

        with sqlite3.connect(
            backup_path,
            # It's not possible to perform `VACUUM` command within a transaction
            autocommit=True,
        ) as db:
            # It seems `backup()` method (and then `VACUUM` command) do not blocks the
            # original database's transactions so it's favored over `VACUUM INTO` command.
            _db = cls(name)
            _db.backup(db)
            _db.close()
            previous_size = cls.size(db)
            db.execute("VACUUM")
            reduced = previous_size - cls.size(db)

        db.close()
        logger.debug(
            f"The database backup file '{backup_name}' is created{
                f" (file size reduced by '{convert_size(reduced)}')"
                if reduced > 0
                else ''
            }"
        )

    @classmethod
    def remove_old_backups(cls, name: str = DEFAULT_NAME) -> None:
        """Removes old backup files exceeding the maximum allowed number.

        Args:
            `name`: The name of the database.
        """
        if (maximum_backups := config["database"]["maximum_backups"]) > 0:
            for backup_file in sorted(
                cls._backup_dir.glob(f"{name}*.db.bak"),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )[maximum_backups:]:
                try:
                    backup_file.unlink()
                    logger.debug(f"Removed old backup file '{backup_file.name}'")
                except Exception:
                    logger.exception(
                        f"Failed to remove backup file '{backup_file.name}'"
                    )

    @classmethod
    def start_backup(cls, name: str | list[str] = DEFAULT_NAME) -> asyncio.Task | None:
        """Starts the database backup procedure.

        The backup interval can be configured with ``backup_interval`` directive
        in the configuration file.

        Can be called again after ``stop_backup()`` to resume the backup procedure.

        Args:
            `name`:
                The name of the database.
                It can also be a list of database names to back up.

        Returns:
            The related AsyncIO Task that can be awaited on.

        Raises:
            `ValueError`:
                When no database name is specified.
            `RuntimeError`:
                When called while the procedure is already running.
        """
        if not len(name):
            raise ValueError("At least one database name must be specified")

        if cls._backup_task is not None:
            raise RuntimeError("The database backup procedure is already running")
        elif config["database"]["backup_interval"] <= 0:
            logger.debug("The database backup procedure is disabled")
            return

        if isinstance(name, str):
            name = [name]

        async def _backup() -> None:
            logger.info("The database backup procedure is started")
            while True:
                backup_interval = config["database"]["backup_interval"]
                if backup_interval <= 0:
                    logger.debug("The database backup procedure is disabled")
                    break

                try:
                    await asyncio.sleep(backup_interval)
                    for _name in name:
                        await asyncio.to_thread(cls.backup, _name)
                        await asyncio.to_thread(cls.remove_old_backups, _name)
                except asyncio.CancelledError:
                    logger.info("The database backup procedure is stopped")
                    raise

        Cleanup.add(cls.stop_backup)
        cls._backup_task = asyncio.create_task(_backup(), name="database_backup")
        return cls._backup_task

    @classmethod
    async def stop_backup(cls) -> None:
        """Stops the database backup procedure."""
        if (task := cls._backup_task) is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

            cls._backup_task = None


class ConnectionPool:
    """The thread-safe database connection pool for read-only operations.

    Pre-populated up to the defined minimum size on initialization and grows
    dynamically on demand. Each acquired connection is exclusive to its caller
    until released.

    SQLite's WAL mode allows multiple threads to read concurrently, but each
    thread must hold its own connection to do so safely. Connections cannot
    be shared across threads. Concurrent write operations must be serialized.
    Callers are responsible for ensuring that at most one connection, whether
    from this pool or elsewhere, is used for write operations on a given
    database at a time.

    Args:
        `name`: The name of the database.
        `size`: The minimum size of the connection pool.
    """

    def __init__(self, name: str, *, size: int | None = None) -> None:
        self._name = name
        self._size = (
            config["database"]["minimum_pool_size"]
            if size is None or size <= 0
            else size
        )

        self._is_closed = False
        self._lock = threading.Lock()
        self._pool = deque(Database(name) for _ in range(self._size))

    def acquire(self) -> sqlite3.Connection:
        """Returns an exclusive connection from the pool.

        Creates a new connection if all pooled connections are in use.

        Raises:
            `RuntimeError`: When the connection pool is closed.
        """
        if self._is_closed:
            raise RuntimeError("The connection pool is closed")

        with self._lock:
            if self._pool:
                return self._pool.popleft()

        return Database(self._name)

    def release(self, connection: sqlite3.Connection) -> None:
        """Returns a connection back to the pool.

        Trims excess idle connections above the minimum size.
        """
        if self._is_closed:
            with suppress(Exception):
                connection.close()
        else:
            with self._lock:
                self._pool.append(connection)
                while len(self._pool) > self._size:
                    with suppress(Exception):
                        self._pool.popleft().close()

    def close(self) -> None:
        """Closes all pooled connections and clears the pool."""
        with self._lock:
            for connection in self._pool:
                with suppress(Exception):
                    connection.close()
            self._pool.clear()

        self._is_closed = True

    @property
    def capacity(self) -> int:
        """The number of idle connections currently held in the pool."""
        with self._lock:
            return len(self._pool)

    @property
    def is_closed(self) -> bool:
        """Whether the connection pool is closed."""
        return self._is_closed


class BaseRepository(ABC):
    """The base implementation for database repositories.

    A single repository instance is not safe for concurrent use across
    multiple threads. Write operations are serialized internally via a
    shared lock, but read operations access the connection directly and
    are not lock-protected, so concurrent reads (or a read concurrent
    with a write or an atomic block) on the same instance from different
    threads are a race condition. A separate instance should be created
    per thread rather than sharing one across threads concurrently.

    Args:
        `connection`:
            The database connection to use.
            If `None`, a new connection will be acquired based on the
            `use_pool` parameter, and write operations are automatically
            routed to a dedicated, shared write connection for this
            database, serialized across all repository instances.

            If provided, this connection is used for both read and write
            operations, with no routing or serialization applied. Useful
            for sharing the same connection across multiple repositories
            to support coordinated transactions. The caller is responsible
            for ensuring this connection is not used concurrently for
            writes elsewhere.

        `atomic`:
            If `True`, when used as a context manager, all operations
            within the context are executed inside a single transaction.
            If an exception occurs, the transaction is rolled back and
            otherwise it is committed upon exiting the context.
            All the write operations outside of the context manager are
            automatically committed individually.

            ``execute()`` must not be called from within an atomic block on
            the same instance. Writes deadlock, waiting on a lock already
            held by the thread that entered the block, and reads bypass
            the transaction entirely, using a separate connection with no
            visibility into its uncommitted changes. Repository methods
            should be called directly (synchronously) instead.

        `use_pool`:
            If `True` and `connection` is `None`, acquires a connection from
            the connection pool instead of creating a new direct connection.

        `pool_size`:
            The minimum size of the connection pool.
    """

    __types_registered = False
    __initialized_repos: ClassVar[set[type]] = set()

    _lock: ClassVar[threading.Lock] = threading.Lock()
    _write_locks: ClassVar[dict[str, threading.RLock]] = {}
    _write_connections: ClassVar[dict[str, sqlite3.Connection]] = {}
    _write_connection_pool: ClassVar[dict[str, ConnectionPool | None]] = {}
    _write_connections_refcount: ClassVar[dict[str, int]] = {}

    _pools: ClassVar[dict[str, ConnectionPool]] = {}
    _pools_refcount: ClassVar[dict[str, int]] = {}

    class _ConnectionOverrideProxy:
        """
        A proxy over a repository instance that substitutes its own
        connection in place of the wrapped instance's ``_connection``.
        """

        __slots__ = ("_instance", "_connection")

        def __init__(
            self, instance: BaseRepository, connection: sqlite3.Connection
        ) -> None:
            self._instance = instance
            self._connection = connection

        def __getattr__(self, name: str):
            attribute = getattr(self._instance, name)
            if getattr(attribute, "__self__", None) is self._instance:
                # Methods fetched from the wrapped instance come back bound to that
                # instance, so inside them `self` is the real repository and
                # `self._connection` is its default connection, not the override.
                # Rebind them to the proxy so nested calls also use the override
                # connection.
                return MethodType(attribute.__func__, self)
            return attribute

    def __init__(
        self,
        connection: sqlite3.Connection | None = None,
        *,
        atomic: bool = False,
        use_pool: bool = True,
        pool_size: int | None = None,
    ) -> None:
        self._pool_size = pool_size
        self._atomic = atomic
        self._is_internal_connection = connection is None
        self._use_pool = use_pool and self._is_internal_connection
        self._is_transaction_started = False

        if not self._is_internal_connection:
            self._read_connection = self._write_connection = connection
            self._write_lock = None
        else:
            name = self.database_name
            self._read_connection = self._acquire_read_connection()

            with BaseRepository._lock:
                if name not in BaseRepository._write_locks:
                    BaseRepository._write_locks[name] = threading.RLock()
                self._write_lock = BaseRepository._write_locks[name]

                if name not in BaseRepository._write_connections:
                    if use_pool:
                        pool = BaseRepository._write_connection_pool[name] = (
                            BaseRepository._pools[name]
                        )
                        BaseRepository._write_connections[name] = pool.acquire()
                    else:
                        BaseRepository._write_connections[name] = Database(name)
                        BaseRepository._write_connection_pool[name] = None
                self._write_connection = BaseRepository._write_connections[name]

                BaseRepository._write_connections_refcount[name] = (
                    BaseRepository._write_connections_refcount.get(name, 0) + 1
                )

        self._connection = self._read_connection

        # SQLite's `%f` means `SS.SSS` (seconds with 3 decimal places),
        # unlike Python's `%f` which means microseconds only.
        self._date_format = "%Y-%m-%d %H:%M:%S.%f"
        self._sqlite_date_format = "%Y-%m-%d %H:%M:%f"

        self._ensure_schema()

    def __enter__(self) -> Self:
        if self._atomic:
            if self._write_lock is not None:
                self._write_lock.acquire()

            # Routing all operations (read and write) inside this atomic block
            # through the shared write connection, so they share one transaction.
            self.__original_connection = self._connection
            self._connection = self._write_connection

            if not self._connection.in_transaction:
                self._connection.execute("BEGIN IMMEDIATE")
                self._is_transaction_started = True

        return self

    def __exit__(self, exc_type, *args) -> None:
        if self._atomic:
            try:
                if self._is_transaction_started:
                    if exc_type is None:
                        try:
                            self._connection.commit()
                        except Exception:
                            self._connection.rollback()
                            raise
                    else:
                        self._connection.rollback()
            finally:
                self._connection = self.__original_connection
                self.__original_connection = None
                self._is_transaction_started = False

                if self._write_lock is not None:
                    self._write_lock.release()

        self.close()

    def _acquire_read_connection(self, *, track: bool = True) -> sqlite3.Connection:
        """Acquires a read connection, pool-sourced or direct."""
        name = self.database_name
        if not self._use_pool:
            return Database(name)

        with BaseRepository._lock:
            if name not in BaseRepository._pools:
                BaseRepository._pools[name] = ConnectionPool(name, size=self._pool_size)
            if track:
                BaseRepository._pools_refcount[name] = (
                    BaseRepository._pools_refcount.get(name, 0) + 1
                )

            pool = BaseRepository._pools[name]

        return pool.acquire()

    def _release_read_connection(
        self, connection: sqlite3.Connection, *, track: bool = True
    ) -> None:
        """Releases a read connection back to the pool, or closes it if direct."""
        name = self.database_name
        if self._use_pool:
            with BaseRepository._lock:
                pool = BaseRepository._pools.get(name)
                if track:
                    count = BaseRepository._pools_refcount.get(name, 1) - 1
                    should_close = count <= 0
                    if should_close:
                        BaseRepository._pools.pop(name, None)
                        BaseRepository._pools_refcount.pop(name, None)
                    else:
                        BaseRepository._pools_refcount[name] = count
                else:
                    should_close = False

            if pool is not None:
                pool.release(connection)
                if should_close:
                    pool.close()
        else:
            with suppress(Exception):
                connection.close()

    def _ensure_schema(self) -> None:
        """Ensures that the custom types and schema are registered."""
        if not BaseRepository.__types_registered:
            sqlite3.register_adapter(bool, lambda b: 1 if b else 0)
            sqlite3.register_converter("BOOLEAN", lambda b: bool(int(b)))
            sqlite3.register_adapter(
                datetime, lambda dt: dt.strftime(self._date_format)
            )
            sqlite3.register_converter(
                "DATETIME",
                lambda b: datetime.fromisoformat(b.decode()).replace(
                    tzinfo=timezone.utc
                ),
            )

            BaseRepository.__types_registered = True

        if (cls := self.__class__) not in (repos := BaseRepository.__initialized_repos):
            self.schema()
            repos.add(cls)

    @abstractmethod
    def schema(self) -> None:
        """Defines the database schema for the repository.

        This method should be overridden by derived classes to create
        the necessary tables and custom types.
        """
        raise NotImplementedError()

    @staticmethod
    def auto_commit[**P, R](method: Callable[P, R]) -> Callable[P, R]:
        """Add implicit commit handling for write operations.

        If a transaction is already active on the connection, the wrapped
        method executes directly. Otherwise, it explicitly begins a new
        transaction block, committing the changes upon successful completion
        or rolling them back if an exception is raised.
        """

        @functools.wraps(method)
        def wrapper(self: Self, *args: P.args, **kwargs: P.kwargs) -> R:
            def run() -> R:
                # Redirecting this call onto the shared write
                # connection so all writes go through one connection
                original = self._connection
                connection = self._connection = self._write_connection

                try:
                    if connection.in_transaction:
                        return method(self, *args, **kwargs)

                    connection.execute("BEGIN IMMEDIATE")
                    try:
                        result = method(self, *args, **kwargs)
                        connection.commit()
                        return result
                    except Exception:
                        connection.rollback()
                        raise
                finally:
                    self._connection = original

            if self._write_lock is None:
                return run()

            with self._write_lock:
                return run()

        wrapper.__is_write__ = True
        return wrapper

    async def execute[**P, R](
        self, method: Callable[P, R], *args: P.args, **kwargs: P.kwargs
    ) -> R:
        """Executes a repository method on a worker thread.

        Delegates the call to `asyncio.to_thread()`. This prevents the underlying
        synchronous database operation from blocking the event loop. It is intended
        for use in asynchronous contexts. Direct, synchronous invocation remains
        preferable when already executing on a worker thread or when minimizing
        latency takes precedence over event loop responsiveness.

        Unlike direct method calls, read operations invoked through this method
        are safe to call concurrently on the same instance, since each call
        acquires its own temporary connection instead of using the instance's
        shared `_connection`. Write operations are also safe to call concurrently,
        regardless of this method, since they share one connection but are
        serialized internally via a lock.

        Must not be called while this instance is inside an atomic block.
        Writes would deadlock waiting on the lock the block already holds,
        and reads would bypass the transaction by using a separate connection
        with no visibility into its uncommitted changes.
        """
        is_write = getattr(getattr(method, "__func__", method), "__is_write__", False)
        if is_write or not self._is_internal_connection:
            return await asyncio.to_thread(method, *args, **kwargs)

        def run() -> R:
            # Only read operations reach this point. A dedicated connection is
            # used instead of ``self._connection`` because it is not safe to use
            # one connection across concurrent reads on the same instance, since
            # each ``execute()`` call runs on a separate thread and a single
            # connection is not safe for concurrent use.
            connection = self._acquire_read_connection(track=False)

            try:
                # ``_ConnectionOverrideProxy`` lets the method run against this
                # connection without mutating the real instance's ``_connection``,
                # so other concurrent calls on the same instance are unaffected.
                return method.__func__(
                    BaseRepository._ConnectionOverrideProxy(self, connection),
                    *args,
                    **kwargs,
                )
            finally:
                self._release_read_connection(connection, track=False)

        return await asyncio.to_thread(run)

    def close(self) -> None:
        """Returns connection to pool or closes direct connection."""
        if self._is_internal_connection and self._read_connection:
            self._release_read_connection(self._read_connection)
            self._read_connection = None

            name = self.database_name
            write_lock = BaseRepository._write_locks.get(name)
            with BaseRepository._lock:
                count = BaseRepository._write_connections_refcount.get(name, 1) - 1
                if count <= 0:
                    BaseRepository._write_locks.pop(name, None)
                    BaseRepository._write_connections_refcount.pop(name, None)
                    write_connection = BaseRepository._write_connections.pop(name, None)
                    pool = BaseRepository._write_connection_pool.pop(name, None)
                else:
                    BaseRepository._write_connections_refcount[name] = count
                    write_connection = None
                    pool = None

            if write_connection is not None:
                # Waiting for any write currently in flight on this
                # connection before closing it out from under it.
                with write_lock:
                    if pool is not None:
                        pool.release(write_connection)
                    else:
                        with suppress(Exception):
                            write_connection.close()

    @property
    def connection(self) -> sqlite3.Connection:
        """The database connection in use."""
        return self._connection

    @property
    def is_closed(self) -> bool:
        """Whether the internal database connection is closed."""
        return self._is_internal_connection and self._read_connection is None

    @property
    def database_name(self) -> str:
        """The name of the database.

        This should be overridden by derived classes to specify
        which database to use.
        """
        return DEFAULT_NAME
