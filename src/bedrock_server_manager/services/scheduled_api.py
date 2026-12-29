"""Bind BSM API contracts and plugin capabilities to scheduler tasks."""

from __future__ import annotations

import inspect
from importlib import import_module
from typing import Annotated, Any, Awaitable, Callable

from pydantic import BaseModel, ConfigDict, Field, create_model

from ..scheduler.runner import DeferredRun
from ..scheduler.targets import ServerTargetModel
from ..scheduler.tasks import _UNSET, EmptyScheduleOptions, TaskDefinition, TaskRegistry


def _derive_api_options_model(
    request_cls: type[BaseModel],
    default_options: dict[str, Any] | None = None,
) -> type[BaseModel]:
    """Build a schedule options Pydantic model from an APIRequest model."""
    fields: dict[str, Any] = {}
    defaults = default_options or {}
    for field_name, field_info in request_cls.model_fields.items():
        if field_name in {"server_name", "schedule_slot"}:
            continue
        annotation: Any = field_info.annotation or Any
        if field_info.metadata:
            annotation = Annotated[(annotation, *field_info.metadata)]
        if field_name in defaults:
            fields[field_name] = (
                annotation,
                Field(default=defaults[field_name], description=field_info.description),
            )
        elif field_info.is_required():
            fields[field_name] = (
                annotation,
                Field(..., description=field_info.description),
            )
        elif field_info.default_factory is not None:
            fields[field_name] = (
                annotation,
                Field(
                    default_factory=field_info.default_factory,
                    description=field_info.description,
                ),
            )
        else:
            fields[field_name] = (
                annotation,
                Field(
                    default=field_info.default,
                    description=field_info.description,
                ),
            )
    if not fields:
        return EmptyScheduleOptions
    return create_model(
        f"{request_cls.__name__}ScheduleOptions",
        __config__=ConfigDict(extra="forbid", strict=True),
        **fields,
    )


def register_api_task(
    registry: TaskRegistry,
    name: str,
    api_function: Callable[..., Any] | str,
    *,
    owner: str = "application",
    generation: int = 0,
    options_model: type[BaseModel] | None = None,
    target_model: Any = _UNSET,
    execution_modes: tuple[str, ...] | list[str] | None = None,
    fan_out: bool = True,
    default_options: dict[str, Any] | None = None,
    slot_field: str | None = None,
    timeout_seconds: float | None = 300,
    requires_server_lock: bool | None = None,
    manage_server_lock: bool = False,
    exclude_unset_options: bool = True,
    reconcile_handler: Callable[[Any, str], Awaitable[bool]] | None = None,
    options_validator: (
        Callable[[Any, dict[str, Any] | None, dict[str, Any]], None] | None
    ) = None,
    description: str = "",
    failure_message: str | None = None,
) -> TaskDefinition:
    """Register an API method to run as a scheduled task."""

    from ..api.contract import get_contract
    from ..plugins.bridge.api_bridge import _api_methods, _api_registry

    import_module("bedrock_server_manager.api")

    resolved_api_name: str | None = None
    resolved_domain: str | None = None
    resolved_method: str | None = None
    target_callable: Callable[..., Any] | None = None
    request_cls: type[BaseModel] | None = None

    if isinstance(api_function, str):
        if "." in api_function:
            domain_part, method_part = api_function.split(".", 1)
            reg_name = _api_methods().get(domain_part, {}).get(method_part, method_part)
            entry = _api_registry.get(reg_name)
            if entry is None:
                raise ValueError(f"Unknown API method '{api_function}'")
            resolved_api_name = reg_name
            resolved_domain = domain_part
            resolved_method = method_part
            target_callable = entry[0]
        else:
            entry = _api_registry.get(api_function)
            if entry is None:
                raise ValueError(f"Unknown API method '{api_function}'")
            resolved_api_name = api_function
            resolved_domain = entry[4]
            resolved_method = next(
                (
                    m
                    for m, r in _api_methods().get(resolved_domain, {}).items()
                    if r == api_function
                ),
                api_function,
            )
            target_callable = entry[0]
    elif callable(api_function):
        target_callable = api_function
        for reg_name, entry in _api_registry.items():
            if inspect.unwrap(entry[0]) is inspect.unwrap(api_function):
                resolved_api_name = reg_name
                resolved_domain = entry[4]
                resolved_method = next(
                    (
                        m
                        for m, r in _api_methods().get(resolved_domain, {}).items()
                        if r == reg_name
                    ),
                    reg_name,
                )
                break
    else:
        raise TypeError("api_function must be a callable or registered API name")

    plugin_api_call = None
    if owner.startswith("plugin:"):
        from ..plugins.bridge.api_bridge import create_app_api

        registry.context.events.check_owner(owner, generation)
        if resolved_api_name is not None:
            entry = _api_registry[resolved_api_name]
            domain = entry[4]
            method = next(
                (
                    m
                    for m, r in _api_methods().get(domain, {}).items()
                    if r == resolved_api_name
                ),
                resolved_api_name,
            )
            bridge = create_app_api(owner.removeprefix("plugin:"), registry.context)
            # Resolving through the bridge rejects internal methods immediately.
            plugin_api_call = getattr(getattr(bridge, domain), method)
        elif (
            target_callable is not None
            and "app_context" in inspect.signature(target_callable).parameters
        ):
            raise TypeError(
                "Plugin task callbacks must not request internal application context"
            )

    if target_callable is not None:
        unwrapped = getattr(target_callable, "__wrapped__", target_callable)
        contract = None
        for candidate in (unwrapped, target_callable):
            try:
                contract = get_contract(candidate)
                break
            except (TypeError, NameError):
                continue
        if contract is not None:
            request_cls = contract[0]
        else:
            try:
                sig = inspect.signature(target_callable)
                first_param = next(iter(sig.parameters.values()), None)
                if (
                    first_param is not None
                    and inspect.isclass(first_param.annotation)
                    and issubclass(first_param.annotation, BaseModel)
                ):
                    request_cls = first_param.annotation
            except (ValueError, TypeError):
                pass

    if target_model is _UNSET:
        if request_cls is not None and "server_name" in request_cls.model_fields:
            resolved_target_model: type[BaseModel] | None = ServerTargetModel
        else:
            resolved_target_model = None
    else:
        resolved_target_model = target_model

    if options_model is None and request_cls is not None:
        options_model = _derive_api_options_model(request_cls, default_options)

    doc = description
    if not doc and target_callable is not None:
        raw_doc = inspect.getdoc(target_callable) or ""
        doc = raw_doc.strip().split("\n")[0] if raw_doc else ""

    err_msg = failure_message or f"Scheduled task '{name}' did not complete"

    async def _api_handler(
        *,
        target: Any = None,
        server_name: str | None = None,
        options: dict[str, Any],
        execution_context: dict[str, Any] | None = None,
    ) -> Any:
        if owner.startswith("plugin:"):
            registry.context.events.check_owner(owner, generation)
        payload: dict[str, Any] = dict(default_options or {})
        payload.update(options)

        resolved_server = server_name
        if resolved_server is None:
            if isinstance(target, str):
                resolved_server = target
            elif isinstance(target, dict):
                candidate_server = target.get("servers") or target.get("server")
                if isinstance(candidate_server, str):
                    resolved_server = candidate_server

        if request_cls is None or "server_name" in request_cls.model_fields:
            if resolved_server is not None:
                payload["server_name"] = resolved_server
        if slot_field and execution_context:
            idempotency = execution_context.get(
                "idempotency_key"
            ) or execution_context.get("slot")
            if idempotency:
                payload[slot_field] = idempotency

        if plugin_api_call is not None:
            result = plugin_api_call(request=payload)
        elif (
            isinstance(api_function, str)
            and resolved_domain is not None
            and resolved_method is not None
        ):
            namespace = getattr(registry.context.api, resolved_domain)
            api_call = getattr(namespace, resolved_method)
            result = api_call(request=payload)
        else:
            assert target_callable is not None
            sig = inspect.signature(target_callable)
            call_kwargs: dict[str, Any] = {}
            if "app_context" in sig.parameters:
                call_kwargs["app_context"] = registry.context
            if "plugin_name" in sig.parameters and owner.startswith("plugin:"):
                call_kwargs["plugin_name"] = owner.removeprefix("plugin:")
            if "request" in sig.parameters:
                result = target_callable(request=payload, **call_kwargs)
            else:
                result = target_callable(payload, **call_kwargs)

        if inspect.isawaitable(result):
            result = await result

        if hasattr(result, "status"):
            status = getattr(result, "status")
            detail = getattr(result, "message", None)
            if status == "skipped":
                server = None
                if resolved_server:
                    try:
                        server = registry.context.get_server(
                            resolved_server, require_installation=False
                        )
                    except Exception:
                        server = None
                if (server is not None and server.operation_lock.locked()) or (
                    isinstance(detail, str) and "already in progress" in detail.lower()
                ):
                    raise DeferredRun(
                        "Scheduled task yielded to active server operation"
                    )
                cleanup_outcome = getattr(
                    getattr(result, "result", None), "outcome", None
                )
                if cleanup_outcome == "noop" or (
                    isinstance(detail, str) and "no backup directory" in detail.lower()
                ):
                    return result
            if status != "success":
                raise RuntimeError(f"{err_msg}: {detail}" if detail else err_msg)
        return result

    return registry.register(
        name,
        _api_handler,
        owner=owner,
        generation=generation,
        options_model=options_model,
        target_model=resolved_target_model,
        execution_modes=execution_modes,
        fan_out=fan_out,
        timeout_seconds=timeout_seconds,
        requires_server_lock=requires_server_lock,
        with_context=bool(slot_field),
        manage_server_lock=manage_server_lock,
        exclude_unset_options=exclude_unset_options,
        reconcile_handler=reconcile_handler,
        options_validator=options_validator,
        description=doc,
        api_method_name=resolved_api_name
        or getattr(target_callable, "__name__", str(api_function)),
    )
