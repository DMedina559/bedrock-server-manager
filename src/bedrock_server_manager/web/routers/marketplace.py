"""FastAPI router for BSM Marketplace sources, catalog, and installations."""

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Security, status

from ...context import AppContext
from ...core.files import FileSizeLimitError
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
from ..access_policy import Permission
from ..deps import get_app_context
from ..deps.auth import require_permissions
from ..schemas import UserResponse

logger = logging.getLogger(__name__)

router = APIRouter(
    tags=["BSM Marketplace"],
)


@router.get(
    "/api/marketplace/sources",
    operation_id="list_marketplace_sources",
    response_model=MarketplaceSourcesListResponse,
)
async def get_marketplace_sources(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLUGINS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceSourcesListResponse:
    """List all configured BSM Marketplace sources."""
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
        require_permissions, scopes=[Permission.PLUGINS_MANAGE]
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
    except FileExistsError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error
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
        require_permissions, scopes=[Permission.PLUGINS_MANAGE]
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
        require_permissions, scopes=[Permission.PLUGINS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceSourceResponse:
    """Update an existing BSM Marketplace source configuration or credentials."""
    try:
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
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    except FileExistsError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error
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
        require_permissions, scopes=[Permission.PLUGINS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> ActionResponse:
    """Delete a configured BSM Marketplace source and its stored credentials."""
    try:
        await app_context.marketplace.delete_source(source_id)
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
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
        require_permissions, scopes=[Permission.PLUGINS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceSourceResponse:
    """Force-refresh a single BSM Marketplace source catalog."""
    try:
        source = await app_context.marketplace.sync_source(source_id, force=True)
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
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
        require_permissions, scopes=[Permission.PLUGINS_READ]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceCatalogResponse:
    """Return the aggregated BSM Marketplace catalog enriched with install/update status."""
    catalog = await app_context.marketplace.get_marketplace_catalog(
        source_id=source_id,
        search=search,
        kind=kind,
        refresh=False,
    )
    return MarketplaceCatalogResponse.model_validate({"status": "success", **catalog})


@router.post(
    "/api/marketplace/install",
    operation_id="install_marketplace_item",
    response_model=MarketplaceInstallResponse,
)
async def post_install_marketplace_item(
    payload: MarketplaceInstallPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLUGINS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceInstallResponse:
    """Download, validate, and install an item from a configured BSM Marketplace source."""
    try:
        result = await app_context.marketplace.install_from_source(
            payload.source_id,
            payload.plugin_id,
            kind=payload.kind,
            overwrite=payload.overwrite,
            force=payload.force,
            enable=payload.enable,
        )
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
    except FileExistsError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error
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
async def post_upgrade_marketplace_item(
    item_id: str,
    payload: MarketplaceUpgradePayload | None = None,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.PLUGINS_MANAGE]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> MarketplaceInstallResponse:
    """Upgrade a tracked BSM Marketplace item from its configured source."""
    force = payload.force if payload is not None else False
    kind = payload.kind if payload is not None else None
    try:
        result = await app_context.marketplace.upgrade_plugin(
            item_id, kind=kind, force=force
        )
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(error),
        ) from error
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
