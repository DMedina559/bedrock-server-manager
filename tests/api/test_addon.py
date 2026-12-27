import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from bedrock_server_manager.api.addon import (
    disable_addon,
    enable_addon,
    import_addon,
    list_installed_addons,
    reorder_addons,
    uninstall_addon,
    update_subpack,
)
from bedrock_server_manager.error import BSMError
from bedrock_server_manager.models import (
    AddonActionItem,
    DisableAddonRequest,
    EnableAddonRequest,
    ImportAddonRequest,
    ListInstalledAddonsRequest,
    ReorderAddonsRequest,
    UninstallAddonRequest,
    UpdateSubpackRequest,
)


async def test_addon_api_lifecycle_and_error_preservation(
    app_context, populated_server, valid_behavior_pack_zip, tmp_path
):
    name = populated_server.server_name

    # Invalid archive and unknown pack preserve existing addons
    before = await list_installed_addons(
        ListInstalledAddonsRequest(server_name=name),
        app_context=app_context,
    )
    archive = tmp_path / "broken.mcpack"
    archive.write_bytes(b"not an archive")
    broken_result = await import_addon(
        ImportAddonRequest(
            server_name=name,
            addon_file_paths=[str(archive)],
        ),
        app_context=app_context,
    )
    assert broken_result.status == "failed"
    assert "broken.mcpack" in broken_result.failed
    assert (
        await list_installed_addons(
            ListInstalledAddonsRequest(server_name=name),
            app_context=app_context,
        )
        == before
    )
    assert not populated_server.operation_lock.locked()

    with pytest.raises(BSMError):
        await update_subpack(
            UpdateSubpackRequest(
                server_name=name,
                pack_uuid="missing-pack",
                pack_type="resource",
                subpack_name="missing",
            ),
            app_context=app_context,
        )
    assert (
        await list_installed_addons(
            ListInstalledAddonsRequest(server_name=name),
            app_context=app_context,
        )
        == before
    )

    # Full lifecycle (defaults to stop_start_server=False)
    import_res = await import_addon(
        ImportAddonRequest(
            server_name=name,
            addon_file_paths=[str(valid_behavior_pack_zip)],
        ),
        app_context=app_context,
    )
    assert import_res.status == "success"
    assert len(import_res.applied) == 1

    async def packs():
        return (
            await list_installed_addons(
                ListInstalledAddonsRequest(server_name=name), app_context=app_context
            )
        ).addons.behavior_packs

    addon = next(pack for pack in await packs() if pack.name == "Valid BP Zip")
    assert addon.status == "ACTIVE"
    world = (
        Path(populated_server.paths.server_dir)
        / "worlds"
        / await populated_server.get_world_name()
    )
    activation = world / "world_behavior_packs.json"
    assert addon.uuid in {
        entry["pack_id"] for entry in json.loads(activation.read_text())
    }
    item = AddonActionItem(pack_uuid=addon.uuid, pack_type="behavior")
    disable_res = await disable_addon(
        DisableAddonRequest(server_name=name, addons=[item]), app_context=app_context
    )
    assert disable_res.status == "success"
    assert disable_res.applied == [addon.uuid]
    assert (
        next(pack for pack in await packs() if pack.uuid == addon.uuid).status
        == "INACTIVE"
    )
    # Disabling again skips cleanly
    disable_again = await disable_addon(
        DisableAddonRequest(server_name=name, addons=[item]), app_context=app_context
    )
    assert disable_again.status == "skipped"
    assert disable_again.skipped == [addon.uuid]

    enable_res = await enable_addon(
        EnableAddonRequest(server_name=name, addons=[item]), app_context=app_context
    )
    assert enable_res.status == "success"
    assert enable_res.applied == [addon.uuid]
    assert (
        next(pack for pack in await packs() if pack.uuid == addon.uuid).status
        == "ACTIVE"
    )
    active = [pack.uuid for pack in await packs() if pack.status == "ACTIVE"]
    await reorder_addons(
        ReorderAddonsRequest(
            server_name=name, pack_type="behavior", uuids=list(reversed(active))
        ),
        app_context=app_context,
    )
    assert [entry["pack_id"] for entry in json.loads(activation.read_text())] == list(
        reversed(active)
    )
    uninstall_res = await uninstall_addon(
        UninstallAddonRequest(server_name=name, addons=[item]), app_context=app_context
    )
    assert uninstall_res.status == "success"
    assert uninstall_res.applied == [addon.uuid]
    assert addon.uuid not in {pack.uuid for pack in await packs()}


def test_addon_requests_reject_invalid_pack_type():
    for pack_type in ("invalid", "", "behavior_packs"):
        with pytest.raises(ValidationError):
            EnableAddonRequest(
                server_name="test_server",
                addons=[{"pack_uuid": "uuid", "pack_type": pack_type}],
            )


async def test_batch_addon_preflight_dedupe_and_restart_only_on_success(
    app_context, populated_server, monkeypatch
):
    name = populated_server.server_name
    stopped = []
    started = []

    async def fake_is_running(*args, **kwargs):
        return True

    async def fake_stop(*args, **kwargs):
        stopped.append(True)

    async def fake_start(*args, **kwargs):
        started.append(True)

    monkeypatch.setattr(populated_server, "is_running", fake_is_running)
    monkeypatch.setattr(populated_server, "stop", fake_stop)
    monkeypatch.setattr(populated_server, "start", fake_start)

    # All-missing import preflights before stopping the server
    missing_res = await import_addon(
        ImportAddonRequest(
            server_name=name,
            addon_file_paths=["/nonexistent/missing.mcpack"],
            stop_start_server=True,
            restart_only_on_success=True,
        ),
        app_context=app_context,
    )
    assert missing_res.status == "failed"
    assert "missing.mcpack" in missing_res.failed
    assert stopped == []
    assert started == []

    # Direct batch dedupe preserves one outcome per unique (uuid, pack_type)
    applied, skipped, failed = await populated_server.addons.enable_addons_batch(
        [("missing-uuid", "behavior"), ("missing-uuid", "behavior")]
    )
    assert applied == []
    assert skipped == []
    assert list(failed.keys()) == ["missing-uuid"]

    # All-failed enable skips restart when restart_only_on_success=True
    enable_res = await enable_addon(
        EnableAddonRequest(
            server_name=name,
            addons=[
                AddonActionItem(pack_uuid="missing-uuid", pack_type="behavior"),
            ],
            stop_start_server=True,
            restart_only_on_success=True,
        ),
        app_context=app_context,
    )
    assert enable_res.status == "failed"
    assert list(enable_res.failed.keys()) == ["missing-uuid"]
    assert stopped == [True]
    assert started == []

    # Multiple invalid import paths with duplicate basenames still preflight cleanly
    stopped.clear()
    dup_missing = await import_addon(
        ImportAddonRequest(
            server_name=name,
            addon_file_paths=[
                "/nonexistent/a/missing.mcpack",
                "/nonexistent/b/missing.mcpack",
            ],
            stop_start_server=True,
            restart_only_on_success=True,
        ),
        app_context=app_context,
    )
    assert dup_missing.status == "failed"
    assert set(dup_missing.failed.keys()) == {
        "/nonexistent/a/missing.mcpack",
        "/nonexistent/b/missing.mcpack",
    }
    assert stopped == []


@pytest.mark.asyncio
async def test_import_addon_mixed_preflight_and_uninstall_write_failure(
    app_context, populated_server, tmp_path, monkeypatch
):
    import os

    from bedrock_server_manager.bedrock.server.addons import manager as addon_core

    name = populated_server.server_name
    valid_file = tmp_path / "good.mcpack"
    valid_file.write_bytes(b"placeholder")
    seen_paths = []

    async def fake_batch(paths):
        seen_paths.extend(paths)
        return ([os.path.basename(p) for p in paths], [], {})

    monkeypatch.setattr(
        populated_server.addons, "process_addon_files_batch", fake_batch
    )

    res = await import_addon(
        ImportAddonRequest(
            server_name=name,
            addon_file_paths=[str(valid_file), "/nonexistent/bad.mcpack"],
            stop_start_server=False,
        ),
        app_context=app_context,
    )
    assert seen_paths == [str(valid_file)]
    assert res.applied == ["good.mcpack"]
    assert "bad.mcpack" in res.failed

    # Uninstall activation JSON write failure preserves physical pack folder
    world_name = await populated_server.get_world_name()
    world_dir = os.path.join(populated_server.paths.server_dir, "worlds", world_name)
    bp_dir = os.path.join(world_dir, "behavior_packs", "pack_one")
    os.makedirs(bp_dir, exist_ok=True)
    with open(os.path.join(bp_dir, "manifest.json"), "w", encoding="utf-8") as fh:
        fh.write(
            '{"format_version": 2, "header": {"name": "Pack One", "uuid": "uuid-1", "version": [1, 0, 0]}}'
        )
    json_path = os.path.join(world_dir, "world_behavior_packs.json")
    with open(json_path, "w", encoding="utf-8") as fh:
        fh.write('[{"pack_id": "uuid-1", "version": [1, 0, 0]}]')

    async def fail_save(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(addon_core, "save_json", fail_save)
    applied, skipped, failed = await populated_server.addons.remove_addons_batch(
        [("uuid-1", "behavior")]
    )
    assert applied == []
    assert skipped == []
    assert "uuid-1" in failed
    assert os.path.isdir(bp_dir)
