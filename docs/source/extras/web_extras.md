# Hosting and web customization

Bind the web host to an address appropriate for its exposure. The default loopback binding is accessible from the local machine; a broader binding can expose BSM to other hosts.

## Reverse proxies

When using a reverse proxy, forward ordinary HTTP traffic and WebSocket upgrades to the configured BSM address. Provide HTTPS at the proxy when traffic crosses an untrusted network. Keep the backend's network exposure consistent with that deployment.

Configure `web.forwarded_allow_ips` for the actual trusted forwarding sources. Its default is `127.0.0.1`; trusting unrelated sources can let clients forge forwarding information. Check authentication and WebSocket behavior through the proxy before making the installation available to users.

CORS origins are stored in database-backed `web.cors_origins` alongside other
web settings. Configure them through Global Settings; changes require a web
server restart. Bootstrap CORS values are imported once for existing installs.

### HTTPS and ingress paths

Terminate TLS at the reverse proxy and forward HTTP to BSM on a private,
restricted connection. Set `web.forwarded_allow_ips` to the immediate proxy's
IP address or CIDR, for example `192.168.1.1` for an OPNsense router or
`127.0.0.1` for a local add-on Nginx proxy. Avoid `*` unless the backend is
accessible only to trusted proxies. BSM checks the immediate peer before
processing `X-Forwarded-For`, `X-Forwarded-Proto`, `X-Forwarded-Host`,
`X-Forwarded-Prefix`, or legacy `X-Ingress-Path` for HTTP and WebSocket
requests. Uvicorn's outer proxy-header processing is disabled; the application
owns this policy so the original peer remains available.

For Home Assistant ingress or a subpath deployment, the gateway must **strip
the external prefix** before forwarding and set `X-Forwarded-Prefix` (or legacy
`X-Ingress-Path`) to that prefix. For example, the external URL
`/api/hassio_ingress/token/app/` is forwarded as `/app/`, with
`X-Forwarded-Prefix: /api/hassio_ingress/token`. When both headers are present
(such as Home Assistant 2026.12+), `X-Forwarded-Prefix` takes precedence and is
applied once; an empty `X-Forwarded-Prefix` falls back to `X-Ingress-Path`.
Note that Home Assistant releases prior to 2026.12 do not overwrite client-sent
`X-Forwarded-Prefix` headers—if running behind an older Home Assistant release,
either require Home Assistant 2026.12+ or clear `X-Forwarded-Prefix` in your
add-on proxy until upgraded. Preserving the prefix in the forwarded request is
not supported. A trailing slash on the header is normalized; malformed prefixes
are rejected. Untrusted clients' forwarding headers are ignored.

The frontend receives its prefix through the single `app-asset-base` element
in the served HTML. API, WebSocket, router, and asset URLs use that runtime
prefix. Deploy the updated frontend package alongside the backend. Session
cookies use the trusted HTTPS scheme and are scoped to the external prefix;
setup, login, refresh, and logout apply the same policy. Sign in again after
changing a deployment's prefix or upgrading from root-scoped cookies.

Configure HTTP-to-HTTPS redirects and HSTS at the TLS-terminating proxy.
BSM retains direct HTTP support for local deployments. An HTTPS frontend
requires an HTTPS remote backend, including its WebSocket connection.

A Caddy test site can simulate the gateway without Home Assistant:

```caddyfile
http://:8088 {
    redir /api/hassio_ingress/test-token /api/hassio_ingress/test-token/ 302
    handle_path /api/hassio_ingress/test-token/* {
        reverse_proxy 192.168.1.100:11325 {
            header_up X-Forwarded-Prefix /api/hassio_ingress/test-token
        }
    }
    handle {
        respond "Outside ingress prefix" 404
    }
}
```

Replace the upstream IP, trust the router's upstream source IP in BSM, and
open `http://ROUTER_IP:8088/api/hassio_ingress/test-token/`. To test HTTPS, use
a TLS-enabled domain in Caddy instead. In the OPNsense plugin GUI, configure
a `handle_path` handler for `/api/hassio_ingress/test-token/*` and attach a
`header_up X-Forwarded-Prefix /api/hassio_ingress/test-token` header. Test nested
page refreshes, redirects, downloads, themes, plugin content, and live updates.

HTML and token responses use `Cache-Control: no-store`. Fingerprinted build
bundles are immutable; mutable static files and custom themes revalidate.
By default, `web.frame_ancestors` is unset (`null`), so BSM emits neither a
`Content-Security-Policy` `frame-ancestors` directive nor `X-Frame-Options`—allowing
cross-origin embedding such as Home Assistant dashboards. To restrict framing to
specific origins (or disallow framing altogether), set `web.frame_ancestors` to a
space-separated CSP source list (for example, `"'none'"` or `"'self' https://ha.example.com"`),
which emits `Content-Security-Policy: frame-ancestors <value>`. Independently,
`web.csp_report_only` accepts an optional CSP policy string (default `null`, not a
boolean) sent verbatim as `Content-Security-Policy-Report-Only` so you can test
CSP policies without replacing or disabling `web.frame_ancestors`.

## Appearance

See [theming](../web/theming.md) for custom CSS themes (`<data_dir>/themes/`) and custom background panoramas (`<config_dir>/panorama.{jpeg,jpg,png,webp}`). Asset paths and frontend behavior follow the installed frontend package rather than a JavaScript build inside the backend checkout.

## Process ownership

Use one manager worker per configuration directory. Services and containers should signal graceful shutdown and allow its cleanup deadline. See [runtime control](web_runtime.md) for local stop commands, administrator shutdown, control credentials and restart policies.
