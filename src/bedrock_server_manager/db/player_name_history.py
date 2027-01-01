"""File-backed store for historical player gamertags keyed by XUID."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import weakref
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from ..foundation.concurrency import run_in_thread

logger = logging.getLogger(__name__)

MAX_NAME_HISTORY_PER_PLAYER = 50
NAME_HISTORY_FILENAME = "player_name_history.json"


class PlayerNameHistoryStore:
    """Persist previous gamertags per XUID in a standalone JSON file.

    Entries are stored newest-first under each XUID and bounded to
    :data:`MAX_NAME_HISTORY_PER_PLAYER` records per player. Read/write errors
    are logged and degraded gracefully so player tracking never fails on disk
    issues.
    """

    def __init__(self, data_dir: str) -> None:
        self._path = os.path.join(data_dir, NAME_HISTORY_FILENAME)
        self._locks: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Lock
        ] = weakref.WeakKeyDictionary()

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        lock = self._locks.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[loop] = lock
        return lock

    @property
    def path(self) -> str:
        """Return the path of the JSON history file."""
        return self._path

    def _read_sync(self, *, strict: bool = False) -> dict[str, list[dict[str, str]]]:
        if not os.path.exists(self._path):
            return {}
        try:
            with open(self._path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            logger.warning(
                "Could not read player name history file '%s': %s", self._path, error
            )
            if strict:
                raise
            return {}
        if not isinstance(raw, dict):
            if strict:
                raise ValueError(
                    f"Invalid player name history format in '{self._path}'."
                )
            return {}
        cleaned: dict[str, list[dict[str, str]]] = {}
        for xuid, entries in raw.items():
            if not isinstance(xuid, str) or not isinstance(entries, list):
                continue
            valid_entries: list[dict[str, str]] = []
            for item in entries:
                if not isinstance(item, dict):
                    continue
                old_name = item.get("name")
                replaced_by = item.get("replaced_by")
                changed_at = item.get("changed_at")
                if (
                    isinstance(old_name, str)
                    and old_name.strip()
                    and isinstance(replaced_by, str)
                    and replaced_by.strip()
                    and isinstance(changed_at, str)
                    and changed_at.strip()
                ):
                    valid_entries.append(
                        {
                            "name": old_name.strip(),
                            "replaced_by": replaced_by.strip(),
                            "changed_at": changed_at.strip(),
                        }
                    )
            if valid_entries:
                cleaned[xuid] = valid_entries[:MAX_NAME_HISTORY_PER_PLAYER]
        return cleaned

    def _write_sync(self, data: dict[str, list[dict[str, str]]]) -> None:
        parent = os.path.dirname(self._path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            prefix=".player_name_history.",
            suffix=".tmp",
            dir=parent or ".",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self._path)
            if os.name != "nt" and parent:
                try:
                    dir_fd = os.open(parent, os.O_RDONLY)
                    try:
                        os.fsync(dir_fd)
                    finally:
                        os.close(dir_fd)
                except OSError:
                    pass
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    async def record_renames(
        self,
        renames: Sequence[dict[str, Any]],
        *,
        max_entries: int | None = None,
    ) -> None:
        """Append one or more ``(xuid, old_name, new_name, changed_at)`` renames."""
        limit = (
            max(1, int(max_entries))
            if max_entries is not None
            else MAX_NAME_HISTORY_PER_PLAYER
        )
        pending: list[tuple[str, str, str, str]] = []
        for item in renames:
            xuid = str(item.get("xuid") or "").strip()
            old_name = str(item.get("old_name") or "").strip()
            new_name = str(item.get("new_name") or "").strip()
            if not xuid or not old_name or not new_name:
                continue
            if old_name.lower() == new_name.lower():
                continue
            raw_changed = item.get("changed_at")
            if isinstance(raw_changed, datetime):
                ts = (
                    raw_changed.replace(tzinfo=timezone.utc)
                    if raw_changed.tzinfo is None
                    else raw_changed.astimezone(timezone.utc)
                ).isoformat()
            elif isinstance(raw_changed, str) and raw_changed.strip():
                ts = raw_changed.strip()
            else:
                ts = datetime.now(timezone.utc).isoformat()
            pending.append((xuid, old_name, new_name, ts))

        if not pending:
            return

        async with self._get_lock():

            def _apply() -> None:
                data = self._read_sync(strict=True)
                changed = False
                for xuid, old_name, new_name, ts in pending:
                    entries = data.setdefault(xuid, [])
                    if (
                        entries
                        and entries[0]["name"] == old_name
                        and entries[0]["replaced_by"] == new_name
                    ):
                        continue
                    entries.insert(
                        0,
                        {
                            "name": old_name,
                            "replaced_by": new_name,
                            "changed_at": ts,
                        },
                    )
                    if len(entries) > limit:
                        del entries[limit:]
                    changed = True
                if changed:
                    self._write_sync(data)

            try:
                await run_in_thread(_apply)
            except (OSError, ValueError) as error:
                logger.warning(
                    "Could not update player name history file '%s': %s",
                    self._path,
                    error,
                )

    async def get_history(self, xuid: str | None) -> list[dict[str, str]]:
        """Return recorded previous gamertags for ``xuid`` (newest first)."""
        clean_xuid = (xuid or "").strip()
        if not clean_xuid:
            return []
        async with self._get_lock():
            data = await run_in_thread(self._read_sync)
            return list(data.get(clean_xuid, []))

    async def prune_history(
        self,
        *,
        max_age_days: int = 0,
        max_entries: int = MAX_NAME_HISTORY_PER_PLAYER,
        dry_run: bool = False,
    ) -> int:
        """Count or remove historical gamertag entries older than ``max_age_days`` or over ``max_entries``.

        When ``max_age_days`` is ``0``, age-based pruning is skipped and only
        the per-player ``max_entries`` cap is enforced.
        """
        from datetime import timedelta

        limit = max(1, int(max_entries))
        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=int(max_age_days))
            if int(max_age_days) > 0
            else None
        )

        async with self._get_lock():

            def _apply() -> int:
                data = self._read_sync(strict=True)
                removed = 0
                updated: dict[str, list[dict[str, str]]] = {}
                for xuid, entries in data.items():
                    kept: list[dict[str, str]] = []
                    for item in entries:
                        if cutoff is not None:
                            raw_ts = item.get("changed_at")
                            try:
                                parsed = (
                                    datetime.fromisoformat(raw_ts)
                                    if isinstance(raw_ts, str)
                                    else None
                                )
                                if parsed is not None:
                                    if parsed.tzinfo is None:
                                        parsed = parsed.replace(tzinfo=timezone.utc)
                                    else:
                                        parsed = parsed.astimezone(timezone.utc)
                                    if parsed < cutoff:
                                        removed += 1
                                        continue
                            except ValueError:
                                pass
                        kept.append(item)
                    if len(kept) > limit:
                        removed += len(kept) - limit
                        kept = kept[:limit]
                    if kept:
                        updated[xuid] = kept
                if not dry_run and removed > 0:
                    self._write_sync(updated)
                return removed

            try:
                return await run_in_thread(_apply)
            except (OSError, ValueError) as error:
                logger.warning(
                    "Could not prune player name history file '%s': %s",
                    self._path,
                    error,
                )
                return 0
