"""Drag-and-drop extraction test for filesystem containment, archives, and transactions."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

FILESYSTEM_FILES = (
    "foundation/errors.py",
    "error.py",
    "foundation/progress.py",
    "foundation/concurrency.py",
    "foundation/io.py",
    "filesystem/operations.py",
)


def test_filesystem_primitives_run_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=FILESYSTEM_FILES,
        script="""
        import asyncio
        import zipfile

        from vendored_app.filesystem.operations import (
            file_transaction,
            resolve_contained_path,
            validate_archive,
        )
        from vendored_app.error import FileOperationError, InvalidServerNameError

        root = TMP_DIR / "workspace"
        root.mkdir()
        safe = resolve_contained_path(root, "nested/file.txt")
        assert safe == (root / "nested" / "file.txt").resolve()

        try:
            resolve_contained_path(root, "../escape.txt")
        except (FileOperationError, InvalidServerNameError, ValueError):
            pass
        else:
            raise AssertionError("Expected path traversal rejection")

        # Validate a clean archive and reject a traversal archive.
        clean_zip = root / "clean.zip"
        with zipfile.ZipFile(clean_zip, "w") as zf:
            zf.writestr("hello.txt", "world")
        with zipfile.ZipFile(clean_zip, "r") as zf:
            validate_archive(zf)

        bad_zip = root / "bad.zip"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../evil.txt", "boom")
        try:
            with zipfile.ZipFile(bad_zip, "r") as zf:
                validate_archive(zf)
        except Exception:
            pass
        else:
            raise AssertionError("Expected archive traversal rejection")

        async def test_tx() -> None:
            target = root / "config.json"
            target.write_text('{"v": 1}', encoding="utf-8")
            try:
                async with file_transaction(root) as tx:
                    tx.watch(target)
                    target.write_text('{"v": 2}', encoding="utf-8")
                    raise RuntimeError("abort")
            except RuntimeError:
                pass
            assert target.read_text(encoding="utf-8") == '{"v": 1}'

            async with file_transaction(root) as tx:
                tx.watch(target)
                target.write_text('{"v": 3}', encoding="utf-8")
            assert target.read_text(encoding="utf-8") == '{"v": 3}'

        asyncio.run(test_tx())
        """,
    )
