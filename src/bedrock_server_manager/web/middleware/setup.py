from fastapi import Request
from fastapi.responses import RedirectResponse

from .ingress import route_path


async def setup_check_middleware(request: Request, call_next):
    """
    Middleware that checks if the application needs setup and redirects users
    to the setup page if so. It bypasses this check for API routes and specific
    allowed paths (like static assets or the setup SPA itself).
    """
    # Paths that should be accessible even if setup is not complete
    allowed_paths = (
        "/setup/status",
        "/setup/create-first-user",
        "/themes",
        "/favicon.ico",
        "/site.webmanifest",
        "/auth/token",
        "/auth/passkey/options",
        "/auth/passkey/verify",
        "/audit-log",
        "/docs",
        "/openapi.json",
        "/image",
        "/api",
        "/app",
    )

    req_path = route_path(request.scope)

    if (
        not any(req_path == p or req_path.startswith(p + "/") for p in allowed_paths)
        and await request.app.state.app_context.check_setup()
    ):
        app_url = request.url_for("serve_spa")
        return RedirectResponse(url=str(app_url))

    response = await call_next(request)
    return response
