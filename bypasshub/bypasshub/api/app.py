import logging
from pathlib import Path
from http import HTTPStatus
from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator

from fastapi import FastAPI, Request, Depends
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import HTTPException, RequestValidationError
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.middleware import Middleware
from fastapi.middleware.gzip import GZipMiddleware
from starlette.exceptions import HTTPException as DefaultHTTPException
from granian.constants import Interfaces
from granian.server.embed import Server
from granian.utils.proxies import wrap_asgi_with_proxy_headers

from .utils import http_not_found
from .types import HTTPSerializedError
from .middlewares import AuthenticationMiddleware
from .routers import user, info, database, subscription, dns
from .. import __version__, __homepage__
from ..config import config
from ..log import LogManager
from ..cleanup import Cleanup
from ..errors import BaseError, UnexpectedError
from ..core.manager import Manager
from ..core.dns import CloudflareDNS

enable_api = config["api"]["enable"]
enable_xray_subscription = config["core"]["enable_xray_subscription"]
logger = logging.getLogger(__name__)


class API:
    """The API server.

    Raises:
        `RuntimeError`:
            When trying to create multiple instances of this class.
    """

    __initiated = False

    def __init__(self) -> None:
        if API.__initiated:
            raise RuntimeError("The API server is already initiated")
        else:
            API.__initiated = True

        self._started = False
        self._server: Server | None = None

        model = {"model": HTTPSerializedError}
        self.app = FastAPI(
            openapi_url=None,
            lifespan=self._lifespan,
            exception_handlers={
                RequestValidationError: self._not_found_handler,
                DefaultHTTPException: self._not_found_handler,
                Exception: self._not_found_handler,
            },
        )
        self.app_api = FastAPI(
            version=__version__,
            title="BypassHub API",
            contact={"url": __homepage__},
            license_info={
                "name": "MIT License",
                "url": f"{__homepage__}/blob/main/LICENSE",
            },
            docs_url="/",
            redoc_url=None,
            openapi_url="/openapi.json" if config["api"]["ui"] else None,
            swagger_ui_oauth2_redirect_url=None,
            swagger_ui_parameters={
                "filter": True,
                "tryItOutEnabled": True,
                "displayRequestDuration": True,
            },
            exception_handlers={Exception: self._api_exception_handler},
            middleware=[
                Middleware(GZipMiddleware, minimum_size=512, compresslevel=3),
                Middleware(AuthenticationMiddleware),
            ],
            dependencies=[Depends(AuthenticationMiddleware.schema)],
            responses={
                HTTPStatus.BAD_REQUEST: model,
                HTTPStatus.INTERNAL_SERVER_ERROR: model,
            },
        )

    @staticmethod
    async def _not_found_handler(*args) -> PlainTextResponse:
        return await http_not_found()

    @staticmethod
    async def _api_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        if not isinstance(exc, BaseError):
            exc = UnexpectedError(cause=exc)

        return await http_exception_handler(
            request, HTTPException(exc.http_code, exc.serialize())
        )

    @asynccontextmanager
    async def _lifespan(self, app: FastAPI) -> AsyncGenerator[None, None]:
        logger.info("The worker process is started")
        app.state.manager = self.app_api.state.manager = Manager()
        app.state.cloudflare_dns = self.app_api.state.cloudflare_dns = CloudflareDNS(
            retry=False, force=True
        )

        yield

        await app.state.manager.close()
        logger.info("The worker process is stopped")

    async def start(self) -> None:
        """Starts the server process if it is not already running."""
        if not self._started and (enable_api or enable_xray_subscription):
            self._started = True

            if enable_xray_subscription:
                self.app.include_router(subscription.subscription_router)
            if enable_api:
                base_root = config["api"]["base_root"].rstrip("/")
                self.app.mount(base_root, self.app_api, "api")
                self.app.add_route(
                    base_root,
                    lambda request: RedirectResponse(
                        f"{base_root}/?{request.url.query}"
                        if request.url.query
                        else f"{base_root}/"
                    ),
                    methods=["GET", "HEAD"],
                    include_in_schema=False,
                )
                for router in (user, info, dns, database, subscription):
                    self.app_api.include_router(router.router)

            static_path = Path(config["main"]["data_path"]) / "static"
            self.app.mount(
                "/",
                name="static",
                app=StaticFiles(
                    html=True,
                    directory=static_path
                    if (static_path / "index.html").is_file()
                    else Path(__file__).parent.parent / "static",
                ),
            )

            socket_path = Path(config["main"]["temp_path"]) / "granian.sock"
            socket_path.unlink(missing_ok=True)
            Cleanup().add(self.stop)

            # TODO: Remove the `Server: granian` response header
            # when Granian supports it, to avoid fingerprinting.
            # See https://github.com/emmett-framework/granian/issues/594
            self._server = Server(
                wrap_asgi_with_proxy_headers(self.app, trusted_hosts="*"),
                uds=socket_path,
                interface=Interfaces.ASGI,
                log_dictconfig=LogManager().config,
                log_access_format="%(addr)s %(status)d %(protocol)s %(method)s %(path)s %(dt_ms).3f",
                log_enabled=True,
                log_access=True,
                runtime_threads=1,
                backlog=2048,
            )
            self._server.uds_permissions = 0o666
            self._server.workers_kill_timeout = config["api"]["graceful_timeout"]

            await self._server.serve()

    def stop(self) -> None:
        """Stops the server process if it is running."""
        if self._started:
            self._started = False
            if (server := self._server) is not None:
                self._server = None
                server.stop()
                logger.info("The API server is stopped")
