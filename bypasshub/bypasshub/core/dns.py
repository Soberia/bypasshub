import asyncio
import logging
from enum import StrEnum
from typing import Final
from urllib import parse
from contextlib import suppress
from http import client, HTTPMethod

import orjson

from .utils import HTTPSConnection
from .errors import CloudflareDNSError
from .. import __package__ as package
from ..config import config
from ..cleanup import Cleanup
from ..errors import UnexpectedError, AlreadyRunningError

type Records = list[
    tuple[
        _RecordType,
        str,  # name
        str,  # content
        bool,  # proxied
    ]
]

RETRY_MIN_DELAY: Final[int] = 5
RETRY_MAX_DELAY: Final[int] = 300

logger = logging.getLogger(__name__)


class _RecordType(StrEnum):
    A = "A"
    AAAA = "AAAA"


class CloudflareDNS:
    """Manages the DNS records on Cloudflare.

    Args:
        `retry`:
            Whether to retry when the setup fails due to transient errors.

        `force`:
            Whether to perform the setup even when the Cloudflare DNS is
            disabled in the configuration.

        `raise_errors`:
            Whether the errors that stop the setup are raised from the task.
            Otherwise they are logged.
    """

    def __init__(
        self, *, retry: bool = True, force: bool = False, raise_errors: bool = True
    ) -> None:
        self.retry = retry
        self.force = force
        self.raise_errors = raise_errors

        self._task: asyncio.Task | None = None
        self._host = "api.cloudflare.com"
        self._domain = config["core"]["domain"].lower().rstrip(".")

    def _generate_records(self) -> Records:
        """Returns the list of DNS records to be created.

        Raises:
            ``CloudflareDNSError``:
                When a service hostname is not a subdomain of the domain.
        """
        enable_ipv6 = config["core"]["enable_ipv6"]
        xray_ipv6 = config["core"]["xray_ipv6"] if enable_ipv6 else None
        hosts = {
            self._domain: (xray_ipv6, True),
            f"www.{self._domain}": (xray_ipv6, True),
        }

        for enabled, sni, proxied in (
            ("enable_vless_tcp", "vless_tcp_sni", False),
            ("enable_vless_xhttp", "vless_xhttp_sni", True),
            ("enable_hysteria", "hysteria_sni", False),
            ("enable_masque", "masque_sni", False),
            ("enable_ocserv", "ocserv_sni", False),
        ):
            if config["core"][enabled]:
                host = config["core"][sni].strip().lower().rstrip(".")
                if host != self._domain and host.endswith(f".{self._domain}"):
                    hosts[host] = (
                        config["core"][
                            f"{'ocserv' if sni == 'ocserv_sni' else 'xray'}_ipv6"
                        ]
                        if enable_ipv6
                        else None,
                        proxied,
                    )

        records: Records = []
        for host, (ipv6, proxied) in hosts.items():
            records.append(
                (_RecordType.A, host, config["core"]["public_ipv4"], proxied)
            )
            if ipv6 is not None:
                records.append((_RecordType.AAAA, host, ipv6, proxied))

        return records

    def _send(
        self, method: HTTPMethod, path: str, body: dict | None
    ) -> tuple[int, str, bytes]:
        """Sends an HTTP request and returns the response."""
        with HTTPSConnection(self._host) as connection:
            connection.request(
                method,
                path,
                orjson.dumps(body) if body is not None else None,
                {
                    "Authorization": f"Bearer {config['core']['cloudflare_api_token']}",
                    "Content-Type": "application/json",
                },
            )

            response = connection.getresponse()
            return (
                response.status,
                response.getheader("Retry-After", ""),
                response.read(),
            )

    async def _request(
        self, method: HTTPMethod, path: str, body: dict | None = None
    ) -> dict | list:
        """Makes an API request and returns the result.

        Raises:
            ``CloudflareDNSError``:
                When the request fails. The `critical` key of
                its payload tells whether retrying is pointless.
        """
        try:
            status, retry_after, raw = await asyncio.to_thread(
                self._send, method, f"/client/v4{path}", body
            )
        except (client.HTTPException, OSError) as error:
            raise CloudflareDNSError("Connection failed") from error

        try:
            data = orjson.loads(raw)
        except orjson.JSONDecodeError:
            data = {}
        if not isinstance(data, dict):
            data = {}

        match status:
            case 400:
                reason = "the request was rejected"
            case 401 | 403:
                reason = (
                    "the API token is invalid or lacks the 'Zone:DNS:Edit' permission"
                )
            case 429:
                reason = "the API rate limit is exceeded"
            case _ if not 200 <= status < 300 or data.get("success") is not True:
                reason = "the request failed"
            case _:
                return data["result"]

        error = next(iter(data.get("errors") or ()), None)
        raise CloudflareDNSError(
            f"Request failed with HTTP {status}, {reason}"
            + (
                f" (code {error.get('code')}: {error.get('message')})"
                if isinstance(error, dict)
                else ""
            ),
            payload={
                "critical": status in (400, 401, 403),
                "retry_after": (
                    float(retry_after)
                    if status == 429 and retry_after.isdigit()
                    else None
                ),
            },
        )

    async def _synchronize(
        self, zone_id: int, records: Records, *, cleanup: bool | None = None
    ) -> bool:
        """Makes the DNS records on Cloudflare match the given records.

        Returns:
            Whether any change was made.
        """
        comment = f"managed by {package}"
        path = f"/zones/{zone_id}/dns_records"
        hosts = {record[1] for record in records}

        deletes: list[dict[str, str]] = []
        missing = set() if cleanup else set(records)
        for record in await self._request(HTTPMethod.GET, f"{path}?per_page=5000"):
            if record["type"] in (_RecordType.A, _RecordType.AAAA) and (
                record.get("comment") == comment
                or (not cleanup and record["name"] in hosts)
            ):
                key = (
                    record["type"],
                    record["name"],
                    record["content"],
                    record["proxied"],
                )
                if key in missing:
                    missing.remove(key)
                else:
                    deletes.append({"id": record["id"]})

        posts = [
            {
                "type": type.value,
                "name": name,
                "content": content,
                "proxied": proxied,
                "ttl": 1,
                "comment": comment,
            }
            for type, name, content, proxied in missing
        ]

        if deletes or posts:
            await self._request(
                HTTPMethod.POST,
                f"{path}/batch",
                {k: v for k, v in (("deletes", deletes), ("posts", posts)) if v},
            )
            return True

        return False

    async def _run(self, *, cleanup: bool | None = None) -> None:
        """Runs the DNS setup procedure.

        Raises:
            ``CloudflareDNSError``:
                When the setup fails and retrying is pointless.
        """
        records = self._generate_records()
        if not records and not cleanup:
            logger.info("No DNS record found to setup on Cloudflare")
            return

        zone_id: str | None = None
        delay = RETRY_MIN_DELAY
        while True:
            try:
                if zone_id is None:
                    zones = await self._request(
                        HTTPMethod.GET,
                        f"/zones?{parse.urlencode({'name': self._domain})}",
                    )
                    if not zones:
                        raise CloudflareDNSError(
                            f"No Cloudflare zone found for domain '{self._domain}'",
                            payload={"critical": True},
                        )
                    zone_id = zones[0]["id"]

                changed = await self._synchronize(zone_id, records, cleanup=cleanup)
            except asyncio.CancelledError:
                logger.debug("Cloudflare DNS setup task is cancelled")
                return
            except Exception as error:
                if isinstance(error, CloudflareDNSError):
                    stop = (
                        error.payload["critical"]
                        or not self.retry
                        or delay == RETRY_MAX_DELAY
                    )
                else:
                    error = UnexpectedError(
                        "Unexpected error happened while setting up "
                        "Cloudflare DNS records",
                        cause=error,
                    )
                    stop = True

                if stop:
                    if self.raise_errors:
                        raise error
                    logger.critical(
                        str(error),
                        exc_info=error if isinstance(error, UnexpectedError) else None,
                    )
                    return

                wait = max(delay, error.payload.get("retry_after") or 0)
                delay = min(delay * 2, RETRY_MAX_DELAY)
                logger.error(
                    "Cloudflare DNS setup failed",
                    extra={"context": {"retry_after": wait, "error": error}},
                )
                await asyncio.sleep(wait)
            else:
                logger.info(
                    "Cloudflare DNS records is {}".format(
                        "updated" if changed else "already up-to-date"
                    )
                )
                return

    def setup(self, *, cleanup: bool | None = None) -> asyncio.Task | None:
        """Starts setting up the DNS records in the background.

        Args:
            `cleanup`:
                Deletes every record that was previously added and adds no record.

        Returns:
            The related AsyncIO task that can be awaited on, or `None` when
            the Cloudflare DNS is disabled.

        Raises:
            ``AlreadyRunningError``:
                When the task is already running.

            ``CloudflareDNSError``:
                When the API token is not configured.
        """
        if self.force or config["core"]["enable_cloudflare_dns"]:
            if self._task is not None and not self._task.done():
                raise AlreadyRunningError("The Cloudflare DNS setup is already running")
            if not config["core"]["cloudflare_api_token"]:
                raise CloudflareDNSError(
                    "The API token is not configured"
                ) from ValueError("'cloudflare_api_token' must be set")

            Cleanup.add(self.cancel)
            self._task = asyncio.create_task(
                self._run(cleanup=cleanup), name="cloudflare_dns_setup"
            )
            return self._task

    async def cancel(self) -> None:
        """Cancels the DNS setup task if it is still running."""
        if (task := self._task) is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

            self._task = None
