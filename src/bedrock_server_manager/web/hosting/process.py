"""Local CLI process control using runtime credentials and explicit paths."""

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import psutil
from httpx2 import AsyncClient, TransportError
from pydantic import BaseModel, ConfigDict, ValidationError

from ...backups.kernel.protocols import register_default_offline_checker
from ...core.system import process as processes
from ...error import (
    BSMError,
    OperationConflictError,
    ServerProcessError,
    ServerStartError,
    ServerStopError,
)
from .control import ControlFiles, ControlRecord
from .runtime import RestartResponse, ShutdownResponse, WebRunOptions, WebRuntime

_detached_children: set[subprocess.Popen] = set()


class WebProcessPaths(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config_dir: str
    data_dir: str
    db_url: str

    @property
    def runtime_dir(self) -> Path:
        return Path(self.config_dir) / "runtime"

    @property
    def control_file(self) -> Path:
        return self.runtime_dir / "web_server.control.json"

    @property
    def pid_file(self) -> Path:
        return self.runtime_dir / "web_server.pid"


def read_control(paths: WebProcessPaths) -> ControlRecord | None:
    last_permission_error: PermissionError | None = None
    for attempt in range(5):
        try:
            return ControlRecord.model_validate_json(paths.control_file.read_text())
        except FileNotFoundError:
            return None
        except PermissionError as error:
            last_permission_error = error
            if attempt < 4:
                time.sleep(0.02 * (attempt + 1))
                continue
            break
        except (OSError, UnicodeError, ValueError) as error:
            raise ServerProcessError("Invalid web runtime control file") from error
    raise ServerProcessError(
        "Invalid web runtime control file"
    ) from last_permission_error


async def verify_web_owner(
    paths: WebProcessPaths, pid: int, record: ControlRecord | None = None
) -> psutil.Process:
    """Verify the host command, configuration and recorded process generation."""

    def verify():
        process = psutil.Process(pid)
        arguments = process.cmdline()
        command = any(
            Path(arg).name.lower()
            in {"bedrock-server-manager", "bedrock-server-manager.exe"}
            for arg in arguments
        ) or any(
            pair == ("-m", "bedrock_server_manager")
            for pair in zip(arguments, arguments[1:])
        )
        if not command or not any(
            pair == ("web", "start") for pair in zip(arguments, arguments[1:])
        ):
            raise ServerProcessError("PID does not identify a BSM web host")
        if record is not None:
            if record.created_at is None or record.config_dir is None:
                raise ServerProcessError(
                    "Control record lacks process-generation identity; refusing forced termination"
                )
            if (
                Path(record.config_dir).resolve() != Path(paths.config_dir).resolve()
                or abs(process.create_time() - record.created_at) > 0.001
            ):
                raise ServerProcessError(
                    "Web process generation or configuration differs"
                )
        else:
            if "--config-dir" not in arguments:
                raise ServerProcessError(
                    "Legacy process configuration cannot be verified"
                )
            index = arguments.index("--config-dir")
            if (
                index + 1 >= len(arguments)
                or Path(arguments[index + 1]).resolve()
                != Path(paths.config_dir).resolve()
            ):
                raise ServerProcessError("Legacy process configuration differs")
        return process

    try:
        return await asyncio.to_thread(verify)
    except (psutil.Error, OSError) as error:
        raise ServerProcessError("Could not verify web process identity") from error


async def force_stop_verified(
    paths: WebProcessPaths, pid: int, record: ControlRecord | None = None
) -> None:
    """Terminate the verified process object, retaining its PID-reuse protection."""
    process = await verify_web_owner(paths, pid, record)

    def terminate():
        try:
            process.terminate()
            try:
                process.wait(timeout=5)
            except psutil.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        except psutil.NoSuchProcess:
            return
        except (psutil.Error, OSError) as error:
            raise ServerStopError(
                "Verified web process could not be stopped"
            ) from error

    await asyncio.to_thread(terminate)


async def start_detached(
    paths: WebProcessPaths, options: WebRunOptions, *, timeout: float = 30
) -> int:
    instance_id = uuid4().hex
    command = [
        sys.executable,
        "-m",
        "bedrock_server_manager",
        "--config-dir",
        paths.config_dir,
        "--data-dir",
        paths.data_dir,
        "--db-url",
        paths.db_url,
        "web",
        "start",
        "--mode",
        "direct",
        "--hosting-mode",
        "detached",
        "--instance-id",
        instance_id,
    ]
    if options.host is not None:
        command.extend(["--host", options.host])
    if options.port is not None:
        command.extend(["--port", str(options.port)])
    if options.debug:
        command.append("--debug")

    def _probe_control() -> None:
        probe = ControlFiles(paths.config_dir, WebRuntime())
        probe.acquire()
        probe.close()

    await asyncio.to_thread(_probe_control)
    for previous in list(_detached_children):
        if previous.poll() is not None:
            _detached_children.discard(previous)
    spawn = asyncio.create_task(
        asyncio.to_thread(
            processes.GuardedProcess(command).popen,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=(
                getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            ),
            start_new_session=os.name != "nt",
            close_fds=True,
        )
    )
    child = None
    try:
        child = await asyncio.shield(spawn)
        async with AsyncClient(timeout=1, trust_env=False) as client:
            async with asyncio.timeout(timeout):
                while True:
                    if child.poll() is not None:
                        raise ServerStartError(
                            "Detached web runtime exited before HTTP readiness; inspect the application log"
                        )
                    record = await asyncio.to_thread(read_control, paths)
                    if record is not None:
                        if record.instance_id != instance_id:
                            raise OperationConflictError(
                                "Another web runtime owns this configuration"
                            )
                        try:
                            response = await client.get(
                                record.url.removesuffix("/runtime/shutdown") + "/info"
                            )
                            if response.status_code == 200:
                                _detached_children.add(child)
                                return record.pid
                        except TransportError:
                            pass
                    await asyncio.sleep(0.05)
    except BaseException as error:
        while not spawn.done():
            try:
                await asyncio.shield(spawn)
            except asyncio.CancelledError:
                continue
        if child is None:
            child = spawn.result()

        def terminate_child() -> None:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)

        cleanup = asyncio.create_task(
            asyncio.to_thread(terminate_child), name="detached-web-rollback"
        )
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                continue
        cleanup.result()
        if isinstance(error, TimeoutError):
            raise ServerStartError(
                "Detached web runtime did not become ready before the startup deadline"
            ) from error
        raise


async def stop_local(
    paths: WebProcessPaths, *, timeout: float = 180, force: bool = False
) -> str:
    record = await asyncio.to_thread(read_control, paths)
    if record is None:
        pid_file = paths.pid_file
        if not await asyncio.to_thread(pid_file.exists):
            legacy_pid_file = Path(paths.config_dir) / "web_server.pid"
            if await asyncio.to_thread(legacy_pid_file.exists):
                pid_file = legacy_pid_file
            else:
                return "Web server not running."
        if not force:
            raise ServerStopError(
                "No graceful runtime control record; use --force only for a verified legacy process"
            )
        pid = await processes.read_pid_from_file(str(pid_file))
        if pid == os.getpid():
            raise ServerProcessError("Refusing to terminate the current process")
        if pid is None or not await processes.is_process_running(pid):
            await asyncio.to_thread(pid_file.unlink, missing_ok=True)
            return "Web server not running (stale PID removed)."
        await force_stop_verified(paths, pid)
        await asyncio.to_thread(pid_file.unlink, missing_ok=True)
        return "Web server stopped by forced termination."
    try:
        async with AsyncClient(timeout=5, trust_env=False) as client:
            response = await client.post(
                record.url,
                json={},
                headers={"X-BSM-Shutdown-Token": record.token.get_secret_value()},
            )
        if response.status_code != 202:
            raise ServerStopError(f"Shutdown rejected (HTTP {response.status_code})")
        try:
            receipt = ShutdownResponse.model_validate(response.json())
        except (ValueError, ValidationError) as error:
            raise ServerStopError(
                "Invalid shutdown response; runtime records retained"
            ) from error
        if receipt.instance_id != record.instance_id or receipt.pid != record.pid:
            raise ServerStopError("Shutdown response belongs to another runtime")
        async with asyncio.timeout(timeout):
            while True:
                current = await asyncio.to_thread(read_control, paths)
                if current is None or current.instance_id != record.instance_id:
                    return "Web server stopped gracefully."
                await asyncio.sleep(0.05)
    except (TransportError, TimeoutError) as error:
        if not force:
            raise ServerStopError(
                "Graceful web shutdown failed; runtime records retained"
            ) from error
        if record.pid == os.getpid():
            raise ServerProcessError("Refusing to terminate the current process")
        await force_stop_verified(paths, record.pid, record)
        current = await asyncio.to_thread(read_control, paths)
        if current is not None and current.instance_id == record.instance_id:
            await asyncio.to_thread(paths.control_file.unlink, missing_ok=True)
            await asyncio.to_thread(paths.pid_file.unlink, missing_ok=True)
        return "Web server stopped by forced termination."


async def restart_local(config_dir: str, *, timeout: float = 180.0) -> str:
    """Request a graceful restart of the local web runtime and await readiness."""
    paths = WebProcessPaths(
        config_dir=config_dir,
        data_dir=config_dir,
        db_url="sqlite:///:memory:",
    )
    record = await asyncio.to_thread(read_control, paths)
    if record is None:
        raise BSMError("Web server is not running.")
    if record.restart_token is None or not record.restart_token.get_secret_value():
        raise BSMError("Running web runtime does not expose local restart control.")
    try:
        async with AsyncClient(
            timeout=5, trust_env=False, follow_redirects=False
        ) as client:
            response = await client.post(
                record.restart_url,
                json={},
                headers={
                    "X-BSM-Restart-Token": record.restart_token.get_secret_value()
                },
            )
    except (TransportError, OSError, TimeoutError) as error:
        raise BSMError(f"Could not contact local web runtime: {error}") from error

    if response.status_code == 503:
        raise BSMError("Web runtime restart is not supported by the running host.")
    if response.status_code == 429:
        raise BSMError("Web runtime restart rate limit exceeded; try again later.")
    if response.status_code == 409:
        raise BSMError("Web runtime cannot restart in its current state.")
    if response.status_code != 202:
        raise BSMError(f"Restart rejected (HTTP {response.status_code})")

    try:
        receipt = RestartResponse.model_validate(response.json())
    except (ValueError, ValidationError) as error:
        raise BSMError("Invalid restart response from web runtime.") from error
    if (
        receipt.instance_id != record.instance_id
        or receipt.pid != record.pid
        or not receipt.restart_requested
    ):
        raise BSMError("Restart response belongs to another runtime.")

    def _pid_alive(pid: int) -> bool:
        try:
            proc = psutil.Process(pid)
            return bool(proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE)
        except psutil.Error:
            return False

    try:
        async with asyncio.timeout(timeout):
            dead_polls = 0
            while True:
                current = await asyncio.to_thread(read_control, paths)
                if current is not None and current.instance_id != record.instance_id:
                    health = await check_local_health(config_dir, timeout=5.0)
                    payload = health.payload or {}
                    if (
                        health.status_code == 200
                        and payload.get("instance_id") == current.instance_id
                        and payload.get("ready") is True
                        and payload.get("lifecycle") == "ready"
                    ):
                        if health.healthy:
                            return "Web server restarted gracefully."
                        return (
                            "Web server restarted (application ready; health degraded)."
                        )
                elif current is None:
                    if not await asyncio.to_thread(_pid_alive, record.pid):
                        dead_polls += 1
                        if dead_polls >= 4:
                            raise ServerStartError(
                                "Web runtime exited during restart; inspect the application log"
                            )
                    else:
                        dead_polls = 0
                await asyncio.sleep(0.05)
    except TimeoutError as error:
        raise ServerStartError(
            "Web runtime did not become ready before the restart deadline"
        ) from error


async def check_bsm_offline(
    config_dir: str, data_dir: str = "", db_url: str = ""
) -> tuple[bool, int | None]:
    """Check whether BSM is currently running. Returns (is_offline, active_pid)."""
    if not config_dir:
        return True, None
    paths = WebProcessPaths(
        config_dir=config_dir,
        data_dir=data_dir or config_dir,
        db_url=db_url or "sqlite:///:memory:",
    )
    control = read_control(paths)
    if paths.pid_file.is_file():
        try:
            pid = await processes.read_pid_from_file(str(paths.pid_file))
            if pid is not None and pid > 0:
                try:
                    proc = await verify_web_owner(paths, pid, control)
                    if proc is not None and proc.is_running():
                        return False, pid
                except Exception:
                    pass
        except Exception:
            pass
    return True, None


class LocalHealthResult(BaseModel):
    """Structured result of probing the local web runtime's /api/health endpoint."""

    model_config = ConfigDict(extra="forbid")
    healthy: bool
    reason: str
    status_code: int | None = None
    payload: dict[str, object] | None = None


async def check_local_health(
    config_dir: str, *, timeout: float = 5.0
) -> LocalHealthResult:
    """Probe the local web runtime's /api/health endpoint using its control record."""
    paths = WebProcessPaths(
        config_dir=config_dir,
        data_dir=config_dir,
        db_url="sqlite:///:memory:",
    )
    try:
        record = await asyncio.to_thread(read_control, paths)
    except ServerProcessError as error:
        return LocalHealthResult(healthy=False, reason=str(error))

    if record is None:
        return LocalHealthResult(
            healthy=False,
            reason=f"Control file not found at {paths.control_file}",
        )
    if record.readiness_token is None:
        return LocalHealthResult(
            healthy=False,
            reason="Control record is missing readiness_token",
        )
    token = record.readiness_token.get_secret_value()
    if not token:
        return LocalHealthResult(
            healthy=False,
            reason="Control record readiness_token is empty",
        )

    host = (
        "127.0.0.1"
        if record.host == "0.0.0.0"
        else "::1" if record.host == "::" else record.host
    )
    netloc = f"[{host}]" if ":" in host else host
    url = f"http://{netloc}:{record.port}/api/health"

    try:
        async with AsyncClient(
            timeout=timeout, trust_env=False, follow_redirects=False
        ) as client:
            response = await client.get(
                url,
                headers={"X-BSM-Readiness-Token": token},
            )
    except (TransportError, OSError, TimeoutError) as error:
        return LocalHealthResult(
            healthy=False,
            reason=f"Failed to reach {url}: {error}",
        )

    if response.status_code != 200:
        return LocalHealthResult(
            healthy=False,
            reason=f"Health endpoint returned HTTP {response.status_code}",
            status_code=response.status_code,
        )

    try:
        payload = response.json()
    except ValueError:
        return LocalHealthResult(
            healthy=False,
            reason="Health endpoint returned invalid JSON",
            status_code=response.status_code,
        )

    if not isinstance(payload, dict):
        return LocalHealthResult(
            healthy=False,
            reason="Health endpoint returned non-object JSON",
            status_code=response.status_code,
        )

    if (
        payload.get("instance_id") != record.instance_id
        or payload.get("pid") != record.pid
    ):
        return LocalHealthResult(
            healthy=False,
            reason="Health response process identity does not match control record",
            status_code=response.status_code,
            payload=payload,
        )

    if (
        payload.get("ready") is True
        and payload.get("lifecycle") == "ready"
        and payload.get("health") == "healthy"
    ):
        return LocalHealthResult(
            healthy=True,
            reason="Application is ready and healthy",
            status_code=response.status_code,
            payload=payload,
        )

    return LocalHealthResult(
        healthy=False,
        reason=(
            f"Application unhealthy (ready={payload.get('ready')}, "
            f"lifecycle={payload.get('lifecycle')}, health={payload.get('health')})"
        ),
        status_code=response.status_code,
        payload=payload,
    )


def _register_backup_offline_checker() -> None:

    register_default_offline_checker(check_bsm_offline)


_register_backup_offline_checker()
