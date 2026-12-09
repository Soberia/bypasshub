import os
import ipaddress
from pathlib import Path
from typing import TYPE_CHECKING

from .types import ConfigCore

if TYPE_CHECKING:
    from ..config import ConfigManager


class CoreConfig:
    """Trade configuration namespace."""

    def __init__(self, manager: ConfigManager) -> None:
        self._manager = manager

    def _apply_env(self, config: ConfigCore) -> None:
        """Applies environment variables to the configuration."""
        environments = {
            variable.lower(): os.environ.get(variable)
            for variable in (
                "ENABLE_VLESS_TCP",
                "ENABLE_VLESS_XHTTP",
                "ENABLE_HYSTERIA",
                "ENABLE_MASQUE",
                "ENABLE_OCSERV",
                "ENABLE_XRAY_SUBSCRIPTION",
                "ENABLE_CLOUDFLARE_DNS",
                "ENABLE_IPV6",
                "DOMAIN",
                "VLESS_TCP_SNI",
                "VLESS_XHTTP_SNI",
                "HYSTERIA_SNI",
                "MASQUE_SNI",
                "OCSERV_SNI",
                "PUBLIC_IPV4",
                "XRAY_IPV6",
                "OCSERV_IPV6",
                "TLS_PORT",
                "QUIC_PORT",
            )
        }

        for key in environments:
            if key.startswith("enable_"):
                environments[key] = bool(environments[key])
            if key.endswith('_port'):
                environments[key] = int(environments[key])

        config["manage_ocserv"] = environments["enable_ocserv"]
        if not any(
            environments[f"enable_{service}"]
            for service in ("vless_tcp", "vless_xhttp", "hysteria", "masque")
        ):
            config["manage_xray"] = False

        try:
            str(ipaddress.IPv4Address(environments["public_ipv4"]))
        except ipaddress.AddressValueError:
            raise SystemExit("'public_ipv4' must be a valid IPv4 address")
        if environments["enable_ipv6"]:
            for ipv6 in ("xray_ipv6", "ocserv_ipv6"):
                try:
                    str(ipaddress.IPv6Address(environments[ipv6]))
                except ipaddress.AddressValueError:
                    raise SystemExit(f"'{ipv6}' must be a valid IPv6 address")

        cloudflare_api_token_path = Path("/run/secrets/cloudflare_api_token")
        if cloudflare_api_token_path.is_file() and (
            cloudflare_api_token := cloudflare_api_token_path.read_text()
        ):
            config["cloudflare_api_token"] = cloudflare_api_token
        else:
            config["cloudflare_api_token"] = ""

        config |= environments

    def _validate(self, config: ConfigCore) -> None:
        """Validates and normalizes trade configuration values.

        Raises:
            `SystemExit`: If validation fails with invalid values.
        """
        self._apply_env(config)
        for key in ("service_timeout", "monitor_interval", "monitor_passive_steps"):
            if config[key] <= 0:
                raise SystemExit(f"'{key}' must be a positive number in config file")

        if config["enable_cloudflare_dns"] and not config["cloudflare_api_token"]:
            raise SystemExit(
                "'cloudflare_api_token' must be set when 'enable_cloudflare_dns' "
                "is enabled"
            )

    @property
    def config(self) -> ConfigCore:
        """The trade configuration."""
        return self._manager._config["core"]
