from typing import Callable

from ...events.models import EventFilter


def app_event(
    event_name: str,
    *,
    priority: int = 0,
    filters: EventFilter | None = None,
    listener_id: str | None = None,
    before: tuple[str, ...] = (),
    after: tuple[str, ...] = (),
    timeout_seconds: float | None = None,
) -> Callable:
    """Decorator to easily register a plugin method as an event listener for an event.

    .. rubric:: Example

    .. code-block:: python

        @app_event("on_load")
        def on_data_updated(self, **kwargs):
            pass
    """

    def decorator(func: Callable) -> Callable:
        existing_names = list(getattr(func, "_app_event_names", ()))
        if not existing_names and hasattr(func, "_app_event_name"):
            existing_names.append(getattr(func, "_app_event_name"))
        if event_name not in existing_names:
            existing_names.append(event_name)
        setattr(func, "_app_event_names", tuple(existing_names))
        setattr(func, "_app_event_name", event_name)
        setattr(func, "_app_event_priority", priority)
        setattr(
            func,
            "_app_event_options",
            dict(
                filters=filters,
                listener_id=listener_id,
                before=before,
                after=after,
                **(
                    {"timeout_seconds": timeout_seconds}
                    if timeout_seconds is not None
                    else {}
                ),
            ),
        )
        return func

    return decorator
