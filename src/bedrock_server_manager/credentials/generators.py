"""Cryptographic secret generation and declarative Pydantic field helpers."""

from __future__ import annotations

import hashlib
import re
import secrets
import string
from dataclasses import dataclass
from typing import Any, Literal, cast
from uuid import uuid4

from cryptography.fernet import Fernet
from pydantic import Field
from pydantic.fields import FieldInfo

from ..error import ConfigurationError

GeneratorKind = Literal["urlsafe", "hex", "fernet", "uuid", "alphanumeric"]

VALID_GENERATOR_KINDS: frozenset[str] = frozenset(
    {"urlsafe", "hex", "fernet", "uuid", "alphanumeric"}
)
MIN_SECRET_BYTES = 16
MAX_SECRET_BYTES = 128
_SAFE_PREFIX_RE = re.compile(r"^[A-Za-z0-9_.-]{0,32}$")
_ALPHANUMERIC_ALPHABET = string.ascii_letters + string.digits
_FINGERPRINT_PREFIX = b"bsm-credential-fingerprint-v1:"


def key_fingerprint(secret: str | bytes) -> str:
    """Return a non-reversible 12-character hex fingerprint for a secret value."""
    raw = secret.encode("utf-8") if isinstance(secret, str) else secret
    return hashlib.sha256(_FINGERPRINT_PREFIX + raw).hexdigest()[:12]


def generate_secret(
    kind: GeneratorKind = "urlsafe",
    *,
    nbytes: int = 32,
    prefix: str = "",
) -> str:
    """Generate a cryptographically random secret string for the requested kind."""
    if kind not in VALID_GENERATOR_KINDS:
        raise ValueError(f"Unsupported secret generator kind '{kind}'.")
    if not isinstance(prefix, str) or not _SAFE_PREFIX_RE.fullmatch(prefix):
        raise ValueError(
            "Secret prefix must be 0-32 ASCII letters, digits, underscores, dots, or hyphens."
        )
    if kind == "fernet":
        if prefix:
            raise ValueError("Fernet secret generator does not support a prefix.")
        return str(Fernet.generate_key().decode("ascii"))
    if kind == "uuid":
        return f"{prefix}{uuid4().hex}"
    if (
        not isinstance(nbytes, int)
        or isinstance(nbytes, bool)
        or not MIN_SECRET_BYTES <= nbytes <= MAX_SECRET_BYTES
    ):
        raise ValueError(
            f"Secret byte length must be an integer between {MIN_SECRET_BYTES} and {MAX_SECRET_BYTES}."
        )
    if kind == "urlsafe":
        return f"{prefix}{secrets.token_urlsafe(nbytes)}"
    if kind == "hex":
        return f"{prefix}{secrets.token_hex(nbytes)}"
    if kind == "alphanumeric":
        body = "".join(secrets.choice(_ALPHANUMERIC_ALPHABET) for _ in range(nbytes))
        return f"{prefix}{body}"
    raise ValueError(f"Unsupported secret generator kind '{kind}'.")


@dataclass(frozen=True)
class GeneratedSecret:
    """Declarative metadata marking a Pydantic credential field as auto-generatable."""

    kind: GeneratorKind = "urlsafe"
    nbytes: int = 32
    prefix: str = ""
    auto_init: bool = False
    reveal_once: bool = False

    def __post_init__(self) -> None:
        if self.kind not in VALID_GENERATOR_KINDS:
            raise ValueError(f"Unsupported secret generator kind '{self.kind}'.")
        if not isinstance(self.prefix, str) or not _SAFE_PREFIX_RE.fullmatch(
            self.prefix
        ):
            raise ValueError(
                "Secret prefix must be 0-32 ASCII letters, digits, underscores, dots, or hyphens."
            )
        if self.kind == "fernet" and self.prefix:
            raise ValueError("Fernet secret generator does not support a prefix.")
        if self.kind in {"urlsafe", "hex", "alphanumeric"}:
            if (
                not isinstance(self.nbytes, int)
                or isinstance(self.nbytes, bool)
                or not MIN_SECRET_BYTES <= self.nbytes <= MAX_SECRET_BYTES
            ):
                raise ValueError(
                    f"Secret byte length must be an integer between {MIN_SECRET_BYTES} and {MAX_SECRET_BYTES}."
                )

    def to_schema_metadata(self) -> dict[str, Any]:
        """Serialize non-secret generator options for JSON Schema ``x-bsm-generate``."""
        return {
            "kind": self.kind,
            "nbytes": self.nbytes,
            "prefix": self.prefix,
            "auto_init": self.auto_init,
            "reveal_once": self.reveal_once,
        }

    def generate(self) -> str:
        """Generate a fresh secret string matching this specification."""
        return generate_secret(self.kind, nbytes=self.nbytes, prefix=self.prefix)


def generated_secret(
    *,
    kind: GeneratorKind = "urlsafe",
    nbytes: int = 32,
    prefix: str = "",
    auto_init: bool = False,
    reveal_once: bool = False,
    **field_kwargs: Any,
) -> Any:
    """Declare a generatable Pydantic credential field without leaking defaults.

    Generation is performed explicitly and persisted atomically by the
    credentials subsystem rather than via ``default_factory``.
    """
    if "default_factory" in field_kwargs:
        raise ValueError(
            "generated_secret() does not allow default_factory; generation is persisted explicitly."
        )
    if "default" in field_kwargs and field_kwargs["default"] is not None:
        raise ValueError(
            "generated_secret() does not allow a non-None literal default value."
        )
    field_kwargs.pop("default", None)

    spec = GeneratedSecret(
        kind=kind,
        nbytes=nbytes,
        prefix=prefix,
        auto_init=auto_init,
        reveal_once=reveal_once,
    )
    raw_extra = field_kwargs.pop("json_schema_extra", None)
    if raw_extra is None:
        extra: dict[str, Any] = {}
    elif isinstance(raw_extra, dict):
        extra = dict(raw_extra)
    else:
        raise TypeError("json_schema_extra on generated_secret() must be a dict.")
    extra["x-bsm-generate"] = spec.to_schema_metadata()
    return Field(default=None, json_schema_extra=extra, **field_kwargs)


def extract_generated_secret_spec(field_info: FieldInfo) -> GeneratedSecret | None:
    """Extract a :class:`GeneratedSecret` specification from a Pydantic field."""
    for item in field_info.metadata:
        if isinstance(item, GeneratedSecret):
            return item
    extra = field_info.json_schema_extra
    if isinstance(extra, dict) and "x-bsm-generate" in extra:
        raw = extra["x-bsm-generate"]
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise ConfigurationError(
                "Invalid x-bsm-generate metadata: expected a mapping."
            )
        raw_kind = raw.get("kind", "urlsafe")
        if not isinstance(raw_kind, str):
            raise ConfigurationError(
                "Invalid x-bsm-generate 'kind': expected a string."
            )
        raw_nbytes = raw.get("nbytes", 32)
        if not isinstance(raw_nbytes, int) or isinstance(raw_nbytes, bool):
            raise ConfigurationError(
                "Invalid x-bsm-generate 'nbytes': expected an integer."
            )
        raw_prefix = raw.get("prefix", "")
        if not isinstance(raw_prefix, str):
            raise ConfigurationError(
                "Invalid x-bsm-generate 'prefix': expected a string."
            )
        raw_auto_init = raw.get("auto_init", False)
        if not isinstance(raw_auto_init, bool):
            raise ConfigurationError(
                "Invalid x-bsm-generate 'auto_init': expected a boolean."
            )
        raw_reveal_once = raw.get("reveal_once", False)
        if not isinstance(raw_reveal_once, bool):
            raise ConfigurationError(
                "Invalid x-bsm-generate 'reveal_once': expected a boolean."
            )
        try:
            return GeneratedSecret(
                kind=cast(GeneratorKind, raw_kind),
                nbytes=raw_nbytes,
                prefix=raw_prefix,
                auto_init=raw_auto_init,
                reveal_once=raw_reveal_once,
            )
        except ValueError as error:
            raise ConfigurationError(
                f"Invalid x-bsm-generate specification: {error}"
            ) from error
    return None
