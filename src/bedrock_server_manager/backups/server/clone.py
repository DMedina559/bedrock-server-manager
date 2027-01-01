"""Prepare an isolated destination without automatically applying a restore."""

import json
from pathlib import Path
from uuid import uuid4

from ...credentials import key_id, private_directory
from ...error import BackupRestoreError
from ...foundation.concurrency import run_in_thread
from ...foundation.io import temporary_directory
from ...models.backup_restore import PrepareBackupCopyResponse
from ...models.install import InstallNewServerRequest
from ...utils.server import core_validate_server_name_format
from ..kernel.archive import publish_archive, write_archive
from ..kernel.models import PREFIXES
from ..kernel.protocols import ServerInstaller
from .unified import inventory


def _is_port_property_line(line: str) -> tuple[str | None, str]:
    """Extract normalized key and value for server-port / server-portv6 property lines."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        return None, ""
    key, _, value = stripped.partition("=")
    norm_key = key.strip()
    if norm_key in ("server-port", "server-portv6"):
        return norm_key, value.strip()
    return None, ""


async def prepare_copy(
    request,
    context,
    *,
    server_installer: ServerInstaller,
) -> PrepareBackupCopyResponse:

    core_validate_server_name_format(request.target_server)
    if request.target_server in context.state.servers.servers:
        raise BackupRestoreError("Choose a new, unused server name.")
    target_directory = (
        Path(context.settings.get("paths.servers")) / request.target_server
    )
    if await run_in_thread(target_directory.exists):
        raise BackupRestoreError(
            "Destination directory already exists; choose an unused server name."
        )
    source = context.get_server(request.server_name, require_installation=False).backups
    async with source.server.operation_lock:
        archive = await run_in_thread(source.resolve_backup, request.backup_id)
        key = request.recovery_key.get_secret_value() if request.recovery_key else None
        password = await run_in_thread(source._password, archive, key)
        async with temporary_directory(
            prefix=".bsm-copy-stage-", parent=archive.parent
        ) as directory:
            staging = Path(directory)
            manifest = await run_in_thread(
                source.unpack_snapshot, archive, staging, password
            )
            if manifest.components.get("server_directory") == "included":
                raise BackupRestoreError(
                    "Use a selected-components backup to prepare a separate server copy."
                )
            if manifest.components["server.properties"] != "included":
                raise BackupRestoreError("A server copy requires server.properties.")
            # Refuse conflicting ports before installing anything.
            for name in context.state.servers.servers:
                server = context.get_server(name, require_installation=False)
                properties = Path(server.paths.server_properties_path)
                if not await run_in_thread(properties.is_file):
                    continue
                text = await run_in_thread(properties.read_text, encoding="utf-8-sig")
                for line in text.splitlines():
                    prop_key, prop_val = _is_port_property_line(line)
                    if prop_key is not None and prop_val in (
                        str(request.server_port),
                        str(request.server_portv6),
                    ):
                        raise BackupRestoreError(
                            "Choose ports that are not used by another registered server."
                        )
            await context.task_manager.report_stage(
                "Installing stopped destination server"
            )
            result = await server_installer(
                InstallNewServerRequest(
                    server_name=request.target_server,
                    target_version=request.target_version,
                ),
                app_context=context,
            )
            if result.status != "success":
                raise BackupRestoreError("Destination installation did not complete.")
            destination = context.get_server(request.target_server).backups
            async with destination.server.operation_lock:
                properties = staging / PREFIXES["server.properties"]
                text = await run_in_thread(properties.read_text, encoding="utf-8-sig")
                lines = [
                    line
                    for line in text.splitlines()
                    if _is_port_property_line(line)[0] is None
                ]
                lines.extend(
                    (
                        f"server-port={request.server_port}",
                        f"server-portv6={request.server_portv6}",
                    )
                )
                await run_in_thread(
                    properties.write_text, "\n".join(lines) + "\n", encoding="utf-8"
                )
                if manifest.components["bsm_settings"] == "included":
                    path = staging / PREFIXES["bsm_settings"]
                    exported = json.loads(await run_in_thread(path.read_bytes))
                    exported["autostart"] = False
                    await run_in_thread(
                        path.write_text, json.dumps(exported), encoding="utf-8"
                    )
                files, directories = await run_in_thread(
                    inventory, staging, manifest.components
                )
                manifest = manifest.model_copy(
                    update={
                        "backup_id": uuid4(),
                        "files": files,
                        "directories": directories,
                        "warnings": [
                            *manifest.warnings,
                            "Prepared copy uses new ports and disables autostart; review before restoring.",
                        ],
                    }
                )
                root = await run_in_thread(
                    private_directory, Path(destination._directory())
                )
                filename = (
                    manifest.created_at.strftime("%Y%m%dT%H%M%SZ")
                    + "_"
                    + uuid4().hex
                    + ".bsmbackup"
                )
                temporary = staging / "copy.bsmbackup"
                await run_in_thread(
                    write_archive,
                    staging,
                    temporary,
                    manifest,
                    password,
                    None if password is None else key_id(password),
                )
                verify = await run_in_thread(private_directory, staging / "verify-copy")
                await run_in_thread(
                    destination.unpack_snapshot, temporary, verify, password
                )
                await run_in_thread(publish_archive, temporary, root / filename)
                await run_in_thread(
                    destination._record_verified, root / filename, manifest
                )
                await destination.pin_snapshot(filename, True)
    return PrepareBackupCopyResponse(
        server_name=request.target_server,
        backup_id=filename,
        message="Stopped destination prepared. Review and restore the copied archive on that server. The archive is pinned; no restore has run.",
    )
