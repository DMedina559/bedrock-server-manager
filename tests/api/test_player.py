from pathlib import Path

import pytest
from pydantic import ValidationError

from bedrock_server_manager.api.player import (
    add_players_manually,
    get_all_known_players,
    remove_players,
    scan_and_update_player_db,
    update_player,
)
from bedrock_server_manager.error import OperationConflictError, ResourceNotFoundError
from bedrock_server_manager.models import (
    AddPlayersManuallyRequest,
    GetAllKnownPlayersRequest,
    PlayerPayload,
    RemovePlayersRequest,
    ScanAndUpdatePlayerDbRequest,
    UpdatePlayerRequest,
)


async def test_player_api_manual_and_log_scan(app_context, real_bedrock_server):
    with pytest.raises(ValidationError):
        AddPlayersManuallyRequest(players=[])

    # Duplicate XUIDs and blank fields are rejected at validation time
    with pytest.raises(ValidationError):
        AddPlayersManuallyRequest(
            players=[
                PlayerPayload(name="Steve", xuid="1234"),
                PlayerPayload(name="SteveClone", xuid="1234"),
            ]
        )
    with pytest.raises(ValidationError):
        AddPlayersManuallyRequest(players=[PlayerPayload(name="Steve", xuid="   ")])
    assert (
        await get_all_known_players(
            GetAllKnownPlayersRequest(), app_context=app_context
        )
    ).players == []

    # Manual players persist, report applied/skipped, and update without duplicates
    response = await add_players_manually(
        AddPlayersManuallyRequest(
            players=[
                PlayerPayload(name="Steve", xuid="1234"),
                PlayerPayload(name="Alex", xuid="5678"),
            ]
        ),
        app_context=app_context,
    )
    assert response.status == "success"
    assert response.applied == ["1234", "5678"]
    assert response.skipped == []
    assert response.failed == {}

    # Re-submitting an unchanged player with a renamed player returns partial
    partial_response = await add_players_manually(
        AddPlayersManuallyRequest(
            players=[
                PlayerPayload(name="Renamed", xuid="1234"),
                PlayerPayload(name="Alex", xuid="5678"),
            ]
        ),
        app_context=app_context,
    )
    assert partial_response.status == "partial"
    assert partial_response.applied == ["1234"]
    assert partial_response.skipped == ["5678"]

    # Re-submitting only unchanged players returns skipped
    skipped_response = await add_players_manually(
        AddPlayersManuallyRequest(players=[PlayerPayload(name="Renamed", xuid="1234")]),
        app_context=app_context,
    )
    assert skipped_response.status == "skipped"
    assert skipped_response.applied == []
    assert skipped_response.skipped == ["1234"]

    await app_context.reload()
    known_response = await get_all_known_players(
        GetAllKnownPlayersRequest(), app_context=app_context
    )
    assert {player.xuid: player.name for player in known_response.players} == {
        "1234": "Renamed",
        "5678": "Alex",
    }

    # Log scan persists real player entries
    Path(real_bedrock_server.paths.server_log_path).write_text(
        "[INFO] Player connected: Steve, xuid: 1234\n[INFO] Player connected:NewPlayer, xuid: 9999\n"
    )
    scan_resp = await scan_and_update_player_db(
        ScanAndUpdatePlayerDbRequest(), app_context=app_context
    )
    assert scan_resp.details.scan_errors == []
    assert scan_resp.details.unique_players_submitted_for_saving == 2
    players = await get_all_known_players(
        GetAllKnownPlayersRequest(), app_context=app_context
    )
    assert {player.xuid: player.name for player in players.players} == {
        "1234": "Steve",
        "5678": "Alex",
        "9999": "NewPlayer",
    }

    # Updating both gamertag and XUID works without storage conflicts
    updated_resp = await update_player(
        UpdatePlayerRequest(
            current_xuid="9999", name="UpdatedPlayer", xuid="2535412345678901"
        ),
        app_context=app_context,
    )
    assert updated_resp.player.name == "UpdatedPlayer"
    assert updated_resp.player.xuid == "2535412345678901"

    # Conflicting gamertag or XUID raises OperationConflictError (not storage_error)
    with pytest.raises(OperationConflictError):
        await update_player(
            UpdatePlayerRequest(
                current_xuid="2535412345678901", name="Steve", xuid="2535412345678901"
            ),
            app_context=app_context,
        )
    with pytest.raises(OperationConflictError):
        await update_player(
            UpdatePlayerRequest(
                current_xuid="2535412345678901", name="UniqueName", xuid="1234"
            ),
            app_context=app_context,
        )
    with pytest.raises(ResourceNotFoundError):
        await update_player(
            UpdatePlayerRequest(current_xuid="404404", name="Missing", xuid="404404"),
            app_context=app_context,
        )

    # Batch add with conflicting gamertag reports conflict in failed instead of crashing
    conflict_batch = await add_players_manually(
        AddPlayersManuallyRequest(players=[PlayerPayload(name="Steve", xuid="777777")]),
        app_context=app_context,
    )
    assert conflict_batch.status == "failed"
    assert conflict_batch.applied == []
    assert conflict_batch.failed["777777"].code == "conflict"

    # Batch remove deletes existing players and skips missing XUIDs
    with pytest.raises(ValidationError):
        RemovePlayersRequest(players=[])
    with pytest.raises(ValidationError):
        RemovePlayersRequest(players=["1234", "1234"])

    remove_resp = await remove_players(
        RemovePlayersRequest(players=["5678", "999999"]),
        app_context=app_context,
    )
    assert remove_resp.status == "partial"
    assert remove_resp.applied == ["5678"]
    assert remove_resp.skipped == ["999999"]

    remaining = await get_all_known_players(
        GetAllKnownPlayersRequest(), app_context=app_context
    )
    assert "5678" not in {p.xuid for p in remaining.players}
