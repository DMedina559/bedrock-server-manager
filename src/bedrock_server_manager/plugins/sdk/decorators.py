"""Standardized declarative decorators for plugin capabilities."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, TypeVar

if TYPE_CHECKING:
    from pydantic import BaseModel

F = TypeVar("F", bound=Callable[..., Any])
_UNSET: Any = object()


def scheduled_task(
    name: str | None = None,
    *,
    options_model: type[BaseModel] | None = None,
    target_model: Any = _UNSET,
    execution_modes: tuple[str, ...] | list[str] | None = None,
    fan_out: bool = True,
    timeout_seconds: float = 300,
    requires_server_lock: bool | None = None,
    with_context: bool = False,
    description: str = "",
) -> Callable[[F], F]:
    """Declare a periodic scheduled plugin task.

    The task name is automatically prefixed with ``<plugin_name>:`` when a
    namespace prefix is omitted. Tasks default to targetless
    (``target_model=None``) unless a Pydantic target model is supplied or a
    legacy handler declares a ``server_name`` parameter without specifying
    ``target_model``.
    """

    def decorator(func: F) -> F:
        task_name = name if name is not None else getattr(func, "__name__", "")
        configs = list(getattr(func, "_scheduled_task_configs", ()))
        configs.append(
            {
                "name": task_name,
                "options_model": options_model,
                "target_model": None if target_model is _UNSET else target_model,
                "target_model_explicit": target_model is not _UNSET,
                "execution_modes": (
                    tuple(execution_modes) if execution_modes is not None else None
                ),
                "fan_out": fan_out,
                "timeout_seconds": timeout_seconds,
                "requires_server_lock": requires_server_lock,
                "with_context": with_context,
                "description": description
                or (getattr(func, "__doc__", "") or "").strip(),
            }
        )
        setattr(func, "_scheduled_task_configs", tuple(configs))
        return func

    return decorator


def target_adapter(
    resource_type: str | None = None,
    *,
    label: str = "",
    description: str = "",
    resolver: str | Callable[..., Any] | None = None,
) -> Callable[[F], F]:
    """Declare a custom scheduler target resource enumerator on a plugin method.

    The resource type is automatically prefixed with ``<plugin_name>:`` when a
    namespace prefix is omitted. The decorated method must return an iterable
    of target IDs, ``{"id": ..., "label": ...}`` dicts, or ``TargetOption``
    instances. ``resolver`` may be either a callable or the name of a sibling
    method on the same plugin instance.
    """

    def decorator(func: F) -> F:
        adapter_name = (
            resource_type
            if resource_type is not None
            else getattr(func, "__name__", "")
        )
        configs = list(getattr(func, "_target_adapter_configs", ()))
        configs.append(
            {
                "resource_type": adapter_name,
                "label": label,
                "description": description
                or (getattr(func, "__doc__", "") or "").strip(),
                "resolver": resolver,
            }
        )
        setattr(func, "_target_adapter_configs", tuple(configs))
        return func

    return decorator


def diagnostic_provider(name: str | None = None) -> Callable[[F], F]:
    """Declare an asynchronous diagnostic provider on a plugin method."""

    def decorator(func: F) -> F:
        provider_name = name if name is not None else getattr(func, "__name__", "")
        names = list(getattr(func, "_diagnostic_provider_names", ()))
        names.append(provider_name)
        setattr(func, "_diagnostic_provider_names", tuple(names))
        return func

    return decorator


def data_provider(topic: str | None = None) -> Callable[[F], F]:
    """Declare a WebSocket topic data provider on a plugin method."""

    def decorator(func: F) -> F:
        topic_name = topic if topic is not None else getattr(func, "__name__", "")
        topics = list(getattr(func, "_data_provider_topics", ()))
        topics.append(topic_name)
        setattr(func, "_data_provider_topics", tuple(topics))
        return func

    return decorator


def player_profile_provider(
    name: str | None = None,
    *,
    title: str = "",
    description: str = "",
    timeout_seconds: float = 5.0,
) -> Callable[[F], F]:
    """Declare an asynchronous player profile section provider on a plugin method.

    Decorated ``async def`` methods are invoked when building ``GET /api/v1/players/me``
    for an authenticated user's linked player. Each provider receives the sanitized
    :class:`~bedrock_server_manager.models.player.MyPlayerInfo` and returns a bounded
    JSON-serializable ``dict[str, JsonValue]`` (at most 50 keys) to display under a
    titled section on the player's profile, or ``None`` / ``{}`` to omit the section.
    """

    def decorator(func: F) -> F:
        provider_name = name if name is not None else getattr(func, "__name__", "")
        configs = list(getattr(func, "_player_profile_provider_configs", ()))
        configs.append(
            {
                "name": provider_name,
                "title": title,
                "description": description
                or (getattr(func, "__doc__", "") or "").strip(),
                "timeout_seconds": max(0.1, float(timeout_seconds)),
            }
        )
        setattr(func, "_player_profile_provider_configs", tuple(configs))
        return func

    return decorator
