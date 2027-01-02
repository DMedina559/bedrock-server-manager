"""Integration tests for Phase 3: lifetime playtime rollups and player analytics."""

from datetime import datetime, timedelta, timezone

import pytest

from bedrock_server_manager.api import player as player_api
from bedrock_server_manager.models.player import (
    AddPlayersManuallyRequest,
    GetAllKnownPlayersRequest,
    GetPlayerActivityRequest,
    GetPlayerHistoryRequest,
    GetPlayerLeaderboardRequest,
)


async def _record_session(
    storage,
    *,
    server_name: str,
    xuid: str,
    name: str,
    start: datetime,
    end: datetime,
) -> None:
    await storage.record_player_activity_batch(
        players_data=[
            {
                "name": name,
                "xuid": xuid,
                "last_server": server_name,
                "seen_at": end,
            }
        ],
        server_timestamps={},
        session_events=[
            {
                "xuid": xuid,
                "name": name,
                "server_name": server_name,
                "action": "connected",
                "timestamp": start,
            },
            {
                "xuid": xuid,
                "name": name,
                "server_name": server_name,
                "action": "disconnected",
                "timestamp": end,
            },
        ],
    )


@pytest.mark.asyncio
async def test_lifetime_playtime_survives_session_pruning(app_context):
    """Pruning old completed sessions never shrinks lifetime totals in player_server_stats."""
    await player_api.add_players_manually(
        AddPlayersManuallyRequest(
            players=[{"name": "Veteran", "xuid": "2535400000003001"}]
        ),
        app_context=app_context,
    )
    all_p = await player_api.get_all_known_players(
        GetAllKnownPlayersRequest(), app_context=app_context
    )
    pid = next(p.id for p in all_p.players if p.name == "Veteran")

    now = datetime.now(timezone.utc)
    old_start = now - timedelta(days=45)
    old_end = old_start + timedelta(hours=2)  # 7200s
    recent_start = now - timedelta(days=2)
    recent_end = recent_start + timedelta(minutes=30)  # 1800s

    storage = app_context.storage
    await _record_session(
        storage,
        server_name="srv1",
        xuid="2535400000003001",
        name="Veteran",
        start=old_start,
        end=old_end,
    )
    await _record_session(
        storage,
        server_name="srv2",
        xuid="2535400000003001",
        name="Veteran",
        start=recent_start,
        end=recent_end,
    )

    # Prune sessions older than 30 days
    async with storage.transaction() as session:
        pruned = await storage.player_repo.prune_completed_sessions(
            session, cutoff_dt=now - timedelta(days=30)
        )
    assert pruned == 1

    # Lifetime totals still include the pruned 7200s session
    hist = await player_api.get_player_history(
        GetPlayerHistoryRequest(player_id=pid), app_context=app_context
    )
    assert hist.total_sessions == 2
    assert hist.total_playtime_seconds == 9000
    assert hist.filtered_total == 1
    assert len(hist.sessions) == 1
    assert hist.sessions[0].server_name == "srv2"

    # Server filter & pagination
    hist_srv1 = await player_api.get_player_history(
        GetPlayerHistoryRequest(player_id=pid, server_name="srv1"),
        app_context=app_context,
    )
    assert hist_srv1.filtered_total == 0
    assert len(hist_srv1.sessions) == 0
    assert hist_srv1.total_playtime_seconds == 9000


@pytest.mark.asyncio
async def test_leaderboard_and_activity_analytics(app_context):
    """Leaderboard ranks players accurately and activity summarizes active, peak, and inactive players."""
    await player_api.add_players_manually(
        AddPlayersManuallyRequest(
            players=[
                {"name": "Alpha", "xuid": "2535400000003011"},
                {"name": "Beta", "xuid": "2535400000003012"},
                {"name": "Dormant", "xuid": "2535400000003013"},
            ]
        ),
        app_context=app_context,
    )

    now = datetime.now(timezone.utc)
    storage = app_context.storage

    # Alpha: 1 session of 3600s yesterday
    t_overlap = now - timedelta(days=1)
    await _record_session(
        storage,
        server_name="survival",
        xuid="2535400000003011",
        name="Alpha",
        start=t_overlap,
        end=t_overlap + timedelta(hours=1),
    )
    # Beta: overlaps Alpha for 10m (600s), plus 2 more 5m sessions (3 sessions total, 1200s)
    await _record_session(
        storage,
        server_name="survival",
        xuid="2535400000003012",
        name="Beta",
        start=t_overlap + timedelta(minutes=10),
        end=t_overlap + timedelta(minutes=20),
    )
    for idx in range(2):
        s_t = now - timedelta(hours=4 - idx)
        await _record_session(
            storage,
            server_name="survival",
            xuid="2535400000003012",
            name="Beta",
            start=s_t,
            end=s_t + timedelta(minutes=5),
        )

    # Dormant: last seen 60 days ago (10m session = 600s)
    dormant_ts = now - timedelta(days=60)
    await _record_session(
        storage,
        server_name="survival",
        xuid="2535400000003013",
        name="Dormant",
        start=dormant_ts,
        end=dormant_ts + timedelta(minutes=10),
    )

    # Playtime leaderboard: Alpha (3600s) > Beta (1200s) > Dormant (600s)
    lb_playtime = await player_api.get_player_leaderboard(
        GetPlayerLeaderboardRequest(metric="playtime", limit=10),
        app_context=app_context,
    )
    assert [e.name for e in lb_playtime.entries[:3]] == ["Alpha", "Beta", "Dormant"]
    assert lb_playtime.entries[0].total_playtime_seconds == 3600

    # Sessions leaderboard (last 7d): Beta (3) > Alpha (1)
    lb_sessions = await player_api.get_player_leaderboard(
        GetPlayerLeaderboardRequest(metric="sessions", window_days=7, limit=10),
        app_context=app_context,
    )
    assert [e.name for e in lb_sessions.entries] == ["Beta", "Alpha"]
    assert lb_sessions.entries[0].total_sessions == 3

    # Activity summary
    act = await player_api.get_player_activity(
        GetPlayerActivityRequest(inactive_days=30), app_context=app_context
    )
    assert act.active_7d == 2
    assert act.active_30d == 2
    assert act.peak_concurrent_30d == 2
    assert act.peak_concurrent_at is not None
    assert any(
        p.name == "Dormant" and p.days_inactive >= 59 for p in act.inactive_players
    )
