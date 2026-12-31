"""Unit and integration tests for the dedicated logs subsystem."""

import os

import pytest

from bedrock_server_manager.logs import (
    is_rotated_log_filename,
    is_valid_log_filename,
    list_app_log_files,
    list_server_log_files,
    parse_application_log_text,
    parse_server_log_text,
    query_application_log,
    query_server_log,
    read_byte_page,
    resolve_log_file,
    search_raw_log_lines,
)


def test_filename_validation_and_rotation_detection():
    assert is_valid_log_filename("bedrock_server_manager_2026.log")
    assert is_valid_log_filename("bedrock_server_manager_2026.log.1")
    assert is_rotated_log_filename("bedrock_server_manager_2026.log.1")
    assert not is_rotated_log_filename("bedrock_server_manager_2026.log")

    for bad in (
        "",
        ".hidden.log",
        "../secret.log",
        "sub/file.log",
        "sub\\file.log",
        "notes.txt",
        "file.log.bak",
        "file.log\x00.txt",
    ):
        assert not is_valid_log_filename(bad)


def test_inventory_and_resolve_rejects_traversal_and_symlinks(tmp_path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    outside = tmp_path / "outside.log"
    outside.write_text("secret\n", encoding="utf-8")

    older = log_dir / "bedrock_server_manager_old.log"
    older.write_text("old\n", encoding="utf-8")
    os.utime(older, (1_700_000_000, 1_700_000_000))

    rotated = log_dir / "bedrock_server_manager_active.log.1"
    rotated.write_text("rotated\n", encoding="utf-8")
    os.utime(rotated, (1_700_000_050, 1_700_000_050))

    active = log_dir / "bedrock_server_manager_active.log"
    active.write_text("active\n", encoding="utf-8")
    os.utime(active, (1_700_000_100, 1_700_000_100))

    (log_dir / "ignore.txt").write_text("not a log\n", encoding="utf-8")
    escape_link = log_dir / "escape.log"
    symlink_created = True
    try:
        escape_link.symlink_to(outside)
    except OSError:
        symlink_created = False

    files = list_app_log_files(log_dir, active_path=active)
    assert [f.filename for f in files] == [active.name, rotated.name, older.name]
    assert files[0].is_active is True
    assert files[1].is_rotated is True
    assert files[2].is_active is False

    assert resolve_log_file(log_dir, "app", active.name) == active.resolve()
    with pytest.raises(ValueError):
        resolve_log_file(log_dir, "app", "../outside.log")
    if symlink_created:
        with pytest.raises(ValueError):
            resolve_log_file(log_dir, "app", "escape.log")
    with pytest.raises(FileNotFoundError):
        resolve_log_file(log_dir, "app", "missing.log")

    # Server inventory
    srv_dir = log_dir / "servers" / "alpha"
    srv_dir.mkdir(parents=True)
    s_log = srv_dir / "alpha_2026.log"
    s_log.write_text("hello server\n", encoding="utf-8")
    srv_files = list_server_log_files(log_dir, "alpha", active_path=s_log)
    assert len(srv_files) == 1
    assert srv_files[0].is_active is True
    assert (
        resolve_log_file(log_dir, "server", s_log.name, server_name="alpha")
        == s_log.resolve()
    )


def test_parse_and_query_application_log(tmp_path):
    log_path = tmp_path / "app.log"
    log_path.write_text(
        "\n"
        + "=" * 100
        + "\n"
        + "Bedrock Server Manager v4.1.0\n"
        + "Operating System: Linux 6.12\n"
        + "Python Version: 3.14.0\n"
        + "Timestamp: 2026-12-24T10:00:00+00:00\n"
        + "=" * 100
        + "\n\n"
        + "2026-12-24T10:00:01.000+00:00 - DEBUG - bedrock_server_manager.core - Booting core\n"
        + "2026-12-24T10:00:02.000+00:00 - INFO - bedrock_server_manager.server [server=alpha] - Server 'alpha' started\n"
        + "2026-12-24T10:00:03.000+00:00 - WARNING - bedrock_server_manager.backups [server=beta] - Low disk space\n"
        + "2026-12-24T10:00:04.000+00:00 - ERROR - bedrock_server_manager.backups [server=alpha] - Backup failed\n"
        + "Traceback (most recent call last):\n"
        + '  File "backup.py", line 42, in run\n'
        + "OSError: no space left\n",
        encoding="utf-8",
    )

    parsed = parse_application_log_text(log_path.read_text(encoding="utf-8"))
    assert len(parsed) == 5
    assert parsed[0].logger == "session"
    assert "Bedrock Server Manager v4.1.0" in parsed[0].message
    assert parsed[4].level == "ERROR"
    assert parsed[4].server_name == "alpha"
    assert parsed[4].traceback is not None
    assert "OSError: no space left" in parsed[4].traceback

    # Default descending order, unfiltered
    all_res = query_application_log(log_path)
    assert all_res.total_entries == 5
    assert all_res.total_matched == 5
    assert all_res.entries[0].level == "ERROR"
    assert all_res.level_counts["DEBUG"] == 1
    assert all_res.level_counts["INFO"] == 2
    assert all_res.level_counts["WARNING"] == 1
    assert all_res.level_counts["ERROR"] == 1
    assert all_res.servers == ["alpha", "beta"]

    # Combined level + server + traceback search filter
    filtered = query_application_log(
        log_path,
        levels=["ERROR", "WARNING"],
        entry_server="alpha",
        search="no space",
    )
    assert filtered.total_matched == 1
    assert filtered.entries[0].message == "Backup failed"
    # Facets reflect the whole file even when filtered
    assert filtered.level_counts["DEBUG"] == 1

    # Logger + time bounds + ascending pagination
    time_filtered = query_application_log(
        log_path,
        logger_filter="backups",
        since="2026-12-24T10:00:03+00:00",
        until="2026-12-24T10:00:03.500+00:00",
        order="asc",
    )
    assert time_filtered.total_matched == 1
    assert time_filtered.entries[0].server_name == "beta"


async def test_read_byte_page_and_raw_search(tmp_path):
    log_path = tmp_path / "server.log"
    lines = [f"[2026-12-24 10:00:{i:02d}] Player_{i} joined world\n" for i in range(20)]
    log_path.write_text("".join(lines), encoding="utf-8")

    page = await read_byte_page(log_path, page_size=128)
    assert page.has_more is True
    assert "Player_19" in page.data

    older = await read_byte_page(
        log_path, before=page.start, file_id=page.file_id, page_size=128
    )
    assert older.end == page.start

    search_res = search_raw_log_lines(log_path, search="player_1")
    # Matches Player_1 and Player_10..Player_19 (11 lines)
    assert search_res.total_matched == 11
    assert search_res.matches[0].line_number == 2


def test_parse_and_query_server_log(tmp_path):
    log_path = tmp_path / "test_20261224.log"
    log_path.write_text(
        "\n".join(
            [
                "NO LOG FILE! - setting up server logging...",
                "[2026-12-24 18:44:20:289 INFO] Starting Server",
                "[2026-12-24 18:44:20:297 WARN] Content logging to console is disabled.",
                "[2026-12-24 18:44:20:316 INFO] ",
                "#####################################################",
                "#               LOADING VANILLA WORLD               #",
                "#####################################################",
                "[2026-12-24 18:44:21:162 INFO] Pack Stack - [00] Hub v4.0.0",
                "[2026-12-24 18:44:21:500 ERROR] [Scripting] ReferenceError: x is not defined",
                "    at main.js:12:4",
                "[2026-12-24 18:44:22:010 INFO] Player connected: Steve, xuid: 123456",
                "Quit correctly",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    entries = parse_server_log_text(
        log_path.read_text(encoding="utf-8"), server_name="test"
    )
    assert len(entries) == 8
    assert entries[0].message == "NO LOG FILE! - setting up server logging..."
    assert entries[1].timestamp == "2026-12-24T18:44:20.289"
    assert entries[1].level == "INFO"
    assert entries[2].level == "WARNING"
    assert entries[3].message.startswith("###")
    assert entries[3].traceback is not None
    assert "LOADING VANILLA WORLD" in entries[3].traceback
    assert entries[4].logger == "packs"
    assert entries[5].level == "ERROR"
    assert entries[5].logger == "Scripting"
    assert entries[5].traceback == "    at main.js:12:4"
    assert entries[6].logger == "players"
    assert entries[7].message == "Quit correctly"

    warn_err = query_server_log(
        log_path, server_name="test", levels=["WARN", "ERROR"], order="desc"
    )
    assert warn_err.total_matched == 2
    assert warn_err.entries[0].logger == "Scripting"
    assert warn_err.entries[1].level == "WARNING"
    assert warn_err.level_counts["WARNING"] == 1
    assert warn_err.level_counts["ERROR"] == 1
    assert "packs" in warn_err.loggers
    assert "players" in warn_err.loggers
    assert "Scripting" in warn_err.loggers
