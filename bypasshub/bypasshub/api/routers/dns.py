from types import NoneType
from http import HTTPStatus

from fastapi import APIRouter, Request

from ..types import HTTPSerializedError
from ...errors import AlreadyRunningError
from ...core.errors import CloudflareDNSError

router = APIRouter(prefix="/dns")

cloudflare_error_responses = {
    HTTPStatus.CONFLICT: {
        "model": HTTPSerializedError,
        "content": {
            "application/json": {
                "examples": {
                    "Cloudflare DNS setup is already running": {
                        "value": {
                            "details": [
                                AlreadyRunningError(
                                    "The Cloudflare DNS setup is already running"
                                ).serialize()
                            ]
                        }
                    }
                }
            }
        },
    },
    HTTPStatus.INTERNAL_SERVER_ERROR: {
        "model": HTTPSerializedError,
        "content": {
            "application/json": {
                "examples": {
                    "Cloudflare DNS setup failed": {
                        "value": {
                            "details": [
                                CloudflareDNSError("Connection failed").serialize()
                            ]
                        }
                    }
                }
            }
        },
    },
}


@router.post(
    "/cloudflare/set",
    tags=["dns"],
    summary="Sets the configured DNS records on Cloudflare",
    responses=cloudflare_error_responses,
)
async def set_cloudflare(request: Request) -> NoneType:
    if task := request.app.state.cloudflare_dns.setup():
        await task


@router.post(
    "/cloudflare/remove",
    tags=["dns"],
    summary="Removes previously managed DNS records from Cloudflare",
    responses=cloudflare_error_responses,
)
async def remove_cloudflare(request: Request) -> NoneType:
    if task := request.app.state.cloudflare_dns.setup(cleanup=True):
        await task
