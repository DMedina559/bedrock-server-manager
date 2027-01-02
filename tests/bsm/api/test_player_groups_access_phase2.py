"""Integration tests for Phase 2 player groups, cross-server access matrix, and rename sync."""

from __future__ import annotations

import pytest

from bedrock_server_manager.api import allowlist as allowlist_api
from bedrock_server_manager.api import ban as ban_api
from bedrock_server_manager.api import player as player_api
from bedrock_server_manager.error import OperationConflictError
from bedrock_server_manager.models.allowlist import (
    AddToAllowlistRequest,
    AllowlistPlayerPayload,
    GetAllowlistRequest,
)
from bedrock_server_manager.models.ban import AddGlobalBanRequest, BanPlayerPayload
from bedrock_server_manager.models.player import (
    AddPlayersManuallyRequest,
    ApplyPlayerGroupRequest,
    CreatePlayerGroupRequest,
    DeletePlayerGroupRequest,
    GetAllKnownPlayersRequest,
    GetPlayerAccessRequest,
    ListPlayerGroupsRequest,
    PlayerPayload,
    PlayerServerAccessUpdate,
    SetPlayerGroupMembersRequest,
    UpdatePlayerAccessRequest,
    UpdatePlayerGroupRequest,
)


@pytest.mark.asyncio
async def test_player_groups_crud_members_and_bulk_apply(
    app_context, real_bedrock_server
):
    server_name = real_bedrock_server.server_name
    xuid1 = "2535413537907001"
    xuid2 = "2535413537907002"
    await player_api.add_players_manually(
        AddPlayersManuallyRequest(
            players=[
                PlayerPayload(name="StaffOne", xuid=xuid1),
                PlayerPayload(name="StaffTwo", xuid=xuid2),
            ]
        ),
        app_context=app_context,
    )
    known = (
        await player_api.get_all_known_players(
            GetAllKnownPlayersRequest(), app_context=app_context
        )
    ).players
    id_by_name = {p.name: p.id for p in known}

    # Create group
    created = await player_api.create_player_group(
        CreatePlayerGroupRequest(
            name="Staff",
            color="#3b82f6",
            description="Server moderators",
            player_ids=[id_by_name["StaffOne"]],
        ),
        app_context=app_context,
    )
    gid = created.group.id
    assert created.group.member_ids == [id_by_name["StaffOne"]]

    # Duplicate name conflict
    with pytest.raises(OperationConflictError):
        await player_api.create_player_group(
            CreatePlayerGroupRequest(name="staff"),
            app_context=app_context,
        )

    # Update metadata & add second member
    updated = await player_api.update_player_group(
        UpdatePlayerGroupRequest(group_id=gid, description="Core staff team"),
        app_context=app_context,
    )
    assert updated.group.description == "Core staff team"

    members_res = await player_api.set_player_group_members(
        SetPlayerGroupMembersRequest(
            group_id=gid, add_player_ids=[id_by_name["StaffTwo"]]
        ),
        app_context=app_context,
    )
    assert set(members_res.group.member_ids) == {
        id_by_name["StaffOne"],
        id_by_name["StaffTwo"],
    }

    # Player list carries group badges
    known_after = (
        await player_api.get_all_known_players(
            GetAllKnownPlayersRequest(), app_context=app_context
        )
    ).players
    staff_one = next(p for p in known_after if p.name == "StaffOne")
    assert [g.name for g in staff_one.groups] == ["Staff"]

    # Scheduler target adapter enumerates player_groups
    group_targets = await app_context.scheduler.list_targets("player_groups")
    assert any(opt.id == str(gid) for opt in group_targets.options)

    # Bulk apply: allowlist_add + permissions_set
    apply_al = await player_api.apply_player_group(
        ApplyPlayerGroupRequest(
            group_id=gid,
            servers=[server_name],
            action="allowlist_add",
            ignores_player_limit=True,
        ),
        app_context=app_context,
    )
    assert apply_al.results[0].status == "success"
    assert set(apply_al.results[0].applied) == {"StaffOne", "StaffTwo"}

    apply_perm = await player_api.apply_player_group(
        ApplyPlayerGroupRequest(
            group_id=gid,
            servers=[server_name],
            action="permissions_set",
            permission="operator",
        ),
        app_context=app_context,
    )
    assert apply_perm.results[0].status == "success"

    # Delete group
    del_res = await player_api.delete_player_group(
        DeletePlayerGroupRequest(group_id=gid), app_context=app_context
    )
    assert del_res.group_id == gid
    remaining = await player_api.list_player_groups(
        ListPlayerGroupsRequest(), app_context=app_context
    )
    assert remaining.groups == []


@pytest.mark.asyncio
async def test_cross_server_player_access_matrix_and_rename_sync(
    app_context, real_bedrock_server
):
    server_name = real_bedrock_server.server_name
    xuid = "2535413537907999"
    await player_api.add_players_manually(
        AddPlayersManuallyRequest(players=[PlayerPayload(name="OldTag", xuid=xuid)]),
        app_context=app_context,
    )
    all_players = await app_context.storage.get_all_players()
    player_id = next(p["id"] for p in all_players if p["xuid"] == xuid)

    # Update access matrix: allowlist + operator + server ban
    upd = await player_api.update_player_access(
        UpdatePlayerAccessRequest(
            player_id=player_id,
            servers=[
                PlayerServerAccessUpdate(
                    server_name=server_name,
                    allowlisted=True,
                    ignores_player_limit=True,
                    permission_level="operator",
                    banned=True,
                    ban_reason="Matrix test",
                )
            ],
            actor_username="admin",
        ),
        app_context=app_context,
    )
    assert upd.updated_servers == [server_name]
    assert upd.errors == {}
    row = next(s for s in upd.servers if s.server_name == server_name)
    assert row.allowlisted is True
    assert row.ignores_player_limit is True
    assert row.permission_level == "operator"
    assert row.banned is True
    assert row.ban_reason == "Matrix test"

    # Add global ban and verify get_player_access surfaces it
    await ban_api.add_global_ban(
        AddGlobalBanRequest(
            players=[BanPlayerPayload(name="OldTag", xuid=xuid, reason="Global test")],
            actor_username="admin",
        ),
        app_context=app_context,
    )
    matrix = await player_api.get_player_access(
        GetPlayerAccessRequest(player_id=player_id), app_context=app_context
    )
    assert matrix.global_ban is not None
    assert matrix.global_ban.reason == "Global test"

    # Rename observed for same XUID -> auto-syncs allowlist.json to NewTag
    await allowlist_api.add_to_allowlist(
        AddToAllowlistRequest(
            server_name=server_name,
            players=[AllowlistPlayerPayload(name="OldTag", xuid=xuid)],
        ),
        app_context=app_context,
    )
    await app_context.storage.save_players([{"name": "NewTag", "xuid": xuid}])
    al = await allowlist_api.get_allowlist(
        GetAllowlistRequest(server_name=server_name), app_context=app_context
    )
    assert any(p.xuid == xuid and p.name == "NewTag" for p in al.players)


@pytest.mark.asyncio
async def test_warning_status_lifecycle_and_active_warning_counts(app_context):
    """Warnings support active/disputed/voided statuses and only active warnings count."""
    from bedrock_server_manager.api import player as player_api
    from bedrock_server_manager.models.player import (
        AddPlayerWarningRequest,
        GetAllKnownPlayersRequest,
        GetPlayerModerationRequest,
        GetPlayerRequest,
        UpdatePlayerModerationRequest,
    )

    p_res = await player_api.add_players_manually(
        AddPlayersManuallyRequest(
            players=[{"name": "WarnedOne", "xuid": "2535499999990001"}]
        ),
        app_context=app_context,
    )
    assert len(p_res.applied) == 1
    all_before = await player_api.get_all_known_players(
        GetAllKnownPlayersRequest(), app_context=app_context
    )
    player_id = next(p.id for p in all_before.players if p.name == "WarnedOne")

    w1 = await player_api.add_player_warning(
        AddPlayerWarningRequest(
            player_id=player_id, reason="First strike", actor_username="admin"
        ),
        app_context=app_context,
    )
    w2 = await player_api.add_player_warning(
        AddPlayerWarningRequest(
            player_id=player_id, reason="Second strike", actor_username="admin"
        ),
        app_context=app_context,
    )
    assert w1.event.status == "active"
    assert w2.event.status == "active"

    one = await player_api.get_player(
        GetPlayerRequest(player_id=player_id), app_context=app_context
    )
    assert one.player.active_warnings == 2

    disputed = await player_api.update_player_moderation_event(
        UpdatePlayerModerationRequest(
            player_id=player_id,
            event_id=w1.event.id,
            status="disputed",
            resolution_note="Under review",
            actor_username="mod1",
        ),
        app_context=app_context,
    )
    assert disputed.event.status == "disputed"
    assert disputed.event.resolution_note == "Under review"
    assert disputed.event.resolved_by == "mod1"
    assert disputed.event.resolved_at is not None

    # Disputed warning no longer counts as active
    one = await player_api.get_player(
        GetPlayerRequest(player_id=player_id), app_context=app_context
    )
    assert one.player.active_warnings == 1

    voided = await player_api.update_player_moderation_event(
        UpdatePlayerModerationRequest(
            player_id=player_id,
            event_id=w2.event.id,
            status="voided",
            resolution_note="Issued in error",
            actor_username="admin",
        ),
        app_context=app_context,
    )
    assert voided.event.status == "voided"

    all_after = await player_api.get_all_known_players(
        GetAllKnownPlayersRequest(), app_context=app_context
    )
    listed = next(p for p in all_after.players if p.id == player_id)
    assert listed.active_warnings == 0

    # Restore w1 back to active (disputed -> active is allowed)
    restored = await player_api.update_player_moderation_event(
        UpdatePlayerModerationRequest(
            player_id=player_id,
            event_id=w1.event.id,
            status="active",
            actor_username="admin",
        ),
        app_context=app_context,
    )
    assert restored.event.status == "active"

    # Voided events are permanent and cannot be restored or disputed
    from bedrock_server_manager.error import UserInputError

    with pytest.raises(UserInputError, match="permanently voided"):
        await player_api.update_player_moderation_event(
            UpdatePlayerModerationRequest(
                player_id=player_id,
                event_id=w2.event.id,
                status="active",
                actor_username="admin",
            ),
            app_context=app_context,
        )

    mod = await player_api.get_player_moderation(
        GetPlayerModerationRequest(player_id=player_id), app_context=app_context
    )
    by_id = {e.id: e for e in mod.events}
    assert by_id[w1.event.id].status == "active"
    assert by_id[w2.event.id].status == "voided"

    # Audit history entries for dispute, void, and restore are recorded
    actions = [e.action for e in mod.events]
    assert "dispute" in actions
    assert "void" in actions
    assert "restore" in actions

    # Audit entries themselves cannot be modified
    void_audit = next(e for e in mod.events if e.action == "void")
    with pytest.raises(UserInputError, match="audit log entry"):
        await player_api.update_player_moderation_event(
            UpdatePlayerModerationRequest(
                player_id=player_id,
                event_id=void_audit.id,
                status="voided",
                actor_username="admin",
            ),
            app_context=app_context,
        )

    # Voiding a global ban event also lifts the active global ban
    from bedrock_server_manager.api import ban as ban_api
    from bedrock_server_manager.models.ban import (
        AddGlobalBanRequest,
        BanPlayerPayload,
        GetGlobalBansRequest,
    )

    await ban_api.add_global_ban(
        AddGlobalBanRequest(
            players=[
                BanPlayerPayload(
                    name="WarnedOne",
                    xuid="2535499999990001",
                    reason="Accidental ban",
                )
            ],
            actor_username="admin",
        ),
        app_context=app_context,
    )
    bans_before = await ban_api.get_global_bans(
        GetGlobalBansRequest(), app_context=app_context
    )
    assert any(b.xuid == "2535499999990001" for b in bans_before.bans)

    mod_after_ban = await player_api.get_player_moderation(
        GetPlayerModerationRequest(player_id=player_id, action="ban"),
        app_context=app_context,
    )
    ban_event_id = mod_after_ban.events[0].id
    await player_api.update_player_moderation_event(
        UpdatePlayerModerationRequest(
            player_id=player_id,
            event_id=ban_event_id,
            status="voided",
            resolution_note="Overturned",
            actor_username="admin",
        ),
        app_context=app_context,
    )
    bans_after = await ban_api.get_global_bans(
        GetGlobalBansRequest(), app_context=app_context
    )
    assert not any(b.xuid == "2535499999990001" for b in bans_after.bans)
