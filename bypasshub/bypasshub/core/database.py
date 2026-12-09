import time
import logging
import sqlite3
import functools
from re import compile
from uuid import uuid4
from io import StringIO
from pathlib import Path
from shutil import copyfileobj
from typing import Self, Final, ClassVar
from datetime import datetime, timedelta
from collections.abc import Callable

from . import errors
from .. import utils
from .constants import PlanUpdateAction
from .types import Credentials, Traffic, Plan, ReservedPlan, PlanHistory
from ..config import config
from ..database import BaseRepository

USERNAME_MIN_LENGTH: Final[int] = 1
USERNAME_MAX_LENGTH: Final[int] = 64

temp_path = Path(config["main"]["temp_path"])
username_pattern = compile(r"\w+$")  # Letters and numbers plus underscore
logger = logging.getLogger(__name__)


class UsersRepository(BaseRepository):
    """The database repository to manage the users."""

    _is_list_generated: ClassVar[bool | None] = None

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._logger = logger.getChild(self.__class__.__name__)

    def schema(self) -> None:
        self._connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                username VARCHAR(64),
                uuid TEXT UNIQUE,
                user_creation_date DATETIME,
                user_latest_activity_date DATETIME,
                plan_start_date DATETIME,
                plan_duration INT, /* in seconds */
                plan_traffic BIGINT, /* in bytes */
                plan_traffic_usage BIGINT DEFAULT 0, /* in bytes */
                plan_extra_traffic BIGINT DEFAULT 0, /* in bytes */
                plan_extra_traffic_usage BIGINT DEFAULT 0, /* in bytes */
                total_upload BIGINT DEFAULT 0, /* in bytes */
                total_download BIGINT DEFAULT 0, /* in bytes */
                PRIMARY KEY (username)
            );
            CREATE TABLE IF NOT EXISTS reserved_plans (
                username VARCHAR(64),
                plan_reserved_date DATETIME,
                plan_duration INT, /* in seconds */
                plan_traffic BIGINT, /* in bytes */
                PRIMARY KEY (username)
                FOREIGN KEY (username) REFERENCES users (username) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER,
                date DATETIME,
                action VARCHAR(64),
                username VARCHAR(64),
                plan_start_date DATETIME,
                plan_duration INT, /* in seconds */
                plan_traffic BIGINT, /* in bytes */
                plan_extra_traffic BIGINT, /* in bytes */
                FOREIGN KEY (username) REFERENCES users (username) ON DELETE CASCADE
            );
            """
        )

    @staticmethod
    def _validate_username[**P, R](method: Callable[P, R]) -> Callable[P, R]:
        """Validates the `username` positional parameter of the passed method."""

        @functools.wraps(method)
        def wrapper(self: Self, username: str, *args: P.args, **kwargs: P.kwargs) -> R:
            return method(self, self.validate_username(username), *args, **kwargs)

        return wrapper

    @staticmethod
    def _is_unlimited_time_plan(plan: Plan) -> bool:
        """Whether it is an unlimited time plan."""
        return plan["plan_start_date"] is None or plan["plan_duration"] is None

    @staticmethod
    def _is_unlimited_traffic_plan(plan: Plan) -> bool:
        """Whether it is an unlimited traffic plan."""
        return plan["plan_traffic"] is None

    @staticmethod
    def _is_plan_has_time(plan: Plan) -> bool:
        """Whether plan still has time left."""
        return UsersRepository._is_unlimited_time_plan(plan) or utils.current_time() < (
            # plan due date
            plan["plan_start_date"] + timedelta(seconds=plan["plan_duration"])
        )

    @staticmethod
    def _is_plan_has_traffic(plan: Plan) -> bool:
        """Whether plan still has unconsumed traffic."""
        return (
            UsersRepository._is_unlimited_traffic_plan(plan)
            or plan["plan_traffic_usage"] < plan["plan_traffic"]
            or plan["plan_extra_traffic_usage"] < plan["plan_extra_traffic"]
        )

    def _is_exist(self, username: str) -> bool:
        """Whether the user is exist in the database."""
        return bool(
            self._connection.execute(
                "SELECT EXISTS(SELECT 1 FROM users WHERE username = ?) AS exist",
                (username,),
            ).fetchone()["exist"]
        )

    @staticmethod
    def validate_username(username: str) -> str:
        """Returns the lowercased version of the passed value after the validation.

        The minimum allowed length is 1 character.
        The maximum allowed length is 64 characters.

        Raises:
            ``errors.InvalidUsernameError``:
                When the username contains illegal characters or length.
        """
        if (
            not USERNAME_MIN_LENGTH <= len(username) <= USERNAME_MAX_LENGTH
        ) or not username_pattern.match(username):
            raise errors.InvalidUsernameError(username)
        return username.lower()

    def validate_credentials(self, credentials: Credentials) -> bool:
        """Whether the user credentials is valid and exist in the database."""
        return bool(
            self._connection.execute(
                """
                SELECT EXISTS (
                    SELECT 1 FROM users WHERE username = ? AND uuid = ?
                ) AS exist
                """,
                (self.validate_username(credentials["username"]), credentials["uuid"]),
            ).fetchone()["exist"]
        )

    @_validate_username
    def is_exist(self, username: str) -> bool:
        """
        Checks whether the user is exist in the
        database after validating the username.
        """
        return self._is_exist(username)

    @_validate_username
    @BaseRepository.auto_commit
    def add_user(self, username: str) -> Credentials:
        """Adds the user to the database.

        Returns:
            The credentials of created user that can be used
            to connect to the services.

        Raises:
            ``errors.UserExistError``:
                When the specified user already exists.
            ``errors.UsersCapacityError``:
                When cannot create the user due to user capacity limit.
                This limit can be configured with `max_users`
                property in the configuration file.
            ``errors.ActiveUsersCapacityError``:
                When cannot create the user due to capacity limit
                of the maximum users that have an active plan is reached.
                This limit can be configured with `max_active_users`
                property in the configuration file.
            ``errors.UUIDOverlapError``:
                When cannot create the user due to overlapped UUIDs.
                It's very unlikely this exception ever rises on collisions.
        """
        if self.has_no_capacity():
            raise errors.UsersCapacityError()
        elif self.has_no_active_capacity():
            raise errors.ActiveUsersCapacityError()

        for retry in range(3):
            uuid = str(uuid4())
            try:
                self._connection.execute(
                    """
                    INSERT INTO users (username, uuid, user_creation_date)
                    VALUES (?, ?, ?)
                    """,
                    (username, uuid, utils.current_time()),
                )
            except sqlite3.IntegrityError as error:
                if error.sqlite_errorcode == errors.SQLITE_CONSTRAINT_PRIMARYKEY:
                    raise errors.UserExistError(username)
                elif error.sqlite_errorcode == errors.SQLITE_CONSTRAINT_UNIQUE:
                    if retry < 2:
                        continue
                    raise errors.UUIDOverlapError()
                raise

            self._logger.debug(f"User '{username}' is added in database")
            return {"username": username, "uuid": uuid}

    @_validate_username
    @BaseRepository.auto_commit
    def delete_user(self, username: str) -> None:
        """Deletes the user from the database.

        Raises:
            ``errors.UserNotExistError``:
                When the specified user does not exist.
        """
        if not self._is_exist(username):
            raise errors.UserNotExistError(username)

        self._connection.execute("DELETE FROM users WHERE username = ?", (username,))
        self._logger.debug(f"User '{username}' is deleted from the database")

    @_validate_username
    def get_credentials(self, username: str) -> Credentials:
        """Returns the user's credentials.

        Raises:
            ``errors.UserNotExistError``:
                When the specified user does not exist.
        """
        credentials = self._connection.execute(
            "SELECT username, uuid FROM users WHERE username = ?", (username,)
        ).fetchone()

        if not credentials:
            raise errors.UserNotExistError(username)

        return dict(credentials)

    def get_username_by_uuid(self, uuid: str) -> str | None:
        """Returns the username matching the given `uuid`."""
        return self._connection.execute(
            "SELECT username FROM users WHERE uuid = ?", (uuid,)
        ).fetchone()

    @_validate_username
    def get_plan(self, username: str) -> Plan:
        """Returns the user's plan.

        Raises:
            ``errors.UserNotExistError``:
                When the specified user does not exist.
        """
        plan = self._connection.execute(
            """
            SELECT
                plan_start_date,
                plan_duration,
                plan_traffic,
                plan_traffic_usage,
                plan_extra_traffic,
                plan_extra_traffic_usage
            FROM
                users
            WHERE
                username = ?
            """,
            (username,),
        ).fetchone()

        if not plan:
            raise errors.UserNotExistError(username)

        return dict(plan)

    @_validate_username
    @BaseRepository.auto_commit
    def set_plan(
        self,
        username: str,
        *,
        id: int | None = None,
        start_date: datetime | str | int | float | None = None,
        duration: timedelta | int | None = None,
        traffic: int | None = None,
        preserve_traffic_usage: bool | None = None,
        callback: Callable | None = None,
    ) -> None:
        """Updates the user's plan in the database.

        Args:
            `id`:
                The identifier related to this plan update that would be
                stored in the database plan history table.
            `start_date`:
                The plan start date in ISO 8601 format if provided value is `str`
                or UNIX timestamp if provided value is a number.
                If omitted, no time restriction will be applied.
                `ValueError` will be raised if the `duration` parameter is not
                specified.
            `duration`:
                The plan duration in seconds.
                `ValueError` will be raised if value is not a positive integer
                or the `start_date` parameter is not specified.
            `traffic`:
                The plan traffic limit in bytes.
                If omitted, no traffic restriction will be applied.
                `ValueError` will be raised if value is not a positive integer.
            `preserve_traffic_usage`:
                If `True` provided, recorded traffic usage will not reset
                and the value from the previous plan will be preserved.
            `callback`:
                The callback function to perform additional queries during the
                same database transaction which is responsible for updating the
                user's plan.

        Raises:
            ``errors.UserNotExistError``:
                When the specified user does not exist.
        """
        if start_date is not None:
            start_date = utils.convert_date(start_date)
            if duration is None:
                raise ValueError("The 'duration' parameter must be specified")
        elif duration is not None:
            raise ValueError("The 'start_date' parameter must be specified")

        if type(duration) is timedelta:
            duration = int(duration.total_seconds())  # ignoring milliseconds
        if type(duration) is int and duration <= 0:
            raise ValueError("The 'duration' parameter should be greater than zero")

        if traffic is not None:
            if traffic <= 0:
                raise ValueError("The 'traffic' parameter should be greater than zero")
            preserve_traffic_usage = None if preserve_traffic_usage else 0
        else:
            preserve_traffic_usage = 0

        if not self._is_exist(username):
            raise errors.UserNotExistError(username)

        values = (start_date, duration, traffic, preserve_traffic_usage, username)
        self._connection.execute(
            """
            UPDATE
                users
            SET
                plan_start_date = ?,
                plan_duration = ?,
                plan_traffic = ?,
                plan_traffic_usage = IFNULL(?, plan_traffic_usage),
                /* flatting the remaining traffic and ignoring the negative values */
                plan_extra_traffic =
                    MAX(plan_extra_traffic - plan_extra_traffic_usage, 0),
                plan_extra_traffic_usage = 0
            WHERE
                username = ?
            """,
            values,
        )

        self._connection.execute(
            """
            INSERT INTO history (
                id,
                date,
                action,
                username,
                plan_start_date,
                plan_duration,
                plan_traffic
            )
            VALUES
                (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                id,
                utils.current_time(),
                PlanUpdateAction.UPDATE_PLAN,
                username,
                *values[:-2],
            ),
        )

        if callback:
            callback()

        self._logger.debug(
            "Plan is updated for user '{}' {}with '{}' time and '{}' traffic".format(
                username,
                f"starting from '{start_date.isoformat()}' " if start_date else "",
                utils.convert_time(duration) if duration else "unlimited",
                utils.convert_size(traffic) if traffic is not None else "unlimited",
            )
        )

    @_validate_username
    @BaseRepository.auto_commit
    def set_plan_extra_traffic(
        self,
        username: str,
        *,
        id: int | None = None,
        extra_traffic: int | None = None,
    ) -> None:
        """Updates the user's plan extra traffic limit in the database.

        Args:
            `id`:
                The identifier related to this plan update that would be
                stored in the database plan history table.
            `extra_traffic`:
                The plan extra traffic limit in bytes.
                If user's plan traffic limit is reached, this value will
                be consumed instead for managing the user's traffic usage.
                `ValueError` will be raised if value is not a positive integer.

        Raises:
            ``errors.UserNotExistError``:
                When the specified user does not exist.
            ``errors.NoTrafficLimitError``:
                When user's plan has no traffic limit.
        """
        if append := extra_traffic is not None:
            if extra_traffic <= 0:
                raise ValueError(
                    "The 'extra_traffic' parameter should be greater than zero"
                )
            elif self._is_unlimited_traffic_plan(self.get_plan(username)):
                raise errors.NoTrafficLimitError(username)

        if not self._is_exist(username):
            raise errors.UserNotExistError(username)

        self._connection.execute(
            """
            UPDATE
                users
            SET
                /* flatting the remaining traffic and ignoring the negative values */
                plan_extra_traffic =
                    MAX(IFNULL(plan_extra_traffic + ? - plan_extra_traffic_usage, 0), 0),
                plan_extra_traffic_usage = 0
            WHERE
                username = ?
            """,
            (extra_traffic, username),
        )

        self._connection.execute(
            """
            INSERT INTO history (
                id,
                date,
                action,
                username,
                plan_extra_traffic
            )
            VALUES
                (?, ?, ?, ?, ?)
            """,
            (
                id,
                utils.current_time(),
                PlanUpdateAction.UPDATE_PLAN_EXTRA_TRAFFIC,
                username,
                extra_traffic,
            ),
        )

        self._logger.debug(
            "{} plan extra traffic for user '{}'".format(
                f"Appended '{utils.convert_size(extra_traffic)}'"
                if append
                else "Reset the",
                username,
            )
        )

    @_validate_username
    def get_reserved_plan(self, username: str) -> ReservedPlan | None:
        """Returns the user's reserved plan if the user has one.

        Raises:
            ``errors.UserNotExistError``:
                When the specified user does not exist.
        """
        if not self._is_exist(username):
            raise errors.UserNotExistError(username)

        reserved_plan = self._connection.execute(
            """
            SELECT
                plan_reserved_date,
                plan_duration,
                plan_traffic
            FROM
                reserved_plans
            WHERE
                username = ?
            """,
            (username,),
        ).fetchone()

        return dict(reserved_plan) if reserved_plan else None

    @_validate_username
    @BaseRepository.auto_commit
    def set_reserved_plan(
        self,
        username: str,
        *,
        id: int | None = None,
        duration: timedelta | int | None = None,
        traffic: int | None = None,
    ) -> None:
        """Creates or updates the user's reserved plan in the database.

        Args:
            `id`:
                The identifier related to this plan update that would be
                stored in the database plan history table.
            `duration`:
                The reserved plan duration in seconds.
                If omitted, no time restriction will be applied.
                `ValueError` will be raised if value is not a positive integer.
            `traffic`:
                The reserved plan traffic limit in bytes.
                If omitted, no traffic restriction will be applied.
                `ValueError` will be raised if value is not a positive integer.

        Raises:
            ``errors.UserNotExistError``:
                When the specified user does not exist.
            ``errors.NoActivePlanError``:
                When the specified user does not have an active plan.
        """
        if type(duration) is timedelta:
            duration = int(duration.total_seconds())  # ignoring milliseconds
        if type(duration) is int and duration <= 0:
            raise ValueError("The 'duration' parameter should be greater than zero")

        if traffic is not None and traffic <= 0:
            raise ValueError("The 'traffic' parameter should be greater than zero")

        if not self.has_active_plan(username):
            raise errors.NoActivePlanError(username)

        try:
            self._connection.execute(
                """
                INSERT INTO reserved_plans (
                    username,
                    plan_reserved_date,
                    plan_duration,
                    plan_traffic
                )
                VALUES
                    (?, ?, ?, ?)
                ON CONFLICT
                    (username)
                DO UPDATE SET
                    plan_reserved_date = ?,
                    plan_duration = ?,
                    plan_traffic = ?
                """,
                (
                    username,
                    *((utils.current_time(), duration, traffic) * 2),
                ),
            )
        except sqlite3.IntegrityError as error:
            if error.sqlite_errorcode == errors.SQLITE_CONSTRAINT_FOREIGNKEY:
                raise errors.UserNotExistError(username)
            raise

        self._connection.execute(
            """
            INSERT INTO history (
                id,
                date,
                action,
                username,
                plan_duration,
                plan_traffic
            )
            VALUES
                (?, ?, ?, ?, ?, ?)
            """,
            (
                id,
                utils.current_time(),
                PlanUpdateAction.UPDATE_RESERVED_PLAN,
                username,
                duration,
                traffic,
            ),
        )

        self._logger.info(
            "Reserved plan is updated for user '{}' with '{}' time and '{}' traffic".format(
                username,
                utils.convert_time(duration) if duration else "unlimited",
                utils.convert_size(traffic) if traffic is not None else "unlimited",
            )
        )

    @_validate_username
    @BaseRepository.auto_commit
    def unset_reserved_plan(self, username: str) -> None:
        """Removes the user's reserved plan from the database.

        Raises:
            ``errors.UserNotExistError``:
                When the specified user does not exist.
        """
        if not self._is_exist(username):
            raise errors.UserNotExistError(username)

        if self._connection.execute(
            "DELETE FROM reserved_plans WHERE username = ? RETURNING *", (username,)
        ).fetchone():
            self._logger.info(f"Reserved plan is removed for user '{username}'")

    @_validate_username
    @BaseRepository.auto_commit
    def activate_reserved_plan(self, username: str) -> bool:
        """Replaces the user's current plan with the reserved one if the user has any.

        Returns:
            Whether the reserved plan is replaced with the user's current plan.
        """
        if reserved_plan := self.get_reserved_plan(username):
            duration = reserved_plan["plan_duration"]
            self.set_plan(
                username,
                start_date=utils.current_time() if duration is not None else None,
                duration=duration,
                traffic=reserved_plan["plan_traffic"],
                callback=functools.partial(self.unset_reserved_plan, username),
            )

            self._logger.info(f"Reserved plan is activated for user '{username}'")
            return True

        return False

    @_validate_username
    def get_plan_history(
        self, username: str, *, id: int | None = None
    ) -> list[PlanHistory]:
        """Returns the user's plan history.

        Args:
            `id`: The plan identifier.

        Raises:
            ``errors.UserNotExistError``:
                When the specified user does not exist.
        """
        if not self._is_exist(username):
            raise errors.UserNotExistError(username)

        id_condition = ""
        values = (username,)
        if id is not None:
            id_condition = " AND id = ?"
            values = (username, id)

        return [
            dict(record)
            for record in self._connection.execute(
                f"SELECT * FROM history WHERE username = ?{id_condition}", values
            ).fetchall()
        ]

    def has_active_plan(self, username: str, *, plan: Plan | None = None) -> bool:
        """
        Whether the user has an active plan.
        A plan is considered active when still has time and traffic.
        """
        plan = plan or self.get_plan(username)
        return self._is_plan_has_time(plan) and self._is_plan_has_traffic(plan)

    def has_active_plan_time(self, username: str, *, plan: Plan | None = None) -> bool:
        """Whether the user has a plan with remained time."""
        return self._is_plan_has_time(plan or self.get_plan(username))

    def has_active_plan_traffic(
        self, username: str, *, plan: Plan | None = None
    ) -> bool:
        """Whether the user has a plan with remained traffic."""
        return self._is_plan_has_traffic(plan or self.get_plan(username))

    def has_unlimited_time_plan(
        self, username: str, *, plan: Plan | None = None
    ) -> bool:
        """Whether the user has an unlimited time plan."""
        return self._is_unlimited_time_plan(plan or self.get_plan(username))

    def has_unlimited_traffic_plan(
        self, username: str, *, plan: Plan | None = None
    ) -> bool:
        """Whether the user has an unlimited traffic plan."""
        return self._is_unlimited_traffic_plan(plan or self.get_plan(username))

    def has_no_capacity(self) -> bool:
        """Whether the count of all the users is bigger than the capacity limit."""
        max_users = config["core"]["max_users"]
        return max_users > 0 and self.get_capacity() >= max_users

    def has_no_active_capacity(self) -> bool:
        """
        Whether the count of all the users that have
        an active plan is bigger than the capacity limit.
        """
        max_active_users = config["core"]["max_active_users"]
        return max_active_users > 0 and self.get_active_capacity() >= max_active_users

    @_validate_username
    def get_total_traffic(self, username: str) -> Traffic:
        """Returns the user's total traffic consumption in bytes.

        Raises:
            ``errors.UserNotExistError``:
                When the specified user does not exist.
        """
        traffic = self._connection.execute(
            "SELECT total_upload, total_download FROM users WHERE username = ?",
            (username,),
        ).fetchone()

        if not traffic:
            raise errors.UserNotExistError(username)

        return {
            "uplink": traffic["total_upload"],
            "downlink": traffic["total_download"],
        }

    @BaseRepository.auto_commit
    def update_traffic(self, username: str, upload: int, download: int) -> Plan:
        """Updates the user's traffic usage and returns the resulting plan.

        Raises:
            ``errors.UserNotExistError``:
                When the specified user does not exist.
        """
        plan = self.get_plan(username)
        session_traffic_usage = upload + download
        if session_traffic_usage <= 0:
            return plan

        added_traffic_usage = added_extra_traffic_usage = 0
        if plan["plan_traffic"] is not None:
            plan_traffic = plan["plan_traffic"]
            previous_traffic_usage = plan["plan_traffic_usage"]
            added_traffic_usage = session_traffic_usage
            plan["plan_traffic_usage"] += added_traffic_usage
            if plan["plan_extra_traffic"] and plan["plan_traffic_usage"] > plan_traffic:
                added_traffic_usage = plan_traffic - previous_traffic_usage
                added_extra_traffic_usage = session_traffic_usage - added_traffic_usage
                plan["plan_traffic_usage"] = plan_traffic
                plan["plan_extra_traffic_usage"] += added_extra_traffic_usage

        self._connection.execute(
            """
                UPDATE
                    users
                SET
                    user_latest_activity_date = ?,
                    plan_traffic_usage = plan_traffic_usage + ?,
                    plan_extra_traffic_usage = plan_extra_traffic_usage + ?,
                    total_upload = total_upload + ?,
                    total_download = total_download + ?
                WHERE
                    username = ?
                """,
            (
                utils.current_time(),
                added_traffic_usage,
                added_extra_traffic_usage,
                upload,
                download,
                username,
            ),
        )

        return plan

    @_validate_username
    @BaseRepository.auto_commit
    def reset_total_traffic(self, username: str) -> None:
        """Resets the user's total traffic consumption.

        Raises:
            ``errors.UserNotExistError``:
                When the specified user does not exist.
        """
        if not self._is_exist(username):
            raise errors.UserNotExistError(username)

        self._connection.execute(
            """
            UPDATE
                users
            SET
                total_upload = 0,
                total_download = 0
            WHERE
                username = ?
            """,
            (username,),
        )

        self._logger.info(f"The total consumed traffic is reset for user '{username}'")

    @_validate_username
    def get_latest_activity(self, username: str) -> datetime | None:
        """Returns the user's latest activity date.

        The latest activity date indicates when the user transmitted data.

        Raises:
            ``errors.UserNotExistError``:
                When the specified user does not exist.
        """
        activity = self._connection.execute(
            "SELECT user_latest_activity_date FROM users WHERE username = ?",
            (username,),
        ).fetchone()

        if not activity:
            raise errors.UserNotExistError(username)

        if activity_date := activity["user_latest_activity_date"]:
            return activity_date

    def get_latest_activities(
        self, from_date: datetime | str | int | float | None = None
    ) -> dict[str, datetime]:
        """Returns all the users latest activity date.

        The latest activity date indicates when the user transmitted data.

        Args:
            `from_date`:
                The date range filter in ISO 8601 format if provided value
                is `str` or UNIX timestamp if provided value is a number.
                If specified, only the activity dates beyond the specified
                date will be included.
        """
        return dict(
            sorted(
                {
                    user["username"]: activity_date
                    for user in self._connection.execute(
                        """
                        SELECT
                            username,
                            user_latest_activity_date
                        FROM
                            users
                        WHERE
                            STRFTIME('%s', user_latest_activity_date) >= STRFTIME('%s', ?)
                        """,
                        (
                            utils.convert_date(from_date)
                            if from_date is not None
                            else 0,
                        ),
                    ).fetchall()
                    if (activity_date := user["user_latest_activity_date"])
                }.items(),
                key=lambda date: date[1],
                reverse=True,
            )
        )

    def generate_list(self) -> None:
        """
        Generates and stores credentials of all the
        users that have an active plan on the disk.

        The services should read this list and generate
        the users on the boot time.
        """
        last_generate = temp_path.joinpath("last-generate")
        last_generate.write_text("")
        stream = StringIO()

        try:
            for row in self._connection.execute(
                """
                SELECT
                    username,
                    uuid,
                    plan_start_date,
                    plan_duration,
                    plan_traffic,
                    plan_traffic_usage,
                    plan_extra_traffic,
                    plan_extra_traffic_usage
                FROM users
                """
            ).fetchall():
                username = row["username"]
                if self.has_active_plan(username, plan=row):
                    # ``activate_reserved_plan()`` method must not be called in here
                    stream.write(f"{username} {row['uuid']}\n")

            stream.seek(0)
            with open(temp_path.joinpath("users"), "w") as file:
                copyfileobj(stream, file)

            last_generate.write_text(str(int(time.time())))
            self._logger.debug(
                f"The users list is {'re' if self._is_list_generated else ''}generated"
            )
        finally:
            stream.close()
            UsersRepository._is_list_generated = True

    def get_usernames(self) -> list[str]:
        """Returns all usernames."""
        return [
            user["username"]
            for user in self._connection.execute(
                "SELECT username FROM users"
            ).fetchall()
        ]

    def get_capacity(self) -> int:
        """Returns the count of all users."""
        return self._connection.execute(
            "SELECT COUNT(*) AS count FROM users"
        ).fetchone()["count"]

    def get_active_capacity(self) -> int:
        """The count of all the users that have an active plan."""
        return sum(
            self.has_active_plan(row["username"], plan=row)
            for row in self._connection.execute(
                """
                SELECT
                    username,
                    plan_start_date,
                    plan_duration,
                    plan_traffic,
                    plan_traffic_usage,
                    plan_extra_traffic,
                    plan_extra_traffic_usage
                FROM users
                """
            ).fetchall()
        )
