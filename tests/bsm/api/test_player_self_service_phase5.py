"""Integration tests for Phase 5: /players/me self-service, first-join events, and moderation pruning."""

from datetime import datetime, timedelta, timezone

import pytest

from bedrock_server_manager.api import player as player_api
from bedrock_server_manager.models.player import (
    AddPlayersManuallyRequest,
    AddPlayerWarningRequest,
    CreatePlayerGroupRequest,
    GetAllKnownPlayersRequest,
    GetMyPlayerProfileRequest,
    GetPlayerModerationRequest,
    LinkPlayerUserRequest,
    PrunePlayerModerationRequest,
    SetPlayerCustomValueRequest,
    UpdatePlayerModerationRequest,
)


@pytest.mark.asyncio
async def test_get_my_player_profile_and_first_join_event(app_context):
    """GET /players/me returns linked player stats/access/moderation, and first join emits once per server."""
    # Create a BSM user to link
    from bedrock_server_manager.db.models import User

    async with app_context.storage.transaction() as session:
        user = User(
            username="selfservice_user",
            hashed_password="test_hashed_password",
            role="user",
        )
        session.add(user)
        await session.flush()
        user_id = int(user.id)
    await player_api.add_players_manually(
        AddPlayersManuallyRequest(
            players=[
                {
                    "name": "LinkedGamer",
                    "xuid": "2535400000005001",
                    "alias": "InternalStaffAlias",
                    "notes": "Confidential staff note",
                }
            ]
        ),
        app_context=app_context,
    )
    all_p = await player_api.get_all_known_players(
        GetAllKnownPlayersRequest(), app_context=app_context
    )
    pid = next(p.id for p in all_p.players if p.name == "LinkedGamer")

    # Set both public and private plugin metadata
    await player_api.set_player_custom_value(
        SetPlayerCustomValueRequest(
            player_id=pid, key="public.economy.coins", value=250
        ),
        app_context=app_context,
    )
    await player_api.set_player_custom_value(
        SetPlayerCustomValueRequest(
            player_id=pid, key="anticheat.internal_score", value=99
        ),
        app_context=app_context,
    )

    # Add player to one public group and one private (admin-only) group
    await player_api.create_player_group(
        CreatePlayerGroupRequest(
            name="VIP", color="#22c55e", is_public=True, player_ids=[pid]
        ),
        app_context=app_context,
    )
    await player_api.create_player_group(
        CreatePlayerGroupRequest(
            name="StaffWatchlist", color="#ef4444", is_public=False, player_ids=[pid]
        ),
        app_context=app_context,
    )

    # Record a warning and void it with an internal resolution note
    warn = await player_api.add_player_warning(
        AddPlayerWarningRequest(
            player_id=pid, reason="Test warning", actor_username="mod_alice"
        ),
        app_context=app_context,
    )
    await player_api.update_player_moderation_event(
        UpdatePlayerModerationRequest(
            player_id=pid,
            event_id=warn.event.id,
            status="voided",
            resolution_note="Internal staff discussion note",
            actor_username="admin_bob",
        ),
        app_context=app_context,
    )

    await player_api.link_player_user(
        LinkPlayerUserRequest(player_id=pid, user_id=user_id),
        app_context=app_context,
    )

    # Track first-join callbacks
    seen_first_joins: list[dict] = []

    async def _capture_first_joins(items: list[dict]) -> None:
        seen_first_joins.extend(items)

    app_context.storage.on_player_first_joins = _capture_first_joins

    now = datetime.now(timezone.utc)
    # First join on srv1 -> triggers first-join
    await app_context.storage.record_player_activity_batch(
        players_data=[
            {
                "name": "LinkedGamer",
                "xuid": "2535400000005001",
                "last_server": "srv1",
                "seen_at": now,
            }
        ],
        server_timestamps={},
        session_events=[
            {
                "xuid": "2535400000005001",
                "name": "LinkedGamer",
                "server_name": "srv1",
                "action": "connected",
                "timestamp": now - timedelta(minutes=15),
            },
            {
                "xuid": "2535400000005001",
                "name": "LinkedGamer",
                "server_name": "srv1",
                "action": "disconnected",
                "timestamp": now - timedelta(minutes=5),
            },
        ],
    )
    assert len(seen_first_joins) == 1
    assert seen_first_joins[0]["server_name"] == "srv1"
    assert seen_first_joins[0]["player_id"] == pid

    # Second join on srv1 -> does NOT trigger first-join again
    await app_context.storage.record_player_activity_batch(
        players_data=[],
        server_timestamps={},
        session_events=[
            {
                "xuid": "2535400000005001",
                "name": "LinkedGamer",
                "server_name": "srv1",
                "action": "connected",
                "timestamp": now - timedelta(minutes=2),
            }
        ],
    )
    assert len(seen_first_joins) == 1

    # Self-service profile
    me = await player_api.get_my_player_profile(
        GetMyPlayerProfileRequest(user_id=user_id), app_context=app_context
    )
    assert len(me.players) == 1
    prof = me.players[0]
    assert prof.player.name == "LinkedGamer"
    assert prof.total_sessions == 2
    assert prof.total_playtime_seconds >= 600

    # Verify administrative/private fields and raw custom metadata are excluded from /players/me
    dumped = prof.model_dump()
    assert "alias" not in dumped["player"]
    assert "notes" not in dumped["player"]
    assert "custom" not in dumped["player"]
    assert "public_custom" not in dumped["player"]
    assert dumped["plugin_sections"] == []

    # Only groups marked is_public=True are exposed on /players/me
    group_names = [g["name"] for g in dumped["player"]["groups"]]
    assert group_names == ["VIP"]

    # Register @player_profile_provider handlers (valid, failing, None-returning)
    from bedrock_server_manager import player_profile_provider

    @player_profile_provider(
        "economy_stats",
        title="Economy",
        description="Player wallet balance.",
    )
    async def _economy_provider(player_info):
        return {"Coins": 250, "Player": player_info.name}

    async def _failing_provider(_player_info):
        raise RuntimeError("boom")

    async def _empty_provider(_player_info):
        return None

    configs = getattr(_economy_provider, "_player_profile_provider_configs", ())
    assert len(configs) == 1
    assert configs[0]["name"] == "economy_stats"
    assert configs[0]["title"] == "Economy"

    pm = app_context.plugin_manager
    pm.register_player_profile_provider(
        plugin_name="economy_plugin",
        provider_name=configs[0]["name"],
        handler=_economy_provider,
        title=configs[0]["title"],
        description=configs[0]["description"],
    )
    pm.register_player_profile_provider(
        plugin_name="broken_plugin",
        provider_name="broken",
        handler=_failing_provider,
    )
    pm.register_player_profile_provider(
        plugin_name="empty_plugin",
        provider_name="empty",
        handler=_empty_provider,
    )
    try:
        # Synchronous handlers must be rejected
        with pytest.raises(ValueError, match="async function"):
            pm.register_player_profile_provider(
                plugin_name="sync_plugin",
                provider_name="sync_bad",
                handler=lambda _p: {"x": 1},
            )

        me_with_plugins = await player_api.get_my_player_profile(
            GetMyPlayerProfileRequest(user_id=user_id), app_context=app_context
        )
        sections = me_with_plugins.players[0].plugin_sections
        assert len(sections) == 1
        assert sections[0].plugin_name == "economy_plugin"
        assert sections[0].provider_name == "economy_stats"
        assert sections[0].title == "Economy"
        assert sections[0].description == "Player wallet balance."
        assert sections[0].data == {"Coins": 250, "Player": "LinkedGamer"}
    finally:
        pm.unregister_player_profile_providers("economy_plugin")
        pm.unregister_player_profile_providers("broken_plugin")
        pm.unregister_player_profile_providers("empty_plugin")

    me_after_unload = await player_api.get_my_player_profile(
        GetMyPlayerProfileRequest(user_id=user_id), app_context=app_context
    )
    assert me_after_unload.players[0].plugin_sections == []

    # Moderation history excludes internal audit actions, staff usernames, and resolution notes
    assert len(dumped["moderation_events"]) == 1
    ev = dumped["moderation_events"][0]
    assert ev["action"] == "warn"
    assert ev["status"] == "voided"
    assert "actor_username" not in ev
    assert "actor_user_id" not in ev
    assert "resolved_by" not in ev
    assert "resolution_note" not in ev


@pytest.mark.asyncio
async def test_prune_player_moderation_events(app_context):
    """Moderation pruning supports dry_run preview and voided_only filtering."""
    await player_api.add_players_manually(
        AddPlayersManuallyRequest(
            players=[{"name": "PruneTarget", "xuid": "2535400000005002"}]
        ),
        app_context=app_context,
    )
    all_p = await player_api.get_all_known_players(
        GetAllKnownPlayersRequest(), app_context=app_context
    )
    pid = next(p.id for p in all_p.players if p.name == "PruneTarget")

    w1 = await player_api.add_player_warning(
        AddPlayerWarningRequest(
            player_id=pid, reason="Active warning", actor_username="admin"
        ),
        app_context=app_context,
    )
    w2 = await player_api.add_player_warning(
        AddPlayerWarningRequest(
            player_id=pid, reason="Voided warning", actor_username="admin"
        ),
        app_context=app_context,
    )
    await player_api.update_player_moderation_event(
        UpdatePlayerModerationRequest(
            player_id=pid,
            event_id=w2.event.id,
            status="voided",
            resolution_note="Mistake",
            actor_username="admin",
        ),
        app_context=app_context,
    )

    preview = await player_api.prune_player_moderation_events(
        PrunePlayerModerationRequest(voided_only=True, dry_run=True),
        app_context=app_context,
    )
    assert preview.dry_run is True
    assert preview.pruned_count == 1

    executed = await player_api.prune_player_moderation_events(
        PrunePlayerModerationRequest(voided_only=True, dry_run=False),
        app_context=app_context,
    )
    assert executed.dry_run is False
    assert executed.pruned_count == 1

    remaining = await player_api.get_player_moderation(
        GetPlayerModerationRequest(player_id=pid), app_context=app_context
    )
    remaining_ids = {e.id for e in remaining.events}
    assert w1.event.id in remaining_ids
    assert w2.event.id not in remaining_ids
