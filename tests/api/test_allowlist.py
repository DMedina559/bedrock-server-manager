from pathlib import Path

import pytest
from pydantic import ValidationError

from bedrock_server_manager.api.allowlist import (
    add_to_allowlist,
    get_allowlist,
    remove_from_allowlist,
)
from bedrock_server_manager.error import BSMError
from bedrock_server_manager.models import (
    AddToAllowlistRequest,
    GetAllowlistRequest,
    RemoveFromAllowlistRequest,
)


async def test_allowlist_api_persists_and_reports_missing_players(
    app_context, real_bedrock_server
):
    name = real_bedrock_server.server_name
    request = AddToAllowlistRequest.model_validate(
        {
            "server_name": name,
            "players": [{"name": "p1", "xuid": "123", "ignoresPlayerLimit": True}],
        }
    )
    first = await add_to_allowlist(request, app_context=app_context)
    assert first.status == "success"
    assert first.applied == ["p1"]
    assert first.skipped == []

    second = await add_to_allowlist(request, app_context=app_context)
    assert second.status == "skipped"
    assert second.applied == []
    assert second.skipped == ["p1"]

    result = await get_allowlist(
        GetAllowlistRequest(server_name=name), app_context=app_context
    )
    assert any(
        p.name == "p1" and p.xuid == "123" and p.ignoresPlayerLimit
        for p in result.players
    )

    removed = await remove_from_allowlist(
        RemoveFromAllowlistRequest(server_name=name, players=["p1", "p2"]),
        app_context=app_context,
    )
    assert removed.status == "partial"
    assert removed.applied == ["p1"]
    assert removed.skipped == ["p2"]
    assert not any(
        p.name == "p1"
        for p in (
            await get_allowlist(
                GetAllowlistRequest(server_name=name), app_context=app_context
            )
        ).players
    )


@pytest.mark.parametrize(
    "model,payload",
    [
        (AddToAllowlistRequest, {"server_name": "", "players": [{"name": "p1"}]}),
        (AddToAllowlistRequest, {"server_name": "test_server", "players": []}),
        (AddToAllowlistRequest, {"server_name": "test_server", "players": "invalid"}),
        (
            AddToAllowlistRequest,
            {
                "server_name": "test_server",
                "players": [{"name": "Steve"}, {"name": "steve"}],
            },
        ),
        (GetAllowlistRequest, {"server_name": ""}),
        (RemoveFromAllowlistRequest, {"server_name": "", "players": ["p1"]}),
        (RemoveFromAllowlistRequest, {"server_name": "test_server", "players": []}),
        (
            RemoveFromAllowlistRequest,
            {"server_name": "test_server", "players": ["Steve", "STEVE"]},
        ),
    ],
)
def test_allowlist_requests_reject_invalid_input(model, payload):
    with pytest.raises(ValidationError):
        model.model_validate(payload)


async def test_allowlist_api_reports_corrupt_disk_data(
    app_context, real_bedrock_server
):
    (Path(real_bedrock_server.paths.server_dir) / "allowlist.json").write_text("broken")
    with pytest.raises(BSMError):
        await get_allowlist(
            GetAllowlistRequest(server_name=real_bedrock_server.server_name),
            app_context=app_context,
        )
