"""Integration tests for Phase 4: directory search/pagination, DB name history, and player merge."""

from datetime import datetime, timedelta, timezone

import pytest

from bedrock_server_manager.api import player as player_api
from bedrock_server_manager.models.player import (
    AddPlayersManuallyRequest,
    AddPlayerWarningRequest,
    CreatePlayerGroupRequest,
    GetAllKnownPlayersRequest,
    GetPlayerHistoryRequest,
    GetPlayerModerationRequest,
    MergePlayerRequest,
    SetPlayerGroupMembersRequest,
    UpdatePlayerRequest,
)


@pytest.mark.asyncio
async def test_directory_search_including_past_names_and_pagination(app_context):
    """GET /players/get supports q (including DB name history), status, sort, limit, offset, and total."""
    await player_api.add_players_manually(
        AddPlayersManuallyRequest(
            players=[
                {"name": "OldHero", "xuid": "2535400000004001", "alias": "Founder"},
                {"name": "PendingGuy"},
                {"name": "ZetaPlayer", "xuid": "2535400000004003"},
            ]
        ),
        app_context=app_context,
    )
    all_res = await player_api.get_all_known_players(
        GetAllKnownPlayersRequest(), app_context=app_context
    )
    assert all_res.total == 3
    hero_id = next(p.id for p in all_res.players if p.name == "OldHero")

    # Manual rename records DB name history
    await player_api.update_player(
        UpdatePlayerRequest(player_id=hero_id, name="NewHero", xuid="2535400000004001"),
        app_context=app_context,
    )

    # Searching by past gamertag "OldHero" still finds "NewHero"
    search_res = await player_api.get_all_known_players(
        GetAllKnownPlayersRequest(q="OldHero"), app_context=app_context
    )
    assert search_res.total == 1
    assert search_res.players[0].name == "NewHero"

    # Status filter: pending
    pending_res = await player_api.get_all_known_players(
        GetAllKnownPlayersRequest(status="pending"), app_context=app_context
    )
    assert pending_res.total == 1
    assert pending_res.players[0].name == "PendingGuy"

    # Sorting & pagination
    page1 = await player_api.get_all_known_players(
        GetAllKnownPlayersRequest(sort="name", limit=2, offset=0),
        app_context=app_context,
    )
    assert page1.total == 3
    assert [p.name for p in page1.players] == ["NewHero", "PendingGuy"]

    page2 = await player_api.get_all_known_players(
        GetAllKnownPlayersRequest(sort="name", limit=2, offset=2),
        app_context=app_context,
    )
    assert page2.total == 3
    assert [p.name for p in page2.players] == ["ZetaPlayer"]


@pytest.mark.asyncio
async def test_merge_duplicate_players_transfers_all_records(app_context):
    """Merging source into target transfers sessions, stats, moderation, groups, and fills blank metadata."""
    await player_api.add_players_manually(
        AddPlayersManuallyRequest(
            players=[
                {
                    "name": "DuplicateSrc",
                    "alias": "SrcAlias",
                    "notes": "From pending",
                },
                {
                    "name": "PrimaryTarget",
                    "xuid": "2535400000004010",
                },
            ]
        ),
        app_context=app_context,
    )
    all_res = await player_api.get_all_known_players(
        GetAllKnownPlayersRequest(), app_context=app_context
    )
    src_id = next(p.id for p in all_res.players if p.name == "DuplicateSrc")
    tgt_id = next(p.id for p in all_res.players if p.name == "PrimaryTarget")

    # Add source to a group and give source a warning
    grp = (
        await player_api.create_player_group(
            CreatePlayerGroupRequest(name="VIPs"), app_context=app_context
        )
    ).group
    await player_api.set_player_group_members(
        SetPlayerGroupMembersRequest(group_id=grp.id, player_ids=[src_id]),
        app_context=app_context,
    )
    await player_api.add_player_warning(
        AddPlayerWarningRequest(
            player_id=src_id, reason="Warning on duplicate", actor_username="admin"
        ),
        app_context=app_context,
    )

    # Record a session for target so we verify stats survive merge
    now = datetime.now(timezone.utc)
    await app_context.storage.record_player_activity_batch(
        players_data=[
            {
                "name": "PrimaryTarget",
                "xuid": "2535400000004010",
                "last_server": "srv1",
                "seen_at": now,
            }
        ],
        server_timestamps={},
        session_events=[
            {
                "xuid": "2535400000004010",
                "name": "PrimaryTarget",
                "server_name": "srv1",
                "action": "connected",
                "timestamp": now - timedelta(minutes=20),
            },
            {
                "xuid": "2535400000004010",
                "name": "PrimaryTarget",
                "server_name": "srv1",
                "action": "disconnected",
                "timestamp": now,
            },
        ],
    )

    merged = await player_api.merge_players(
        MergePlayerRequest(source_player_id=src_id, target_player_id=tgt_id),
        app_context=app_context,
    )
    assert merged.merged_from_id == src_id
    assert merged.player.id == tgt_id
    assert merged.player.name == "PrimaryTarget"
    assert merged.player.alias == "SrcAlias"
    assert merged.player.notes == "From pending"
    assert merged.player.active_warnings == 1
    assert any(g.id == grp.id for g in merged.player.groups)

    # Source deleted
    after_all = await player_api.get_all_known_players(
        GetAllKnownPlayersRequest(), app_context=app_context
    )
    assert after_all.total == 1

    # Moderation event transferred
    mod = await player_api.get_player_moderation(
        GetPlayerModerationRequest(player_id=tgt_id), app_context=app_context
    )
    assert len(mod.events) == 1
    assert mod.events[0].reason == "Warning on duplicate"

    # Name history includes DuplicateSrc -> PrimaryTarget
    hist = await player_api.get_player_history(
        GetPlayerHistoryRequest(player_id=tgt_id), app_context=app_context
    )
    assert any(e.name == "DuplicateSrc" for e in hist.name_history)
    assert hist.total_playtime_seconds == 1200
