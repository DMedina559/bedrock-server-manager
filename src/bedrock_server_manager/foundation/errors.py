"""Generic, zero-dependency exception hierarchy for reusable subsystems."""

from __future__ import annotations


class SubsystemError(Exception):
    """Base exception for reusable subsystem components."""


class CancelledError(SubsystemError):
    """An operation was cancelled before completion."""


class FileSystemError(SubsystemError):
    """Base exception for filesystem, path containment, or archive errors."""


class ConfigurationError(SubsystemError):
    """Base exception for invalid or missing subsystem configuration."""


class StorageError(SubsystemError):
    """Base exception for persistence or database storage errors."""


class ProcessError(SubsystemError):
    """Base exception for operating system or subprocess errors."""


class NetworkError(SubsystemError):
    """Base exception for network or HTTP transport errors."""


class ValidationError(SubsystemError, ValueError):
    """Base exception for invalid caller input."""


class ResourceNotFoundError(SubsystemError, LookupError):
    """A requested resource does not exist."""


class ConflictError(SubsystemError):
    """An operation conflicts with current runtime or resource state."""
