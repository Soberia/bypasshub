import logging
import argparse
from typing import Any
from contextlib import suppress, asynccontextmanager
from collections.abc import Sequence, AsyncGenerator

lazy import orjson
lazy from click import style

from . import __version__
from .core import errors
from .utils import gather
from .log import LogManager
from .errors import UnexpectedError
lazy from .database import Database
lazy from .core.manager import Manager
lazy from .core.dns import CloudflareDNS
lazy from .core.database import UsersRepository
lazy from .core.services.xray import Xray

logger = logging.getLogger(__name__)


class UsernameAction(argparse.Action):
    """Custom action which only stores the unique values."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        setattr(namespace, self.dest, set(values))


class DateAction(argparse.Action):
    """Custom action which converts the value to the integer if possible."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        with suppress(ValueError):
            values = int(values)

        setattr(namespace, self.dest, values)


class ArgumentParser(argparse.ArgumentParser):
    """Custom argument parser which capitalizes the output message."""

    class _ArgumentGroup(argparse._ArgumentGroup):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            self.title = self.title and self.title.title()

    class _HelpFormatter(argparse.RawDescriptionHelpFormatter):
        def _format_usage(self, *args, **kwargs) -> str:
            return super()._format_usage(*args, **kwargs).replace("usage:", "Usage:", 1)

        def _format_action(self, action: argparse.Action) -> str:
            parts = super()._format_action(action)
            if action.nargs == argparse.PARSER:
                parts = "\n".join(parts.split("\n")[1:])
            return parts

        def _format_action_invocation(self, action: argparse.Action) -> str:
            action.help = action.help and (action.help[0].upper() + action.help[1:])
            formatted = super()._format_action_invocation(action)

            # Only keeping the last `metavar`
            if action.option_strings and action.nargs != 0:
                formatted = formatted.replace(
                    f" {
                        self._format_args(
                            action, self._get_default_metavar_for_optional(action)
                        )
                    }",
                    "",
                    len(action.option_strings) - 1,
                )

            return formatted

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs, formatter_class=self._HelpFormatter)

    def add_argument_group(self, *args, **kwargs) -> _ArgumentGroup:
        group = self._ArgumentGroup(self, *args, **kwargs)
        self._action_groups.append(group)
        return group


class CLI:
    """The command line interface.

    Returns:
        Whether any command is executed.
    """

    def __init__(self) -> None:
        self._log_manager = LogManager()

    def __await__(self) -> bool:
        return self._run().__await__()

    def _setup_parser(self) -> None:
        """Sets up the argument parser and its subparsers."""
        self._parser = parser = ArgumentParser(
            prog=__package__,
            epilog="Run '%(prog)s COMMAND --help' for more information on a command",
        )

        parser.add_argument(
            "-v", "--version", action="version", version=f"%(prog)s {__version__}"
        )
        parser.add_argument(
            "--debug", "--verbose", action="store_true", help="Show more log"
        )

        subparser = parser.add_subparsers(
            title="commands", dest="command", metavar="[command]"
        )
        user = subparser.add_parser("user", help="Manage the users")
        plan = subparser.add_parser("plan", help="Update the user's plan")
        reserved_plan = subparser.add_parser(
            "reserved-plan", help="Update the user's reserved plan"
        )
        info = subparser.add_parser("info", help="Get the users' info")
        dns = subparser.add_parser("dns", help="Manage DNS records")
        database = subparser.add_parser("database", help="Manage the database")

        user.set_defaults(handler=self._handle_user)
        plan.set_defaults(handler=self._handle_plan)
        reserved_plan.set_defaults(handler=self._handle_reserved_plan)
        info.set_defaults(handler=self._handle_info)
        dns.set_defaults(handler=self._handle_dns)
        database.set_defaults(handler=self._handle_database)

        single_username_arguments = {"help": "The user's username"}
        username_arguments = {
            "action": UsernameAction,
            "nargs": "+",
            "help": "The user's username. Multiple usernames could be specified",
        }

        # user
        user_commands = user.add_subparsers(
            title="commands", dest="user_action", metavar="command", required=True
        )
        user_add = user_commands.add_parser("add", help="Add users")
        user_delete = user_commands.add_parser("delete", help="Delete users")
        user_reset_total_traffic = user_commands.add_parser(
            "reset-total-traffic", help="Reset the user's total traffic consumption"
        )
        for item in (user_add, user_delete):
            item.add_argument(
                "--force",
                action="store_true",
                help=(
                    "Ignore failures to reflect the changes to the services "
                    "and perform the action anyway"
                ),
            )

        # plan
        plan.add_argument(
            "-s",
            "--start-date",
            action=DateAction,
            metavar="<DATE|TIMESTAMP>",
            help=(
                "The plan start date in ISO 8601 format or UNIX timestamp. "
                "If not specified, no time restriction will be applied"
            ),
        )
        plan.add_argument(
            "-d",
            "--duration",
            type=int,
            metavar="<SECONDS>",
            help="The plan duration in seconds",
        )
        plan.add_argument(
            "-t",
            "--traffic",
            type=int,
            metavar="<BYTES>",
            help=(
                "The plan traffic limit in bytes. "
                "If not specified, no traffic restriction will be applied"
            ),
        )
        plan.add_argument(
            "-e",
            "--extra-traffic",
            type=int,
            metavar="<BYTES>",
            help=(
                "The plan extra traffic limit in bytes. "
                "If user's plan traffic limit is reached, this value will be consumed "
                "instead for managing the user's traffic usage"
            ),
        )
        plan.add_argument(
            "--reset-extra-traffic",
            default=None,
            action="store_true",
            help="Reset the extra traffic limit",
        )
        plan.add_argument(
            "--preserve-traffic",
            default=None,
            action="store_true",
            help="Do not reset the recorded traffic usage from the previous plan",
        )

        # reserved plan
        reserved_plan_commands = reserved_plan.add_subparsers(
            title="commands",
            dest="reserved_plan_action",
            metavar="command",
            required=True,
        )
        reserved_plan_set = reserved_plan_commands.add_parser(
            "set", help="Set the user's reserved plan"
        )
        reserved_plan_set.add_argument(
            "-d",
            "--duration",
            type=int,
            metavar="<SECONDS>",
            help=(
                "The reserved plan duration in seconds. "
                "If not specified, no time restriction will be applied"
            ),
        )
        reserved_plan_set.add_argument(
            "-t",
            "--traffic",
            type=int,
            metavar="<BYTES>",
            help=(
                "The reserved plan traffic limit in bytes. "
                "If not specified, no traffic restriction will be applied"
            ),
        )
        reserved_plan_remove = reserved_plan_commands.add_parser(
            "remove", help="Remove the reserved plan"
        )

        # info
        info_commands = info.add_subparsers(
            title="commands", dest="info_action", metavar="command", required=True
        )
        info_commands.add_parser("users", help="Show all the users")
        info_commands.add_parser("capacity", help="Show count of all the users")
        info_commands.add_parser(
            "active-capacity",
            help="Show count of all the users that have an active plan",
        )
        info_credentials = info_commands.add_parser(
            "credentials", help="Show the user's credentials"
        )
        info_plan = info_commands.add_parser("plan", help="Show the user's plan")
        info_reserved_plan = info_commands.add_parser(
            "reserved-plan", help="Show the user's reserved plan"
        )
        info_plan_history = info_commands.add_parser(
            "plan-history", help="Show the user's plan history"
        )
        info_plan_history.add_argument("username", **single_username_arguments)
        info_plan_history.add_argument(
            "id",
            nargs="?",
            help=(
                "The plan history record ID. "
                "If not specified, all the records are shown"
            ),
        )
        info_total_traffic = info_commands.add_parser(
            "total-traffic",
            help="Show the user's total traffic consumption in bytes",
        )
        info_latest_activity = info_commands.add_parser(
            "latest-activity", help="Show the user's latest activity date"
        )
        info_latest_activities = info_commands.add_parser(
            "latest-activities",
            help="Show the latest activity date of all the users",
        )
        info_latest_activities.add_argument(
            "date",
            action=DateAction,
            metavar="<DATE|TIMESTAMP>",
            nargs="?",
            default="",
            help=(
                "The date range in ISO 8601 format or UNIX timestamp. "
                "If specified, only the activity dates beyond the specified date "
                "will be included"
            ),
        )
        info_is_exist = info_commands.add_parser(
            "is-exist", help="Show whether the user exists in the database"
        )
        info_has_active_plan = info_commands.add_parser(
            "has-active-plan",
            help=(
                "Show whether the user has an active plan. "
                "A plan is considered active when still has time and traffic"
            ),
        )
        info_has_active_plan_time = info_commands.add_parser(
            "has-active-plan-time",
            help="Show whether the user has a plan with remained time",
        )
        info_has_active_plan_traffic = info_commands.add_parser(
            "has-active-plan-traffic",
            help="Show whether the user has a plan with remained traffic",
        )
        info_has_unlimited_time = info_commands.add_parser(
            "has-unlimited-time",
            help="Show whether the user has an unrestricted time plan",
        )
        info_has_unlimited_traffic = info_commands.add_parser(
            "has-unlimited-traffic",
            help="Show whether the user has an unrestricted traffic plan",
        )
        info_commands.add_parser(
            "has-no-capacity",
            help=(
                "Show whether the count of all the users "
                "is bigger than the capacity limit"
            ),
        )
        info_commands.add_parser(
            "has-no-active-capacity",
            help=(
                "Show whether the count of all the users that have "
                "an active plan is bigger than the capacity limit"
            ),
        )
        info_subscription = info_commands.add_parser(
            "subscription", help="Generates 'Xray-core' subscriptions for the user"
        )
        info_subscription.add_argument(
            "--json",
            default=None,
            action="store_true",
            help=(
                "Provide the JSON configuration instead of share URLs. "
                "Share URLs can't represent every protocol"
            ),
        )
        info_subscription_link = info_commands.add_parser(
            "subscription-link",
            help="Generates 'Xray-core' subscription link for the user",
        )
        info_subscription_link.add_argument(
            "--json",
            default=None,
            action="store_true",
            help=(
                "Provide the JSON configuration through the "
                "subscription link instead of share URLs"
            ),
        )

        for item in (
            user_add,
            user_delete,
            user_reset_total_traffic,
            plan,
            reserved_plan_set,
            reserved_plan_remove,
        ):
            item.add_argument("username", **username_arguments)
        for item in (
            info_credentials,
            info_plan,
            info_reserved_plan,
            info_total_traffic,
            info_latest_activity,
            info_is_exist,
            info_has_active_plan,
            info_has_active_plan_time,
            info_has_active_plan_traffic,
            info_has_unlimited_time,
            info_has_unlimited_traffic,
            info_subscription,
            info_subscription_link,
        ):
            item.add_argument("username", **single_username_arguments)

        # dns
        dns_commands = dns.add_subparsers(
            title="commands", dest="dns_action", metavar="command", required=True
        )
        cloudflare_dns = dns_commands.add_parser(
            "cloudflare", help="Manage DNS records on Cloudflare"
        )
        cloudflare_dns_commands = cloudflare_dns.add_subparsers(
            title="commands",
            dest="cloudflare_dns_action",
            metavar="command",
            required=True,
        )
        cloudflare_dns_commands.add_parser(
            "set", help="Set the configured DNS records on Cloudflare"
        )
        cloudflare_dns_commands.add_parser(
            "remove", help="Remove previously managed DNS records from Cloudflare"
        )

        # database
        database_commands = database.add_subparsers(
            title="commands", dest="database_action", metavar="command", required=True
        )
        database_commands.add_parser(
            "sync", help="Manually synchronize the services with the database"
        )
        database_commands.add_parser(
            "dump", help="Dump the database as JSON to the STDOUT"
        )
        database_backup = database_commands.add_parser(
            "backup", help="Generate and store a database backup"
        )
        database_backup.add_argument(
            "suffix",
            metavar="<SUFFIX>",
            nargs="?",
            help="The backup suffix (default: %%timestamp%%)",
        )

    def _log(
        self,
        exception: Exception,
        *,
        traceback: bool | None = None,
        log_sync: bool | None = None,
    ) -> None:
        """Logs the exception and its causes to the logger."""
        for error in (
            exception.exceptions
            if isinstance(exception, ExceptionGroup)
            else (exception,)
        ):
            if log_sync or not isinstance(
                error,
                errors.SynchronizationError,  # already logged
            ):
                if isinstance(error, errors.StateSynchronizerTimeout):
                    error.message += f" (is '{__package__}' running?)"
                    traceback = False

                logger.exception(
                    str(error) if isinstance(error, errors.BaseError) else error,
                    exc_info=error if traceback else None,
                )

    @asynccontextmanager
    async def _manager(self) -> AsyncGenerator[Manager]:
        """Runs the manager in an async context and handles exceptions."""
        async with Manager(
            skip_retry=True, users_repository=UsersRepository(use_pool=False)
        ) as manager:
            try:
                yield manager
            except Exception as error:
                self._log(error, traceback=True)
                self._parser.exit(1)

    async def _handle_user(self) -> None:
        arguments = self._arguments
        async with self._manager() as manager:
            match arguments.user_action:
                case "add":
                    (credentials, exceptions) = await gather(
                        *[
                            manager.add_user(username, force=arguments.force)
                            for username in arguments.username
                        ]
                    )

                    for exception in exceptions:
                        if isinstance(exception, errors.SynchronizationError):
                            credentials.append(exception.payload)
                        self._log(exception)

                    if credentials:
                        print(
                            style(f"{'Users Credentials':-^42}", fg="cyan"),
                            "\n".join(
                                [
                                    f"{credential['username']}@{credential['uuid']}"
                                    for credential in credentials
                                ]
                            ),
                            sep="\n",
                        )
                case "delete":
                    for exception in (
                        await gather(
                            *[
                                manager.delete_user(username, force=arguments.force)
                                for username in arguments.username
                            ]
                        )
                    )[1]:
                        self._log(exception)
                case "reset-total-traffic":
                    for username in arguments.username:
                        manager.repository.reset_total_traffic(username)

    async def _handle_plan(self) -> None:
        arguments = self._arguments
        async with self._manager() as manager:
            for exception in (
                await gather(
                    *[
                        manager.update_plan(
                            username,
                            start_date=arguments.start_date,
                            duration=arguments.duration,
                            traffic=arguments.traffic,
                            extra_traffic=arguments.extra_traffic,
                            reset_extra_traffic=arguments.reset_extra_traffic,
                            preserve_traffic_usage=arguments.preserve_traffic,
                        )
                        for username in arguments.username
                    ]
                )
            )[1]:
                self._log(exception)

    async def _handle_reserved_plan(self) -> None:
        arguments = self._arguments
        async with self._manager() as manager:
            for username in arguments.username:
                try:
                    match arguments.reserved_plan_action:
                        case "set":
                            manager.repository.set_reserved_plan(
                                username,
                                duration=arguments.duration,
                                traffic=arguments.traffic,
                            )
                        case "remove":
                            manager.repository.unset_reserved_plan(username)
                except Exception as error:
                    self._log(error)

    async def _handle_info(self) -> None:
        arguments = self._arguments
        async with self._manager() as manager:
            repository = manager.repository
            match arguments.info_action:
                case "users":
                    print(*repository.get_usernames(), sep="\n")
                case "capacity":
                    print(repository.get_capacity())
                case "active-capacity":
                    print(repository.get_active_capacity())
                case "credentials":
                    credentials = repository.get_credentials(arguments.username)
                    print(f"{credentials['username']}@{credentials['uuid']}")
                case "plan":
                    print(
                        *[
                            (
                                f"{key.replace('plan_', '').replace('_', '-')}:"
                                f" {'-' if value is None else value}"
                            )
                            for key, value in repository.get_plan(
                                arguments.username
                            ).items()
                        ],
                        sep="\n",
                    )
                case "reserved-plan":
                    if reserved_plan := repository.get_reserved_plan(
                        arguments.username
                    ):
                        print(
                            *[
                                (
                                    f"{key.replace('plan_', '').replace('_', '-')}:"
                                    f" {'-' if value is None else value}"
                                )
                                for key, value in reserved_plan.items()
                            ],
                            sep="\n",
                        )
                case "plan-history":
                    separator = style(f"{'':-^42}", fg="cyan")
                    for record in (
                        history := repository.get_plan_history(
                            arguments.username, id=arguments.id
                        )
                    ):
                        print(
                            *[
                                (
                                    f"{key.replace('plan_', '').replace('_', '-')}:"
                                    f" {'-' if value is None else value}"
                                )
                                for key, value in record.items()
                            ],
                            sep="\n",
                        )
                        if record is not history[-1]:
                            print(separator)
                case "total-traffic":
                    print(
                        *[
                            f"{key}: {value}"
                            for key, value in repository.get_total_traffic(
                                arguments.username
                            ).items()
                        ],
                        sep="\n",
                    )
                case "latest-activity":
                    if latest_activity := repository.get_latest_activity(
                        arguments.username
                    ):
                        print(latest_activity)
                case "latest-activities":
                    if latest_activities := repository.get_latest_activities(
                        arguments.date or None
                    ):
                        print(
                            *[
                                f"{key}: {value}"
                                for key, value in latest_activities.items()
                            ],
                            sep="\n",
                        )
                case "is-exist":
                    print(repository.is_exist(arguments.username))
                case "has-active-plan":
                    print(repository.has_active_plan(arguments.username))
                case "has-active-plan-time":
                    print(repository.has_active_plan_time(arguments.username))
                case "has-active-plan-traffic":
                    print(repository.has_active_plan_traffic(arguments.username))
                case "has-unlimited-time":
                    print(repository.has_unlimited_time_plan(arguments.username))
                case "has-unlimited-traffic":
                    print(repository.has_unlimited_traffic_plan(arguments.username))
                case "has-no-capacity":
                    print(repository.has_no_capacity())
                case "has-no-active-capacity":
                    print(repository.has_no_active_capacity())
                case "subscription":
                    credentials = repository.get_credentials(arguments.username)
                    print(
                        orjson.dumps(
                            Xray.generate_subscription_json(**credentials)
                        ).decode()
                        if arguments.json
                        else Xray.generate_subscription_urls(credentials["uuid"])
                    )
                case "subscription-link":
                    print(
                        Xray.generate_subscription_link(
                            **repository.get_credentials(arguments.username),
                            json=arguments.json,
                        )
                    )

    async def _handle_dns(self) -> None:
        arguments = self._arguments
        match arguments.dns_action:
            case "cloudflare":
                try:
                    if task := CloudflareDNS(retry=False, force=True).setup(
                        cleanup=arguments.cloudflare_dns_action == "remove"
                    ):
                        await task
                except Exception as error:
                    self._log(error, traceback=isinstance(error, UnexpectedError))
                    self._parser.exit(1)

    async def _handle_database(self) -> None:
        arguments = self._arguments
        async with self._manager() as manager:
            match arguments.database_action:
                case "sync":
                    try:
                        if not manager.connected:
                            manager.connect()
                        print(
                            "Services are"
                            f" {'synced' if (await manager.sync()) else 'in sync'}"
                        )
                    except Exception as error:
                        self._log(error, log_sync=True)
                case "dump":
                    print(
                        orjson.dumps(
                            Database.dump(), option=orjson.OPT_INDENT_2
                        ).decode()
                    )
                case "backup":
                    suffix = arguments.suffix
                    Database.backup(suffix=suffix and f".{suffix}")
                    print("Database backup is located in: ./database/backup")

    async def _run(self) -> bool:
        self._setup_parser()
        self._arguments = self._parser.parse_args()
        if self._arguments.debug:
            self._log_manager.modify_console_logger(True)
            self._log_manager.modify_handler(
                "console", level=logging.DEBUG, traceback=True, console_timestamp=False
            )
        else:
            self._log_manager.modify_handler("console", console_timestamp=False)
            # Temporarily avoiding to store the traceback
            self._log_manager.modify_handler("storage", traceback=False)

        executed = False
        if handler := getattr(self._arguments, "handler", None):
            await handler()
            executed = True

        self._log_manager.modify_handler("console", console_timestamp=True)
        if not self._arguments.debug:
            self._log_manager.modify_handler("storage", traceback=True)

        return executed
