"""FastAPI router for BSM Marketplace sources, catalog, and installations."""

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Security, status

from ...context import AppContext
from ...error import UserInputError
from ...filesystem.operations import FileSizeLimitError
from ...marketplace.models import ItemKind
from ...models import (
    ActionResponse,
    MarketplaceCatalogResponse,
    MarketplaceInstallPayload,
    MarketplaceInstallResponse,
    MarketplaceSourceCreatePayload,
    MarketplaceSourceResponse,
    MarketplaceSourcesListResponse,
    MarketplaceSourceUpdatePayload,
    MarketplaceUpgradePayload,
)
from ..deps import get_app_context
from ..deps.auth import require_context_permission, require_permissions
from ..schemas import UserResponse
from ..security.access_metadata import describe_access
from ..security.access_policy import Permission

logger = logging.getLogger(__name__)

router = APIRouter(
    tags=["BSM Marketplace"],
)

MARKETPLACE_ITEM_PERMISSIONS: dict[ItemKind, Permission] = {
    "plugin": Permission.PLUGINS_MANAGE,
    "theme": Permission.THEMES_MANAGE,
}

MARKETPLACE_ITEM_ACCESS = [
    {
        "condition": "kind=plugin",
        "schemes": ["OAuth2PasswordBearer", "APIKeyCookie", "IntegrationToken"],
        "permissions": [Permission.PLUGINS_MANAGE],
    },
    {
        "condition": "kind=theme",
        "schemes": ["OAuth2PasswordBearer", "APIKeyCookie", "IntegrationToken"],
        "permissions": [Permission.THEMES_MANAGE],
    },
]


async def _require_any_marketplace_manage(request: Request, user: UserResponse) -> None:
    """Require at least plugin or theme management permission before probing an unspecified kind."""
    for perm in (Permission.PLUGINS_MANAGE, Permission.THEMES_MANAGE):
        try:
            await require_context_permission(request, user, perm)
            return
        except HTTPException as exc:
            if exc.status_code != status.HTTP_403_FORBIDDEN:
                raise
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Permission denied: requires plugin or theme management permission.",
    )


@router.get(
    "/api/marketplace/sources",
    operation_id="list_marketplace_sources",
    response_model=MarketplaceSourcesListResponse,
)
async def get_marketplace_sources(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.MARKETPLACE_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceSourcesListResponse:
    """List all configured BSM Marketplace sources."""
    del current_user
    sources = await app_context.marketplace.list_sources()
    return MarketplaceSourcesListResponse.model_validate(
        {"status": "success", "sources": sources}
    )


@router.post(
    "/api/marketplace/sources",
    operation_id="create_marketplace_source",
    response_model=MarketplaceSourceResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_create_marketplace_source(
    payload: MarketplaceSourceCreatePayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.MARKETPLACE_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceSourceResponse:
    """Create a new local, GitHub, or HTTP catalog BSM Marketplace source."""
    try:
        source = await app_context.marketplace.create_source(
            name=payload.name,
            source_type=payload.source_type,
            mode=payload.mode,
            location=payload.location,
            ref=payload.ref,
            enabled=payload.enabled,
            allow_insecure=payload.allow_insecure,
            token=payload.token,
            sync_immediately=payload.sync_immediately,
        )
    except FileSizeLimitError as error:
        raise HTTPException(status_code=413, detail=str(error)) from error
    logger.info(
        "User '%s' created %s marketplace source '%s'.",
        current_user.username,
        payload.source_type,
        payload.name,
    )
    return MarketplaceSourceResponse.model_validate(
        {
            "status": "success",
            "source": source,
            "message": f"BSM Marketplace source '{source['name']}' created.",
        }
    )


@router.post(
    "/api/marketplace/sources/sync",
    operation_id="sync_all_marketplace_sources",
    response_model=MarketplaceSourcesListResponse,
)
async def post_sync_all_marketplace_sources(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.MARKETPLACE_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceSourcesListResponse:
    """Force-refresh all enabled BSM Marketplace sources."""
    sources = await app_context.marketplace.sync_all_sources(force=True)
    logger.info("User '%s' synced all marketplace sources.", current_user.username)
    return MarketplaceSourcesListResponse.model_validate(
        {
            "status": "success",
            "sources": sources,
            "message": "BSM Marketplace sources synced.",
        }
    )


@router.patch(
    "/api/marketplace/sources/{source_id}",
    operation_id="update_marketplace_source",
    response_model=MarketplaceSourceResponse,
)
async def patch_update_marketplace_source(
    source_id: str,
    payload: MarketplaceSourceUpdatePayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.MARKETPLACE_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceSourceResponse:
    """Update an existing BSM Marketplace source configuration or credentials."""
    source = await app_context.marketplace.update_source(
        source_id,
        name=payload.name,
        mode=payload.mode,
        location=payload.location,
        ref=payload.ref,
        clear_ref=payload.clear_ref,
        enabled=payload.enabled,
        allow_insecure=payload.allow_insecure,
        token=payload.token,
        clear_token=payload.clear_token,
    )
    logger.info(
        "User '%s' updated marketplace source '%s'.", current_user.username, source_id
    )
    return MarketplaceSourceResponse.model_validate(
        {
            "status": "success",
            "source": source,
            "message": f"BSM Marketplace source '{source['name']}' updated.",
        }
    )


@router.delete(
    "/api/marketplace/sources/{source_id}",
    operation_id="delete_marketplace_source",
    response_model=ActionResponse,
)
async def delete_marketplace_source(
    source_id: str,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.MARKETPLACE_DELETE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ActionResponse:
    """Delete a configured BSM Marketplace source and its stored credentials."""
    await app_context.marketplace.delete_source(source_id)
    logger.info(
        "User '%s' deleted marketplace source '%s'.", current_user.username, source_id
    )
    return ActionResponse(
        status="success", message=f"BSM Marketplace source '{source_id}' deleted."
    )


@router.post(
    "/api/marketplace/sources/{source_id}/sync",
    operation_id="sync_marketplace_source",
    response_model=MarketplaceSourceResponse,
)
async def post_sync_marketplace_source(
    source_id: str,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.MARKETPLACE_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceSourceResponse:
    """Force-refresh a single BSM Marketplace source catalog."""
    try:
        source = await app_context.marketplace.sync_source(source_id, force=True)
    except FileSizeLimitError as error:
        raise HTTPException(status_code=413, detail=str(error)) from error
    logger.info(
        "User '%s' synced marketplace source '%s'.", current_user.username, source_id
    )
    return MarketplaceSourceResponse.model_validate(
        {
            "status": "success",
            "source": source,
            "message": f"BSM Marketplace source '{source['name']}' synced.",
        }
    )


@router.get(
    "/api/marketplace/catalog",
    operation_id="get_marketplace_catalog",
    response_model=MarketplaceCatalogResponse,
)
async def get_marketplace_catalog(
    source_id: str | None = Query(
        default=None, description="Optional source ID to filter marketplace entries."
    ),
    search: str | None = Query(
        default=None,
        description="Optional text search across name, author, description, and tags.",
    ),
    kind: Literal["plugin", "theme"] | None = Query(
        default=None,
        description="Optional item kind filter ('plugin' or 'theme').",
    ),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.MARKETPLACE_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceCatalogResponse:
    """Return the aggregated BSM Marketplace catalog enriched with install/update status."""
    del current_user
    catalog = await app_context.marketplace.get_marketplace_catalog(
        source_id=source_id,
        search=search,
        kind=kind,
        allowed_kinds=frozenset(MARKETPLACE_ITEM_PERMISSIONS),
        refresh=False,
    )
    return MarketplaceCatalogResponse.model_validate({"status": "success", **catalog})


@router.post(
    "/api/marketplace/install",
    operation_id="install_marketplace_item",
    response_model=MarketplaceInstallResponse,
)
@describe_access(
    "custom",
    additional_checks=["marketplace-item-kind"],
    allowed_roles=["admin"],
    credential_alternatives=MARKETPLACE_ITEM_ACCESS,
)
async def post_install_marketplace_item(
    request: Request,
    payload: MarketplaceInstallPayload,
    current_user: UserResponse = Security(require_permissions, scopes=[]),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceInstallResponse:
    """Download, validate, and install an item from a configured BSM Marketplace source."""
    if payload.kind is None:
        await _require_any_marketplace_manage(request, current_user)

    async def _authorize(resolved_kind: ItemKind) -> None:
        permission = MARKETPLACE_ITEM_PERMISSIONS.get(resolved_kind)
        if permission is None:
            raise UserInputError(
                f"Unsupported marketplace item kind '{resolved_kind}'."
            )
        await require_context_permission(request, current_user, permission)

    try:
        result = await app_context.marketplace.install_from_source(
            payload.source_id,
            payload.plugin_id,
            kind=payload.kind,
            overwrite=payload.overwrite,
            force=payload.force,
            enable=payload.enable,
            authorize_kind=_authorize,
        )
    except FileSizeLimitError as error:
        raise HTTPException(
            status_code=413,
            detail=str(error),
        ) from error
    logger.info(
        "User '%s' installed %s '%s' v%s from source '%s'.",
        current_user.username,
        result.get("kind", "plugin"),
        result["plugin_name"],
        result["version"],
        result["source_name"],
    )
    return MarketplaceInstallResponse.model_validate(result)


@router.post(
    "/api/marketplace/{item_id}/upgrade",
    operation_id="upgrade_marketplace_item",
    response_model=MarketplaceInstallResponse,
)
@describe_access(
    "custom",
    additional_checks=["marketplace-item-kind"],
    allowed_roles=["admin"],
    credential_alternatives=MARKETPLACE_ITEM_ACCESS,
)
async def post_upgrade_marketplace_item(
    request: Request,
    item_id: str,
    payload: MarketplaceUpgradePayload | None = None,
    current_user: UserResponse = Security(require_permissions, scopes=[]),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceInstallResponse:
    """Upgrade a tracked BSM Marketplace item from its configured source."""
    force = payload.force if payload is not None else False
    kind = payload.kind if payload is not None else None
    if kind is None:
        await _require_any_marketplace_manage(request, current_user)

    async def _authorize(resolved_kind: ItemKind) -> None:
        permission = MARKETPLACE_ITEM_PERMISSIONS.get(resolved_kind)
        if permission is None:
            raise UserInputError(
                f"Unsupported marketplace item kind '{resolved_kind}'."
            )
        await require_context_permission(request, current_user, permission)

    try:
        result = await app_context.marketplace.upgrade_plugin(
            item_id, kind=kind, force=force, authorize_kind=_authorize
        )
    except FileSizeLimitError as error:
        raise HTTPException(
            status_code=413,
            detail=str(error),
        ) from error
    logger.info(
        "User '%s' upgraded %s '%s' to v%s from source '%s'.",
        current_user.username,
        result.get("kind", "plugin"),
        result["plugin_name"],
        result["version"],
        result["source_name"],
    )
    return MarketplaceInstallResponse.model_validate(result)
