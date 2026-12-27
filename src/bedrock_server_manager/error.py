# bedrock_server_manager/error.py
"""Custom exception hierarchy for the bedrock_server_manager package.

Key Principles:
    - A single base exception, ``BSMError``, for all application errors.
    - A clear hierarchy with logical categories (e.g., FileError, ServerError).
    - Inheritance from standard Python exceptions (e.g., ValueError, FileNotFoundError)
      to allow for flexible and standard exception handling.
"""

from pydantic import BaseModel

from .foundation.errors import CancelledError as _FoundationCancelledError
from .foundation.errors import ConfigurationError as _FoundationConfigurationError
from .foundation.errors import ConflictError as _FoundationConflictError
from .foundation.errors import FileSystemError as _FoundationFileSystemError
from .foundation.errors import NetworkError as _FoundationNetworkError
from .foundation.errors import ProcessError as _FoundationProcessError
from .foundation.errors import ResourceNotFoundError as _FoundationResourceNotFoundError
from .foundation.errors import StorageError as _FoundationStorageError
from .foundation.errors import SubsystemError
from .foundation.errors import ValidationError as _FoundationValidationError

# --- Base Exception ---


class BSMError(SubsystemError):
    """Base class for all custom exceptions in this project."""

    pass


# --- Primary Exception Categories ---


class APICancelledError(BSMError, _FoundationCancelledError):
    """An API operation was canceled by a plugin before execution."""


class FileError(BSMError, _FoundationFileSystemError):
    """Base for errors related to file or directory operations."""

    pass


class ServerError(BSMError):
    """Base for errors related to managing the Bedrock server process."""

    pass


class ConfigurationError(BSMError, _FoundationConfigurationError):
    """Base for errors related to configuration files or values."""

    pass


class StorageError(BSMError, _FoundationStorageError):
    """Base for errors related to database persistence or storage transactions."""

    pass


class SystemError(BSMError, _FoundationProcessError):
    """Base for errors related to interactions with the host operating system."""

    pass


class NetworkError(BSMError, _FoundationNetworkError):
    """Base for errors related to network connectivity."""

    pass


class UserInputError(BSMError, _FoundationValidationError):
    """Base for errors caused by invalid user input. Inherits from ``ValueError`` for
    broader compatibility.
    """

    pass


class ResourceNotFoundError(BSMError, _FoundationResourceNotFoundError):
    """A requested domain resource does not exist."""


class OperationConflictError(BSMError, _FoundationConflictError):
    """An operation conflicts with the current domain state."""


class DependencyUnavailableError(BSMError):
    """A required dependency could not be reached or inspected."""


# --- Specific Exceptions by Category ---


# File and Directory Errors
class AppFileNotFoundError(FileError, FileNotFoundError):
    """Raised when an essential application file or directory is not found. Inherits from
    ``FileNotFoundError`` for standard exception handling.
    """

    def __init__(self, path: str, description: str = "Required file or directory"):
        self.path = path
        self.description = description
        super().__init__(f"{self.description} not found at path: {self.path}")


class FileOperationError(FileError):
    """Raised for general failures during file operations like copy, move, or delete."""

    pass


class DownloadError(FileError, OSError):
    """Raised when downloading a file fails. Inherits from OSError."""

    pass


class ExtractError(FileError):
    """Raised when extracting an archive (zip, etc.) fails."""

    pass


class BackupRestoreError(FileOperationError):
    """Raised when a backup or restore operation fails."""

    pass


class IncompleteOperationError(BSMError):
    """An aggregate operation failed, preserving validated component results."""

    def __init__(self, message: str, result: BaseModel):
        super().__init__(message)
        self.result = result


# Server Process and Communication Errors
class ServerProcessError(ServerError):
    """Base for errors in starting, stopping, or checking the server process."""

    pass


class ServerStartError(ServerProcessError):
    """Raised when the server process fails to start."""

    pass


class ServerStopError(ServerProcessError):
    """Raised when the server process fails to stop."""

    pass


class ServerNotRunningError(ServerProcessError):
    """Raised when an operation requires the server to be running, but it's not."""

    pass


class ServerRunningError(ServerProcessError):
    """Raised when an operation requires the server to be stopped."""


class SendCommandError(ServerError):
    """Raised when sending a command to the server console fails."""

    pass


# Configuration Errors
class ConfigParseError(ConfigurationError, ValueError):
    """Raised when a configuration file is malformed or contains invalid values. Inherits
    from ``ValueError`` for standard exception handling.
    """

    pass


class BlockedCommandError(ConfigParseError):
    """Raised when an attempt is made to send a command blocked by configuration."""

    pass


# System and Environment Errors
class PermissionsError(SystemError, PermissionError):
    """Raised for OS-level file or directory permission errors. Inherits from
    ``PermissionError`` for standard exception handling.
    """

    pass


class CommandNotFoundError(SystemError):
    """Raised when a required system command (e.g., 'systemctl', 'unzip') is not found."""

    def __init__(self, command_name: str, message="System command not found"):
        self.command_name = command_name
        self.message = message
        super().__init__(f"{self.message}: '{self.command_name}'")


# Network Errors
class InternetConnectivityError(NetworkError):
    """Raised when an operation requires internet access, but it's unavailable."""

    pass


# User Input Errors
class MissingArgumentError(UserInputError):
    """Raised when a required function or command-line argument is missing."""

    pass


class InvalidServerNameError(UserInputError):
    """Raised when a provided server name is invalid or contains illegal characters."""

    pass


class APIResponseValidationError(RuntimeError):
    """An operation produced invalid output; this is not bad caller input."""
