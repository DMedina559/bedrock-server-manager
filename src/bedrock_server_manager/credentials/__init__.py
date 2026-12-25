"""Dedicated credentials subsystem for host keys and declarative plugin secrets."""

from .backup import (
    BACKUP_KEYRING_HEADER,
    BackupCredentials,
    KeyRecord,
    KeyStore,
    key_id,
)
from .generators import (
    GeneratedSecret,
    GeneratorKind,
    extract_generated_secret_spec,
    generate_secret,
    generated_secret,
    key_fingerprint,
)
from .jwt import PRIVATE_FIELDS, JwtCredentials, signing_key
from .mfa import MfaCredentials
from .plugins import (
    MANAGED_CREDENTIALS_FILENAME,
    PluginCredentialsStore,
    evaluate_credentials_status,
    sanitize_credentials_schema,
    validate_credentials_model,
)
from .service import CredentialsService, HostCredentialKind
from .storage import (
    CREDENTIALS_DIR_NAME,
    atomic_bytes,
    atomic_json,
    copy_credentials_tree,
    fsync_directory,
    locked_credential_file,
    private_directory,
    protect,
)

__all__ = [
    "BACKUP_KEYRING_HEADER",
    "CREDENTIALS_DIR_NAME",
    "MANAGED_CREDENTIALS_FILENAME",
    "PRIVATE_FIELDS",
    "BackupCredentials",
    "CredentialsService",
    "GeneratedSecret",
    "GeneratorKind",
    "HostCredentialKind",
    "JwtCredentials",
    "KeyRecord",
    "KeyStore",
    "MfaCredentials",
    "PluginCredentialsStore",
    "atomic_bytes",
    "atomic_json",
    "copy_credentials_tree",
    "evaluate_credentials_status",
    "extract_generated_secret_spec",
    "fsync_directory",
    "generate_secret",
    "generated_secret",
    "key_fingerprint",
    "key_id",
    "locked_credential_file",
    "private_directory",
    "protect",
    "sanitize_credentials_schema",
    "signing_key",
    "validate_credentials_model",
]
