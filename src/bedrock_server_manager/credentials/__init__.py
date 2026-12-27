"""Credentials exports load lazily so credentials.storage and generators stay isolated."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .backup import BACKUP_KEYRING_HEADER as BACKUP_KEYRING_HEADER
    from .backup import BackupCredentials as BackupCredentials
    from .backup import KeyRecord as KeyRecord
    from .backup import KeyStore as KeyStore
    from .backup import key_id as key_id
    from .generators import GeneratedSecret as GeneratedSecret
    from .generators import GeneratorKind as GeneratorKind
    from .generators import (
        extract_generated_secret_spec as extract_generated_secret_spec,
    )
    from .generators import generate_secret as generate_secret
    from .generators import generated_secret as generated_secret
    from .generators import key_fingerprint as key_fingerprint
    from .jwt import PRIVATE_FIELDS as PRIVATE_FIELDS
    from .jwt import JwtCredentials as JwtCredentials
    from .jwt import signing_key as signing_key
    from .mfa import MfaCredentials as MfaCredentials
    from .plugins import MANAGED_CREDENTIALS_FILENAME as MANAGED_CREDENTIALS_FILENAME
    from .plugins import PluginCredentialsStore as PluginCredentialsStore
    from .plugins import evaluate_credentials_status as evaluate_credentials_status
    from .plugins import sanitize_credentials_schema as sanitize_credentials_schema
    from .plugins import validate_credentials_model as validate_credentials_model
    from .service import CredentialsService as CredentialsService
    from .service import HostCredentialKind as HostCredentialKind
    from .storage import CREDENTIALS_DIR_NAME as CREDENTIALS_DIR_NAME
    from .storage import atomic_bytes as atomic_bytes
    from .storage import atomic_json as atomic_json
    from .storage import copy_credentials_tree as copy_credentials_tree
    from .storage import fsync_directory as fsync_directory
    from .storage import locked_credential_file as locked_credential_file
    from .storage import private_directory as private_directory
    from .storage import protect as protect

_EXPORTS: dict[str, tuple[str, str]] = {
    "BACKUP_KEYRING_HEADER": (".backup", "BACKUP_KEYRING_HEADER"),
    "BackupCredentials": (".backup", "BackupCredentials"),
    "KeyRecord": (".backup", "KeyRecord"),
    "KeyStore": (".backup", "KeyStore"),
    "key_id": (".backup", "key_id"),
    "GeneratedSecret": (".generators", "GeneratedSecret"),
    "GeneratorKind": (".generators", "GeneratorKind"),
    "extract_generated_secret_spec": (".generators", "extract_generated_secret_spec"),
    "generate_secret": (".generators", "generate_secret"),
    "generated_secret": (".generators", "generated_secret"),
    "key_fingerprint": (".generators", "key_fingerprint"),
    "PRIVATE_FIELDS": (".jwt", "PRIVATE_FIELDS"),
    "JwtCredentials": (".jwt", "JwtCredentials"),
    "signing_key": (".jwt", "signing_key"),
    "MfaCredentials": (".mfa", "MfaCredentials"),
    "MANAGED_CREDENTIALS_FILENAME": (".plugins", "MANAGED_CREDENTIALS_FILENAME"),
    "PluginCredentialsStore": (".plugins", "PluginCredentialsStore"),
    "evaluate_credentials_status": (".plugins", "evaluate_credentials_status"),
    "sanitize_credentials_schema": (".plugins", "sanitize_credentials_schema"),
    "validate_credentials_model": (".plugins", "validate_credentials_model"),
    "CredentialsService": (".service", "CredentialsService"),
    "HostCredentialKind": (".service", "HostCredentialKind"),
    "CREDENTIALS_DIR_NAME": (".storage", "CREDENTIALS_DIR_NAME"),
    "atomic_bytes": (".storage", "atomic_bytes"),
    "atomic_json": (".storage", "atomic_json"),
    "copy_credentials_tree": (".storage", "copy_credentials_tree"),
    "fsync_directory": (".storage", "fsync_directory"),
    "locked_credential_file": (".storage", "locked_credential_file"),
    "private_directory": (".storage", "private_directory"),
    "protect": (".storage", "protect"),
}


def __getattr__(name: str) -> Any:
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = _EXPORTS[name]
    value = getattr(import_module(module_name, __name__), attr_name)
    globals()[name] = value
    return value


__all__ = [
    "BACKUP_KEYRING_HEADER",
    "BackupCredentials",
    "KeyRecord",
    "KeyStore",
    "key_id",
    "GeneratedSecret",
    "GeneratorKind",
    "extract_generated_secret_spec",
    "generate_secret",
    "generated_secret",
    "key_fingerprint",
    "PRIVATE_FIELDS",
    "JwtCredentials",
    "signing_key",
    "MfaCredentials",
    "MANAGED_CREDENTIALS_FILENAME",
    "PluginCredentialsStore",
    "evaluate_credentials_status",
    "sanitize_credentials_schema",
    "validate_credentials_model",
    "CredentialsService",
    "HostCredentialKind",
    "CREDENTIALS_DIR_NAME",
    "atomic_bytes",
    "atomic_json",
    "copy_credentials_tree",
    "fsync_directory",
    "locked_credential_file",
    "private_directory",
    "protect",
]
