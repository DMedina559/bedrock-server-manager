"""Full-directory drag-and-drop extraction test for the backups/kernel engine."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored


def test_backups_kernel_full_directory_extraction(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=("error.py",),
        directories=("foundation", "credentials", "backups/kernel"),
        script="""
        from vendored_app.backups.kernel.archive import digest, safe_name
        from vendored_app.backups.kernel.contents import (
            DEFAULT_COMPONENTS,
            BackupComponents,
        )
        from vendored_app.backups.kernel.models import BackupManifest
        from vendored_app.backups.kernel.staging import sync_tree
        from vendored_app.error import BackupRestoreError

        assert safe_name("worlds/overworld/level.dat") == "worlds/overworld/level.dat"
        try:
            safe_name("../escape.dat")
        except BackupRestoreError:
            pass
        else:
            raise AssertionError("Expected BackupRestoreError on traversal name")

        src_dir = TMP_DIR / "source_data"
        src_dir.mkdir()
        sample = src_dir / "hello.txt"
        sample.write_text("backup payload", encoding="utf-8")
        (src_dir / "nested").mkdir()
        (src_dir / "nested" / "data.bin").write_bytes(b"\\x00\\x01\\x02\\x03" * 256)

        h = digest(sample)
        assert len(h) == 64

        sync_tree(src_dir)
        assert sample.read_text(encoding="utf-8") == "backup payload"

        assert DEFAULT_COMPONENTS
        assert BackupComponents is not None
        assert BackupManifest is not None
        """,
    )
