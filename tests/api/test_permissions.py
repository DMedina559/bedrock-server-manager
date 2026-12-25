import pytest
from pydantic import ValidationError

from bedrock_server_manager.api.permissions import (
    get_permissions,
    remove_permissions,
    set_permissions,
)
from bedrock_server_manager.api.player import add_players_manually
from bedrock_server_manager.models import (
    AddPlayersManuallyRequest,
    GetPermissionsRequest,
    PlayerPayload,
    PlayerPermissionPayload,
    RemovePermissionsRequest,
    SetPermissionsRequest,
)


async def test_permission_api_updates_real_file_and_omits_global_players(
    app_context, real_bedrock_server
):
    name = real_bedrock_server.server_name
    await add_players_manually(
        AddPlayersManuallyRequest(
            players=[PlayerPayload(name="GlobalOnly", xuid="999999")]
        ),
        app_context=app_context,
    )

    for level in ("operator", "member", "visitor"):
        response = await set_permissions(
            SetPermissionsRequest(
                server_name=name,
                players=[
                    PlayerPermissionPayload(xuid="123", name="Player", permission=level)
                ],
            ),
            app_context=app_context,
        )
        assert response.status == "success"
        assert response.applied == ["123"]
        assert response.skipped == []

        result = await get_permissions(
            GetPermissionsRequest(server_name=name), app_context=app_context
        )
        assert [p.xuid for p in result.permissions] == ["123"]
        assert result.permissions[0].permission_level == level

    unchanged = await set_permissions(
        SetPermissionsRequest(
            server_name=name,
            players=[
                PlayerPermissionPayload(xuid="123", name="Player", permission="visitor")
            ],
        ),
        app_context=app_context,
    )
    assert unchanged.status == "skipped"
    assert unchanged.applied == []
    assert unchanged.skipped == ["123"]

    # Batch remove deletes existing entry and skips missing XUIDs
    removed = await remove_permissions(
        RemovePermissionsRequest(server_name=name, players=["123", "999"]),
        app_context=app_context,
    )
    assert removed.status == "partial"
    assert removed.applied == ["123"]
    assert removed.skipped == ["999"]

    after_remove = await get_permissions(
        GetPermissionsRequest(server_name=name), app_context=app_context
    )
    assert after_remove.permissions == []

    # Removing again skips cleanly
    removed_again = await remove_permissions(
        RemovePermissionsRequest(server_name=name, players=["123"]),
        app_context=app_context,
    )
    assert removed_again.status == "skipped"
    assert removed_again.applied == []
    assert removed_again.skipped == ["123"]


@pytest.mark.parametrize(
    "payload",
    [
        {
            "server_name": "",
            "players": [{"xuid": "123", "name": "Player", "permission": "member"}],
        },
        {"server_name": "test_server", "players": []},
        {
            "server_name": "test_server",
            "players": [{"xuid": "", "name": "Player", "permission": "member"}],
        },
        {
            "server_name": "test_server",
            "players": [{"xuid": "123", "name": "Player", "permission": "invalid"}],
        },
        {
            "server_name": "test_server",
            "players": [
                {"xuid": "123", "permission": "member"},
                {"xuid": "123", "permission": "operator"},
            ],
        },
    ],
)
def test_permission_request_validation(payload):
    with pytest.raises(ValidationError):
        SetPermissionsRequest.model_validate(payload)
