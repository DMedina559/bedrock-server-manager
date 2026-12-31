"""Drag-and-drop extraction test for the generic processes subsystem."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

PROCESSES_FILES = (
    "foundation/errors.py",
    "foundation/progress.py",
    "foundation/concurrency.py",
    "foundation/io.py",
    "foundation/logging.py",
    "error.py",
    "processes/spec.py",
    "processes/process.py",
)


def test_processes_subsystem_runs_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=PROCESSES_FILES,
        script="""
        import asyncio
        import sys

        from vendored_app.processes.process import (
            GuardedProcess,
            ProcessRecoveryState,
            read_pid_from_file,
            remove_pid_file_if_exists,
            write_pid_to_file,
        )
        from vendored_app.processes.spec import ProcessSpec

        async def main() -> None:
            pid_file = TMP_DIR / "worker.pid"
            spec = ProcessSpec(
                name="worker",
                executable=sys.executable,
                working_directory=TMP_DIR,
                pid_file=pid_file,
                args=("-c", "import os; print(os.environ['CUSTOM_GUARD'])"),
                guard_variable="CUSTOM_GUARD",
            )
            assert spec.command()[0] == sys.executable

            gp = GuardedProcess(spec.command(), guard_variable="CUSTOM_GUARD")
            assert gp.guard_env["CUSTOM_GUARD"] == "1"

            await write_pid_to_file(str(pid_file), 12345)
            assert await read_pid_from_file(str(pid_file)) == 12345
            await remove_pid_file_if_exists(str(pid_file))
            assert await read_pid_from_file(str(pid_file)) is None

            state = ProcessRecoveryState()
            key = state.key("worker", str(TMP_DIR), str(TMP_DIR))
            state.recovered_pids[key] = 12345
            state.clear()
            assert not state.recovered_pids

        asyncio.run(main())
        """,
    )
