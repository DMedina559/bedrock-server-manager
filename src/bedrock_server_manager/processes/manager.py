"""Generic async process manager driven by :class:`~.spec.ProcessSpec`."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from .process import remove_pid_file_if_exists, write_pid_to_file
from .spec import ProcessSpec


class ProcessManager:
    """Manage the lifecycle of a single OS process described by :class:`ProcessSpec`.

    Independent of Minecraft or any specific host application.
    """

    def __init__(self, spec: ProcessSpec) -> None:
        self.spec = spec
        self._process: asyncio.subprocess.Process | None = None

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

    async def start(
        self,
        *,
        stdout: int | None = asyncio.subprocess.PIPE,
        stderr: int | None = asyncio.subprocess.PIPE,
    ) -> int:
        """Spawn the configured process and optionally persist its PID file.

        :raises RuntimeError: When the process is already running.
        """
        if self.is_running():
            raise RuntimeError(f"Process '{self.spec.name}' is already running")
        env = os.environ.copy()
        env.update(self.spec.env)
        if self.spec.guard_variable:
            env[self.spec.guard_variable] = "1"
        cwd = Path(self.spec.working_directory)
        cwd.mkdir(parents=True, exist_ok=True)
        self._process = await asyncio.create_subprocess_exec(
            *self.spec.command(),
            cwd=str(cwd),
            env=env,
            stdout=stdout,
            stderr=stderr,
        )
        if self.spec.pid_file is not None:
            await write_pid_to_file(str(self.spec.pid_file), self._process.pid)
        return self._process.pid

    async def wait(self, timeout: float | None = None) -> int:
        """Wait for the managed process to exit and clean up its PID file."""
        if self._process is None:
            raise RuntimeError(f"Process '{self.spec.name}' has not been started")
        try:
            code = await asyncio.wait_for(self._process.wait(), timeout=timeout)
        finally:
            if self._process.returncode is not None and self.spec.pid_file is not None:
                await remove_pid_file_if_exists(str(self.spec.pid_file))
        return code

    async def stop(self, timeout: float = 10.0) -> int | None:
        """Gracefully terminate the process, escalating to ``kill()`` on timeout."""
        if self._process is None:
            return None
        if self._process.returncode is None:
            self._process.terminate()
            try:
                await asyncio.wait_for(self._process.wait(), timeout=timeout)
            except TimeoutError:
                self._process.kill()
                await self._process.wait()
        if self.spec.pid_file is not None:
            await remove_pid_file_if_exists(str(self.spec.pid_file))
        return self._process.returncode
