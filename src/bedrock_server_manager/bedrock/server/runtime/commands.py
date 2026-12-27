"""Bedrock console command validation and formatting helpers."""

from __future__ import annotations

from ....error import SendCommandError


def validate_command(command: str) -> bytes:
    if not command or not command.strip():
        raise SendCommandError("Command cannot be empty.")
    if any(ord(c) < 32 or 127 <= ord(c) <= 159 or c in "\u2028\u2029" for c in command):
        raise SendCommandError(
            "Console commands must be a single line without control characters."
        )
    try:
        data = command.encode("utf-8")
    except UnicodeEncodeError as error:
        raise SendCommandError("Command must contain valid UTF-8 text.") from error
    if len(data) > 64 * 1024:
        raise SendCommandError("Console command exceeds 64 KiB.")
    return data + b"\n"


def kick_command(name: str, reason: str) -> str:
    # Bedrock uses double-quoted arguments, not shell escaping.
    validate_command(name)
    validate_command(reason)
    quoted = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'kick "{quoted}" {reason}'
