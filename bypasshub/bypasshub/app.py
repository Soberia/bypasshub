import asyncio
import logging

from . import __version__
from . import utils
from .log import LogManager
from .cleanup import Cleanup
from .database import Database
from .config import ConfigManager
lazy from .cli import CLI
lazy from .api.app import API
lazy from .core.state import State
lazy from .core.monitor import Monitor
lazy from .core.dns import CloudflareDNS
lazy from .core.database import UsersRepository

logger = logging.getLogger(__name__)


async def start() -> None:
    """Starts the app.

    Raises:
        `RuntimeError`:
            When another instance of the app is running.
    """
    ConfigManager()
    LogManager()
    Cleanup()

    if await CLI():
        return

    if utils.is_duplicated_instance():
        raise RuntimeError(
            f"Only one instance of '{__package__}' should run at the same time"
        )

    logger.info(f"'{__package__}' v{__version__} is started")

    # The services are in a waiting state for list of the
    # users to be generated. Prioritizing the generation of
    # this list to speed up the starting time of the services.
    with UsersRepository(use_pool=False) as users:
        users.generate_list()

    State().run()
    utils.Process(
        daemon=True,
        name=f"{__package__}_api",
        target=lambda: asyncio.run(API().start(), loop_factory=utils.create_event_loop),
    ).start()

    await asyncio.wait(
        filter(
            None,
            (
                Database.start_backup(),
                Monitor().start(),
                CloudflareDNS(raise_errors=False).setup(),
            ),
        )
    )
