"""Declarative specification for a managed operating-system process."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class ProcessSpec:
    """Generic process identity and launch specification independent of any game or host."""

    name: str
    executable: str | Path
    working_directory: Path
    pid_file: Path | None = None
    args: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    guard_variable: str | None = None

    def command(self) -> list[str]:
        """Return the argv list for launching this process."""
        return [str(self.executable), *self.args]
