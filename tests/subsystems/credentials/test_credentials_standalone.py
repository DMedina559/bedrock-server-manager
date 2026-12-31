"""Standalone BSM-agnostic tests for the credentials subsystem."""

from __future__ import annotations

from typing import Annotated

import pytest
from cryptography.fernet import Fernet
from pydantic import BaseModel, Field, SecretBytes, SecretStr

from bedrock_server_manager.credentials import (
    GeneratedSecret,
    evaluate_credentials_status,
    generate_secret,
    generated_secret,
    sanitize_credentials_schema,
    validate_credentials_model,
)
from bedrock_server_manager.error import ConfigurationError


def test_generate_secret_kinds_and_validation():
    urlsafe = generate_secret("urlsafe", nbytes=32, prefix="whsec_")
    assert urlsafe.startswith("whsec_")
    assert len(urlsafe) > len("whsec_") + 32

    hex_val = generate_secret("hex", nbytes=24, prefix="k_")
    assert hex_val.startswith("k_")
    assert len(hex_val) == len("k_") + 48

    fernet_val = generate_secret("fernet")
    Fernet(fernet_val.encode("ascii"))

    uuid_val = generate_secret("uuid", prefix="id_")
    assert uuid_val.startswith("id_")
    assert len(uuid_val) == len("id_") + 32

    alpha = generate_secret("alphanumeric", nbytes=20)
    assert len(alpha) == 20
    assert alpha.isalnum()

    with pytest.raises(ValueError):
        generate_secret("fernet", prefix="bad_")
    with pytest.raises(ValueError):
        generate_secret("urlsafe", nbytes=4)
    with pytest.raises(ValueError):
        generate_secret("urlsafe", prefix="bad space!")
    with pytest.raises(ValueError):
        generated_secret(default_factory=lambda: "nope")
    with pytest.raises(ValueError):
        generated_secret(default="hardcoded")


def test_secret_bytes_rejected_in_credentials_model():
    class BadCreds(BaseModel):
        token: SecretBytes

    with pytest.raises(ConfigurationError, match="SecretBytes"):
        validate_credentials_model(BadCreds)

    class NestedBad(BaseModel):
        raw: SecretBytes

    class OuterBad(BaseModel):
        nested: NestedBad

    with pytest.raises(ConfigurationError, match="SecretBytes"):
        validate_credentials_model(OuterBad)


def test_recursive_schema_sanitization_strips_nested_defaults_and_preserves_generate():
    class NestedAuth(BaseModel):
        secret: str = Field(default="leaked-default", examples=["ex1"])

    class ComplexCreds(BaseModel):
        auth: NestedAuth
        webhook: SecretStr | None = generated_secret(
            kind="urlsafe",
            nbytes=32,
            prefix="whsec_",
            auto_init=True,
            reveal_once=True,
        )
        fernet_key: Annotated[
            SecretStr | None,
            GeneratedSecret(kind="fernet", auto_init=False),
        ] = None

    schema = sanitize_credentials_schema(ComplexCreds)
    nested_prop = schema["$defs"]["NestedAuth"]["properties"]["secret"]
    assert "default" not in nested_prop
    assert "examples" not in nested_prop
    assert nested_prop["writeOnly"] is True
    assert nested_prop["format"] == "password"

    assert schema["properties"]["webhook"]["x-bsm-generate"] == {
        "kind": "urlsafe",
        "nbytes": 32,
        "prefix": "whsec_",
        "auto_init": True,
        "reveal_once": True,
    }
    assert schema["properties"]["fernet_key"]["x-bsm-generate"] == {
        "kind": "fernet",
        "nbytes": 32,
        "prefix": "",
        "auto_init": False,
        "reveal_once": False,
    }


def test_optional_only_readiness_and_schema_evolution():
    class OptionalCreds(BaseModel):
        playerdb_token: SecretStr | None = None
        geyser_token: SecretStr | None = None

    empty_status = evaluate_credentials_status("opt_plugin", OptionalCreds, {}, None)
    assert empty_status["status"] == "unconfigured"
    assert empty_status["configured"] is False

    set_status = evaluate_credentials_status(
        "opt_plugin", OptionalCreds, {"playerdb_token": "abc"}, None
    )
    assert set_status["status"] == "configured"
    assert set_status["configured"] is True

    class StrictCreds(BaseModel):
        token: SecretStr = Field(min_length=10)

    invalid_status = evaluate_credentials_status(
        "strict_plugin", StrictCreds, {"token": "short"}, None
    )
    assert invalid_status["status"] == "invalid"
    assert invalid_status["configured"] is False
