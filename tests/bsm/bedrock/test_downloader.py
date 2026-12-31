import asyncio
import threading

"""
Integration tests for bedrock_server_manager/core/downloader.py
"""

import os
import platform
import zipfile
from pathlib import Path

import pytest
from bsm_test_utils import RouteBehavior

from bedrock_server_manager.bedrock.downloader import (
    BedrockDownloader,
    prune_old_downloads,
)
from bedrock_server_manager.context import AppContext
from bedrock_server_manager.error import InternetConnectivityError


async def test_prune_old_downloads(tmp_path):
    """Test prune_old_downloads keeps the specified amount of files and deletes the oldest."""
    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()

    files = [
        "bedrock-server-file1.zip",
        "bedrock-server-file2.zip",
        "bedrock-server-file3.zip",
        "bedrock-server-file4.zip",
        "bedrock-server-file5.zip",
    ]
    for i, file_name in enumerate(files):
        file_path = downloads_dir / file_name
        file_path.touch()
        time_to_set = 1000000000 + (i * 100)
        os.utime(file_path, (time_to_set, time_to_set))

    await prune_old_downloads(str(downloads_dir), 3)

    remaining_files = os.listdir(downloads_dir)
    assert len(remaining_files) == 3
    assert "bedrock-server-file1.zip" not in remaining_files
    assert "bedrock-server-file2.zip" not in remaining_files
    assert "bedrock-server-file5.zip" in remaining_files


async def test_downloader_init_and_lookup(
    bedrock_download_catalog, app_context: AppContext
):
    """Test initialization and looking up LATEST, PREVIEW, and failed URLs."""
    downloader = BedrockDownloader(
        settings_obj=app_context.settings,
        server_dir="/fake/server/dir",
        target_version="LATEST",
    )
    assert downloader.server_dir == os.path.abspath("/fake/server/dir")
    assert downloader.input_target_version == "LATEST"
    assert downloader._version_type == "LATEST"

    preview_downloader = BedrockDownloader(
        settings_obj=app_context.settings,
        server_dir="/fake/server/dir",
        target_version="PREVIEW",
    )
    assert preview_downloader._version_type == "PREVIEW"

    server = bedrock_download_catalog.publish()
    links_path = "/api/v1.0/download/links"
    await app_context.settings.set("downloader.download_url", server.url + links_path)

    latest_url = await downloader._lookup_bedrock_download_url()
    assert server.url in latest_url and "bedrock-server" in latest_url

    preview_url = await preview_downloader._lookup_bedrock_download_url()
    assert server.url in preview_url and "preview" in preview_url

    bedrock_download_catalog.publish(stable="1.26.46.1")
    updated_url = await downloader._lookup_bedrock_download_url()
    assert updated_url.endswith("/bedrock-server-1.26.46.1.zip")
    assert updated_url != latest_url

    server.add_route(links_path, RouteBehavior(status_code=503))
    with pytest.raises(
        InternetConnectivityError, match="Could not contact the Minecraft download API"
    ):
        await downloader._lookup_bedrock_download_url()
    assert [request.path for request in server.requests] == [links_path] * 4


async def test_downloader_prepare_assets_and_full_setup(
    app_context, tmp_path, download_api, bedrock_download_catalog
):
    await app_context.settings.set("paths.downloads", str(tmp_path / "downloads"))
    downloader = BedrockDownloader(
        app_context.settings, str(tmp_path / "server_prep"), "LATEST"
    )
    version, zip_path, download_dir = await downloader.prepare_download_assets()
    assert version
    assert downloader.resolved_download_url.startswith(download_api.url)
    assert os.path.isfile(zip_path)
    with zipfile.ZipFile(zip_path) as archive:
        assert "server.properties" in archive.namelist()
    assert "stable" in zip_path
    assert os.path.dirname(zip_path) == download_dir

    server_dir = tmp_path / "server_full"
    full_dl = BedrockDownloader(app_context.settings, str(server_dir), "LATEST")
    result_version = await full_dl.full_server_setup(is_update=False)
    assert result_version == full_dl.actual_version
    assert (server_dir / "server.properties").is_file()
    binary = (
        "bedrock_server.exe" if platform.system() == "Windows" else "bedrock_server"
    )
    assert (server_dir / binary).is_file()

    properties = server_dir / "server.properties"
    custom_name = "server-name=Keep existing settings"
    properties.write_text(custom_name + "\n", encoding="utf-8")
    bedrock_download_catalog.publish(stable="1.26.46.1")
    update = BedrockDownloader(app_context.settings, str(server_dir), "LATEST")
    assert await update.full_server_setup(is_update=True) == "1.26.46.1"
    names = [
        line
        for line in properties.read_text(encoding="utf-8").splitlines()
        if line.startswith("server-name=")
    ]
    assert names == [custom_name]


async def test_downloader_extract_server_files_fresh_and_update(
    app_context: AppContext, tmp_path, dummy_server_zip
):
    """Test extraction process for both a fresh install and an update preserving properties."""
    server_dir = tmp_path / "server"
    server_dir.mkdir()

    zip_path = dummy_server_zip(target_dir=tmp_path, version="1.20.0.01")

    downloader = BedrockDownloader(app_context.settings, str(server_dir), "LATEST")
    downloader.resolved_download_url = f"https://example.com/{zip_path.name}"
    downloader.actual_version = "1.20.0.01"
    downloader.zip_file_path = str(zip_path)
    downloader.specific_download_dir = str(tmp_path)

    await downloader.extract_server_files(is_update=False)

    if platform.system() == "Windows":
        assert (server_dir / "bedrock_server.exe").exists()
    else:
        assert (server_dir / "bedrock_server").exists()
    assert (server_dir / "server.properties").exists()
    assert (server_dir / "behavior_packs").is_dir()

    # Update preserves custom properties and admin config/keys/system packs
    existing_props = server_dir / "server.properties"
    existing_props.write_text(
        "server-name=My Custom Server\nold-prop=false\n# some custom comment\nlegacy-prop=123"
    )
    custom_packet_cfg = server_dir / "packetlimitconfig.json"
    custom_packet_cfg.write_text('{"limitGroups": [], "custom": true}')
    keys_dir = server_dir / "keys"
    keys_dir.mkdir(exist_ok=True)
    custom_identity_key = keys_dir / "server_identity_key.pem"
    custom_identity_key.write_text("CUSTOM-PEM-CONTENT")
    sys_bp_dir = server_dir / "system_behavior_packs" / "my_sys_bp"
    sys_bp_dir.mkdir(parents=True, exist_ok=True)
    (sys_bp_dir / "manifest.json").write_text('{"header": {"name": "sys-bp"}}')
    sys_rp_dir = server_dir / "system_resource_packs" / "my_sys_rp"
    sys_rp_dir.mkdir(parents=True, exist_ok=True)
    (sys_rp_dir / "manifest.json").write_text('{"header": {"name": "sys-rp"}}')

    new_zip_path = tmp_path / "modified_server.zip"
    with zipfile.ZipFile(zip_path, "r") as z_in:
        with zipfile.ZipFile(new_zip_path, "w") as z_out:
            for item in z_in.infolist():
                if item.filename not in ("server.properties", "packetlimitconfig.json"):
                    z_out.writestr(item, z_in.read(item.filename))
            z_out.writestr(
                "server.properties",
                "# Server Name Comment\nserver-name=Dedicated Server\nnew-prop=true\nold-prop=true",
            )
            z_out.writestr("packetlimitconfig.json", '{"limitGroups": ["default"]}')
            z_out.writestr("keys/server_identity_key.pem", "OVERWRITTEN-PEM")
            z_out.writestr("system_behavior_packs/my_sys_bp/manifest.json", "{}")
            z_out.writestr("system_resource_packs/my_sys_rp/manifest.json", "{}")

    downloader.zip_file_path = str(new_zip_path)
    await downloader.extract_server_files(is_update=True)

    content = existing_props.read_text()
    assert "# Server Name Comment\nserver-name=My Custom Server" in content
    assert "new-prop=true" in content
    assert "old-prop=false" in content
    assert "# Legacy or custom properties" in content
    assert "legacy-prop=123" in content
    assert custom_packet_cfg.read_text() == '{"limitGroups": [], "custom": true}'
    assert custom_identity_key.read_text() == "CUSTOM-PEM-CONTENT"
    assert (
        sys_bp_dir / "manifest.json"
    ).read_text() == '{"header": {"name": "sys-bp"}}'
    assert (
        sys_rp_dir / "manifest.json"
    ).read_text() == '{"header": {"name": "sys-rp"}}'


async def test_cancel_install_rolls_back_files_before_returning(
    app_context, tmp_path, dummy_server_zip, monkeypatch
):
    from bedrock_server_manager.filesystem.operations import FileTransaction

    target = tmp_path / "cancel-install"
    target.mkdir()
    (target / "server.properties").write_text("old properties")
    binary = (
        "bedrock_server.exe" if platform.system() == "Windows" else "bedrock_server"
    )
    (target / binary).write_bytes(b"old executable")
    original_files = {p.name: p.read_bytes() for p in target.iterdir()}
    archive = dummy_server_zip(target_dir=tmp_path, version="1.26.45.1")
    downloader = BedrockDownloader(app_context.settings, str(target), "LATEST")
    downloader.zip_file_path = str(archive)
    replace = FileTransaction.replace
    replaced = asyncio.Event()
    drain = threading.Event()
    loop = asyncio.get_running_loop()

    def pause_after_first_replace(self, source, destination):
        replace(self, source, destination)
        loop.call_soon_threadsafe(replaced.set)
        assert drain.wait(5)

    monkeypatch.setattr(FileTransaction, "replace", pause_after_first_replace)
    task = asyncio.create_task(downloader.extract_server_files(is_update=False))
    try:
        await asyncio.wait_for(replaced.wait(), 5)
        task.cancel()
    finally:
        drain.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert {p.name: p.read_bytes() for p in target.iterdir()} == original_files
    assert not list(tmp_path.glob("bsm-rollback-*"))


@pytest.mark.parametrize(
    "filename",
    [
        "bedrock-server-1.26.45.1.zip",
        "custom_build 2026.ZIP",
        "my.server-v1.zip",
    ],
)
def test_normalize_custom_zip_filename_accepts_safe_names(filename):
    from bedrock_server_manager.bedrock.downloader import normalize_custom_zip_filename

    assert normalize_custom_zip_filename(filename) == filename


@pytest.mark.parametrize(
    "filename",
    [
        None,
        "",
        "../outside.zip",
        "/outside.zip",
        "sub/archive.zip",
        "sub\\archive.zip",
        "bad..name.zip",
        ".hidden.zip",
        ".zip",
        "archive.tar.gz",
        "bad$name.zip",
        "CON.zip",
        "a" * 252 + ".zip",
    ],
)
def test_normalize_custom_zip_filename_rejects_unsafe_names(filename):
    from bedrock_server_manager.bedrock.downloader import normalize_custom_zip_filename
    from bedrock_server_manager.error import UserInputError

    with pytest.raises(UserInputError):
        normalize_custom_zip_filename(filename)


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("bedrock-server-1.26.45.1.zip", "1.26.45.1"),
        ("bedrock-server-1.21.0.ZIP", "1.21.0"),
        ("custom-build-2.3.4.5.zip", "2.3.4.5"),
        ("nightly-build.zip", "nightly-build"),
    ],
)
def test_parse_custom_zip_version(filename, expected):
    from bedrock_server_manager.bedrock.downloader import parse_custom_zip_version

    assert parse_custom_zip_version(filename) == expected


def test_validate_custom_server_zip_checks_structure_and_integrity(tmp_path: Path):
    from bedrock_server_manager.bedrock.downloader import validate_custom_server_zip
    from bedrock_server_manager.error import UserInputError

    def _write_zip(name: str, entries: dict[str, bytes]) -> Path:
        archive = tmp_path / name
        with zipfile.ZipFile(archive, "w") as zf:
            for entry_name, content in entries.items():
                zf.writestr(entry_name, content)
        return archive

    linux_zip = _write_zip(
        "linux.zip", {"bedrock_server": b"elf", "server.properties": b"a=1\n"}
    )
    windows_zip = _write_zip(
        "windows.zip", {"bedrock_server.exe": b"pe", "server.properties": b"a=1\n"}
    )
    validate_custom_server_zip(linux_zip, os_name="Linux")
    validate_custom_server_zip(windows_zip, os_name="Windows")

    with pytest.raises(UserInputError, match="does not match this host OS"):
        validate_custom_server_zip(windows_zip, os_name="Linux")
    with pytest.raises(UserInputError, match="does not match this host OS"):
        validate_custom_server_zip(linux_zip, os_name="Windows")

    nested_zip = _write_zip(
        "nested.zip",
        {
            "bedrock-server-1.26/bedrock_server": b"elf",
            "bedrock-server-1.26/server.properties": b"a=1\n",
        },
    )
    with pytest.raises(UserInputError, match="inside a subdirectory"):
        validate_custom_server_zip(nested_zip, os_name="Linux")

    no_props = _write_zip("no_props.zip", {"bedrock_server": b"elf"})
    with pytest.raises(UserInputError, match="server.properties"):
        validate_custom_server_zip(no_props, os_name="Linux")

    no_exe = _write_zip("no_exe.zip", {"server.properties": b"a=1\n"})
    with pytest.raises(UserInputError, match="missing required executable"):
        validate_custom_server_zip(no_exe, os_name="Linux")

    traversal = _write_zip(
        "traversal.zip",
        {"../evil": b"x", "bedrock_server": b"elf", "server.properties": b"a=1\n"},
    )
    with pytest.raises(UserInputError):
        validate_custom_server_zip(traversal, os_name="Linux")

    not_a_zip = tmp_path / "not_a_zip.zip"
    not_a_zip.write_bytes(b"not a zip archive")
    with pytest.raises(UserInputError):
        validate_custom_server_zip(not_a_zip, os_name="Linux")

    corrupt = _write_zip(
        "corrupt.zip",
        {
            "bedrock_server": b"binary-content-here",
            "server.properties": b"server-name=Test\n",
        },
    )
    raw = bytearray(corrupt.read_bytes())
    idx = raw.index(b"binary-content-here")
    raw[idx] ^= 0xFF
    corrupt.write_bytes(bytes(raw))
    with pytest.raises(UserInputError, match="Corrupt entry"):
        validate_custom_server_zip(corrupt, os_name="Linux")


def test_atomic_stream_file_overwrite_flag_and_symlinks(tmp_path):
    import io
    import os

    from bedrock_server_manager.error import UserInputError
    from bedrock_server_manager.filesystem.operations import atomic_stream_file

    target = tmp_path / "archive.zip"
    written = atomic_stream_file(io.BytesIO(b"first"), target, overwrite=False)
    assert written == 5
    assert target.read_bytes() == b"first"

    with pytest.raises(FileExistsError):
        atomic_stream_file(io.BytesIO(b"second"), target, overwrite=False)
    assert target.read_bytes() == b"first"

    written = atomic_stream_file(io.BytesIO(b"replaced"), target, overwrite=True)
    assert written == 8
    assert target.read_bytes() == b"replaced"

    if os.name == "posix":
        outside = tmp_path / "outside.zip"
        outside.write_bytes(b"secret")
        link = tmp_path / "linked.zip"
        link.symlink_to(outside)
        with pytest.raises(UserInputError):
            atomic_stream_file(io.BytesIO(b"data"), link, overwrite=True)
        assert outside.read_bytes() == b"secret"
