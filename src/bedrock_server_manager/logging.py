"""Application logging with concise console output and diagnostic file records."""

import copy
import logging
import os
import platform
import re
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from typing import Any, Optional
from uuid import uuid4

from .failures import classify_failure
from .foundation.logging import (  # noqa: F401
    RepeatedFailureReporter as RepeatedFailureReporter,
)
from .foundation.logging import log_operation_error as _foundation_log_operation_error

DEFAULT_LOG_KEEP = 5
MAX_LOG_BYTES = 10 * 1024 * 1024
LOG_BACKUP_COUNT = 4
_logging_configured = False
_HANDLER_MARKER = "_bsm_handler"
_CONSOLE_MARKER = "_bsm_console_handler"
_FILE_MARKER = "_bsm_file_handler"

_NOISY_DEPENDENCY_LOGGERS = (
    "aiosqlite",
    "sqlalchemy.engine",
    "httpcore",
    "httpx",
    "httpx2",
    "websockets",
    "multipart",
    "python_multipart",
    "urllib3",
    "watchfiles",
    "asyncio",
)

# Protect common credential representations in URLs, messages, and tracebacks.
_CREDENTIAL = re.compile(
    r"(?i)((?<![/\w.-])(?:access_token|refresh_token|trusted_device_token|bsm_trusted_device_[a-f0-9]{32}|token|password|secret|jwt_secret_key|authorization|api_key|otp|recovery_key|recovery_codes|provisioning_uri|qr_svg)"
    r"['\"]?\s*[:=]\s*)(?:\[[^\]]*\]|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s&,'\"}]+)"
)
_OPAQUE_CREDENTIAL = re.compile(r"\bbsm_(?:td|it)_[a-fA-F0-9]{32}\.[A-Za-z0-9_-]+")
_BEARER = re.compile(r"(?i)\bBearer\s+[^\s,;\'\"]+")
_URL_CREDENTIAL = re.compile(
    r"([a-zA-Z][a-zA-Z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@", re.IGNORECASE
)
_REGISTRATION_LINK = re.compile(
    r"((?:/app/register|/api/register(?:/validate)?)/)[^/\s?'\"#]+"
)


def log_operation_error(
    logger: logging.Logger | logging.LoggerAdapter,
    message: str,
    *args: object,
    error: Exception,
) -> None:
    """Report a failure once as it propagates through application layers.

    Expected input and state conflicts are DEBUG diagnostics.
    Operational failures retain their traceback. Wrapping a reported exception
    preserves its reporting ownership through the exception cause chain.
    """
    _foundation_log_operation_error(
        logger,
        message,
        *args,
        error=error,
        is_expected=lambda err: classify_failure(err).expected,
    )


class _TransportFilter(logging.Filter):
    """Filter routine HTTP access and WebSocket lifecycle chatter.

    When ``debug_transport`` is False (default), routine access and WebSocket
    open/close records below WARNING are suppressed so default DEBUG file
    logging stays focused on application diagnostics. When ``debug_transport``
    is True (``bsm web start --debug``), they are emitted at DEBUG while raw
    protocol frame dumps remain dropped.
    """

    def __init__(self, *, debug_transport: bool = False):
        super().__init__()
        self.debug_transport = debug_transport

    def filter(self, record: logging.LogRecord) -> bool:
        # Protocol frame dumps include arbitrary client payloads and cannot be
        # made safe by credential-pattern redaction alone.
        msg = str(record.msg)
        if record.levelno <= logging.DEBUG and msg.startswith(("< ", "> ")):
            return False
        if (
            not self.debug_transport
            and record.levelno <= logging.DEBUG
            and record.name in ("uvicorn.error", "uvicorn.access", "uvicorn.asgi")
        ):
            return False
        routine = record.name == "uvicorn.access" or (
            record.msg in ("connection open", "connection closed")
            or ('"WebSocket %s" [accepted]' in msg)
        )
        if routine and record.levelno < logging.WARNING:
            if not self.debug_transport:
                return False
            if record.levelno == logging.INFO:
                record.levelno = logging.DEBUG
                record.levelname = "DEBUG"
        return True


def configure_web_logging(*, debug: bool = False) -> None:
    """Inherit application verbosity without replacing host handlers."""
    for name in ("uvicorn.error", "uvicorn.access", "uvicorn.asgi"):
        logger = logging.getLogger(name)
        logger.setLevel(logging.NOTSET)
        logger.propagate = True
        existing = [f for f in logger.filters if isinstance(f, _TransportFilter)]
        if existing:
            for flt in existing:
                flt.debug_transport = debug
        else:
            logger.addFilter(_TransportFilter(debug_transport=debug))
    if debug:
        root = logging.getLogger()
        for handler in root.handlers:
            if getattr(handler, _CONSOLE_MARKER, False):
                handler.setLevel(logging.DEBUG)
        if root.level > logging.DEBUG:
            root.setLevel(logging.DEBUG)


def _safe_text(value: str) -> str:
    value = _URL_CREDENTIAL.sub(r"\1[redacted]@", value)
    value = _REGISTRATION_LINK.sub(r"\1[redacted]", value)
    value = _BEARER.sub("Bearer [redacted]", value)
    value = _OPAQUE_CREDENTIAL.sub("[redacted]", value)
    return _CREDENTIAL.sub(r"\1[redacted]", value)


class ApplicationFormatter(logging.Formatter):
    """Keep records safe for plain-text viewers without mutating shared records.

    Console tracebacks are shown only when DEBUG logging is enabled. Files retain
    tracebacks at every level. Embedded control characters cannot create fake log
    lines or terminal escape sequences; formatter-generated tracebacks stay multiline.
    """

    def formatTime(self, record, datefmt=None) -> str:
        """Write an unambiguous UTC instant independently of the host timezone."""
        moment = datetime.fromtimestamp(record.created, timezone.utc)
        return (
            moment.strftime(datefmt)
            if datefmt
            else moment.isoformat(timespec="milliseconds")
        )

    def __init__(
        self,
        fmt: str,
        *,
        console: bool = False,
        handler: logging.Handler | None = None,
    ):
        super().__init__(fmt)
        self.console = console
        self._handler = handler

    def _console_debug_enabled(self) -> bool:
        if self._handler is not None:
            return self._handler.level <= logging.DEBUG
        return logging.getLogger().isEnabledFor(logging.DEBUG)

    @staticmethod
    def _escape_controls(value: str) -> str:
        return "".join(
            (
                f"\\x{ord(char):02x}"
                if ord(char) < 32 or 127 <= ord(char) <= 159 or char in "\u2028\u2029"
                else char
            )
            for char in value
        )

    def formatException(self, ei) -> str:
        text = super().formatException(ei)
        return "".join(
            "\n" if char == "\n" else self._escape_controls(char) for char in text
        )

    def format(self, record: logging.LogRecord) -> str:
        local = copy.copy(record)
        message = _safe_text(record.getMessage())
        server_name = getattr(record, "server_name", None)
        if server_name is not None:
            local.name = "%s [server=%s]" % (record.name, _safe_text(str(server_name)))
            if self.console and str(server_name) not in message:
                message = "Server '%s': %s" % (server_name, message)
        local.name = self._escape_controls(_safe_text(local.name))
        local.msg = self._escape_controls(message)
        local.args = ()
        # Another handler's formatter may have populated this cache already.
        local.exc_text = None
        if self.console and not self._console_debug_enabled():
            local.exc_info = None
            local.stack_info = None
        return _safe_text(super().format(local))


def _prune_old_logs(
    log_dir: str, base_name: str = "bedrock_server_manager", keep: int = 5
) -> None:
    """Reserve one retention slot for the log about to be created."""
    if keep < 1:
        raise ValueError("Log retention must be at least one file.")
    try:
        prefix = f"{base_name}_"
        files: list[str] = []
        with os.scandir(log_dir) as entries:
            for entry in entries:
                try:
                    if (
                        not entry.is_symlink()
                        and entry.is_file(follow_symlinks=False)
                        and entry.name.startswith(prefix)
                        and entry.name.endswith(".log")
                    ):
                        files.append(entry.path)
                except OSError:
                    continue
        files.sort(key=os.path.getmtime)
        for path in files[: max(0, len(files) - keep + 1)]:
            try:
                os.remove(path)
                base_filename = os.path.basename(path)
                rotated_prefix = f"{base_filename}."
                with os.scandir(log_dir) as entries:
                    for entry in entries:
                        if (
                            not entry.is_symlink()
                            and entry.is_file(follow_symlinks=False)
                            and entry.name.startswith(rotated_prefix)
                            and entry.name[len(rotated_prefix) :].isdigit()
                        ):
                            os.remove(entry.path)
            except OSError as error:
                logging.getLogger(__name__).warning(
                    "Could not remove old log '%s': %s", path, error
                )
    except OSError as error:
        logging.getLogger(__name__).warning(
            "Could not prune logs in '%s': %s", log_dir, error
        )


def _coerce_int_override(raw: Any, default: int, *, minimum: int = 1) -> int:
    if isinstance(raw, bool):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value >= minimum else default


def _configured_log_keep(keep: int | None) -> int:
    if keep is not None:
        return _coerce_int_override(keep, DEFAULT_LOG_KEEP, minimum=1)
    try:
        from .config.bcm_config import get_explicit_logging_overrides

        explicit = get_explicit_logging_overrides()
        if "log_keep" in explicit:
            return _coerce_int_override(
                explicit["log_keep"], DEFAULT_LOG_KEEP, minimum=1
            )
    except Exception:
        pass
    return DEFAULT_LOG_KEEP


def prepare_server_log_path(
    log_dir: str, server_name: str, keep: int | None = None
) -> str:
    """Prune old server logs and return a new timestamped log file path."""
    effective_keep = _configured_log_keep(keep)
    os.makedirs(log_dir, exist_ok=True)
    for legacy_name in ("server_output.log", "server_output.txt"):
        legacy_path = os.path.join(log_dir, legacy_name)
        if os.path.isfile(legacy_path):
            try:
                if os.path.getsize(legacy_path) > 0:
                    mtime = datetime.fromtimestamp(
                        os.path.getmtime(legacy_path), timezone.utc
                    ).strftime("%Y%m%d_%H%M%S_%f")
                    archived = os.path.join(
                        log_dir,
                        f"{server_name}_{mtime}_{os.getpid()}_{uuid4().hex}.log",
                    )
                    os.replace(legacy_path, archived)
                else:
                    os.remove(legacy_path)
            except OSError:
                pass
    _prune_old_logs(log_dir, base_name=server_name, keep=effective_keep)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    return os.path.join(
        log_dir,
        f"{server_name}_{timestamp}_{os.getpid()}_{uuid4().hex}.log",
    )


def _configure_handler(handler: logging.Handler, level: int, *, console: bool) -> None:
    setattr(handler, _HANDLER_MARKER, True)
    setattr(handler, _CONSOLE_MARKER if console else _FILE_MARKER, True)
    handler.setLevel(level)
    handler.setFormatter(
        ApplicationFormatter(
            (
                "%(levelname)s: %(message)s"
                if console
                else "%(asctime)s - %(levelname)s - %(name)s - %(message)s"
            ),
            console=console,
            handler=handler,
        )
    )


def _parse_level(value: object, *, default: int) -> tuple[int, bool]:
    level = logging.getLevelName(str(value).upper())
    if isinstance(level, int):
        return level, False
    return default, True


def get_active_application_log_paths(log_dir: str | None = None) -> set[str]:
    """Return normalized realpaths of all open file handlers on the root logger.

    When ``log_dir`` is provided, only handlers whose file resides directly
    inside ``log_dir`` are included.
    """
    target_dir = (
        os.path.normcase(os.path.realpath(log_dir)) if log_dir is not None else None
    )
    active: set[str] = set()
    for handler in list(logging.getLogger().handlers):
        if not isinstance(handler, logging.FileHandler):
            continue
        base_filename = getattr(handler, "baseFilename", None)
        if not base_filename:
            continue
        try:
            real_path = os.path.normcase(os.path.realpath(base_filename))
            if target_dir is not None:
                if (
                    os.path.normcase(os.path.realpath(os.path.dirname(base_filename)))
                    != target_dir
                ):
                    continue
            active.add(real_path)
        except OSError:
            continue
    return active


def get_application_log_path(log_dir: str) -> str | None:
    """Return the file this process writes in the requested log directory."""
    directory = os.path.normcase(os.path.realpath(log_dir))
    for handler in logging.getLogger().handlers:
        if isinstance(handler, logging.FileHandler) and getattr(
            handler, _HANDLER_MARKER, False
        ):
            if (
                os.path.normcase(
                    os.path.realpath(os.path.dirname(handler.baseFilename))
                )
                == directory
            ):
                return handler.baseFilename
    return None


def setup_logging(
    force_reconfigure: bool = False,
    config_dir: Optional[str] = None,
    log_level: Optional[str] = None,
    console_log_level: Optional[str] = None,
) -> logging.Logger:
    """Configure BSM handlers while preserving handlers installed by the host.

    Reconfiguration replaces only owned handlers. Repeated setup updates all
    owned handler levels, and a failed file setup leaves console logging usable.
    File logging defaults to ``DEBUG`` while console logging defaults to ``INFO``
    unless overridden explicitly.
    """
    global _logging_configured
    from .config.bcm_config import (
        get_config_dir,
        get_explicit_logging_overrides,
        load_config,
    )

    loaded_cfg: dict[str, object] | None = None

    def _cfg() -> dict[str, object]:
        nonlocal loaded_cfg
        if loaded_cfg is None:
            loaded_cfg = load_config()
        return loaded_cfg

    requested_file = (
        log_level if log_level is not None else _cfg().get("logging_level", "DEBUG")
    )
    if console_log_level is not None:
        requested_console: object = console_log_level
    elif log_level is not None:
        requested_console = log_level
    else:
        requested_console = _cfg().get("console_logging_level", "INFO")

    file_level, invalid_file_level = _parse_level(requested_file, default=logging.INFO)
    console_level, invalid_console_level = _parse_level(
        requested_console, default=logging.INFO
    )
    root_level = min(file_level, console_level)

    root = logging.getLogger()
    root.setLevel(root_level)
    # Dependency DEBUG records can dump SQL bind values, frames, and request URLs.
    # Keep their warnings/errors while application diagnostics remain usable.
    for name in _NOISY_DEPENDENCY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

    try:
        explicit = get_explicit_logging_overrides()
    except Exception:
        explicit = {}
    keep_count = _coerce_int_override(
        explicit.get("log_keep"), DEFAULT_LOG_KEEP, minimum=1
    )
    max_bytes = _coerce_int_override(
        explicit.get("log_max_bytes"), MAX_LOG_BYTES, minimum=1024
    )
    backup_count = _coerce_int_override(
        explicit.get("log_backup_count"), LOG_BACKUP_COUNT, minimum=0
    )

    owned = [
        handler for handler in root.handlers if getattr(handler, _HANDLER_MARKER, False)
    ]
    if _logging_configured and owned and not force_reconfigure:
        for handler in owned:
            if getattr(handler, _CONSOLE_MARKER, False):
                handler.setLevel(console_level)
            else:
                handler.setLevel(file_level)
                if isinstance(handler, RotatingFileHandler):
                    handler.maxBytes = max_bytes
                    handler.backupCount = backup_count
        if invalid_file_level:
            root.warning("Invalid logging level %r; using INFO.", requested_file)
        if invalid_console_level and console_log_level is not None:
            root.warning(
                "Invalid console logging level %r; using INFO.", requested_console
            )
        return root
    for handler in owned:
        root.removeHandler(handler)
        handler.close()
    _logging_configured = False

    console = logging.StreamHandler(sys.stdout)
    _configure_handler(console, console_level, console=True)
    root.addHandler(console)
    if invalid_file_level:
        root.warning("Invalid logging level %r; using INFO.", requested_file)
    if invalid_console_level and console_log_level is not None:
        root.warning("Invalid console logging level %r; using INFO.", requested_console)

    log_dir = os.path.join(
        config_dir if config_dir is not None else get_config_dir(), "logs"
    )
    try:
        os.makedirs(log_dir, exist_ok=True)
        _prune_old_logs(log_dir, keep=keep_count)
        # Windows clock resolution can repeat even with microseconds displayed.
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        path = os.path.join(
            log_dir,
            f"bedrock_server_manager_{timestamp}_{os.getpid()}_{uuid4().hex}.log",
        )
        file_handler = RotatingFileHandler(
            path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
        )
        _configure_handler(file_handler, file_level, console=False)
        root.addHandler(file_handler)
        _logging_configured = True
    except OSError as error:
        root.warning(
            "File logging unavailable in '%s': %s; console logging remains enabled.",
            log_dir,
            error,
        )

    logging.captureWarnings(True)
    root.debug(
        "Logging configured (file=%s, console=%s).",
        logging.getLevelName(file_level),
        logging.getLevelName(console_level),
    )
    return root


def apply_logging_config(
    *,
    logging_level: Optional[str] = None,
    console_logging_level: Optional[str] = None,
    log_max_bytes: Optional[int] = None,
    log_backup_count: Optional[int] = None,
) -> None:
    """Update active owned logging handlers live without rotating session files."""
    root = logging.getLogger()
    owned = [h for h in root.handlers if getattr(h, _HANDLER_MARKER, False)]
    if not owned:
        return

    file_level: int | None = None
    console_level: int | None = None
    if logging_level is not None:
        parsed, invalid = _parse_level(logging_level, default=logging.INFO)
        if not invalid:
            file_level = parsed
    if console_logging_level is not None:
        parsed, invalid = _parse_level(console_logging_level, default=logging.INFO)
        if not invalid:
            console_level = parsed

    levels: list[int] = []
    for handler in owned:
        if getattr(handler, _CONSOLE_MARKER, False):
            if console_level is not None:
                handler.setLevel(console_level)
            levels.append(handler.level)
        else:
            if file_level is not None:
                handler.setLevel(file_level)
            if isinstance(handler, RotatingFileHandler):
                if log_max_bytes is not None:
                    handler.maxBytes = log_max_bytes
                if log_backup_count is not None:
                    handler.backupCount = log_backup_count
            levels.append(handler.level)
    if levels:
        root.setLevel(min(levels))


def log_separator(
    logger: logging.Logger,
    app_name: Optional[str] = None,
    app_version: str = "0.0.0",
) -> None:
    """Write session metadata to owned file handlers under their output locks."""
    os_info = f'{platform.system()} {platform.version() if platform.system() == "Windows" else platform.release()}'
    lines = [
        "=" * 100,
        f'{app_name or "Application"} v{app_version}',
        f"Operating System: {os_info}",
        f"Python Version: {platform.python_version()}",
        f"Timestamp: {datetime.now(timezone.utc).isoformat()}",
        "=" * 100,
    ]
    for handler in logger.handlers:
        if not isinstance(handler, logging.FileHandler) or not getattr(
            handler, _HANDLER_MARKER, False
        ):
            continue
        handler.acquire()
        try:
            if handler.stream is not None and not handler.stream.closed:
                handler.stream.write(
                    "\n" + "\n".join(_safe_text(line) for line in lines) + "\n\n"
                )
                handler.flush()
        except OSError:
            logger.exception("Could not write log session metadata.")
        finally:
            handler.release()
