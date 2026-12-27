"""Full-directory drag-and-drop extraction tests preserving real package __init__.py files."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored


def test_full_directory_foundation_filesystem_and_processes_extraction(
    tmp_path: Path,
) -> None:
    run_vendored(
        tmp_path,
        files=("error.py",),
        directories=("foundation", "filesystem", "processes"),
        script="""
        import asyncio
        import sys

        from vendored_app.filesystem import resolve_contained_path
        from vendored_app.foundation.serialization import to_plain_json_data
        from vendored_app.processes import ProcessManager, ProcessSpec, read_pid_from_file

        async def main() -> None:
            # Verify full-directory lazy package exports work unmodified.
            assert to_plain_json_data({"k": [1, 2]}) == {"k": [1, 2]}
            safe = resolve_contained_path(TMP_DIR, "work/sub.txt")
            assert safe == (TMP_DIR / "work" / "sub.txt").resolve()

            # Spawn and gracefully stop a real subprocess via ProcessManager + ProcessSpec.
            pid_file = TMP_DIR / "worker.pid"
            spec = ProcessSpec(
                name="demo-worker",
                executable=sys.executable,
                working_directory=TMP_DIR,
                pid_file=pid_file,
                args=("-c", "import time; time.sleep(30)"),
                guard_variable="DEMO_GUARD",
            )
            mgr = ProcessManager(spec)
            pid = await mgr.start()
            assert pid > 0
            assert mgr.is_running()
            assert await read_pid_from_file(str(pid_file)) == pid

            code = await mgr.stop(timeout=5.0)
            assert code is not None
            assert not mgr.is_running()
            assert await read_pid_from_file(str(pid_file)) is None

        asyncio.run(main())
        """,
    )
