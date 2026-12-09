from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Query, Depends
from fastapi.responses import Response, JSONResponse, PlainTextResponse

from .user import user_not_exist_example
from ..utils import http_not_found
from ..types import HTTPSerializedError
from ..dependencies import get_manager, validate_username
from ...core import errors
from ...core.manager import Manager
from ...core.types import Credentials
from ...core.services.xray import Xray

type SubscriptionResponse = JSONResponse | PlainTextResponse

router = APIRouter(prefix="/subscription")
subscription_router = APIRouter()


def _subscription_response(
    username: str, uuid: str, json: bool
) -> SubscriptionResponse:
    if json:
        return JSONResponse(Xray.generate_subscription_json(username, uuid))
    return PlainTextResponse(Xray.generate_subscription_urls(uuid))


@subscription_router.get("/subscription", include_in_schema=False, response_model=None)
async def xray_subscription(
    manager: Annotated[Manager, Depends(get_manager)],
    *,
    username: Annotated[str, Query()],
    uuid: Annotated[str, Query()],
    json: Annotated[bool, Query()] = False,
) -> Response:
    try:
        if await manager.repository.execute(
            manager.repository.validate_credentials,
            Credentials(username=username, uuid=uuid),
        ):
            return _subscription_response(username, uuid, json)
    except errors.InvalidUsernameError:
        pass

    return await http_not_found()


@router.get(
    "",
    tags=["subscription"],
    summary="Generates 'Xray-core' subscriptions for the user",
    response_model=None,
    responses={
        HTTPStatus.OK: {
            "content": {
                "text/plain": {"schema": {"type": "string"}},
                "application/json": {
                    "schema": {
                        "type": "array",
                        "items": {"type": "object", "additionalProperties": True},
                    },
                },
            },
        },
        HTTPStatus.BAD_REQUEST: {
            "model": HTTPSerializedError,
            "content": {"application/json": {"examples": {**user_not_exist_example}}},
        },
    },
)
async def api_xray_subscription(
    manager: Annotated[Manager, Depends(get_manager)],
    *,
    username: Annotated[str, Depends(validate_username)],
    json: Annotated[
        bool,
        Query(
            description=(
                "Provide the JSON configuration instead of share URLs. "
                "Share URLs can't represent every protocol."
            )
        ),
    ] = False,
) -> SubscriptionResponse:
    return _subscription_response(
        **(
            await manager.repository.execute(
                manager.repository.get_credentials, username
            )
        ),
        json=json,
    )


@router.get(
    "/link",
    tags=["subscription"],
    summary="Generates 'Xray-core' subscription link for the user",
    responses={
        HTTPStatus.BAD_REQUEST: {
            "model": HTTPSerializedError,
            "content": {"application/json": {"examples": {**user_not_exist_example}}},
        },
    },
)
async def xray_subscription_link(
    manager: Annotated[Manager, Depends(get_manager)],
    *,
    username: Annotated[str, Depends(validate_username)],
    json: Annotated[
        bool,
        Query(
            description=(
                "Provide the JSON configuration through the "
                "subscription link instead of share URLs."
            ),
        ),
    ] = False,
) -> PlainTextResponse:
    return PlainTextResponse(
        Xray.generate_subscription_link(
            **(
                await manager.repository.execute(
                    manager.repository.get_credentials, username
                )
            ),
            json=json,
        )
    )
