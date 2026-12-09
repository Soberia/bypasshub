from threading import Lock
from datetime import datetime
from typing import TypedDict, Literal, TYPE_CHECKING

from . import constants

if TYPE_CHECKING:
    from .services.xray import Xray
    from .services.openconnect import OpenConnect

type Service = Xray | OpenConnect


class _ConfigCoreEnvironments(TypedDict):
    enable_vless_tcp: bool
    enable_vless_xhttp: bool
    enable_hysteria: bool
    enable_masque: bool
    enable_ocserv: bool
    enable_xray_subscription: bool
    enable_cloudflare_dns: bool
    enable_ipv6: bool
    domain: str
    vless_tcp_sni: str
    vless_xhttp_sni: str
    hysteria_sni: str
    masque_sni: str
    ocserv_sni: str
    public_ipv4: str
    xray_ipv6: str
    ocserv_ipv6: str
    tls_port: int
    quic_port: int
    cloudflare_api_token: str


class ConfigCore(_ConfigCoreEnvironments):
    manage_xray: bool
    manage_ocserv: bool
    max_users: int
    max_active_users: int
    service_timeout: float
    monitor_interval: float
    monitor_passive_steps: int
    monitor_zombies: bool
    xray_api_socket_path: str
    xray_internal_socket_path: str
    occtl_broker_socket_path: str


class _PlanConstraint(TypedDict):
    plan_duration: int | None
    plan_traffic: int | None


class _PlanBase(_PlanConstraint):
    plan_start_date: datetime | None
    plan_extra_traffic: int


class Plan(_PlanBase):
    plan_traffic_usage: int
    plan_extra_traffic_usage: int


class Credentials(TypedDict):
    username: str
    uuid: str


class User(Credentials, Plan):
    user_creation_date: datetime | None
    user_latest_activity_date: datetime | None
    total_upload: int
    total_download: int


class ReservedPlan(_PlanConstraint):
    plan_reserved_date: datetime | None


class UserReservedPlan(ReservedPlan):
    username: str


class PlanHistory(_PlanBase):
    id: int | None
    date: datetime
    action: constants.PlanUpdateAction
    username: str
    plan_extra_traffic: int | None


class Traffic(TypedDict):
    uplink: int
    downlink: int


class _ManagerUserState(TypedDict):
    lock: Lock
    synced: bool
    has_active_plan: bool
    services: dict[
        Literal[constants.XrayService.NAME, constants.OpenConnectService.NAME],
        constants.ServiceState,
    ]


class ManagerState(TypedDict):
    reasons: dict[str, constants.ManagerReason]
    users: dict[str, _ManagerUserState]
