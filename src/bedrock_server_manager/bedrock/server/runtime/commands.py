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


def _quote_target(name: str) -> str:
    validate_command(name)
    return name.replace("\\", "\\\\").replace('"', '\\"')


def kick_command(name: str, reason: str) -> str:
    # Bedrock uses double-quoted arguments, not shell escaping.
    quoted = _quote_target(name)
    if reason and reason.strip():
        validate_command(reason)
        return f'kick "{quoted}" {reason}'
    return f'kick "{quoted}"'


def tell_command(name: str, message: str) -> str:
    """Build a validated Bedrock ``tell`` (private whisper) console command."""
    quoted = _quote_target(name)
    validate_command(message)
    return f'tell "{quoted}" {message}'


def title_command(name: str, message: str, *, mode: str = "title") -> str:
    """Build a validated Bedrock ``title`` or ``actionbar`` console command."""
    quoted = _quote_target(name)
    validate_command(message)
    slot = "actionbar" if mode == "actionbar" else "title"
    return f'title "{quoted}" {slot} {message}'


def transfer_command(name: str, host: str, port: int = 19132) -> str:
    """Build a validated Bedrock ``transfer`` console command."""
    quoted = _quote_target(name)
    validate_command(host)
    if any(c.isspace() for c in host):
        raise SendCommandError("Transfer host must not contain whitespace.")
    if not (1 <= int(port) <= 65535):
        raise SendCommandError("Transfer port must be between 1 and 65535.")
    return f'transfer "{quoted}" {host} {int(port)}'
