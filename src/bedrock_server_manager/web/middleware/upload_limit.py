"""Bound backup and content upload bodies before the multipart parser spools them to disk."""

from starlette.formparsers import MultiPartException
from starlette.responses import JSONResponse

from ...filesystem.operations import (
    DEFAULT_CONTENT_UPLOAD_BYTES as DEFAULT_CONTENT_UPLOAD_BYTES,
)
from ...filesystem.operations import (
    DEFAULT_PLUGIN_UPLOAD_BYTES as DEFAULT_PLUGIN_UPLOAD_BYTES,
)
from ...filesystem.operations import (
    DEFAULT_THEME_UPLOAD_BYTES as DEFAULT_THEME_UPLOAD_BYTES,
)
from ...models.common import APIErrorResponse, ErrorEnvelope
from ..versions import strip_api_version
from .ingress import route_path


def _payload_too_large_response(message: str) -> JSONResponse:
    envelope = ErrorEnvelope(error=APIErrorResponse(code="http_error", message=message))
    return JSONResponse(envelope.model_dump(mode="json"), status_code=413)


class MultipartUploadLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = strip_api_version(route_path(scope)) if scope["type"] == "http" else ""
        if scope["type"] != "http" or scope.get("method") != "POST":
            return await self.app(scope, receive, send)

        is_backup_import = path.startswith("/api/server/") and path.endswith(
            "/backups/import"
        )
        is_content_upload = path == "/api/content/upload"
        is_custom_download_upload = path == "/api/downloads/custom/upload"
        is_plugin_upload = path == "/api/plugins/upload"
        is_theme_upload = path == "/api/themes/upload"
        if not (
            is_backup_import
            or is_content_upload
            or is_custom_download_upload
            or is_plugin_upload
            or is_theme_upload
        ):
            return await self.app(scope, receive, send)

        context = scope["app"].state.app_context
        # Allow bounded multipart framing and small auxiliary form fields.
        if is_backup_import:
            limit = (
                int(context.settings.get("backups.max_archive_bytes", 1024**4)) + 65536
            )
            message = "Backup exceeds upload limit."
        elif is_plugin_upload:
            limit = (
                int(
                    context.settings.get(
                        "web.max_plugin_upload_bytes", DEFAULT_PLUGIN_UPLOAD_BYTES
                    )
                )
                + 65536
            )
            message = "Uploaded plugin file exceeds upload limit."
        elif is_theme_upload:
            limit = (
                int(
                    context.settings.get(
                        "web.max_theme_upload_bytes", DEFAULT_THEME_UPLOAD_BYTES
                    )
                )
                + 65536
            )
            message = "Uploaded theme file exceeds upload limit."
        else:
            limit = (
                int(
                    context.settings.get(
                        "web.max_content_upload_bytes", DEFAULT_CONTENT_UPLOAD_BYTES
                    )
                )
                + 65536
            )
            message = (
                "Uploaded custom install ZIP exceeds upload limit."
                if is_custom_download_upload
                else "Uploaded content file exceeds upload limit."
            )

        headers = dict(scope.get("headers", []))
        try:
            length = int(headers.get(b"content-length", b"0"))
        except ValueError:
            length = 0
        if length > limit:
            return await _payload_too_large_response(message)(scope, receive, send)
        received = 0
        exceeded = False
        response_sent = False

        async def bounded_receive():
            nonlocal received, exceeded
            message_event = await receive()
            if message_event["type"] == "http.request":
                received += len(message_event.get("body", b""))
                if received > limit:
                    exceeded = True
                    # Starlette closes all partial spool files for multipart errors.
                    raise MultiPartException(message)
            return message_event

        async def bounded_send(message_event):
            nonlocal response_sent
            if exceeded:
                if not response_sent and message_event["type"] == "http.response.start":
                    response_sent = True
                    await _payload_too_large_response(message)(scope, receive, send)
                return
            await send(message_event)

        try:
            await self.app(scope, bounded_receive, bounded_send)
        except MultiPartException:
            if exceeded:
                if not response_sent:
                    response_sent = True
                    await _payload_too_large_response(message)(scope, receive, send)
                return
            raise
