"""Compose the web application, registered routers, and plugin extensions."""

from collections.abc import Mapping

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from starlette.routing import BaseRoute

from ..config import get_installed_version
from ..context import AppContext
from ..logging import setup_logging
from ..models.common import ErrorEnvelope
from . import routers
from .errors import configure_errors
from .hosting.lifespan import application_lifespan
from .hosting.runtime import WebRuntime
from .middleware.configure import DEFAULT_ORIGINS, configure_middleware
from .openapi_tags import OPENAPI_TAGS
from .security.access_metadata import configure_access_schema, validate_core_access
from .security.access_policy import AccessPolicy
from .static import mount_static
from .swagger import configure_swagger
from .versions import (
    ApiVersionSpec,
    build_version_router,
    get_api_versions,
    get_plugin_ext_prefixes,
    get_primary_plugin_ext_prefix,
)

_CORE_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    code: {"model": ErrorEnvelope}
    for code in (400, 401, 403, 404, 409, 422, 429, 500, 503)
}
_CORE_ROUTER_CACHE: tuple[tuple[object, ...], list[BaseRoute]] | None = None


def _get_core_routes(
    versions: Mapping[str, ApiVersionSpec] | None = None,
) -> list[BaseRoute]:
    global _CORE_ROUTER_CACHE
    registry = versions if versions is not None else get_api_versions()
    signature: tuple[object, ...] = (
        tuple(routers.root_routers),
        tuple((name, spec.prefix, spec.routers) for name, spec in registry.items()),
    )
    if _CORE_ROUTER_CACHE is None or _CORE_ROUTER_CACHE[0] != signature:
        template = FastAPI(
            redoc_url=None,
            docs_url=None,
            openapi_url=None,
            openapi_tags=OPENAPI_TAGS,
            responses=_CORE_ERROR_RESPONSES,
        )
        for router in routers.root_routers:
            template.include_router(router)
        for spec in registry.values():
            template.include_router(build_version_router(spec))
        validate_core_access(template, AccessPolicy())
        _CORE_ROUTER_CACHE = (signature, list(template.router.routes))
    return list(_CORE_ROUTER_CACHE[1])


def _register_openapi_routes(
    app: FastAPI, versions: Mapping[str, ApiVersionSpec]
) -> None:
    """Expose a dedicated OpenAPI JSON endpoint for each registered API version."""
    for version_name, spec in versions.items():

        def _make_openapi_handler(target_version: str):
            async def _openapi_endpoint() -> JSONResponse:
                return JSONResponse(app.state.get_version_openapi(target_version))

            _openapi_endpoint.__name__ = f"openapi_{target_version}"
            return _openapi_endpoint

        app.add_api_route(
            spec.openapi_url,
            _make_openapi_handler(version_name),
            methods=["GET"],
            include_in_schema=False,
        )


def create_web_app(
    app_context: AppContext,
    runtime: WebRuntime | None = None,
    *,
    api_versions: Mapping[str, ApiVersionSpec] | None = None,
) -> FastAPI:
    """Build the web application without starting runtime services."""
    versions = dict(api_versions) if api_versions is not None else get_api_versions()
    app = FastAPI(
        title="Bedrock Server Manager",
        version=get_installed_version(),
        redoc_url=None,
        docs_url=None,
        openapi_url=None,
        openapi_tags=OPENAPI_TAGS,
        swagger_ui_parameters={
            "defaultModelsExpandDepth": -1,
            "filter": True,
            "deepLinking": True,
        },
        lifespan=application_lifespan(app_context, runtime),
        responses=_CORE_ERROR_RESPONSES,
    )
    configure_errors(app)
    app.state.app_context = app_context
    app.state.web_runtime = runtime
    app.state.api_versions = versions
    app_context._web_runtime = runtime
    mount_static(app, app_context.settings.get("paths.themes"))
    configure_middleware(
        app,
        app_context.settings.get("web.cors_origins", DEFAULT_ORIGINS),
        app_context.settings.get("web.forwarded_allow_ips", "127.0.0.1"),
        api_versions=versions,
    )
    app.router.routes.extend(_get_core_routes(versions))
    app.state.access_policy = getattr(
        app_context.plugin_manager, "access_policy", AccessPolicy()
    )
    app.state.access_policy.bind_schema(app)
    configure_access_schema(
        app, app.state.access_policy, versioned=True, versions=versions
    )
    _register_openapi_routes(app, versions)
    configure_swagger(app, versions=versions)
    app_context.plugin_manager.bind_web_app(
        app,
        plugin_ext_prefixes=get_plugin_ext_prefixes(versions),
        primary_plugin_ext_prefix=get_primary_plugin_ext_prefix(versions),
    )
    return app


def create_app(
    app_context: AppContext | None = None,
    runtime: WebRuntime | None = None,
    *,
    config_dir: str | None = None,
    data_dir: str | None = None,
    db_url: str | None = None,
    log_level: str | None = None,
    configure_logging: bool = True,
) -> FastAPI:
    """Build a ready-to-serve FastAPI application, loading a fresh context if omitted.

    Callable with zero arguments as an importable ASGI factory (for example,
    ``uvicorn bedrock_server_manager.web.app:create_app --factory``) and reused
    across consecutive runtime restart generations and Uvicorn reload workers.
    """
    if app_context is None:
        from .hosting.reload import (
            get_active_worker_exit_hook,
            load_reload_launch_state,
        )

        launch = load_reload_launch_state()
        if launch is not None:
            config_dir = config_dir or launch.config_dir
            data_dir = data_dir or launch.data_dir
            db_url = db_url or launch.db_url
            log_level = log_level or launch.log_level
        if any(
            value is not None for value in (config_dir, data_dir, db_url, log_level)
        ):
            from ..config import bcm_config

            if config_dir is not None:
                bcm_config.set_custom_config_dir(config_dir)
            if data_dir is not None:
                bcm_config.set_custom_data_dir(data_dir)
            if db_url is not None:
                bcm_config.set_custom_db_url(db_url)
            if log_level is not None:
                bcm_config.set_custom_log_level(log_level)
        if configure_logging:

            setup_logging(
                force_reconfigure=False,
                config_dir=config_dir,
                log_level=log_level,
            )
        app_context = AppContext(
            config_dir=config_dir,
            data_dir=data_dir,
            db_url=db_url,
            log_level=log_level,
        )
        from ..utils.general import run_async, startup_checks

        run_async(app_context.load())
        startup_checks(app_context)
        if launch is not None and runtime is None:
            from .hosting.control import ControlFiles

            runtime = WebRuntime(
                hosting_mode=launch.hosting_mode,
                debug=launch.debug,
                reload_enabled=True,
                restart_supported=False,
            )
            runtime.on_ready = lambda rt=runtime, cfg=app_context.config_dir, h=launch.host, p=launch.port: ControlFiles(
                cfg, rt
            ).publish(
                h, p
            )
            exit_hook = get_active_worker_exit_hook()
            if exit_hook is not None:
                runtime.attach(exit_hook)
    return create_web_app(app_context, runtime=runtime)
