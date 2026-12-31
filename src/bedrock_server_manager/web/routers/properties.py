import logging

from fastapi import APIRouter, Depends, Security, status

from ...api import properties as properties_api
from ...context import AppContext
from ...models import (
    GetPacketLimitConfigRequest,
    GetPacketLimitConfigResponse,
    GetPropertiesRequest,
    GetPropertiesResponse,
    GetRawPropertiesRequest,
    GetRawPropertiesResponse,
    PacketLimitConfigPayload,
    PropertiesPayload,
    ReloadPacketLimitConfigRequest,
    ReloadPacketLimitConfigResponse,
    SetPacketLimitConfigRequest,
    SetPacketLimitConfigResponse,
    SetPropertiesRequest,
    SetPropertiesResponse,
)
from ..deps import get_app_context, validate_server_exists
from ..deps.auth import require_permissions
from ..schemas import UserResponse
from ..security.access_policy import Permission

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Server Properties"])


@router.post(
    "/server/{server_name}/properties/set",
    operation_id="set_properties",
    response_model=SetPropertiesResponse,
    status_code=status.HTTP_200_OK,
)
async def post_properties_set(
    payload: PropertiesPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PROPERTIES_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> SetPropertiesResponse:
    properties_data = payload.properties
    result = await properties_api.set_properties(
        request=SetPropertiesRequest(
            server_name=server_name, properties_to_update=properties_data
        ),
        app_context=app_context,
    )
    logger.info(
        "User '%s' updated %d server propert(y/ies) for server '%s'.",
        current_user.username,
        len(properties_data),
        server_name,
    )
    return result


@router.get(
    "/server/{server_name}/properties/get",
    operation_id="get_properties",
    response_model=GetPropertiesResponse,
)
async def get_properties(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PROPERTIES_READ]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> GetPropertiesResponse:
    return await properties_api.get_properties(
        request=GetPropertiesRequest(server_name=server_name),
        app_context=app_context,
    )


@router.get(
    "/server/{server_name}/properties/raw",
    operation_id="get_raw_properties",
    response_model=GetRawPropertiesResponse,
)
async def get_raw_properties(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PROPERTIES_READ]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> GetRawPropertiesResponse:
    """Return the raw document using the same access policy as structured properties."""
    return await properties_api.get_raw_properties(
        request=GetRawPropertiesRequest(server_name=server_name),
        app_context=app_context,
    )


@router.get(
    "/server/{server_name}/packet-limit-config",
    operation_id="get_packet_limit_config",
    response_model=GetPacketLimitConfigResponse,
)
async def get_packet_limit_config(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PROPERTIES_READ]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> GetPacketLimitConfigResponse:
    """Return parsed and raw ``packetlimitconfig.json`` for a server."""
    return await properties_api.get_packet_limit_config(
        request=GetPacketLimitConfigRequest(server_name=server_name),
        app_context=app_context,
    )


@router.put(
    "/server/{server_name}/packet-limit-config",
    operation_id="set_packet_limit_config",
    response_model=SetPacketLimitConfigResponse,
    status_code=status.HTTP_200_OK,
)
async def put_packet_limit_config(
    payload: PacketLimitConfigPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PROPERTIES_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> SetPacketLimitConfigResponse:
    """Validate and update ``packetlimitconfig.json`` for a server."""
    result = await properties_api.set_packet_limit_config(
        request=SetPacketLimitConfigRequest(
            server_name=server_name, config=payload.config
        ),
        app_context=app_context,
    )
    logger.info(
        "User '%s' updated packetlimitconfig.json for server '%s' (%d limit group(s)).",
        current_user.username,
        server_name,
        len(payload.config.limitGroups),
    )
    return result


@router.post(
    "/server/{server_name}/packet-limit-config/reload",
    operation_id="reload_packet_limit_config",
    response_model=ReloadPacketLimitConfigResponse,
    status_code=status.HTTP_200_OK,
)
async def post_reload_packet_limit_config(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PROPERTIES_MANAGE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> ReloadPacketLimitConfigResponse:
    """Hot-reload ``packetlimitconfig.json`` on a running Bedrock server."""
    result = await properties_api.reload_packet_limit_config(
        request=ReloadPacketLimitConfigRequest(server_name=server_name),
        app_context=app_context,
    )
    logger.info(
        "User '%s' requested reloadpacketlimitconfig for server '%s' (reloaded=%s).",
        current_user.username,
        server_name,
        result.reloaded,
    )
    return result
