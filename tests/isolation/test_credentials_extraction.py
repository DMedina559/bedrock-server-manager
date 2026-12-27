"""Drag-and-drop extraction test for private credential storage and generators."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

CREDENTIALS_FILES = (
    "foundation/errors.py",
    "error.py",
    "credentials/storage.py",
    "credentials/generators.py",
)


def test_credentials_primitives_run_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=CREDENTIALS_FILES,
        script="""
        import json

        from vendored_app.credentials.generators import (
            generate_secret,
            key_fingerprint,
        )
        from vendored_app.credentials.storage import (
            atomic_bytes,
            atomic_json,
            private_directory,
        )

        secret_dir = private_directory(TMP_DIR / "secrets")
        assert secret_dir.is_dir()

        token = generate_secret("hex", nbytes=24)
        assert len(token) == 48
        assert len(key_fingerprint(token)) == 12

        cred_file = secret_dir / "service.json"
        atomic_json(cred_file, {"token": token})
        loaded = json.loads(cred_file.read_text(encoding="utf-8"))
        assert loaded["token"] == token

        raw_file = secret_dir / "key.bin"
        atomic_bytes(raw_file, b"binary-secret")
        assert raw_file.read_bytes() == b"binary-secret"
        """,
    )
