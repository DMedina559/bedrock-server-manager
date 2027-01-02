"""Registration of built-in server and system maintenance tasks."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

import aiofiles.ospath

from ..backups.kernel.selection import selection
from ..backups.server.assurance import parsed_time
from ..error import BackupRestoreError, UserInputError
from ..foundation.concurrency import run_in_thread
from .runner import DeferredRun
from .targets import PlayerTargetModel, ServerPlayerTargetModel, ServerTargetModel
from .tasks import (
    BackupScheduleOptions,
    EmptyScheduleOptions,
    PlayerAllowlistAddScheduleOptions,
    PlayerBanScheduleOptions,
    PlayerMessageScheduleOptions,
    PlayerReasonScheduleOptions,
    PruneDownloadsScheduleOptions,
    SyncMarketplaceSourcesScheduleOptions,
    VerifyScheduleOptions,
)

if TYPE_CHECKING:
    from .service import Scheduler

logger = logging.getLogger(__name__)


def register_builtin_tasks(scheduler: Scheduler) -> None:
    """Register core backup/restore, server management, and system APIs into the scheduler."""
    from ..services.scheduled_api import register_api_task

    scheduler.tasks.configure_api_task_binder(register_api_task)

    def _validate_backup_options(
        sched: Scheduler, targets: dict[str, Any] | None, options: dict[str, Any]
    ) -> None:
        from ..models.backup_restore import CreateSnapshotRequest

        allowed = {"encrypted", "mode", "components", "stop_start_server"}
        if set(options) - allowed:
            raise UserInputError("Unknown scheduled task option")
        sample_server = "server"
        if isinstance(targets, dict):
            servers = targets.get("servers")
            if isinstance(servers, list) and servers:
                sample_server = str(servers[0])
        try:
            CreateSnapshotRequest(server_name=sample_server, **options)
            selection(
                sched.context.settings,
                options.get("mode"),
                options.get("components"),
            )
        except (ValueError, TypeError, BackupRestoreError) as error:
            raise UserInputError(
                "Invalid backup content or encryption options"
            ) from error

    async def _reconcile_backup_slot(server: Any, idempotency_key: str) -> bool:
        if server is None or not hasattr(server, "backups"):
            return False
        async with server.operation_lock:

            def _has_slot_archive() -> bool:
                value = server.backups.catalog.load()
                return any(
                    item.get("schedule_slot") == idempotency_key
                    and (server.backups.catalog.directory / filename).is_file()
                    for filename, item in value["archives"].items()
                )

            return await run_in_thread(_has_slot_archive)

    def _validate_verify_options(
        sched: Scheduler, targets: dict[str, Any] | None, options: dict[str, Any]
    ) -> None:
        del sched, targets
        allowed = {"minimum_age_hours"}
        if set(options) - allowed:
            raise UserInputError("Unknown scheduled task option")
        age = options.get("minimum_age_hours", 168)
        if type(age) is not int or not 0 <= age <= 8760:
            raise UserInputError("Verification age must be an integer from 0 to 8760")

    async def _verify_backups_handler(
        *, server_name: str, options: dict[str, Any]
    ) -> None:
        server = scheduler.context.get_server(server_name, require_installation=False)
        age = options.get("minimum_age_hours", 168)
        failed = 0
        for item in await server.backups.list_snapshots():
            if server.operation_lock.waiting:
                raise DeferredRun("Verification yielded to interactive work")
            checked = item.verification.verified_at
            if (
                item.verification.status != "verified"
                or not checked
                or datetime.now(timezone.utc) - parsed_time(checked)
                >= timedelta(hours=age)
            ):
                try:
                    await server.backups.verify_snapshot(item.backup_id)
                except Exception as error:
                    scheduler._log_failures.report(
                        "verification", "Scheduler %s failed: %s", error
                    )
                    failed += 1
        if failed:
            raise RuntimeError(
                "Some scheduled archive verifications failed; inspect backup health"
            )

    scheduler.tasks.register_api_task(
        "backup:create",
        "backup_restore.create_server_backup",
        owner="application",
        options_model=BackupScheduleOptions,
        target_model=ServerTargetModel,
        default_options={"purpose": "scheduled"},
        slot_field="schedule_slot",
        timeout_seconds=None,
        requires_server_lock=True,
        manage_server_lock=False,
        exclude_unset_options=True,
        reconcile_handler=_reconcile_backup_slot,
        options_validator=_validate_backup_options,
        description="Create a scheduled server snapshot archive.",
        failure_message="Scheduled backup did not complete",
    )
    scheduler.tasks.register(
        "backup:verify",
        _verify_backups_handler,
        owner="application",
        options_model=VerifyScheduleOptions,
        target_model=ServerTargetModel,
        timeout_seconds=None,
        requires_server_lock=True,
        manage_server_lock=False,
        exclude_unset_options=True,
        options_validator=_validate_verify_options,
        description="Verify snapshot archive integrity for backups older than minimum_age_hours.",
    )
    scheduler.tasks.register_api_task(
        "backup:prune",
        "backup_restore.prune_old_backups",
        owner="application",
        target_model=ServerTargetModel,
        timeout_seconds=None,
        requires_server_lock=True,
        manage_server_lock=False,
        description="Prune old backups according to server retention policies.",
    )
    scheduler.tasks.register_api_task(
        "server:start",
        "server.start",
        owner="application",
        target_model=ServerTargetModel,
        requires_server_lock=True,
        manage_server_lock=False,
        description="Start the Bedrock server.",
    )
    scheduler.tasks.register_api_task(
        "server:stop",
        "server.stop",
        owner="application",
        target_model=ServerTargetModel,
        requires_server_lock=True,
        manage_server_lock=False,
        description="Stop the Bedrock server.",
    )
    scheduler.tasks.register_api_task(
        "server:restart",
        "server.restart",
        owner="application",
        target_model=ServerTargetModel,
        requires_server_lock=True,
        manage_server_lock=False,
        description="Restart the Bedrock server.",
    )
    scheduler.tasks.register_api_task(
        "server:update",
        "install.update_server",
        owner="application",
        target_model=ServerTargetModel,
        timeout_seconds=None,
        requires_server_lock=True,
        manage_server_lock=False,
        description="Check for and install Bedrock server updates (with pre-update backup).",
    )
    scheduler.tasks.register_api_task(
        "server:send_command",
        "server.send_command",
        owner="application",
        target_model=ServerTargetModel,
        requires_server_lock=False,
        manage_server_lock=False,
        description="Send a console command to a running Bedrock server.",
    )
    scheduler.tasks.register_api_task(
        "world:export",
        "world.export_world",
        owner="application",
        target_model=ServerTargetModel,
        timeout_seconds=None,
        requires_server_lock=True,
        manage_server_lock=False,
        description="Export the active server world to a .mcworld archive.",
    )
    scheduler.tasks.register_api_task(
        "world:reset",
        "world.reset_world",
        owner="application",
        target_model=ServerTargetModel,
        timeout_seconds=None,
        requires_server_lock=True,
        manage_server_lock=False,
        description="Reset the active server world directory so it regenerates on next start.",
    )
    scheduler.tasks.register_api_task(
        "player:scan",
        "player.scan_and_update_player_db",
        owner="application",
        target_model=None,
        timeout_seconds=None,
        requires_server_lock=False,
        manage_server_lock=False,
        description="Scan server logs to discover and update known players in the database.",
    )

    async def _prune_downloads_handler(*, options: dict[str, Any]) -> None:
        base_dir = scheduler.context.settings.get("paths.downloads")
        if not base_dir:
            raise RuntimeError("DOWNLOAD_DIR setting is missing in configuration")
        channel = options.get("directory")
        keep = options.get("keep_count")
        channels = [channel] if channel else ["stable", "preview"]
        for subdir in channels:
            target_dir = os.path.normpath(os.path.join(base_dir, subdir))
            if not os.path.abspath(target_dir).startswith(
                os.path.abspath(base_dir) + os.sep
            ):
                raise RuntimeError(f"Invalid download cache channel: {subdir}")
            if not await aiofiles.ospath.isdir(target_dir):
                continue
            res = await scheduler.context.api.misc.prune_download_cache(
                {"download_dir": target_dir, "keep_count": keep}
            )
            if res.status not in ("success", "skipped"):
                raise RuntimeError(
                    res.message
                    or f"Scheduled download cache prune failed for '{subdir}'"
                )

    scheduler.tasks.register(
        "system:prune_downloads",
        _prune_downloads_handler,
        owner="application",
        options_model=PruneDownloadsScheduleOptions,
        target_model=None,
        timeout_seconds=None,
        requires_server_lock=False,
        manage_server_lock=False,
        exclude_unset_options=True,
        description="Prune old downloaded Bedrock server installer archives.",
    )

    async def _sync_marketplace_sources_handler(*, options: dict[str, Any]) -> None:
        force = bool(options.get("force", False))
        results = await scheduler.context.marketplace.sync_all_sources(force=force)
        failed = [
            src["name"]
            for src in results
            if src.get("enabled") and src.get("last_error")
        ]
        if failed:
            raise RuntimeError(
                f"Marketplace source sync failed for: {', '.join(failed)}"
            )

    scheduler.tasks.register(
        "system:sync_marketplace_sources",
        _sync_marketplace_sources_handler,
        owner="application",
        options_model=SyncMarketplaceSourcesScheduleOptions,
        target_model=None,
        timeout_seconds=None,
        requires_server_lock=False,
        manage_server_lock=False,
        exclude_unset_options=True,
        description="Sync all enabled BSM Marketplace sources and check for updates.",
    )

    async def _resolve_player_identity(player_ref: str) -> tuple[str, str | None]:
        resolved = await scheduler.targets.resolve("players", str(player_ref))
        if isinstance(resolved, dict):
            name = str(resolved.get("name") or player_ref)
            xuid = resolved.get("xuid")
            return name, str(xuid) if xuid else None
        return str(player_ref), None

    async def _player_unban_handler(
        *, target: dict[str, Any], options: dict[str, Any]
    ) -> None:
        from ..api.ban import remove_server_ban
        from ..models.ban import RemoveServerBanRequest

        server_name = str(target["servers"])
        player_ref = str(target["players"])
        _, xuid = await _resolve_player_identity(player_ref)
        target_xuid = xuid or player_ref
        await remove_server_ban(
            RemoveServerBanRequest(
                server_name=server_name,
                players=[target_xuid],
                reason=options.get("reason") or "Scheduled unban",
                actor_username="scheduler",
            ),
            app_context=scheduler.context,
        )

    scheduler.tasks.register(
        "player:unban",
        _player_unban_handler,
        owner="application",
        options_model=PlayerReasonScheduleOptions,
        target_model=ServerPlayerTargetModel,
        requires_server_lock=False,
        manage_server_lock=False,
        exclude_unset_options=True,
        description="Remove one or more players from a server's ban list.",
    )

    async def _player_global_unban_handler(
        *, target: dict[str, Any], options: dict[str, Any]
    ) -> None:
        from ..api.ban import remove_global_ban
        from ..models.ban import RemoveGlobalBanRequest

        player_ref = str(target["players"])
        _, xuid = await _resolve_player_identity(player_ref)
        target_xuid = xuid or player_ref
        await remove_global_ban(
            RemoveGlobalBanRequest(
                players=[target_xuid],
                reason=options.get("reason") or "Scheduled global unban",
                actor_username="scheduler",
            ),
            app_context=scheduler.context,
        )

    scheduler.tasks.register(
        "player:global_unban",
        _player_global_unban_handler,
        owner="application",
        options_model=PlayerReasonScheduleOptions,
        target_model=PlayerTargetModel,
        requires_server_lock=False,
        manage_server_lock=False,
        exclude_unset_options=True,
        description="Remove one or more players from the global ban list.",
    )

    async def _player_ban_handler(
        *, target: dict[str, Any], options: dict[str, Any]
    ) -> None:
        from ..api.ban import add_server_ban
        from ..models.ban import AddServerBanRequest, BanPlayerPayload

        server_name = str(target["servers"])
        player_ref = str(target["players"])
        name, xuid = await _resolve_player_identity(player_ref)
        if not xuid:
            raise UserInputError(
                f"Cannot ban player '{name}': verified XUID is required."
            )
        await add_server_ban(
            AddServerBanRequest(
                server_name=server_name,
                players=[
                    BanPlayerPayload(
                        name=name,
                        xuid=xuid,
                        reason=options.get("reason"),
                        duration_seconds=options.get("duration_seconds"),
                    )
                ],
                actor_username="scheduler",
            ),
            app_context=scheduler.context,
        )

    scheduler.tasks.register(
        "player:ban",
        _player_ban_handler,
        owner="application",
        options_model=PlayerBanScheduleOptions,
        target_model=ServerPlayerTargetModel,
        requires_server_lock=False,
        manage_server_lock=False,
        exclude_unset_options=True,
        description="Ban one or more players on targeted servers.",
    )

    async def _player_global_ban_handler(
        *, target: dict[str, Any], options: dict[str, Any]
    ) -> None:
        from ..api.ban import add_global_ban
        from ..models.ban import AddGlobalBanRequest, BanPlayerPayload

        player_ref = str(target["players"])
        name, xuid = await _resolve_player_identity(player_ref)
        if not xuid:
            raise UserInputError(
                f"Cannot globally ban player '{name}': verified XUID is required."
            )
        await add_global_ban(
            AddGlobalBanRequest(
                players=[
                    BanPlayerPayload(
                        name=name,
                        xuid=xuid,
                        reason=options.get("reason"),
                        duration_seconds=options.get("duration_seconds"),
                    )
                ],
                actor_username="scheduler",
            ),
            app_context=scheduler.context,
        )

    scheduler.tasks.register(
        "player:global_ban",
        _player_global_ban_handler,
        owner="application",
        options_model=PlayerBanScheduleOptions,
        target_model=PlayerTargetModel,
        requires_server_lock=False,
        manage_server_lock=False,
        exclude_unset_options=True,
        description="Globally ban one or more players across all servers.",
    )

    async def _player_allowlist_add_handler(
        *, target: dict[str, Any], options: dict[str, Any]
    ) -> None:
        from ..api.allowlist import add_to_allowlist
        from ..models.allowlist import AddToAllowlistRequest, AllowlistPlayerPayload

        server_name = str(target["servers"])
        player_ref = str(target["players"])
        name, xuid = await _resolve_player_identity(player_ref)
        await add_to_allowlist(
            AddToAllowlistRequest(
                server_name=server_name,
                players=[
                    AllowlistPlayerPayload(
                        name=name,
                        xuid=xuid,
                        ignoresPlayerLimit=bool(
                            options.get("ignores_player_limit", False)
                        ),
                    )
                ],
            ),
            app_context=scheduler.context,
        )

    scheduler.tasks.register(
        "player:allowlist_add",
        _player_allowlist_add_handler,
        owner="application",
        options_model=PlayerAllowlistAddScheduleOptions,
        target_model=ServerPlayerTargetModel,
        requires_server_lock=False,
        manage_server_lock=False,
        exclude_unset_options=True,
        description="Add one or more players to a server's allowlist.",
    )

    async def _player_allowlist_remove_handler(
        *, target: dict[str, Any], options: dict[str, Any]
    ) -> None:
        from ..api.allowlist import remove_from_allowlist
        from ..models.allowlist import RemoveFromAllowlistRequest

        del options
        server_name = str(target["servers"])
        player_ref = str(target["players"])
        name, _ = await _resolve_player_identity(player_ref)
        await remove_from_allowlist(
            RemoveFromAllowlistRequest(server_name=server_name, players=[name]),
            app_context=scheduler.context,
        )

    scheduler.tasks.register(
        "player:allowlist_remove",
        _player_allowlist_remove_handler,
        owner="application",
        options_model=EmptyScheduleOptions,
        target_model=ServerPlayerTargetModel,
        requires_server_lock=False,
        manage_server_lock=False,
        exclude_unset_options=True,
        description="Remove one or more players from a server's allowlist.",
    )

    async def _player_kick_handler(
        *, target: dict[str, Any], options: dict[str, Any]
    ) -> None:
        from ..api.player import kick_players
        from ..models.player import KickPlayersRequest

        server_name = str(target["servers"])
        player_ref = str(target["players"])
        name, _ = await _resolve_player_identity(player_ref)
        await kick_players(
            KickPlayersRequest(
                server_name=server_name,
                players=[name],
                reason=options.get("reason"),
                actor_username="scheduler",
            ),
            app_context=scheduler.context,
        )

    scheduler.tasks.register(
        "player:kick",
        _player_kick_handler,
        owner="application",
        options_model=PlayerReasonScheduleOptions,
        target_model=ServerPlayerTargetModel,
        requires_server_lock=False,
        manage_server_lock=False,
        exclude_unset_options=True,
        description="Kick one or more online players from a running server.",
    )

    async def _player_message_handler(
        *, target: dict[str, Any], options: dict[str, Any]
    ) -> None:
        from ..api.player import message_players
        from ..models.player import MessagePlayersRequest

        server_name = str(target["servers"])
        player_ref = str(target["players"])
        name, _ = await _resolve_player_identity(player_ref)
        await message_players(
            MessagePlayersRequest(
                server_name=server_name,
                players=[name],
                message=str(options["message"]),
                mode=options.get("mode", "tell"),
            ),
            app_context=scheduler.context,
        )

    scheduler.tasks.register(
        "player:message",
        _player_message_handler,
        owner="application",
        options_model=PlayerMessageScheduleOptions,
        target_model=ServerPlayerTargetModel,
        requires_server_lock=False,
        manage_server_lock=False,
        exclude_unset_options=True,
        description="Send a whisper, title, or actionbar message to online players.",
    )
