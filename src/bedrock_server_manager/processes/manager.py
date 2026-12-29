"""Generic async process manager driven by :class:`~.spec.ProcessSpec`."""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from .process import read_pid_from_file, remove_pid_file_if_exists, write_pid_to_file
from .spec import ProcessSpec

logger = logging.getLogger(__name__)
OutputCallback = Callable[[bytes], Any]
DEFAULT_READ_CHUNK_SIZE = 65_536


@dataclass
class ProcessRuntime:
    """Per-generation ownership record for a spawned subprocess and its drain tasks."""

    process: asyncio.subprocess.Process
    generation: str = field(default_factory=lambda: uuid4().hex)
    drain_tasks: list[asyncio.Task[None]] = field(default_factory=list)


class ProcessManager:
    """Manage the lifecycle of a single OS process described by :class:`ProcessSpec`.

    Serializes startup and shutdown transitions, drains piped output streams in
    bounded chunks per process generation, and rolls back child processes if
    initialization fails.
    """

    def __init__(self, spec: ProcessSpec) -> None:
        self.spec = spec
        self._runtime: ProcessRuntime | None = None
        self._lock = asyncio.Lock()
        self._pending_cleanup_tasks: set[asyncio.Task[None]] = set()

    @property
    def pending_cleanup_count(self) -> int:
        """Number of cancellation-resistant drain tasks still finishing in the background."""
        return len(self._pending_cleanup_tasks)

    @property
    def pid(self) -> int | None:
        """Return the OS process ID when a process has been started."""
        return self._runtime.process.pid if self._runtime is not None else None

    @property
    def generation(self) -> str | None:
        """Return the active runtime generation token, if any."""
        return self._runtime.generation if self._runtime is not None else None

    @property
    def returncode(self) -> int | None:
        """Return the exit code if the process has terminated, else ``None``."""
        return self._runtime.process.returncode if self._runtime is not None else None

    def is_running(self) -> bool:
        """Return ``True`` while the managed child process is still alive."""
        return self._runtime is not None and self._runtime.process.returncode is None

    async def _drain_stream(
        self,
        stream: asyncio.StreamReader,
        callback: OutputCallback,
    ) -> None:
        try:
            while True:
                chunk = await stream.read(DEFAULT_READ_CHUNK_SIZE)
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

    def _track_pending_cleanup(self, task: asyncio.Task[None]) -> None:
        if task.done() or task in self._pending_cleanup_tasks:
            return
        self._pending_cleanup_tasks.add(task)

        def _done(finished: asyncio.Task[None]) -> None:
            self._pending_cleanup_tasks.discard(finished)
            if not finished.cancelled():
                finished.exception()

        task.add_done_callback(_done)

    @staticmethod
    def _close_process_transports(proc: asyncio.subprocess.Process) -> None:
        """Explicitly close subprocess pipe transports to prevent FD leaks (SA-19)."""
        transport = getattr(proc, "_transport", None)
        if transport is None:
            return
        get_pipe = getattr(transport, "get_pipe_transport", None)
        if callable(get_pipe):
            for fd in (0, 1, 2):
                pipe = get_pipe(fd)
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
        try:
            transport.close()
        except Exception:
            pass

    async def _finish_drain_tasks(
        self,
        runtime: ProcessRuntime,
        *,
        cancel: bool = False,
        timeout: float | None = 2.0,
    ) -> None:
        tasks = list(runtime.drain_tasks)
        runtime.drain_tasks.clear()
        if not tasks:
            return
        try:
            grace = 0.25 if timeout is None else max(0.05, min(0.25, timeout))
            if cancel:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                _, still_pending = await asyncio.wait(tasks, timeout=grace)
                for task in still_pending:
                    self._track_pending_cleanup(task)
                return
            wait_budget = 2.0 if timeout is None else max(0.0, timeout)
            if wait_budget > 0:
                _, pending = await asyncio.wait(tasks, timeout=wait_budget)
            else:
                pending = {task for task in tasks if not task.done()}
            if pending:
                for task in pending:
                    task.cancel()
                _, still_pending = await asyncio.wait(pending, timeout=grace)
                for task in still_pending:
                    self._track_pending_cleanup(task)
        except BaseException:
            # The runtime list was cleared above. Keep ownership even when
            # the caller is cancelled while waiting for output callbacks.
            for task in tasks:
                if not task.done():
                    task.cancel()
                    self._track_pending_cleanup(task)
            raise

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

    @staticmethod
    async def _shielded_step(coro: Any) -> Any:
        task = asyncio.ensure_future(coro)
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
        try:
            return task.result()
        finally:
            if cancelled:
                raise asyncio.CancelledError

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
        bounded 64 KiB chunks asynchronously, or pass explicit file handles or
        ``None`` (inherit). Passing ``PIPE`` without a corresponding callback is
        rejected to prevent pipe deadlocks.

        If PID persistence fails or startup is cancelled, the child process is
        terminated and reaped before the error propagates.

        :raises RuntimeError: When the process is already running.
        :raises ValueError: When ``PIPE`` is passed without a matching output callback.
        """
        if stdout == asyncio.subprocess.PIPE and on_stdout is None:
            raise ValueError(
                "stdout=PIPE requires an on_stdout callback to prevent pipe deadlocks"
            )
        if stderr == asyncio.subprocess.PIPE and on_stderr is None:
            raise ValueError(
                "stderr=PIPE requires an on_stderr callback to prevent pipe deadlocks"
            )

        async with self._lock:
            if self.is_running():
                raise RuntimeError(f"Process '{self.spec.name}' is already running")
            if self._runtime is not None:
                await self._finish_drain_tasks(self._runtime, cancel=True)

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
            runtime = ProcessRuntime(process=proc)
            try:
                # Attach stream drainers immediately so high-volume child output
                # cannot block pipes while PID persistence runs or rolls back (SA-17).
                if on_stdout is not None and proc.stdout is not None:
                    runtime.drain_tasks.append(
                        asyncio.create_task(
                            self._drain_stream(proc.stdout, on_stdout),
                            name=f"process-stdout:{self.spec.name}:{runtime.generation[:8]}",
                        )
                    )
                if on_stderr is not None and proc.stderr is not None:
                    runtime.drain_tasks.append(
                        asyncio.create_task(
                            self._drain_stream(proc.stderr, on_stderr),
                            name=f"process-stderr:{self.spec.name}:{runtime.generation[:8]}",
                        )
                    )
                if self.spec.pid_file is not None:
                    await write_pid_to_file(str(self.spec.pid_file), proc.pid)
                self._runtime = runtime
                return proc.pid
            except BaseException:
                # Terminate & reap while drain tasks remain active, then stop drainers.
                cancelled = False
                for step in (
                    self._terminate_and_reap(proc),
                    self._finish_drain_tasks(runtime, cancel=True, timeout=0.25),
                ):
                    try:
                        await self._shielded_step(step)
                    except asyncio.CancelledError:
                        cancelled = True
                self._close_process_transports(proc)
                try:
                    await self._shielded_step(self._cleanup_pid_file(proc.pid))
                except asyncio.CancelledError:
                    cancelled = True
                self._runtime = None
                if cancelled:
                    raise asyncio.CancelledError
                raise

    async def wait(self, timeout: float | None = None) -> int:
        """Wait for the managed process to exit and clean up its generation."""
        runtime = self._runtime
        if runtime is None:
            raise RuntimeError(f"Process '{self.spec.name}' has not been started")
        try:
            code = await asyncio.wait_for(runtime.process.wait(), timeout=timeout)
        finally:
            if runtime.process.returncode is not None:
                cancelled = False
                async with self._lock:
                    try:
                        await self._shielded_step(
                            self._finish_drain_tasks(runtime, cancel=False)
                        )
                    except asyncio.CancelledError:
                        cancelled = True
                    self._close_process_transports(runtime.process)
                    if self._runtime is runtime:
                        try:
                            await self._shielded_step(
                                self._cleanup_pid_file(runtime.process.pid)
                            )
                        except asyncio.CancelledError:
                            cancelled = True
                if cancelled:
                    raise asyncio.CancelledError
        return code

    async def stop(self, timeout: float = 10.0) -> int | None:
        """Gracefully terminate the process within ``timeout`` total seconds."""
        async with self._lock:
            runtime = self._runtime
            if runtime is None:
                return None
            deadline = time.monotonic() + max(0.0, timeout)
            cancelled = False
            code: int | None
            try:
                code = await self._shielded_step(
                    self._terminate_and_reap(runtime.process, timeout=timeout)
                )
            except asyncio.CancelledError:
                cancelled = True
                code = runtime.process.returncode
            remaining = max(0.0, deadline - time.monotonic())
            try:
                await self._shielded_step(
                    self._finish_drain_tasks(
                        runtime, cancel=(remaining == 0.0), timeout=min(remaining, 2.0)
                    )
                )
            except asyncio.CancelledError:
                cancelled = True
            self._close_process_transports(runtime.process)
            try:
                await self._shielded_step(self._cleanup_pid_file(runtime.process.pid))
            except asyncio.CancelledError:
                cancelled = True
            if cancelled:
                raise asyncio.CancelledError
            return code
