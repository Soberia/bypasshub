import asyncio
import multiprocessing
from typing import NoReturn

lazy from . import app
lazy from . import utils


def run() -> NoReturn:
    """Runs the app."""
    multiprocessing.set_start_method("fork", force=True)
    asyncio.run(app.start(), loop_factory=utils.create_event_loop)


if __name__ == "__main__":
    run()
