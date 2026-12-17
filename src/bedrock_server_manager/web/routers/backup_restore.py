"""FastAPI router for server backup, restore, and pruning operations."""

import logging

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Security,
    UploadFile,
    status,
)
from fastapi.responses import Response, StreamingResponse

from ...api import backup_restore as backup_restore_api
from ...backups import transfer as backup_transfer
from ...context import AppContext
from ...models import (
    BackupHealthResponse,
    BackupKeyInfo,
    BackupKeysInfo,
    CleanupBackupDestinationRequest,
    CreateSnapshotRequest,
    DeleteSnapshotRequest,
    DestinationCleanupPayload,
    InspectSnapshotRequest,
    ListSnapshotsRequest,
    ListSnapshotsResponse,
    ManageSnapshotRequest,
    ManageSnapshotResponse,
    PlanSnapshotRestoreRequest,
    PrepareBackupCopyRequest,
    PruneOldBackupsRequest,
    RecoveryReportResponse,
    RestoreRecoveryResponse,
    RestoreSnapshotRequest,
    SnapshotCopyPayload,
    SnapshotCreatePayload,
    SnapshotInspectPayload,
    SnapshotManagePayload,
    SnapshotPlanPayload,
    SnapshotRestorePayload,
    TaskAcceptedResponse,
)
from ..access_metadata import describe_access
from ..access_policy import Permission
from ..deps import get_app_context, validate_server_exists
from ..deps.auth import require_permissions, require_recent_interactive
from ..deps.server import validate_server_registered
from ..schemas import UserResponse

# bedrock_server_manager/web/routers/backup_restore.py


logger = logging.getLogger(__name__)

router = APIRouter(tags=["Backup & Restore"])


# --- API Routes ---
@router.put(
    "/api/server/{server_name}/backups/prune",
    operation_id="prune_backups",
    response_model=TaskAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def put_prune_backups(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_PRUNE]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """
    Initiates a background task to prune old backups for a specific server.

    This action adheres to the retention policies defined in the application settings.
    """
    identity = current_user.username
    logger.info(
        "Request to prune backups for server '%s' by user '%s'.", server_name, identity
    )
    task_id = await app_context.task_manager.run_task(
        backup_restore_api.prune_old_backups,
        username=current_user.username,
        app_context=app_context,
        request=PruneOldBackupsRequest.model_validate({"server_name": server_name}),
    )

    return TaskAcceptedResponse(
        status="accepted",
        message=f"Backup pruning for server '{server_name}' initiated in background.",
        task_id=task_id,
    )


# Portable archive endpoints.


def _request(payload, model, server_name, **extra):
    values = payload.model_dump()
    if hasattr(payload, "recovery_key"):
        values["recovery_key"] = payload.recovery_key
    return model(server_name=server_name, **values, **extra)


async def _accepted(context, user, function, request) -> TaskAcceptedResponse:
    task_id = await context.task_manager.run_task(
        function, username=user.username, app_context=context, request=request
    )
    return TaskAcceptedResponse(
        status="accepted", task_id=task_id, message="Backup operation accepted."
    )


@router.get(
    "/api/server/{server_name}/backups",
    operation_id="list_server_snapshots",
    response_model=ListSnapshotsResponse,
)
async def get_snapshots(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_READ]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> ListSnapshotsResponse:
    """List completed portable server backup archives."""
    return await backup_restore_api.list_server_snapshots(
        ListSnapshotsRequest(server_name=server_name), app_context=app_context
    )


@router.post(
    "/api/server/{server_name}/backups",
    operation_id="create_server_snapshot",
    response_model=TaskAcceptedResponse,
    status_code=202,
)
async def post_snapshot(
    payload: SnapshotCreatePayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_CREATE]
    ),
    server_name: str = Depends(validate_server_exists),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """Capture one server backup using the configured encryption default."""
    return await _accepted(
        app_context,
        current_user,
        backup_restore_api.create_server_backup,
        _request(payload, CreateSnapshotRequest, server_name),
    )


@router.post(
    "/api/server/{server_name}/backups/{backup_id}/inspect",
    operation_id="inspect_server_snapshot",
    response_model=TaskAcceptedResponse,
    status_code=202,
)
async def post_inspect(
    backup_id: str,
    payload: SnapshotInspectPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_READ]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """Authenticate an archive before displaying its private component inventory."""
    return await _accepted(
        app_context,
        current_user,
        backup_restore_api.inspect_server_backup,
        _request(payload, InspectSnapshotRequest, server_name, backup_id=backup_id),
    )


@router.post(
    "/api/server/{server_name}/backups/{backup_id}/plan",
    operation_id="plan_snapshot_restore",
    response_model=TaskAcceptedResponse,
    status_code=202,
)
async def post_plan(
    backup_id: str,
    payload: SnapshotPlanPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_RESTORE]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """Prepare a reviewed selection without stopping the Minecraft server."""
    return await _accepted(
        app_context,
        current_user,
        backup_restore_api.plan_server_restore,
        _request(payload, PlanSnapshotRestoreRequest, server_name, backup_id=backup_id),
    )


@router.post(
    "/api/server/{server_name}/backups/{backup_id}/restore",
    operation_id="restore_server_snapshot",
    response_model=TaskAcceptedResponse,
    status_code=202,
)
async def post_snapshot_restore(
    backup_id: str,
    payload: SnapshotRestorePayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_RESTORE]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """Restore explicitly selected components using a current review token."""
    return await _accepted(
        app_context,
        current_user,
        backup_restore_api.restore_server_snapshot,
        _request(payload, RestoreSnapshotRequest, server_name, backup_id=backup_id),
    )


@router.delete(
    "/api/server/{server_name}/backups/{backup_id}",
    operation_id="delete_server_snapshot",
    response_model=ManageSnapshotResponse,
)
async def delete_snapshot(
    backup_id: str,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_MANAGE]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> ManageSnapshotResponse:
    """Delete an unprotected local backup archive for a server."""
    return await backup_restore_api.delete_server_backup(
        DeleteSnapshotRequest(server_name=server_name, backup_id=backup_id),
        app_context=app_context,
    )


@router.get(
    "/api/server/{server_name}/backups/{backup_id}/download",
    operation_id="download_server_snapshot",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {
                "application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"}
                }
            }
        }
    },
)
async def download_snapshot(
    backup_id: str,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_READ]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> StreamingResponse:
    """Download the stored archive unchanged, preserving encryption."""
    try:
        path, size, stream = await backup_transfer.open_snapshot_download(
            app_context, server_name, backup_id
        )
    except FileNotFoundError as error:
        raise HTTPException(404, "Backup no longer exists.") from error

    return StreamingResponse(
        stream,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{path.name}"',
            "Content-Length": str(size),
            "Cache-Control": "no-store",
        },
    )


@router.post(
    "/api/server/{server_name}/backups/import",
    operation_id="import_server_snapshot",
    response_model=ListSnapshotsResponse,
)
async def import_snapshot(
    file: UploadFile = File(..., json_schema_extra={"format": "binary"}),
    recovery_key: str | None = Form(None),
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_MANAGE]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> ListSnapshotsResponse:
    """Validate an uploaded archive before publishing it under a fresh local ID."""
    try:
        return await backup_transfer.import_snapshot_upload(
            app_context, server_name, file, recovery_key
        )
    except backup_transfer.BackupUploadTooLargeError as error:
        raise HTTPException(413, str(error)) from error
    finally:
        await file.close()


@router.post(
    "/api/server/{server_name}/backups/{backup_id}/export",
    operation_id="export_decrypted_snapshot",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {
                "application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"}
                }
            }
        }
    },
)
@describe_access(
    "permission",
    additional_checks=["recent-interactive-verification"],
)
async def export_snapshot(
    backup_id: str,
    payload: SnapshotInspectPayload,
    request: Request,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_EXPORT]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> StreamingResponse:
    """Explicitly export an unencrypted archive; temporary files remain private."""
    await require_recent_interactive(request, current_user, app_context)
    stream = await backup_transfer.export_decrypted_snapshot(
        app_context,
        server_name,
        backup_id,
        payload.recovery_key.get_secret_value() if payload.recovery_key else None,
    )
    return StreamingResponse(
        stream,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": 'attachment; filename="decrypted.bsmbackup"',
            "Cache-Control": "no-store",
        },
    )


@router.get(
    "/api/backups/keys", operation_id="list_backup_keys", response_model=BackupKeysInfo
)
async def list_keys(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_KEYS]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> BackupKeysInfo:
    """List key identifiers without exposing recovery credentials."""
    return await backup_transfer.list_backup_keys(app_context)


@router.post(
    "/api/backups/keys", operation_id="rotate_backup_key", response_model=BackupKeyInfo
)
@describe_access(
    "permission",
    additional_checks=["recent-interactive-verification"],
)
async def rotate_key(
    request: Request,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_KEYS]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> BackupKeyInfo:
    """Generate a new active key and retain all previous keys."""
    await require_recent_interactive(request, current_user, app_context)
    return await backup_transfer.rotate_backup_key(app_context)


@router.get(
    "/api/backups/keys/{key_id}/emergency-kit",
    operation_id="download_backup_emergency_kit",
    response_class=Response,
    responses={200: {"content": {"text/plain": {"schema": {"type": "string"}}}}},
)
@describe_access(
    "permission",
    additional_checks=[
        "interactive-recent-verification-or-explicit-integration-key-grant"
    ],
)
async def emergency_kit(
    key_id: str,
    request: Request,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_KEYS]
    ),
    app_context: AppContext = Depends(get_app_context),
) -> Response:
    """Export one recovery credential through a dedicated administrative route."""
    await require_recent_interactive(request, current_user, app_context)
    kit = await backup_transfer.get_backup_emergency_kit(app_context, key_id)
    return Response(
        kit,
        media_type="text/plain",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": 'attachment; filename="bsm-backup-emergency-kit.txt"',
        },
    )


@router.get(
    "/api/server/{server_name}/backups/recovery",
    operation_id="get_restore_recovery",
    response_model=RestoreRecoveryResponse,
)
async def get_recovery(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_READ]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> RestoreRecoveryResponse:
    """Inspect whether a restore journal needs attention."""
    return await backup_restore_api.get_restore_recovery(
        ListSnapshotsRequest(server_name=server_name), app_context=app_context
    )


@router.post(
    "/api/server/{server_name}/backups/recovery",
    operation_id="recover_server_backup",
    response_model=TaskAcceptedResponse,
    status_code=202,
)
async def retry_recovery(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_RESTORE]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """Retry journal recovery; stop a running server before rolling back data."""
    return await _accepted(
        app_context,
        current_user,
        backup_restore_api.recover_server_backup,
        ListSnapshotsRequest(server_name=server_name),
    )


@router.get(
    "/api/server/{server_name}/backups/health",
    operation_id="get_backup_health",
    response_model=BackupHealthResponse,
)
async def backup_health(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_READ]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> BackupHealthResponse:
    """Read backup verification, storage and key health."""
    return await backup_restore_api.get_backup_health(
        ListSnapshotsRequest(server_name=server_name), app_context=app_context
    )


@router.post(
    "/api/server/{server_name}/backups/{backup_id}/manage",
    operation_id="manage_server_snapshot",
    response_model=TaskAcceptedResponse,
    status_code=202,
)
async def manage_snapshot(
    backup_id: str,
    payload: SnapshotManagePayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_MANAGE]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """Verify, pin, retry a destination copy, or test an emergency recovery key."""
    return await _accepted(
        app_context,
        current_user,
        backup_restore_api.manage_server_snapshot,
        _request(payload, ManageSnapshotRequest, server_name, backup_id=backup_id),
    )


@router.post(
    "/api/server/{server_name}/backups/{backup_id}/prepare-copy",
    operation_id="prepare_backup_copy",
    response_model=TaskAcceptedResponse,
    status_code=202,
)
async def prepare_backup_copy(
    backup_id: str,
    payload: SnapshotCopyPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_DESTINATIONS]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """Prepare a stopped new server; review its component restore separately."""
    return await _accepted(
        app_context,
        current_user,
        backup_restore_api.prepare_backup_copy,
        _request(payload, PrepareBackupCopyRequest, server_name, backup_id=backup_id),
    )


@router.post(
    "/api/server/{server_name}/backups/{backup_id}/dry-run",
    operation_id="dry_run_server_restore",
    response_model=TaskAcceptedResponse,
    status_code=202,
)
async def dry_run_restore(
    backup_id: str,
    payload: SnapshotPlanPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_RESTORE]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """Validate an isolated restore without stopping or modifying the server."""
    return await _accepted(
        app_context,
        current_user,
        backup_restore_api.dry_run_server_restore,
        _request(payload, PlanSnapshotRestoreRequest, server_name, backup_id=backup_id),
    )


@router.post(
    "/api/server/{server_name}/backup-destinations/{destination}/cleanup",
    operation_id="cleanup_backup_destination",
    response_model=TaskAcceptedResponse,
    status_code=202,
)
async def cleanup_destination(
    destination: str,
    payload: DestinationCleanupPayload,
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_DESTINATIONS]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> TaskAcceptedResponse:
    """Preview external cleanup; a reviewed token explicitly authorizes deletion."""
    return await _accepted(
        app_context,
        current_user,
        backup_restore_api.cleanup_backup_destination,
        CleanupBackupDestinationRequest(
            server_name=server_name, destination=destination, token=payload.token
        ),
    )


@router.get(
    "/api/server/{server_name}/backups/report",
    operation_id="download_backup_recovery_report",
    response_model=RecoveryReportResponse,
)
async def download_recovery_report(
    current_user: UserResponse = Security(
        require_permissions, scopes=[Permission.BACKUPS_READ]
    ),
    server_name: str = Depends(validate_server_registered),
    app_context: AppContext = Depends(get_app_context),
) -> Response:
    """Download a redacted JSON recovery report."""
    result = await backup_restore_api.download_backup_recovery_report(
        ListSnapshotsRequest(server_name=server_name), app_context=app_context
    )
    return Response(
        content=result.model_dump_json(indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="bsm-recovery-report.json"',
            "Cache-Control": "no-store",
        },
    )
