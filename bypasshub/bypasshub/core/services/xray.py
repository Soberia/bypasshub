import logging
import functools
from re import compile
from io import StringIO
from typing import Self
from pathlib import Path
from contextlib import suppress
from urllib.parse import quote
from collections.abc import Awaitable, Callable

import orjson
from grpc import aio, StatusCode
from google.protobuf.message import Message
from xray_rpc.common.protocol.user_pb2 import User
from xray_rpc.common.serial.typed_message_pb2 import TypedMessage
from xray_rpc.proxy.vless.account_pb2 import Account as VlessAccount
from xray_rpc.proxy.masque.config_pb2 import Account as MasqueAccount
from xray_rpc.proxy.hysteria.account.config_pb2 import Account as HysteriaAccount
from xray_rpc.app.stats.command.command_pb2 import QueryStatsRequest
from xray_rpc.app.stats.command.command_pb2_grpc import StatsServiceStub
from xray_rpc.app.proxyman.command.command_pb2_grpc import HandlerServiceStub
from xray_rpc.app.proxyman.command.command_pb2 import (
    AddUserOperation,
    AlterInboundRequest,
    RemoveUserOperation,
)

from .base import BaseService
from .. import errors
from ..types import Traffic
from ..constants import XrayService
from ...config import config

enable_cloudflare_dns = config["core"]["enable_cloudflare_dns"]
enable_vless_tcp = config["core"]["enable_vless_tcp"]
enable_vless_xhttp = config["core"]["enable_vless_xhttp"]
enable_hysteria = config["core"]["enable_hysteria"]
enable_masque = config["core"]["enable_masque"]
domain = config["core"]["domain"]
vless_tcp_sni = config["core"]["vless_tcp_sni"]
vless_xhttp_sni = config["core"]["vless_xhttp_sni"]
hysteria_sni = config["core"]["hysteria_sni"]
masque_sni = config["core"]["masque_sni"]
tls_port = config["core"]["tls_port"]
quic_port = config["core"]["quic_port"]
timeout = config["core"]["service_timeout"]
xray_api_socket_path = Path(config["core"]["xray_api_socket_path"])
subscription_path = Path(config["main"]["data_path"]) / "subscription"

substitute_pattern = compile(r"\$(?:\{(\w+)\}|(\w+))")
logger = logging.getLogger(__name__)


class Xray(BaseService):
    """
    The `Xray-core` proxy server service.

    NOTE:   The `Xray-core` uses `gRPC` for its API.
            The `gRPC` Python implementation requires the process not to be
            forked before establishing the connection. Therefore, this class
            must not be instantiated before forking the running process.
            See: https://github.com/grpc/grpc/tree/master/examples/python/multiprocessing

    Attributes:
        `timeout`:
            The time in seconds to wait for the communications to the
            service to be finished. After that, ``errors.XrayTimeoutError``
            will be raised.
            `ValueError` will be raised if value is not a positive number.
            The default value is equal to ``service_timeout`` property of the
            configuration file.
    """

    NAME = XrayService.NAME
    ALIAS = XrayService.ALIAS

    def __init__(self, timeout: float = timeout) -> None:
        self.timeout = timeout
        if self.timeout <= 0:
            raise ValueError("The 'timeout' parameter should be greater than zero")

        self._channel = aio.insecure_channel(f"unix:{xray_api_socket_path}")
        self._stats_stub = StatsServiceStub(self._channel)
        self._proxyman_stub = HandlerServiceStub(self._channel)

        self._inbounds: list[str] = []
        if enable_vless_tcp:
            self._inbounds.append("vless-tcp")
        if enable_vless_xhttp:
            self._inbounds.append("vless-xhttp")
        if enable_hysteria:
            self._inbounds.append("hysteria")
        if enable_masque:
            self._inbounds.append("masque")

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exception) -> None:
        await self.close()

    def _exception_handler[**P, R](
        method: Callable[P, Awaitable[R]],
    ) -> Callable[P, Awaitable[R]]:
        """Handles the common exceptions for the passed method."""

        @functools.wraps(method)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            try:
                return await method(*args, **kwargs)
            except aio.AioRpcError as error:
                if "already exists" in (details := error.details().lower()):
                    raise errors.UserExistError()
                elif "not found" in details:
                    raise errors.UserNotExistError()
                elif (
                    "no such file or directory" in details
                    or "connection refused" in details
                    or error.code() == StatusCode.DEADLINE_EXCEEDED
                ):
                    raise errors.XrayTimeoutError()
                raise

        return wrapper

    @staticmethod
    def _account(tag: str, uuid: str) -> Message:
        match tag:
            case "vless-tcp":
                return VlessAccount(id=uuid, flow="xtls-rprx-vision")
            case "vless-xhttp":
                return VlessAccount(id=uuid)
            case "hysteria":
                return HysteriaAccount(auth=uuid)
            case "masque":
                return MasqueAccount(password=uuid)

    @staticmethod
    def _typed_message(message: Message) -> TypedMessage:
        return TypedMessage(
            type=message.DESCRIPTOR.full_name, value=message.SerializeToString()
        )

    async def _alter(self, tag: str, operation: Message) -> None:
        await self._proxyman_stub.AlterInbound(
            AlterInboundRequest(tag=tag, operation=self._typed_message(operation)),
            timeout=self.timeout,
        )

    @staticmethod
    def _substitute(text: str, uuid: str, *, username: str | None = None) -> str:
        """Replaces `$NAME` / `${NAME}` with values for given string."""
        values = {
            "DOMAIN": domain,
            "VLESS_TCP_SNI": vless_tcp_sni,
            "VLESS_XHTTP_SNI": vless_xhttp_sni,
            "HYSTERIA_SNI": hysteria_sni,
            "MASQUE_SNI": masque_sni,
            "TLS_PORT": tls_port,
            "QUIC_PORT": quic_port,
            "UUID": uuid,
            "PASSWORD": uuid,
        }

        if username is not None:
            values["USERNAME"] = username

        return substitute_pattern.sub(
            lambda match: str(values.get((match[1] or match[2]).upper(), match[0])),
            text,
        )

    @_exception_handler
    async def add_user(self, username: str, uuid: str) -> None:
        added: list[str] = []
        email = f"{username}@{domain}"

        try:
            for tag in self._inbounds:
                await self._alter(
                    tag,
                    AddUserOperation(
                        user=User(
                            email=email,
                            account=self._typed_message(self._account(tag, uuid)),
                        )
                    ),
                )
                added.append(tag)
        except Exception:
            # Rolling back so the user isn't left in only some of the inbounds
            for tag in added:
                with suppress(aio.AioRpcError):
                    await self._alter(tag, RemoveUserOperation(email=email))
            raise

        logger.debug(f"User '{username}' is added")

    @_exception_handler
    async def delete_user(self, username: str) -> None:
        missing = 0
        for tag in self._inbounds:
            try:
                await self._alter(
                    tag, RemoveUserOperation(email=f"{username}@{domain}")
                )
            except aio.AioRpcError as error:
                if "not found" in error.details().lower():
                    missing += 1
                    continue
                raise

        if self._inbounds and missing == len(self._inbounds):
            raise errors.UserNotExistError()

        logger.debug(f"User '{username}' is deleted")

    @_exception_handler
    async def user_traffic_usage(self, username: str, reset: bool = True) -> Traffic:
        return {
            stat.name.split(">>>")[-1]: stat.value
            for stat in (
                await self._stats_stub.QueryStats(
                    QueryStatsRequest(
                        pattern=f"user>>>{username}@{domain}>>>traffic", reset=reset
                    ),
                    timeout=self.timeout,
                )
            ).stat
        }

    @_exception_handler
    async def users_traffic_usage(self, reset: bool = True) -> dict[str, Traffic]:
        stats = {}
        for stat in (
            await self._stats_stub.QueryStats(
                QueryStatsRequest(pattern="user", reset=reset), timeout=self.timeout
            )
        ).stat:
            sections = stat.name.split(">>>")
            username = sections[1].split("@")[0]
            try:
                stats[username][sections[-1]] = stat.value
            except KeyError:
                stats[username] = {sections[-1]: stat.value}

        return stats

    async def close(self) -> None:
        """Closes the connection to the service."""
        await self._channel.close(self.timeout)

    @staticmethod
    def generate_subscription_link(
        username: str, uuid: str, *, json: bool | None = None
    ) -> str:
        """Generates `Xray-core` subscription link for the user.

        Args:
            `json`: If `True`, the link returns the `Xray-core` JSON configurations.
        """
        return (
            f"https://{domain}:{tls_port}/subscription"
            f"?username={username}&uuid={uuid}{'&json=true' if json else ''}"
        )

    @staticmethod
    def generate_subscription_json(username: str, uuid: str) -> list[dict]:
        """Generates `Xray-core` JSON configuration for the user."""
        try:
            custom = orjson.loads(
                Xray._substitute(
                    (subscription_path / "subscription.json").read_text(
                        encoding="utf-8"
                    ),
                    uuid,
                    username=username,
                )
            )
        except FileNotFoundError, OSError, orjson.JSONDecodeError:
            custom = []
        if isinstance(custom, dict):
            custom = [custom]
        if isinstance(custom, list):
            custom = [item for item in custom if isinstance(item, dict)]

        outbounds: dict[str, dict] = {}
        if enable_vless_tcp:
            outbounds["VLESS-TCP"] = {
                "protocol": "vless",
                "settings": {
                    "address": vless_tcp_sni,
                    "port": tls_port,
                    "id": uuid,
                    "encryption": "none",
                    "flow": "xtls-rprx-vision",
                },
                "streamSettings": {"security": "tls", "method": "raw"},
            }

        if enable_vless_xhttp:
            outbounds["VLESS-XHTTP"] = {
                "protocol": "vless",
                "settings": {
                    "address": vless_xhttp_sni,
                    "port": tls_port,
                    "id": uuid,
                    "encryption": "none",
                },
                "streamSettings": {
                    "security": "tls",
                    "method": "xhttp",
                    "tlsSettings": {"serverName": vless_xhttp_sni},
                    "xhttpSettings": {"mode": "auto"},
                },
            }
            if enable_cloudflare_dns:
                outbounds["VLESS-XHTTP-ECH"] = {
                    **outbounds["VLESS-XHTTP"],
                    "streamSettings": {
                        **outbounds["VLESS-XHTTP"]["streamSettings"],
                        "tlsSettings": {
                            **outbounds["VLESS-XHTTP"]["streamSettings"]["tlsSettings"],
                            "echConfigList": "https://1.1.1.1/dns-query",
                        },
                    },
                }

        if enable_hysteria:
            outbounds["HYSTERIA"] = {
                "protocol": "hysteria",
                "settings": {
                    "version": 2,
                    "address": hysteria_sni,
                    "port": quic_port,
                },
                "streamSettings": {
                    "security": "tls",
                    "method": "hysteria",
                    "hysteriaSettings": {"version": 2, "auth": uuid},
                },
            }

        if enable_masque:
            outbounds["MASQUE-H2"] = {
                "protocol": "masque",
                "settings": {"address": masque_sni, "port": quic_port},
                "streamSettings": {
                    "security": "tls",
                    "method": "masque",
                    "tlsSettings": {"serverName": masque_sni, "alpn": ["h2"]},
                    "masqueSettings": {"user": f"{username}@{domain}", "pass": uuid},
                },
            }
            outbounds["MASQUE-H3"] = {
                **outbounds["MASQUE-H2"],
                "streamSettings": {
                    **outbounds["MASQUE-H2"]["streamSettings"],
                    "tlsSettings": {
                        **outbounds["MASQUE-H2"]["streamSettings"]["tlsSettings"],
                        "alpn": ["h3"],
                    },
                },
            }

        return [
            {
                "remarks": (remark := f"{domain}-{name}"),
                "outbounds": [{"tag": remark, **outbound}],
            }
            for name, outbound in outbounds.items()
        ] + custom

    @staticmethod
    def generate_subscription_urls(uuid: str) -> str:
        """Generates `Xray-core` share URLs for the user.

        Share URLs can't represent every protocol. `MASQUE` is not included,
        Use ``generate_subscription_json()`` for full protocol support.
        """
        shared = "encryption=none&security=tls"
        stream = StringIO()

        try:
            custom = Xray._substitute(
                (subscription_path / "subscription.txt").read_text(encoding="utf-8"),
                uuid,
            ).strip()
        except OSError:
            custom = ""

        try:
            if enable_vless_tcp:
                stream.write(
                    f"vless://{uuid}@{vless_tcp_sni}:{tls_port}?{shared}"
                    f"&type=tcp&flow=xtls-rprx-vision#{domain}-VLESS-TCP\n"
                )
            if enable_vless_xhttp:
                xhttp = (
                    f"vless://{uuid}@{vless_xhttp_sni}:{tls_port}?{shared}"
                    f"&sni={vless_xhttp_sni}&type=xhttp&mode=auto"
                )
                stream.write(f"{xhttp}#{domain}-VLESS-XHTTP\n")
                if enable_cloudflare_dns:
                    ech = quote("https://1.1.1.1/dns-query", safe="")
                    stream.write(f"{xhttp}&ech={ech}#{domain}-VLESS-XHTTP-ECH\n")
            if enable_hysteria:
                stream.write(
                    f"hysteria2://{uuid}@{hysteria_sni}:{quic_port}/"
                    f"?sni={hysteria_sni}#{domain}-HYSTERIA\n"
                )

            if custom:
                stream.write(f"{custom}")
            return stream.getvalue().rstrip("\n")

        finally:
            stream.close()
