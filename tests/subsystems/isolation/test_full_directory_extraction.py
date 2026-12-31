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

            # 1. Concurrent starts are serialized; only one succeeds and no orphan leaks (SA-08).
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
            results = await asyncio.gather(
                mgr.start(), mgr.start(), return_exceptions=True
            )
            pids = [r for r in results if isinstance(r, int)]
            errors = [r for r in results if isinstance(r, RuntimeError)]
            assert len(pids) == 1 and len(errors) == 1
            assert mgr.is_running()
            assert await read_pid_from_file(str(pid_file)) == pids[0]

            code = await mgr.stop(timeout=5.0)
            assert code is not None
            assert not mgr.is_running()
            assert await read_pid_from_file(str(pid_file)) is None

            # 2. High-volume continuous output (>2 MiB with NO newlines) never blocks (SA-09).
            noisy_spec = ProcessSpec(
                name="noisy-worker",
                executable=sys.executable,
                working_directory=TMP_DIR,
                args=("-c", "import sys; sys.stdout.write('x' * (2 * 1024 * 1024))"),
            )
            noisy_mgr = ProcessManager(noisy_spec)
            await noisy_mgr.start()
            assert await noisy_mgr.wait(timeout=10.0) == 0

            # Explicit PIPE without a callback is rejected.
            try:
                await noisy_mgr.start(stdout=asyncio.subprocess.PIPE)
            except ValueError:
                pass
            else:
                raise AssertionError("Expected ValueError for PIPE without callback")

            captured_bytes = 0
            def _on_out(chunk: bytes) -> None:
                nonlocal captured_bytes
                captured_bytes += len(chunk)

            await noisy_mgr.start(on_stdout=_on_out)
            assert await noisy_mgr.wait(timeout=10.0) == 0
            assert captured_bytes == 2 * 1024 * 1024

            # 3. Failed PID persistence rolls back cleanly with specific persistence error (SA-10, SA-17).
            from vendored_app.error import FileOperationError

            bad_pid_dir = TMP_DIR / "pid_is_a_directory"
            bad_pid_dir.mkdir()
            bad_spec = ProcessSpec(
                name="rollback-worker",
                executable=sys.executable,
                working_directory=TMP_DIR,
                pid_file=bad_pid_dir,
                args=("-c", "import sys, time; sys.stdout.write('x' * (2 * 1024 * 1024)); sys.stdout.flush(); time.sleep(30)"),
            )
            bad_mgr = ProcessManager(bad_spec)
            try:
                await asyncio.wait_for(
                    bad_mgr.start(on_stdout=lambda _chunk: None), timeout=5.0
                )
            except (FileOperationError, OSError):
                pass
            else:
                raise AssertionError("Expected FileOperationError/OSError on PID write")
            assert not bad_mgr.is_running()
            assert bad_mgr.pid is None

            # 4. Blocked 2 MiB output callback closes pipe transports and tracks cancellation-resistant tasks (SA-16, SA-19, SA-20).
            release = asyncio.Event()

            async def _resistant_callback(_chunk: bytes) -> None:
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    await release.wait()

            stalled_spec = ProcessSpec(
                name="stalled-cb-worker",
                executable=sys.executable,
                working_directory=TMP_DIR,
                args=("-c", "import sys, time; sys.stdout.write('x' * (2 * 1024 * 1024)); sys.stdout.flush(); time.sleep(30)"),
            )
            stalled_mgr = ProcessManager(stalled_spec)
            await stalled_mgr.start(on_stdout=_resistant_callback)
            await asyncio.sleep(0.05)
            code = await asyncio.wait_for(stalled_mgr.stop(timeout=0.15), timeout=2.0)
            assert code is not None
            assert not stalled_mgr.is_running()
            # Transport is closed and cancellation-resistant task remains tracked until released.
            assert stalled_mgr._runtime is not None
            transport = getattr(stalled_mgr._runtime.process, "_transport", None)
            if transport is not None:
                assert transport.is_closing()
            assert stalled_mgr.pending_cleanup_count == 1
            release.set()
            await asyncio.sleep(0.05)
            assert stalled_mgr.pending_cleanup_count == 0

            # Cancelling wait() while an output callback drains must retain
            # the callback until it finishes, even after the child has exited.
            entered = asyncio.Event()
            release_wait = asyncio.Event()

            async def blocked_output(_chunk: bytes) -> None:
                entered.set()
                while not release_wait.is_set():
                    try:
                        await release_wait.wait()
                    except asyncio.CancelledError:
                        pass

            completed_spec = ProcessSpec(
                name="completed-worker",
                executable=sys.executable,
                working_directory=TMP_DIR,
                args=("-c", "print('done')"),
            )
            completed_mgr = ProcessManager(completed_spec)
            await completed_mgr.start(on_stdout=blocked_output)
            await entered.wait()
            async with asyncio.timeout(2):
                while completed_mgr.returncode is None:
                    await asyncio.sleep(0.01)
            waiting = asyncio.create_task(completed_mgr.wait())
            async with asyncio.timeout(2):
                while completed_mgr._runtime.drain_tasks:
                    await asyncio.sleep(0.01)
            waiting.cancel()
            try:
                await waiting
            except asyncio.CancelledError:
                pass
            else:
                raise AssertionError("Expected caller cancellation")
            assert completed_mgr.pending_cleanup_count == 1
            release_wait.set()
            async with asyncio.timeout(2):
                while completed_mgr.pending_cleanup_count:
                    await asyncio.sleep(0.01)
            await completed_mgr.stop()

        asyncio.run(main())
        """,
    )
