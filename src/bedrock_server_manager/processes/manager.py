"""Generic async process manager driven by :class:`~.spec.ProcessSpec`."""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .process import read_pid_from_file, remove_pid_file_if_exists, write_pid_to_file
from .spec import ProcessSpec

logger = logging.getLogger(__name__)
OutputCallback = Callable[[bytes], Any]


class ProcessManager:
    """Manage the lifecycle of a single OS process described by :class:`ProcessSpec`.

    Serializes startup and shutdown transitions, drains piped output streams when
    callbacks are attached, and rolls back child processes if initialization fails.
    """

    def __init__(self, spec: ProcessSpec) -> None:
        self.spec = spec
        self._process: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._drain_tasks: list[asyncio.Task[None]] = []

    @property
    def pid(self) -> int | None:
        """Return the OS process ID when a process has been started."""
        return self._process.pid if self._process is not None else None

    @property
    def returncode(self) -> int | None:
        """Return the exit code if the process has terminated, else ``None``."""
        return self._process.returncode if self._process is not None else None

    def is_running(self) -> bool:
        """Return ``True`` while the managed child process is still alive."""
        return self._process is not None and self._process.returncode is None

    async def _drain_stream(
        self,
        stream: asyncio.StreamReader,
        callback: OutputCallback,
    ) -> None:
        try:
            while True:
                chunk = await stream.readline()
                if not chunk:
                    break
                try:
                    result = callback(chunk)
                    if inspect.isawaitable(result):
                        await result
                except Exception:
                    logger.warning(
                        "Output callback failed for process '%s'",
                        self.spec.name,
                        exc_info=True,
                    )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug(
                "Stream reader stopped for process '%s'",
                self.spec.name,
                exc_info=True,
            )

    async def _finish_drain_tasks(self, *, cancel: bool = False) -> None:
        tasks = list(self._drain_tasks)
        self._drain_tasks.clear()
        if not tasks:
            return
        if cancel:
            for task in tasks:
                if not task.done():
                    task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _cleanup_pid_file(self, expected_pid: int | None) -> None:
        if self.spec.pid_file is None:
            return
        try:
            if expected_pid is not None:
                current = await read_pid_from_file(str(self.spec.pid_file))
                if current is not None and current != expected_pid:
                    return
            await remove_pid_file_if_exists(str(self.spec.pid_file))
        except Exception:
            logger.warning(
                "Failed to remove PID file '%s' for process '%s'",
                self.spec.pid_file,
                self.spec.name,
                exc_info=True,
            )

    async def _terminate_and_reap(
        self,
        proc: asyncio.subprocess.Process,
        *,
        timeout: float = 5.0,
    ) -> int:
        if proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=timeout)
            except TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
        return proc.returncode if proc.returncode is not None else -1

    async def start(
        self,
        *,
        stdout: int | None = asyncio.subprocess.DEVNULL,
        stderr: int | None = asyncio.subprocess.DEVNULL,
        on_stdout: OutputCallback | None = None,
        on_stderr: OutputCallback | None = None,
    ) -> int:
        """Spawn the configured process and optionally persist its PID file.

        Defaults to ``DEVNULL`` for stdout/stderr so high-volume output cannot
        deadlock unread pipes. Provide ``on_stdout``/``on_stderr`` to stream
        lines asynchronously, or pass explicit file handles / ``None`` (inherit).

        If PID persistence fails or startup is cancelled, the child process is
        terminated and reaped before the error propagates.

        :raises RuntimeError: When the process is already running.
        """
        async with self._lock:
            if self.is_running():
                raise RuntimeError(f"Process '{self.spec.name}' is already running")
            await self._finish_drain_tasks(cancel=True)

            eff_stdout = asyncio.subprocess.PIPE if on_stdout is not None else stdout
            eff_stderr = asyncio.subprocess.PIPE if on_stderr is not None else stderr

            env = os.environ.copy()
            env.update(self.spec.env)
            if self.spec.guard_variable:
                env[self.spec.guard_variable] = "1"
            cwd = Path(self.spec.working_directory)
            cwd.mkdir(parents=True, exist_ok=True)

            proc = await asyncio.create_subprocess_exec(
                *self.spec.command(),
                cwd=str(cwd),
                env=env,
                stdout=eff_stdout,
                stderr=eff_stderr,
            )
            try:
                if self.spec.pid_file is not None:
                    await write_pid_to_file(str(self.spec.pid_file), proc.pid)
                if on_stdout is not None and proc.stdout is not None:
                    self._drain_tasks.append(
                        asyncio.create_task(
                            self._drain_stream(proc.stdout, on_stdout),
                            name=f"process-stdout:{self.spec.name}",
                        )
                    )
                if on_stderr is not None and proc.stderr is not None:
                    self._drain_tasks.append(
                        asyncio.create_task(
                            self._drain_stream(proc.stderr, on_stderr),
                            name=f"process-stderr:{self.spec.name}",
                        )
                    )
                self._process = proc
                return proc.pid
            except BaseException:
                await asyncio.shield(self._finish_drain_tasks(cancel=True))
                await asyncio.shield(self._terminate_and_reap(proc))
                await asyncio.shield(self._cleanup_pid_file(proc.pid))
                self._process = None
                raise

    async def wait(self, timeout: float | None = None) -> int:
        """Wait for the managed process to exit and clean up its PID file."""
        proc = self._process
        if proc is None:
            raise RuntimeError(f"Process '{self.spec.name}' has not been started")
        try:
            code = await asyncio.wait_for(proc.wait(), timeout=timeout)
        finally:
            if proc.returncode is not None:
                await self._finish_drain_tasks(cancel=False)
                async with self._lock:
                    if self._process is proc:
                        await self._cleanup_pid_file(proc.pid)
        return code

    async def stop(self, timeout: float = 10.0) -> int | None:
        """Gracefully terminate the process, escalating to ``kill()`` on timeout."""
        async with self._lock:
            proc = self._process
            if proc is None:
                return None
            code = await self._terminate_and_reap(proc, timeout=timeout)
            await self._finish_drain_tasks(cancel=False)
            await self._cleanup_pid_file(proc.pid)
            return code
