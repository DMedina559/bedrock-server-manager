# Web composition and package boundaries

`web.app.create_web_app` assembles the application from a loaded context without starting services, and `web.app.create_app` wraps it as an importable zero-argument ASGI factory reusable across restart generations. Keep request processing and runtime behavior in their owning modules:

| Concern | Module |
|---|---|
| Startup and shutdown | `web.hosting.lifespan` |
| Sanitized HTTP exception envelopes | `web.errors` |
| Middleware order and CORS | `web.middleware.configure` |
| Shutdown mutation admission | `web.middleware.lifecycle` |
| Request identity, setup, ingress | `web.middleware.auth`, `setup`, `ingress` |
| Frontend/theme static mounts | `web.static` |
| Windows SCM web host | `web.hosting.windows_service` |

Middleware executes ingress first, followed by legacy API path compatibility (`web.middleware.legacy_compat`), CORS, auth/multipart body limits (`web.middleware.auth_body`, `web.middleware.upload_limit`), security and registration-privacy headers, identity, setup, and shutdown admission. Preserve this order when adding a layer. Static mounts handle ingress prefixes, but are ASGI applications rather than HTTP middleware.

Core system helpers manage operating-system services without importing the web runtime. The Windows web-service host belongs to `web`; the CLI composes that host when running under the Windows service dispatcher.

Metrics observations live in `models.system`, and revision metadata lives in `foundation.revision`. Centralized models keep service code decoupled from HTTP/plugin runtime types.

Within `diagnostics`, `composition` wires application providers, `health` evaluates evidence, `activity` bounds event details and recent counters, `comparison` compares snapshots, `sampling` owns optional periodic health history, and `history` manages independent database persistence. `service` coordinates these components and supplies narrow callbacks to application services.
