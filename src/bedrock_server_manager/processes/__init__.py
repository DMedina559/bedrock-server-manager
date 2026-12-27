"""Reusable cross-platform process management, PID tracking, and resource helpers."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .base import (
        ProcessResourceMonitor,
        check_internet_connectivity,
        delete_path_robustly,
        find_files,
        set_server_folder_permissions,
    )
    from .base import is_server_running as is_bedrock_server_running
    from .manager import ProcessManager
    from .process import (
        GuardedProcess,
        ProcessRecoveryState,
        find_untracked_server_process,
        get_pid_file_path,
        get_verified_bedrock_process,
        is_process_running,
        read_pid_from_file,
        remove_pid_file_if_exists,
        write_pid_to_file,
    )
    from .spec import ProcessSpec

_EXPORTS: dict[str, tuple[str, str]] = {
    "GuardedProcess": (".process", "GuardedProcess"),
    "ProcessManager": (".manager", "ProcessManager"),
    "ProcessRecoveryState": (".process", "ProcessRecoveryState"),
    "ProcessResourceMonitor": (".base", "ProcessResourceMonitor"),
    "ProcessSpec": (".spec", "ProcessSpec"),
    "check_internet_connectivity": (".base", "check_internet_connectivity"),
    "delete_path_robustly": (".base", "delete_path_robustly"),
    "find_files": (".base", "find_files"),
    "find_untracked_server_process": (".process", "find_untracked_server_process"),
    "get_pid_file_path": (".process", "get_pid_file_path"),
    "get_verified_bedrock_process": (".process", "get_verified_bedrock_process"),
    "is_bedrock_server_running": (".base", "is_server_running"),
    "is_process_running": (".process", "is_process_running"),
    "read_pid_from_file": (".process", "read_pid_from_file"),
    "remove_pid_file_if_exists": (".process", "remove_pid_file_if_exists"),
    "set_server_folder_permissions": (".base", "set_server_folder_permissions"),
    "write_pid_to_file": (".process", "write_pid_to_file"),
}


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    module = importlib.import_module(module_name, __name__)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "GuardedProcess",
    "ProcessManager",
    "ProcessRecoveryState",
    "ProcessResourceMonitor",
    "ProcessSpec",
    "check_internet_connectivity",
    "delete_path_robustly",
    "find_files",
    "find_untracked_server_process",
    "get_pid_file_path",
    "get_verified_bedrock_process",
    "is_bedrock_server_running",
    "is_process_running",
    "read_pid_from_file",
    "remove_pid_file_if_exists",
    "set_server_folder_permissions",
    "write_pid_to_file",
]
