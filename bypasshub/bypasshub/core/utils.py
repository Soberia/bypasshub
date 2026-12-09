import socket
from http import client

from ..config import config


class HTTPSConnection(client.HTTPSConnection):
    """
    HTTPS connection tunneled through an HTTP proxy on a
    unix socket to `Xray-core` for accessing the internet.

    Arguments:
        `port`: The port of the target host.
        `timeout`: The timeout for the connection.
    """

    def __init__(
        self, host: str, *, port: int | None = None, timeout: float | None = None
    ) -> None:
        super().__init__(host, timeout=timeout or config["main"]["request_timeout"])
        self.set_tunnel(self.host, port or 443)

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(config["core"]["xray_internal_socket_path"])
        self._tunnel()
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)
