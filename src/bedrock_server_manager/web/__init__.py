"""Web exports load lazily so web.hosting and web.realtime stay isolated."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .app import create_app as create_app
    from .app import create_web_app as create_web_app
    from .deps import cookie_scheme as cookie_scheme
    from .deps import get_app_context as get_app_context
    from .deps import get_current_user as get_current_user
    from .deps import get_current_user_optional as get_current_user_optional
    from .deps import no_store as no_store
    from .deps import oauth2_scheme as oauth2_scheme
    from .deps import require_permissions as require_permissions
    from .deps import validate_server_exists as validate_server_exists

_EXPORTS: dict[str, tuple[str, str]] = {
    "create_app": (".app", "create_app"),
    "create_web_app": (".app", "create_web_app"),
    "cookie_scheme": (".deps", "cookie_scheme"),
    "get_app_context": (".deps", "get_app_context"),
    "get_current_user": (".deps", "get_current_user"),
    "get_current_user_optional": (".deps", "get_current_user_optional"),
    "no_store": (".deps", "no_store"),
    "oauth2_scheme": (".deps", "oauth2_scheme"),
    "require_permissions": (".deps", "require_permissions"),
    "validate_server_exists": (".deps", "validate_server_exists"),
}


def __getattr__(name: str) -> Any:
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = _EXPORTS[name]
    value = getattr(import_module(module_name, __name__), attr_name)
    globals()[name] = value
    return value


__all__ = [
    "create_app",
    "create_web_app",
    "cookie_scheme",
    "get_app_context",
    "get_current_user",
    "get_current_user_optional",
    "no_store",
    "oauth2_scheme",
    "require_permissions",
    "validate_server_exists",
]
