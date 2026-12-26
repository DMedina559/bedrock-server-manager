# bedrock_server_manager/api/backup_restore.py
"""Provide API functions for server backup, restore, and pruning operations."""

import asyncio
import logging

import aiofiles.ospath

from ..backups.models import BackupCreated
from ..context import AppContext
from ..error import (
    BackupRestoreError,
    IncompleteOperationError,
)
from ..events import trigger_event
from ..events.operations import OperationName, track_operation
from ..models.backup_restore import (
    BackupHealthResponse,
    CleanupBackupDestinationRequest,
    CleanupBackupDestinationResponse,
    CreateSnapshotRequest,
    CreateSnapshotResponse,
    DeleteSnapshotRequest,
    InspectSnapshotRequest,
    InspectSnapshotResponse,
    ListSnapshotsRequest,
    ListSnapshotsResponse,
    ManageSnapshotRequest,
    ManageSnapshotResponse,
    PlanSnapshotRestoreRequest,
    PlanSnapshotRestoreResponse,
    PrepareBackupCopyRequest,
    PrepareBackupCopyResponse,
    PruneOldBackupsRequest,
    PruneOldBackupsResponse,
    RecoveryReportResponse,
    RestoreRecoveryResponse,
    RestoreSnapshotRequest,
    RestoreSnapshotResponse,
    SnapshotReuseRequest,
    SnapshotReuseResponse,
)
from ..plugins.api_bridge import api_method
from ..plugins.scopes import PluginScope

logger = logging.getLogger(__name__)


@api_method("prune_old_backups", required_scope=PluginScope.BACKUPS_PRUNE)
@trigger_event(
    before="before_prune_backups",
    after="after_prune_backups",
    identity_keys=("server_name",),
)
async def prune_old_backups(
    request: PruneOldBackupsRequest, *, app_context: AppContext
) -> PruneOldBackupsResponse:
    """Prunes old backups for a server based on retention settings."""
    server_name = request.server_name
    server = app_context.get_server(server_name, require_installation=False)
    try:
        await server.operation_lock.acquire(timeout=300)
    except asyncio.TimeoutError:
        logger.warning(
            "An operation for '%s' is already in progress. Skipping concurrent prune.",
            server_name,
        )
        return PruneOldBackupsResponse(
            server_name=server_name,
            status="skipped",
            message="Backup/restore operation already in progress.",
        )
    try:
        if (
            not server.backups.server_backup_directory
            or not await aiofiles.ospath.isdir(server.backups.server_backup_directory)
        ):
            return PruneOldBackupsResponse(
                server_name=server_name,
                status="skipped",
                message="No backup directory is available.",
            )
        result = await server.backups.prune_snapshots()
        if result.outcome == "failed":
            raise IncompleteOperationError("Backup retention failed.", result)
        return PruneOldBackupsResponse(
            server_name=server_name,
            status=(
                "partial"
                if result.failures
                else "skipped" if result.outcome == "noop" else "success"
            ),
            message=f"Backup retention {result.outcome}: {len(result.deleted)} deleted, {len(result.failures)} failed.",
            result=result,
        )
    finally:
        server.operation_lock.release()


@api_method("create_server_backup", required_scope=PluginScope.BACKUPS_CREATE)
@track_operation(OperationName.BACKUP_REQUEST)
@trigger_event(
    before="before_backup", after="after_backup", identity_keys=("server_name",)
)
async def create_server_backup(
    request: CreateSnapshotRequest, *, app_context: AppContext
) -> CreateSnapshotResponse:
    """Capture one coherent, optionally encrypted server archive."""
    from .server import server_lifecycle_manager

    server = app_context.get_server(request.server_name)
    sequence = app_context.operations.sequence()
    names = {item.name for item in sequence.ancestry} if sequence else set()
    purpose = request.purpose
    if purpose in {"manual", "pre_start"}:
        if OperationName.SERVER_UPDATE in names:
            purpose = "pre_update"
        elif OperationName.SERVER_START in names:
            purpose = "pre_start"
    async with server.operation_lock:
        async with server_lifecycle_manager(
            request.server_name,
            stop_before=request.stop_start_server,
            start_after=request.stop_start_server,
            restart_on_success_only=False,
            app_context=app_context,
        ):
            snapshot = await server.backups.create_snapshot(
                encrypted=request.encrypted,
                mode=request.mode,
                components=request.components,
                purpose=purpose,
                _schedule_slot=request.schedule_slot,
                progress=app_context.task_manager.report_stage,
            )
    return CreateSnapshotResponse(
        server_name=request.server_name,
        message="Server backup created.",
        backup=BackupCreated.from_summary(snapshot),
    )


@api_method("list_server_snapshots", required_scope=PluginScope.BACKUPS_READ)
async def list_server_snapshots(
    request: ListSnapshotsRequest, *, app_context: AppContext
) -> ListSnapshotsResponse:
    """List portable archives without decrypting their private manifests."""
    server = app_context.get_server(request.server_name, require_installation=False)
    return ListSnapshotsResponse(backups=await server.backups.list_snapshots())


@api_method("inspect_server_backup", required_scope=PluginScope.BACKUPS_READ)
async def inspect_server_backup(
    request: InspectSnapshotRequest, *, app_context: AppContext
) -> InspectSnapshotResponse:
    """Authenticate a backup and return its manifest without secret file values."""
    server = app_context.get_server(request.server_name, require_installation=False)
    return InspectSnapshotResponse(
        backup=await server.backups.inspect_snapshot(
            request.backup_id,
            request.recovery_key.get_secret_value() if request.recovery_key else None,
        )
    )


@api_method("plan_server_restore", required_scope=PluginScope.BACKUPS_RESTORE)
async def plan_server_restore(
    request: PlanSnapshotRestoreRequest, *, app_context: AppContext
) -> PlanSnapshotRestoreResponse:
    """Validate selected contents and bind a restore plan to current destinations."""
    server = app_context.get_server(request.server_name, require_installation=False)
    return PlanSnapshotRestoreResponse(
        plan=await server.backups.plan_restore(
            request.backup_id,
            request.components,
            request.recovery_key.get_secret_value() if request.recovery_key else None,
        )
    )


@api_method("restore_server_snapshot", required_scope=PluginScope.BACKUPS_RESTORE)
@track_operation(OperationName.BACKUP_RESTORE)
@trigger_event(
    before="before_restore", after="after_restore", identity_keys=("server_name",)
)
async def restore_server_snapshot(
    request: RestoreSnapshotRequest, *, app_context: AppContext
) -> RestoreSnapshotResponse:
    """Apply a reviewed restore and keep restart failures separate from data recovery."""
    from ..api.server import start_server, stop_server
    from ..models import StartServerRequest, StopServerRequest

    server = app_context.get_server(request.server_name, require_installation=False)

    async def stop():
        await stop_server(
            StopServerRequest(server_name=request.server_name), app_context=app_context
        )

    async def start():
        await start_server(
            StartServerRequest(server_name=request.server_name), app_context=app_context
        )

    result = await server.backups.restore_snapshot(
        request.backup_id,
        request.components,
        request.token,
        request.recovery_key.get_secret_value() if request.recovery_key else None,
        stop_server=stop if request.stop_running else None,
        start_server=start,
        restart=request.restart,
        progress=app_context.task_manager.report_stage,
    )
    return RestoreSnapshotResponse(
        server_name=request.server_name,
        result=result,
        status=(
            "partial" if result.restart_error or result.cleanup_warning else "success"
        ),
        message="Selected backup components restored.",
    )


@api_method("get_restore_recovery", required_scope=PluginScope.BACKUPS_READ)
async def get_restore_recovery(
    request: ListSnapshotsRequest, *, app_context: AppContext
) -> RestoreRecoveryResponse:
    """Inspect recovery state without exposing journal files or secret settings."""
    server = app_context.get_server(request.server_name, require_installation=False)
    return RestoreRecoveryResponse(recovery=await server.backups.recovery_state())


@api_method("recover_server_backup", required_scope=PluginScope.BACKUPS_RESTORE)
@track_operation(OperationName.BACKUP_RESTORE)
@trigger_event(
    before="before_restore", after="after_restore", identity_keys=("server_name",)
)
async def recover_server_backup(
    request: ListSnapshotsRequest, *, app_context: AppContext
) -> RestoreRecoveryResponse:
    """Retry an interrupted restore's recovery while preserving its journal on failure."""
    server = app_context.get_server(request.server_name, require_installation=False)
    return RestoreRecoveryResponse(
        recovery=await server.backups.recover_pending_restore()
    )


@api_method("get_backup_health", required_scope=PluginScope.BACKUPS_READ)
async def get_backup_health(
    request: ListSnapshotsRequest, *, app_context: AppContext
) -> BackupHealthResponse:
    """Report durable backup health without opening secret archive contents."""
    server = app_context.get_server(request.server_name, require_installation=False)
    return BackupHealthResponse(health=await server.backups.backup_health())


@api_method("delete_server_backup", expose_to_plugins=False)
async def delete_server_backup(
    request: DeleteSnapshotRequest, *, app_context: AppContext
) -> ManageSnapshotResponse:
    """Delete an unprotected local backup archive for a server."""
    from ..utils.progress import report_stage

    await report_stage("Deleting backup")
    backups = app_context.get_server(
        request.server_name, require_installation=False
    ).backups
    await backups.delete_snapshot(request.backup_id)
    return ManageSnapshotResponse(message=f"Deleted backup '{request.backup_id}'.")


@api_method("manage_server_snapshot", required_scope=PluginScope.BACKUPS_MANAGE)
async def manage_server_snapshot(
    request: ManageSnapshotRequest,
    *,
    app_context: AppContext,
    plugin_name: str | None = None,
) -> ManageSnapshotResponse:
    """Verify, pin, copy, or test a recovery key against an authenticated archive."""
    if request.action == "delete" and plugin_name is not None:
        raise PermissionError(
            "Plugins are not permitted to delete server backups via manage_server_snapshot."
        )
    backups = app_context.get_server(
        request.server_name, require_installation=False
    ).backups
    key = request.recovery_key.get_secret_value() if request.recovery_key else None
    from ..utils.progress import report_stage

    await report_stage(
        {
            "verify": "Verifying backup",
            "test_key": "Testing recovery key",
            "delete": "Deleting backup",
            "drill": "Testing backup recovery",
            "copy": "Copying backup",
            "annotate": "Updating backup notes",
            "pin": "Pinning backup",
            "unpin": "Unpinning backup",
        }.get(request.action, "Managing backup")
    )
    if request.action in ("verify", "test_key"):
        if request.action == "test_key" and not key:
            raise BackupRestoreError("Enter the recovery key from your emergency kit.")
        await backups.verify_snapshot(
            request.backup_id, key, record_failure=request.action != "test_key"
        )
    elif request.action == "delete":
        await backups.delete_snapshot(request.backup_id)
    elif request.action == "drill":
        from ..backups.assurance import recovery_drill

        await recovery_drill(backups, request.backup_id, key)
    elif request.action == "annotate":
        await backups.annotate_snapshot(request.backup_id, request.label, request.notes)
    elif request.action in ("pin", "unpin"):
        await backups.pin_snapshot(request.backup_id, request.action == "pin")
    else:
        if not request.destination:
            raise BackupRestoreError("Select a configured backup destination.")
        await backups.copy_snapshot(request.backup_id, request.destination)
    return ManageSnapshotResponse(message="Backup operation completed.")


@api_method("prepare_backup_copy", expose_to_plugins=False)
@track_operation(OperationName.BACKUP_RESTORE)
async def prepare_backup_copy(
    request: PrepareBackupCopyRequest, *, app_context: AppContext
) -> PrepareBackupCopyResponse:
    """Install a stopped destination and publish a port-remapped archive for review."""
    from ..backups.clone import prepare_copy
    from .install import install_new_server

    return await prepare_copy(request, app_context, server_installer=install_new_server)


@api_method("can_reuse_server_backup", required_scope=PluginScope.BACKUPS_READ)
async def can_reuse_server_backup(
    request: SnapshotReuseRequest, *, app_context: AppContext
) -> SnapshotReuseResponse:
    """Check coverage and availability without exposing archive paths or file values."""
    server = app_context.get_server(request.server_name, require_installation=False)
    return SnapshotReuseResponse(
        reusable=await server.backups.can_reuse_sequence_snapshot(
            mode=request.mode, components=request.components
        )
    )


@api_method("dry_run_server_restore", required_scope=PluginScope.BACKUPS_RESTORE)
async def dry_run_server_restore(
    request: PlanSnapshotRestoreRequest, *, app_context: AppContext
) -> PlanSnapshotRestoreResponse:
    """Validate and copy selected contents in isolation without stopping Minecraft."""
    server = app_context.get_server(request.server_name, require_installation=False)
    return PlanSnapshotRestoreResponse(
        plan=await server.backups.plan_restore(
            request.backup_id,
            request.components,
            request.recovery_key.get_secret_value() if request.recovery_key else None,
            dry_run=True,
        )
    )


@api_method("cleanup_backup_destination", expose_to_plugins=False)
async def cleanup_backup_destination(
    request: CleanupBackupDestinationRequest, *, app_context: AppContext
) -> CleanupBackupDestinationResponse:
    """Preview external copy cleanup, or apply an unchanged reviewed plan."""
    from ..backups.assurance import cleanup_destination

    backups = app_context.get_server(
        request.server_name, require_installation=False
    ).backups
    return CleanupBackupDestinationResponse(
        plan=await cleanup_destination(backups, request.destination, request.token)
    )


@api_method("download_backup_recovery_report", required_scope=PluginScope.BACKUPS_READ)
async def download_backup_recovery_report(
    request: ListSnapshotsRequest, *, app_context: AppContext
) -> RecoveryReportResponse:
    """Export allowlisted recovery evidence without file paths or secret values."""
    from ..backups.reports import recovery_report

    server = app_context.get_server(request.server_name, require_installation=False)
    return RecoveryReportResponse(report=await recovery_report(server.backups))
