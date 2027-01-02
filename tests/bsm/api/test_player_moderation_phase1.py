"""Integration and unit tests for Phase 1 player moderation, one-shot schedules, and live actions."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from bedrock_server_manager.api import ban as ban_api
from bedrock_server_manager.api import player as player_api
from bedrock_server_manager.bedrock.server.runtime.commands import (
    kick_command,
    tell_command,
    title_command,
    transfer_command,
)
from bedrock_server_manager.error import SendCommandError
from bedrock_server_manager.models.ban import (
    AddGlobalBanRequest,
    AddServerBanRequest,
    BanPlayerPayload,
    GetGlobalBansRequest,
    GetServerBansRequest,
    RemoveGlobalBanRequest,
)
from bedrock_server_manager.models.player import (
    AddPlayersManuallyRequest,
    AddPlayerWarningRequest,
    GetPlayerModerationRequest,
    KickPlayersRequest,
    MessagePlayersRequest,
    PlayerPayload,
    TransferPlayersRequest,
)
from bedrock_server_manager.scheduler.engine import occurrences
from bedrock_server_manager.state.settings import ScheduledTask


def test_console_command_builders_and_validation():
    assert kick_command('Alex"1', "Rule violation") == 'kick "Alex\\"1" Rule violation'
    assert kick_command("Steve", "") == 'kick "Steve"'
    assert tell_command("Steve", "Hello there") == 'tell "Steve" Hello there'
    assert title_command("Steve", "Welcome") == 'title "Steve" title Welcome'
    assert (
        title_command("Steve", "Heads up", mode="actionbar")
        == 'title "Steve" actionbar Heads up'
    )
    assert transfer_command("Steve", "play.example.com", 19133) == (
        'transfer "Steve" play.example.com 19133'
    )

    with pytest.raises(SendCommandError):
        tell_command("Steve", "bad\nline")
    with pytest.raises(SendCommandError):
        transfer_command("Steve", "bad host", 19132)
    with pytest.raises(SendCommandError):
        transfer_command("Steve", "127.0.0.1", 70000)


def test_one_shot_schedule_model_and_occurrences():
    run_at = (datetime.now(timezone.utc) + timedelta(hours=2)).replace(microsecond=0)
    cfg = ScheduledTask(
        schedule_kind="once",
        run_at=run_at.isoformat(),
        task="player:unban",
        targets={"servers": ["srv1"], "players": ["2535413537906883"]},
    )
    slots = occurrences(cfg.model_dump())
    assert slots == [run_at]

    with pytest.raises(ValueError):
        ScheduledTask(schedule_kind="once", run_at=None, task="player:scan")
    with pytest.raises(ValueError):
        ScheduledTask(
            schedule_kind="once",
            run_at="2027-01-02T12:00:00",
            task="player:scan",
        )
    with pytest.raises(ValueError):
        ScheduledTask(
            schedule_kind="recurring",
            run_at=run_at.isoformat(),
            task="player:scan",
        )


@pytest.mark.asyncio
async def test_temp_server_ban_schedules_unban_and_logs_moderation(
    app_context, real_bedrock_server
):
    server_name = real_bedrock_server.server_name
    xuid = "2535413537906883"
    await player_api.add_players_manually(
        AddPlayersManuallyRequest(
            players=[PlayerPayload(name="TempBanned", xuid=xuid)]
        ),
        app_context=app_context,
    )
    all_players = await app_context.storage.get_all_players()
    player_id = next(p["id"] for p in all_players if p["xuid"] == xuid)

    add_res = await ban_api.add_server_ban(
        AddServerBanRequest(
            server_name=server_name,
            players=[
                BanPlayerPayload(
                    name="TempBanned",
                    xuid=xuid,
                    reason="Griefing",
                    duration_seconds=3600,
                )
            ],
            actor_username="admin",
        ),
        app_context=app_context,
    )
    assert add_res.applied == [xuid]

    bans_res = await ban_api.get_server_bans(
        GetServerBansRequest(server_name=server_name),
        app_context=app_context,
    )
    assert len(bans_res.bans) == 1
    ban = bans_res.bans[0]
    assert ban.expires_at is not None
    assert ban.unban_schedule_id is not None

    # Linked one-shot schedule exists in scheduler
    snap = await app_context.scheduler.snapshot()
    linked = next(
        (s for s in snap.schedules if s.schedule_id == ban.unban_schedule_id), None
    )
    assert linked is not None
    assert linked.configuration.schedule_kind == "once"
    assert linked.configuration.task == "player:unban"

    # Triggering the scheduled unban at/after expiry removes the ban and disables the one-shot job
    await app_context.scheduler.tick_once(
        now=datetime.now(timezone.utc) + timedelta(hours=2)
    )
    for _ in range(50):
        bans_after = await ban_api.get_server_bans(
            GetServerBansRequest(server_name=server_name),
            app_context=app_context,
        )
        if not bans_after.bans:
            break
        import asyncio

        await asyncio.sleep(0.05)

    assert bans_after.bans == []

    # Moderation log captured both ban and scheduled unban
    mod = await player_api.get_player_moderation(
        GetPlayerModerationRequest(player_id=player_id),
        app_context=app_context,
    )
    actions = [ev.action for ev in mod.events]
    assert "ban" in actions
    assert "unban" in actions


@pytest.mark.asyncio
async def test_global_bans_and_effective_ban_filtering(
    app_context, real_bedrock_server
):
    server_name = real_bedrock_server.server_name
    xuid_active = "2535413537906001"
    xuid_expired = "2535413537906002"
    past_iso = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()

    add_res = await ban_api.add_global_ban(
        AddGlobalBanRequest(
            players=[
                BanPlayerPayload(
                    name="GlobalActive",
                    xuid=xuid_active,
                    reason="Cheating",
                    duration_seconds=7200,
                ),
                BanPlayerPayload(
                    name="GlobalExpired",
                    xuid=xuid_expired,
                    reason="Old ban",
                    expires_at=past_iso,
                ),
            ],
            actor_username="admin",
        ),
        app_context=app_context,
    )
    assert set(add_res.applied) == {xuid_active, xuid_expired}

    global_all = await ban_api.get_global_bans(
        GetGlobalBansRequest(include_expired=True), app_context=app_context
    )
    assert len(global_all.bans) == 2
    assert all(b.is_global for b in global_all.bans)

    # Effective bans for the server include only non-expired global bans
    async with app_context.storage.transaction() as session:
        effective = await app_context.storage.ban_repo.get_effective_bans(
            session, server_name
        )
    assert [b.xuid for b in effective] == [xuid_active]

    # Server ban query with include_global=True and include_expired=False
    srv_bans = await ban_api.get_server_bans(
        GetServerBansRequest(
            server_name=server_name, include_global=True, include_expired=False
        ),
        app_context=app_context,
    )
    assert [b.xuid for b in srv_bans.bans] == [xuid_active]

    # Removing global ban cleans up its linked unban schedule
    active_schedule_id = next(
        b.unban_schedule_id for b in global_all.bans if b.xuid == xuid_active
    )
    assert active_schedule_id is not None
    rm_res = await ban_api.remove_global_ban(
        RemoveGlobalBanRequest(
            players=[xuid_active], reason="Appealed", actor_username="admin"
        ),
        app_context=app_context,
    )
    assert rm_res.applied == [xuid_active]
    snap = await app_context.scheduler.snapshot()
    assert all(s.schedule_id != active_schedule_id for s in snap.schedules)


@pytest.mark.asyncio
async def test_player_warnings_and_typed_live_actions(
    app_context, real_bedrock_server, monkeypatch
):
    server_name = real_bedrock_server.server_name
    xuid = "2535413537906777"
    await player_api.add_players_manually(
        AddPlayersManuallyRequest(players=[PlayerPayload(name="Steve", xuid=xuid)]),
        app_context=app_context,
    )
    all_players = await app_context.storage.get_all_players()
    player_id = next(p["id"] for p in all_players if p["xuid"] == xuid)

    warn_res = await player_api.add_player_warning(
        AddPlayerWarningRequest(
            player_id=player_id,
            reason="Watch language in chat",
            server_name=server_name,
            actor_username="mod1",
        ),
        app_context=app_context,
    )
    assert warn_res.event.action == "warn"
    assert warn_res.event.actor_username == "mod1"

    sent_commands: list[str] = []

    async def _fake_send(cmd: str) -> None:
        sent_commands.append(cmd)

    monkeypatch.setattr(real_bedrock_server, "is_running", AsyncMock(return_value=True))
    monkeypatch.setattr(real_bedrock_server, "send_command", _fake_send)

    kick_res = await player_api.kick_players(
        KickPlayersRequest(
            server_name=server_name,
            players=["Steve"],
            reason="AFK",
            actor_username="mod1",
        ),
        app_context=app_context,
    )
    assert kick_res.applied == ["Steve"]
    assert sent_commands[-1] == 'kick "Steve" AFK'

    msg_res = await player_api.message_players(
        MessagePlayersRequest(
            server_name=server_name,
            players=["Steve"],
            message="Restart in 5m",
            mode="title",
        ),
        app_context=app_context,
    )
    assert msg_res.applied == ["Steve"]
    assert sent_commands[-1] == 'title "Steve" title Restart in 5m'

    transfer_res = await player_api.transfer_players(
        TransferPlayersRequest(
            server_name=server_name,
            players=["Steve"],
            host="lobby.example.com",
            port=19135,
        ),
        app_context=app_context,
    )
    assert transfer_res.applied == ["Steve"]
    assert sent_commands[-1] == 'transfer "Steve" lobby.example.com 19135'

    mod_kicks = await player_api.get_player_moderation(
        GetPlayerModerationRequest(player_id=player_id, action="kick"),
        app_context=app_context,
    )
    assert mod_kicks.total == 1
    assert mod_kicks.events[0].reason == "AFK"
