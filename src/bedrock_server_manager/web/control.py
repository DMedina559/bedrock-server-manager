"""Private local control records and an OS-held single-instance lock."""

import json
import os
import time
from importlib import import_module
from pathlib import Path
from typing import Any
from uuid import uuid4

import psutil
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from ..error import OperationConflictError
from .runtime import WebRuntime


class ControlRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    instance_id: str
    pid: int = Field(gt=0)
    config_dir: str | None = None
    created_at: float | None = Field(default=None, gt=0)
    host: str
    port: int = Field(ge=1, le=65535)
    token: SecretStr
    readiness_token: SecretStr | None = None
    restart_token: SecretStr | None = None

    @property
    def base_url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}"

    @property
    def url(self) -> str:
        return f"{self.base_url}/api/runtime/shutdown"

    @property
    def restart_url(self) -> str:
        return f"{self.base_url}/api/runtime/restart"


class ControlFiles:
    def __init__(self, config_dir: str | Path, runtime: WebRuntime):
        self.config_dir = Path(config_dir)
        self.directory = self.config_dir / "runtime"
        self.runtime = runtime
        self._file: Any = None

    def acquire(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / "web_server.lock"
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        self._file = os.fdopen(fd, "r+b")
        try:
            if os.name == "nt":
                msvcrt: Any = import_module("msvcrt")

                if path.stat().st_size == 0:
                    self._file.write(b"0")
                    self._file.flush()
                self._file.seek(0)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl: Any = import_module("fcntl")

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self._file.close()
            self._file = None
            raise OperationConflictError(
                "A web runtime already owns this configuration"
            ) from error

        for legacy_pid in (
            self.directory / "web_server.pid",
            self.config_dir / "web_server.pid",
        ):
            if (
                legacy_pid.exists()
                and not (self.directory / "web_server.control.json").exists()
            ):
                try:
                    pid = int(legacy_pid.read_text().strip())
                except ValueError:
                    pid = 0
                if pid > 0 and psutil.pid_exists(pid):
                    self._file.close()
                    self._file = None
                    raise OperationConflictError(
                        "A legacy web PID record is still live; stop it before starting a new runtime"
                    )

    def publish(self, host: str, port: int) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        try:
            created_at = psutil.Process().create_time()
        except psutil.Error:
            # Graceful credential control remains available without introspection.
            # Forced termination requires a verified creation time and will refuse.
            created_at = None
        record = ControlRecord(
            instance_id=self.runtime.instance_id,
            pid=os.getpid(),
            config_dir=str(self.config_dir.resolve()),
            created_at=created_at,
            host="127.0.0.1" if host == "0.0.0.0" else "::1" if host == "::" else host,
            port=port,
            token=self.runtime._token,
            readiness_token=self.runtime._readiness_token,
            restart_token=self.runtime._restart_token,
        )
        data = record.model_dump(
            mode="json", exclude={"token", "readiness_token", "restart_token"}
        )
        data["token"] = record.token.get_secret_value()
        data["readiness_token"] = self.runtime._readiness_token
        data["restart_token"] = self.runtime._restart_token
        self._write("web_server.control.json", json.dumps(data))
        self._write("web_server.pid", str(record.pid))

    def clear_record(self) -> None:
        """Remove the published control record while retaining the OS lock and PID."""
        if self._file is None:
            return
        target = self.directory / "web_server.control.json"
        for attempt in range(5):
            try:
                target.unlink(missing_ok=True)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02 * (attempt + 1))

    def _write(self, name: str, data: str) -> None:
        from ..credentials.storage import protect

        temporary = self.directory / f".{name}.{uuid4().hex}"
        target = self.directory / name
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                protect(temporary)
                stream.write(data)
            for attempt in range(5):
                try:
                    os.replace(temporary, target)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.02 * (attempt + 1))
            protect(target)
        finally:
            temporary.unlink(missing_ok=True)

    def close(self) -> None:
        if self._file is None:
            return
        # The OS lock prevents another runtime from publishing during cleanup.
        try:
            for name in ("web_server.control.json", "web_server.pid"):
                (self.directory / name).unlink(missing_ok=True)
        finally:
            self._file.close()
            self._file = None
