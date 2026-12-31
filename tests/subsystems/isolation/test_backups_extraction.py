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
        from datetime import datetime, timezone
        from uuid import uuid4

        from vendored_app.backups.kernel.archive import (
            digest,
            header,
            safe_name,
            unpack,
            write_archive,
        )
        from vendored_app.backups.kernel.contents import (
            DEFAULT_COMPONENTS,
            BackupComponents,
        )
        from vendored_app.backups.kernel.models import (
            BASE_COMPONENTS,
            ArchiveFile,
            BackupFile,
            BackupManifest,
            GenericArchiveManifest,
        )
        from vendored_app.backups.kernel.staging import sync_tree
        from vendored_app.error import BackupRestoreError

        assert safe_name("worlds/overworld/level.dat") == "worlds/overworld/level.dat"
        try:
            safe_name("../escape.dat")
        except BackupRestoreError:
            pass
        else:
            raise AssertionError("Expected BackupRestoreError on traversal name")

        # 1. Stage sample files in a directory tree
        staging_dir = TMP_DIR / "staging"
        world_dir = staging_dir / "world"
        nested_dir = world_dir / "nested"
        nested_dir.mkdir(parents=True)

        text_payload = "backup payload"
        binary_payload = b"\\x00\\x01\\x02\\x03" * 256
        sample = world_dir / "hello.txt"
        sample.write_text(text_payload, encoding="utf-8")
        binary_file = nested_dir / "data.bin"
        binary_file.write_bytes(binary_payload)

        sync_tree(staging_dir)

        # 2. Build a valid BackupManifest and write an encrypted archive
        now = datetime.now(timezone.utc)
        components = {
            comp: ("included" if comp == "world" else "absent")
            for comp in BASE_COMPONENTS
        }
        manifest = BackupManifest(
            backup_id=uuid4(),
            created_at=now,
            capture_started_at=now,
            capture_finished_at=now,
            bsm_version="4.0.0-standalone",
            bedrock_version="1.21.0",
            source_server="standalone-srv",
            source_world="overworld",
            capture_method="offline",
            components=components,
            directories=["world", "world/nested"],
            files=[
                BackupFile(
                    path="world/hello.txt",
                    component="world",
                    size=sample.stat().st_size,
                    sha256=digest(sample),
                ),
                BackupFile(
                    path="world/nested/data.bin",
                    component="world",
                    size=binary_file.stat().st_size,
                    sha256=digest(binary_file),
                ),
            ],
        )

        archive_path = TMP_DIR / "standalone.bsmbackup"
        password = "standalone-test-recovery-key"
        write_archive(
            staging_dir,
            archive_path,
            manifest,
            password=password,
            key_id="standalone-key-1",
        )
        assert archive_path.is_file()

        # 3. Inspect public header
        archive_header = header(archive_path)
        assert archive_header.encrypted is True
        assert archive_header.key_id == "standalone-key-1"

        # 4. Reject missing/wrong password on encrypted archive
        try:
            unpack(archive_path, TMP_DIR / "bad_pw", password=None, materialize=False)
        except BackupRestoreError:
            pass
        else:
            raise AssertionError("Expected BackupRestoreError when password is missing")

        # 5. Verify archive integrity without materializing files
        verify_dir = TMP_DIR / "verify_only"
        verified = unpack(
            archive_path, verify_dir, password=password, materialize=False
        )
        assert verified.backup_id == manifest.backup_id
        assert len(verified.files) == 2
        assert not (verify_dir / "world" / "hello.txt").exists()

        # 6. Restore archive and verify byte-for-byte contents
        restore_dir = TMP_DIR / "restored"
        restored = unpack(
            archive_path, restore_dir, password=password, materialize=True
        )
        assert restored.backup_id == manifest.backup_id
        assert (restore_dir / "world" / "hello.txt").read_text(
            encoding="utf-8"
        ) == text_payload
        assert (restore_dir / "world" / "nested" / "data.bin").read_bytes() == binary_payload

        assert DEFAULT_COMPONENTS
        assert BackupComponents is not None

        # Verify host-agnostic GenericArchiveManifest full encrypted round trip
        generic_staging = TMP_DIR / "generic_staging"
        (generic_staging / "data").mkdir(parents=True)
        generic_file = generic_staging / "data" / "hello.txt"
        generic_file.write_text("generic payload", encoding="utf-8")
        generic_manifest = GenericArchiveManifest(
            backup_id=uuid4(),
            created_at=now,
            capture_started_at=now,
            capture_finished_at=now,
            directories=["data"],
            files=[
                ArchiveFile(
                    path="data/hello.txt",
                    size=generic_file.stat().st_size,
                    sha256=digest(generic_file),
                )
            ],
            metadata={"app": "custom-host", "env": "prod"},
        )
        generic_archive = TMP_DIR / "generic.archive"
        write_archive(
            generic_staging,
            generic_archive,
            generic_manifest,
            password=password,
            key_id="generic-key-1",
        )
        generic_restore = TMP_DIR / "generic_restored"
        restored_generic = unpack(
            generic_archive,
            generic_restore,
            password=password,
            materialize=True,
            manifest_model=GenericArchiveManifest,
        )
        assert isinstance(restored_generic, GenericArchiveManifest)
        assert restored_generic.metadata["app"] == "custom-host"
        assert (generic_restore / "data" / "hello.txt").read_text(
            encoding="utf-8"
        ) == "generic payload"
        """,
    )
