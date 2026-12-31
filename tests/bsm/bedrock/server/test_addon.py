import json
import os
from unittest.mock import patch

import pytest
from bsm_test_utils import (
    PackFaults,
    PackSpec,
    create_behavior_pack,
    create_resource_pack,
    write_mcpack,
)
from pydantic import ValidationError

from bedrock_server_manager.bedrock.data import SubpackRecord
from bedrock_server_manager.error import ConfigParseError
from bedrock_server_manager.models.addon import ListInstalledAddonsResponse


async def test_addon_lifecycle_and_subpack_listing(real_bedrock_server):
    """Test listing, enabling, disabling, reordering, subpack extensions, and removing addons."""
    server = real_bedrock_server
    with patch.object(server, "get_world_name", return_value="test_world"):
        world_dir = os.path.join(server.paths.server_dir, "worlds", "test_world")
        bp_dir = os.path.join(world_dir, "behavior_packs")
        rp_dir = os.path.join(world_dir, "resource_packs")
        os.makedirs(bp_dir, exist_ok=True)
        os.makedirs(rp_dir, exist_ok=True)

        bp1_path = create_behavior_pack(bp_dir, name="bp1", as_zip=False)
        bp2_path = create_behavior_pack(bp_dir, name="bp2", as_zip=False)
        rp_path = create_resource_pack(rp_dir, name="rp1", as_zip=False)

        with open(os.path.join(bp1_path, "manifest.json")) as f:
            bp1_uuid = json.load(f)["header"]["uuid"]
        with open(os.path.join(bp2_path, "manifest.json")) as f:
            bp2_uuid = json.load(f)["header"]["uuid"]
        with open(os.path.join(rp_path, "manifest.json")) as f:
            rp_uuid = json.load(f)["header"]["uuid"]

        addons = await server.addons.list_installed_addons()
        assert len(addons["behavior_packs"]) == 2
        assert len(addons["resource_packs"]) == 1
        assert {p["uuid"] for p in addons["behavior_packs"]} == {bp1_uuid, bp2_uuid}
        assert addons["resource_packs"][0]["uuid"] == rp_uuid

        # Enable and Disable
        await server.addons.enable_addon(bp1_uuid, "behavior")
        bp_json_path = os.path.join(world_dir, "world_behavior_packs.json")
        assert os.path.exists(bp_json_path)
        with open(bp_json_path) as f:
            data = json.load(f)
            assert len(data) == 1 and data[0]["pack_id"] == bp1_uuid

        addons = await server.addons.list_installed_addons()
        bp1_entry = next(p for p in addons["behavior_packs"] if p["uuid"] == bp1_uuid)
        assert bp1_entry["status"] == "ACTIVE"

        await server.addons.disable_addon(bp1_uuid, "behavior")
        with open(bp_json_path) as f:
            assert json.load(f) == []
        addons = await server.addons.list_installed_addons()
        bp1_entry = next(p for p in addons["behavior_packs"] if p["uuid"] == bp1_uuid)
        assert bp1_entry["status"] == "INACTIVE"

        # Reorder enabled addons
        await server.addons.enable_addon(bp1_uuid, "behavior")
        await server.addons.enable_addon(bp2_uuid, "behavior")
        await server.addons.reorder_addons([bp2_uuid, bp1_uuid], "behavior")
        with open(bp_json_path) as f:
            data = json.load(f)
            assert [d["pack_id"] for d in data] == [bp2_uuid, bp1_uuid]

        # Remove addons
        await server.addons.remove_addon(bp1_uuid, "behavior")
        await server.addons.remove_addon(bp2_uuid, "behavior")
        addons = await server.addons.list_installed_addons()
        assert len(addons["behavior_packs"]) == 0
        with open(bp_json_path) as f:
            assert json.load(f) == []

        # Subpack manifest extensions (with and without extra pack)
        subpack_path = create_resource_pack(rp_dir, name="subpacks", as_zip=False)
        manifest_path = os.path.join(subpack_path, "manifest.json")
        with open(manifest_path) as stream:
            manifest = json.load(stream)
        manifest["subpacks"] = [
            {
                "folder_name": f"variant_{index}",
                "name": f"Variant {index}",
                "memory_performance_tier": index,
                "extension": {"future": True},
            }
            for index in range(5)
        ]
        original = json.dumps(manifest)
        with open(manifest_path, "w") as stream:
            stream.write(original)

        addons = await server.addons.list_installed_addons()
        response = ListInstalledAddonsResponse.model_validate(
            {"status": "success", "addons": addons}
        )
        pack = next(p for p in response.addons.resource_packs if p.subpacks)
        assert [p.memory_tier for p in pack.subpacks] == list(range(5))
        assert len(response.addons.resource_packs) == 2
        with open(manifest_path) as stream:
            assert stream.read() == original


async def test_process_mcpack_archives(real_bedrock_server, tmp_path):
    """Test processing valid and corrupt .mcpack archives."""
    server = real_bedrock_server

    with patch.object(server, "get_world_name", return_value="test_world"):
        world_dir = os.path.join(server.paths.server_dir, "worlds", "test_world")
        os.makedirs(world_dir, exist_ok=True)

        bad_mcpack = write_mcpack(
            tmp_path,
            PackSpec(
                name="test_invalid_pack",
                pack_type="data",
                faults=PackFaults(malformed_json=True),
            ),
        )
        with pytest.raises(ConfigParseError):
            await server.addons.process_addon_file(str(bad_mcpack))
        addons = await server.addons.list_installed_addons()
        assert addons.get("behavior_packs", []) == []

        mcpack_path = write_mcpack(
            tmp_path, PackSpec(name="test_pack", pack_type="data")
        )
        await server.addons.process_addon_file(str(mcpack_path))
        addons = await server.addons.list_installed_addons()
        assert len(addons["behavior_packs"]) == 1
        assert addons["behavior_packs"][0]["status"] == "ACTIVE"


def test_subpack_memory_tier_validation():
    for fields, expected in [
        ({"memory_performance_tier": 2}, 2),
        ({"memory_tier": 3}, 3),
        ({"memory_tier": 3, "memory_performance_tier": 2}, 3),
    ]:
        original = dict(fields)
        record = SubpackRecord.model_validate({"folder_name": "default", **fields})
        assert record.memory_tier == expected
        assert "memory_performance_tier" not in record.model_dump()
        assert fields == original

    for field in ("memory_tier", "memory_performance_tier"):
        with pytest.raises(ValidationError):
            SubpackRecord.model_validate({"folder_name": "default", field: -1})


async def test_addon_update_subpack_export_and_world_traversal(
    real_bedrock_server, tmp_path
):
    """Test update_subpack, export_addon, and world_name path traversal rejection."""
    import zipfile

    from bedrock_server_manager.error import (
        AppFileNotFoundError,
        UserInputError,
    )

    server = real_bedrock_server
    world_dir = os.path.join(server.paths.server_dir, "worlds", "test_world")
    rp_dir = os.path.join(world_dir, "resource_packs")
    os.makedirs(rp_dir, exist_ok=True)
    rp_path = create_resource_pack(rp_dir, name="exportable", as_zip=False)
    with open(os.path.join(rp_path, "manifest.json")) as f:
        rp_uuid = json.load(f)["header"]["uuid"]

    # update_subpack fails before activation
    with pytest.raises(AppFileNotFoundError):
        await server.addons.update_subpack(
            rp_uuid, "resource", "hd_variant", world_name="test_world"
        )

    await server.addons.enable_addon(rp_uuid, "resource", world_name="test_world")

    # update_subpack rejects non-active pack UUID
    with pytest.raises(UserInputError, match="not currently active"):
        await server.addons.update_subpack(
            "00000000-0000-0000-0000-000000000000",
            "resource",
            "hd_variant",
            world_name="test_world",
        )

    # update_subpack persists subpack selection for active pack
    await server.addons.update_subpack(
        rp_uuid, "resource", "hd_variant", world_name="test_world"
    )
    rp_json_path = os.path.join(world_dir, "world_resource_packs.json")
    with open(rp_json_path) as f:
        entries = json.load(f)
    assert entries[0]["pack_id"] == rp_uuid
    assert entries[0]["subpack"] == "hd_variant"

    # export_addon produces a valid .mcpack archive containing manifest.json
    export_dir = tmp_path / "exported_addons"
    exported_path = await server.addons.export_addon(
        rp_uuid, "resource", str(export_dir), world_name="test_world"
    )
    assert exported_path.endswith(".mcpack")
    assert os.path.isfile(exported_path)
    with zipfile.ZipFile(exported_path, "r") as zf:
        assert "manifest.json" in zf.namelist()

    # Path traversal in world_name is rejected across addon operations
    for bad_world in ("../escape", "nested/world"):
        with pytest.raises(UserInputError):
            await server.addons.list_installed_addons(world_name=bad_world)
        with pytest.raises(UserInputError):
            await server.addons.update_subpack(
                rp_uuid, "resource", "hd_variant", world_name=bad_world
            )
        with pytest.raises(UserInputError):
            await server.addons.export_addon(
                rp_uuid, "resource", str(export_dir), world_name=bad_world
            )
