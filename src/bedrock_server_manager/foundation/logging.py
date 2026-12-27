"""Generic, zero-dependency logging helpers for reusable subsystems."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable


def log_operation_error(
    logger: logging.Logger | logging.LoggerAdapter,
    message: str,
    *args: object,
    error: Exception,
    is_expected: Callable[[Exception], bool] | None = None,
) -> None:
    """Report a failure once as it propagates through application layers.

    Expected errors log at DEBUG without a traceback; unexpected operational
    failures log at ERROR with traceback and mark the exception so wrapping
    layers do not duplicate the report.
    """
    expected = bool(is_expected(error)) if is_expected is not None else False
    level = logging.DEBUG if expected else logging.ERROR
    if not logger.isEnabledFor(level):
        return
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if getattr(current, "_bsm_failure_log_level", 0) >= level:
            return
        current = current.__cause__
    error_text = str(error)
    if (
        error_text
        and error_text not in message
        and all(arg is not error and arg != error_text for arg in args)
    ):
        message = f"{message.rstrip('.')}: %s"
        args = (*args, error)
    logger.log(
        level,
        message,
        *args,
        exc_info=(type(error), error, error.__traceback__) if not expected else None,
    )
    setattr(error, "_bsm_failure_log_level", level)


class RepeatedFailureReporter:
    """Report a retrying background failure once per minute, and its recovery."""

    def __init__(self, logger: logging.Logger | logging.LoggerAdapter):
        self.logger = logger
        self.failures: dict[str, tuple[type[Exception], str, float]] = {}

    def report(self, key: str, message: str, error: Exception) -> None:
        now = time.monotonic()
        previous = self.failures.get(key)
        signature = (type(error), str(error))
        if previous is None or previous[:2] != signature or now - previous[2] >= 60:
            self.logger.warning(message, key, error, exc_info=True)
            self.failures[key] = (*signature, now)

    def recover(self, key: str) -> None:
        if self.failures.pop(key, None) is not None:
            self.logger.info("Background service recovered: %s.", key)
