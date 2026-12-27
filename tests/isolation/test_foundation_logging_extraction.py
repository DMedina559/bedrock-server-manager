"""Drag-and-drop extraction test for zero-dep foundation logging helpers."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

FOUNDATION_LOGGING_FILES = ("foundation/logging.py",)


def test_foundation_logging_runs_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=FOUNDATION_LOGGING_FILES,
        script="""
        import logging

        from vendored_app.foundation.logging import (
            RepeatedFailureReporter,
            log_operation_error,
        )

        records: list[logging.LogRecord] = []

        class _Capture(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record)

        log = logging.getLogger("vendored.test")
        log.setLevel(logging.DEBUG)
        log.handlers = [_Capture()]
        log.propagate = False

        reporter = RepeatedFailureReporter(log)
        reporter.report("poll", "poll %s failed: %s", RuntimeError("boom"))
        reporter.report("poll", "poll %s failed: %s", RuntimeError("boom"))
        assert len(records) == 1
        reporter.recover("poll")
        assert len(records) == 2
        reporter.report("poll", "poll %s failed: %s", RuntimeError("boom"))
        assert len(records) == 3

        log_operation_error(
            log,
            "expected failure",
            error=ValueError("bad"),
            is_expected=lambda err: isinstance(err, ValueError),
        )
        assert records[-1].levelno == logging.DEBUG
        assert records[-1].exc_info is None

        log_operation_error(
            log,
            "unexpected failure",
            error=RuntimeError("crash"),
            is_expected=lambda err: isinstance(err, ValueError),
        )
        assert records[-1].levelno == logging.ERROR
        assert records[-1].exc_info is not None
        """,
    )
