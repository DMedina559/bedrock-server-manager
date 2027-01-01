"""Bedrock world component."""

import logging
import os
import re
import shutil
import tempfile
import threading
import zipfile
from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Optional
from uuid import uuid4

import aiofiles
import aiofiles.ospath

from ...error import (
    AppFileNotFoundError,
    BackupRestoreError,
    ConfigParseError,
    ExtractError,
    FileOperationError,
    MissingArgumentError,
    ServerRunningError,
)
from ...filesystem.operations import (
    atomic_world_archive,
    extract_archive,
    file_transaction,
    resolve_contained_path,
)
from ...foundation.concurrency import check_cancellation, run_in_thread
from ...foundation.io import get_io_workers, resolve_io_workers, temporary_directory
from ...logging import log_operation_error
from ...processes import base as system_base

if TYPE_CHECKING:
    from ..server_instance import BedrockServer


class ServerWorlds:
    """World operations for one Bedrock server."""

    def __init__(self, server: "BedrockServer") -> None:
        self.server = server
        self.logger = logging.LoggerAdapter(
            logging.getLogger(__name__), {"server_name": server.server_name}
        )

    @property
    def _worlds_base_dir_in_server(self) -> str:
        """str: The absolute path to the 'worlds' subdirectory within the server's
        installation directory (:attr:`~.ServerResources.server_dir`).
        """
        return os.path.join(self.server.paths.server_dir, "worlds")

    async def _get_active_world_directory_path(self) -> str:
        """Resolve the active world directory from the server properties."""
        active_world_name: str = await self.server.get_world_name()
        if not active_world_name or not isinstance(active_world_name, str):
            raise ConfigParseError(
                f"Active world name ('{active_world_name}') received from get_world_name() is invalid for server '{self.server.server_name}'."
            )
        return str(
            resolve_contained_path(
                self._worlds_base_dir_in_server, active_world_name, single_segment=True
            )
        )

    async def extract_mcworld(
        self,
        mcworld_file_path: str,
        target_world_dir_name: str,
        *,
        allow_absolute_target: bool = False,
    ) -> str:
        """Validate and extract a world archive, returning its installed directory.

        Stage the new world before replacing an existing target.
        """
        async with self.server.operation_lock:
            if not isinstance(mcworld_file_path, str) or not mcworld_file_path:
                raise MissingArgumentError(
                    "Path to the .mcworld file cannot be empty and must be a string."
                )
            if not target_world_dir_name:
                raise MissingArgumentError(
                    "Target world directory name cannot be empty."
                )
            if allow_absolute_target and os.path.isabs(target_world_dir_name):
                full_target_extract_dir = os.path.normpath(target_world_dir_name)
            else:
                full_target_extract_dir = str(
                    resolve_contained_path(
                        self._worlds_base_dir_in_server,
                        target_world_dir_name,
                        single_segment=True,
                    )
                )
            mcworld_filename = os.path.basename(mcworld_file_path)
            self.logger.debug(
                "Server '%s': Preparing to extract '%s' into world directory '%s'.",
                self.server.server_name,
                mcworld_filename,
                target_world_dir_name,
            )
            if not await aiofiles.ospath.isfile(mcworld_file_path):
                raise AppFileNotFoundError(mcworld_file_path, ".mcworld file")
            target = Path(full_target_extract_dir)
            try:
                await run_in_thread(target.parent.mkdir, parents=True, exist_ok=True)
                io_workers = get_io_workers(self.server.settings)
                async with temporary_directory(target.parent) as staging:

                    def prepare(
                        cancellation_event: threading.Event | None = None,
                    ) -> None:
                        with zipfile.ZipFile(mcworld_file_path, "r") as archive:
                            extract_archive(
                                archive,
                                staging,
                                cancellation_event=cancellation_event,
                                max_workers=io_workers,
                            )
                        entries = list(staging.iterdir())
                        if not any(
                            (
                                item.name.lower() in ("level.dat", "level.txt")
                                for item in entries
                            )
                        ):
                            if len(entries) == 1 and entries[0].is_dir():
                                nested = entries[0]
                                temp_nested = staging / f".bsm-unwrap-{uuid4().hex}"
                                nested.rename(temp_nested)
                                for item in temp_nested.iterdir():
                                    shutil.move(str(item), staging)
                                temp_nested.rmdir()
                        if not any(
                            item.is_file()
                            and item.name.lower() in ("level.dat", "level.txt")
                            for item in staging.iterdir()
                        ):
                            raise zipfile.BadZipFile(
                                "Archive contains no world metadata"
                            )

                    await run_in_thread(prepare)
                    async with file_transaction(target.parent) as transaction:
                        await run_in_thread(transaction.replace, staging, target)
                        await run_in_thread(staging.mkdir)
                return full_target_extract_dir
            except zipfile.BadZipFile as error:
                raise ExtractError(
                    f"Invalid .mcworld file: {mcworld_filename}"
                ) from error
            except OSError as error:
                raise FileOperationError(
                    f"Error extracting world '{mcworld_filename}': {error}"
                ) from error

    async def _live_export_world(
        self,
        world_dir_name: str,
        target_mcworld_file_path: str,
        poll_interval: float = 1.0,
        timeout: float = 30.0,
        capture_directory: str | None = None,
        *,
        spool=None,
        hashes=None,
        max_workers: int | None = None,
    ) -> None:
        """Executes a live world backup using Bedrock server's save hold/query/resume protocol."""
        run = self.server.process.run
        if run is None or not run.current():
            raise BackupRestoreError(
                "Live backup requires an owned BDS process with console and output pipes."
            )
        async with run.save_session(
            timeout=timeout, poll_interval=poll_interval
        ) as file_list_with_sizes:
            full_source_world_dir = str(
                resolve_contained_path(
                    self._worlds_base_dir_in_server,
                    world_dir_name,
                    single_segment=True,
                )
            )

            def _copy_and_truncate_world(
                cancellation_event: threading.Event | None = None,
            ) -> None:

                from ...backups.kernel.archive import safe_name
                from ...backups.server.unified import copy_source

                effective_workers = (
                    resolve_io_workers(max_workers)
                    if max_workers is not None
                    else get_io_workers(self.server.settings)
                )

                resolved_world_root = Path(full_source_world_dir).resolve()
                size_limits: dict[Path, int] = {}
                for rpath, rsize in file_list_with_sizes:
                    check_cancellation(cancellation_event)
                    if rsize < 0:
                        raise BackupRestoreError("Invalid live backup file size.")
                    clean_rel_path = rpath
                    if clean_rel_path.startswith(
                        world_dir_name + "/"
                    ) or clean_rel_path.startswith(world_dir_name + "\\"):
                        start_idx = len(world_dir_name) + 1
                        clean_rel_path = clean_rel_path[start_idx:]
                    elif "/" in clean_rel_path or "\\" in clean_rel_path:
                        if not os.path.exists(
                            os.path.join(full_source_world_dir, clean_rel_path)
                        ):
                            parts = re.split("[/\\\\]", clean_rel_path, maxsplit=1)
                            if len(parts) == 2 and os.path.exists(
                                os.path.join(full_source_world_dir, parts[1])
                            ):
                                clean_rel_path = parts[1]
                    safe_name(clean_rel_path.replace("\\", "/"))
                    src_file = os.path.join(full_source_world_dir, clean_rel_path)
                    if not Path(src_file).resolve().is_relative_to(resolved_world_root):
                        raise BackupRestoreError("Unsafe live backup source.")
                    if (
                        not os.path.isfile(src_file)
                        or os.path.getsize(src_file) < rsize
                    ):
                        raise BackupRestoreError(
                            "Live backup source is missing or shorter than reported."
                        )
                    size_limits[Path(src_file)] = rsize

                with (
                    nullcontext(capture_directory)
                    if capture_directory
                    else tempfile.TemporaryDirectory()
                ) as temp_dir:
                    if os.path.exists(full_source_world_dir):
                        copy_source(
                            Path(full_source_world_dir),
                            Path(temp_dir),
                            cancellation_event,
                            hashes=hashes,
                            inherited_private=True,
                            spool=spool,
                            materialize=spool is None,
                            max_workers=effective_workers,
                            size_limits=size_limits,
                        )
                    elif spool is not None:
                        spool.record_directory(Path(temp_dir))
                    if capture_directory is None:
                        atomic_world_archive(
                            temp_dir,
                            target_mcworld_file_path,
                            cancellation_event=cancellation_event,
                            max_workers=effective_workers,
                        )

            await run_in_thread(_copy_and_truncate_world)
            self.logger.info(
                "Server '%s': Live world archive created: %s",
                self.server.server_name,
                target_mcworld_file_path,
            )

    async def export_world(
        self, world_dir_name: str, target_mcworld_file_path: str
    ) -> None:
        """Export a world to the requested ``.mcworld`` path.

        Use save hold/query/resume for a running active world. Replace an existing
        export and clean temporary archive files.
        """
        async with self.server.operation_lock:
            if not isinstance(world_dir_name, str) or not world_dir_name:
                raise MissingArgumentError(
                    "Source world directory name cannot be empty and must be a string."
                )
            if not target_mcworld_file_path:
                raise MissingArgumentError("Target .mcworld file path cannot be empty.")
            full_source_world_dir = str(
                resolve_contained_path(
                    self._worlds_base_dir_in_server,
                    world_dir_name,
                    single_segment=True,
                )
            )
            mcworld_filename = os.path.basename(target_mcworld_file_path)
            self.logger.debug(
                "Server '%s': Exporting world '%s' to .mcworld file '%s'.",
                self.server.server_name,
                world_dir_name,
                mcworld_filename,
            )
            if not await aiofiles.ospath.isdir(full_source_world_dir):
                raise AppFileNotFoundError(
                    full_source_world_dir, "Source world directory"
                )
            target_parent_dir = os.path.dirname(target_mcworld_file_path)
            if target_parent_dir:
                try:
                    await run_in_thread(os.makedirs, target_parent_dir, exist_ok=True)
                except OSError as e:
                    raise FileOperationError(
                        f"Cannot create target directory '{target_parent_dir}': {e}"
                    ) from e
            is_running = await self.server.is_running(force_scan=True)
            active_world_name = await self.server.get_world_name()
            if (
                is_running
                and active_world_name
                and (world_dir_name == active_world_name)
            ):
                await self._live_export_world(world_dir_name, target_mcworld_file_path)
                return
            try:
                await run_in_thread(
                    atomic_world_archive,
                    full_source_world_dir,
                    target_mcworld_file_path,
                    max_workers=get_io_workers(self.server.settings),
                )
            except OSError as error:
                raise BackupRestoreError(
                    f"Failed to create .mcworld for server '{self.server.server_name}': {error}"
                ) from error

    async def import_world(self, mcworld_backup_file_path: str) -> str:
        """Replace the active world from a validated archive and return its name.

        Extraction failure preserves the existing world.
        """
        async with self.server.operation_lock:
            if await self.server.is_running():
                raise ServerRunningError(
                    f"Cannot import world for server '{self.server.server_name}' while the server is running. Stop the server first."
                )
            if (
                not isinstance(mcworld_backup_file_path, str)
                or not mcworld_backup_file_path
            ):
                raise MissingArgumentError(
                    ".mcworld backup file path cannot be empty and must be a string."
                )
            mcworld_filename = os.path.basename(mcworld_backup_file_path)
            self.logger.debug(
                "Server '%s': Importing active world from backup '%s'.",
                self.server.server_name,
                mcworld_filename,
            )
            if not await aiofiles.ospath.isfile(mcworld_backup_file_path):
                raise AppFileNotFoundError(
                    mcworld_backup_file_path, ".mcworld backup file"
                )
            try:
                active_world_dir_name = str(await self.server.get_world_name())
                self.logger.debug(
                    "Target active world name for server '%s' is '%s'.",
                    self.server.server_name,
                    active_world_dir_name,
                )
            except (AppFileNotFoundError, ConfigParseError, Exception) as e:
                raise BackupRestoreError(
                    f"Cannot import world: Failed to get active world name for '{self.server.server_name}'."
                ) from e
            try:
                await self.extract_mcworld(
                    mcworld_backup_file_path, active_world_dir_name
                )
                self.logger.info(
                    "Server '%s': Active world import from '%s' completed successfully into '%s'.",
                    self.server.server_name,
                    mcworld_filename,
                    active_world_dir_name,
                )
                return active_world_dir_name
            except (
                AppFileNotFoundError,
                ExtractError,
                FileOperationError,
                MissingArgumentError,
                Exception,
            ) as e_extract:
                raise BackupRestoreError(
                    f"World import for server '{self.server.server_name}' failed into '{active_world_dir_name}': {e_extract}"
                ) from e_extract

    async def delete_world(self) -> bool:
        """Permanently delete the active world; absence also counts as success.

        The server normally regenerates that world at its next start.
        """
        async with self.server.operation_lock:
            try:
                active_world_dir = await self._get_active_world_directory_path()
                active_world_name = os.path.basename(active_world_dir)
            except (AppFileNotFoundError, ConfigParseError, Exception) as e:
                log_operation_error(
                    self.logger,
                    "Server '%s': Cannot delete active world, failed to determine path: %s",
                    self.server.server_name,
                    e,
                    error=e,
                )
                raise
            self.logger.debug(
                "Deleting active world '%s' for server '%s'.",
                active_world_dir,
                self.server.server_name,
            )
            if not await aiofiles.ospath.exists(active_world_dir):
                self.logger.debug(
                    "Server '%s': Active world directory '%s' does not exist. Nothing to delete.",
                    self.server.server_name,
                    active_world_dir,
                )
                return True
            if not await aiofiles.ospath.isdir(active_world_dir):
                raise FileOperationError(
                    f"Path for active world '{active_world_name}' is not a directory: {active_world_dir}"
                )
            success = await system_base.delete_path_robustly(
                active_world_dir,
                f"active world directory '{active_world_name}' for server '{self.server.server_name}'",
            )
            if success:
                self.logger.info(
                    "Server '%s': Successfully deleted active world directory '%s'.",
                    self.server.server_name,
                    active_world_dir,
                )
            else:
                raise FileOperationError(
                    f"Failed to completely delete active world directory '{active_world_name}' for server '{self.server.server_name}'. Check logs."
                )
            return success

    async def has_world_icon(self) -> bool:
        """Return whether the active world has a regular ``world_icon.jpeg`` file."""
        icon_path = await self.get_world_icon_filesystem_path()
        if icon_path and await aiofiles.ospath.isfile(icon_path):
            self.logger.debug(
                "Server '%s': World icon found at '%s'.",
                self.server.server_name,
                icon_path,
            )
            return True
        if icon_path:
            self.logger.debug(
                "Server '%s': World icon not found or is not a file at determined path '%s'.",
                self.server.server_name,
                icon_path,
            )
        return False

    @property
    def world_icon_filename(self) -> str:
        """str: The standard filename for a world's icon image (``world_icon.jpeg``)."""
        return "world_icon.jpeg"

    async def get_world_icon_filesystem_path(self) -> Optional[str]:
        """Optional[str]: The absolute filesystem path to the world icon for the active world.

        This is constructed by joining the active world's directory path (from
        :meth:`._get_active_world_directory_path`) with the standard icon filename
        (:attr:`.world_icon_filename`).

        Returns ``None`` if the active world directory path cannot be determined
        (e.g., if ``get_world_name()`` fails or is unavailable).
        """
        try:
            active_world_dir = await self._get_active_world_directory_path()
            return os.path.join(active_world_dir, self.world_icon_filename)
        except (AppFileNotFoundError, ConfigParseError, Exception) as e:
            self.logger.warning(
                "Server '%s': Cannot determine world icon path because active world name is unavailable: %s",
                self.server.server_name,
                e,
            )
            return None
