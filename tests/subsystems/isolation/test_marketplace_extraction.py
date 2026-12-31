"""Drag-and-drop extraction test for MarketplaceService with custom artifact handlers."""

from __future__ import annotations

from pathlib import Path

from .harness import run_vendored

MARKETPLACE_FILES = (
    "foundation/errors.py",
    "foundation/progress.py",
    "foundation/concurrency.py",
    "foundation/io.py",
    "foundation/logging.py",
    "error.py",
    "filesystem/operations.py",
    "credentials/storage.py",
    "processes/spec.py",
    "processes/process.py",
    "processes/base.py",
    "marketplace/models.py",
    "marketplace/security.py",
    "marketplace/http.py",
    "marketplace/credentials.py",
    "marketplace/protocols.py",
    "marketplace/catalog.py",
    "marketplace/helpers.py",
    "marketplace/providers/base.py",
    "marketplace/providers/http_catalog.py",
    "marketplace/service.py",
)


def test_marketplace_custom_artifact_handler_runs_without_bsm(tmp_path: Path) -> None:
    run_vendored(
        tmp_path,
        files=MARKETPLACE_FILES,
        script="""
        import asyncio
        from pathlib import Path
        from types import SimpleNamespace

        from vendored_app.error import UserInputError
        from vendored_app.marketplace.service import MarketplaceService

        class _TemplateHandler:
            def __init__(self) -> None:
                self.installed: dict[str, str] = {}

            def validate_id(self, item_id: str) -> str:
                if not item_id.startswith("tpl_"):
                    raise UserInputError("Template IDs must start with 'tpl_'")
                return item_id

            async def install(self, *, host, artifact_path: Path, filename: str, overwrite: bool, max_bytes: int):
                content = artifact_path.read_text(encoding="utf-8")
                self.installed[filename] = content
                return {"filename": filename, "size": len(content)}

            async def list_installed(self, host):
                return dict(self.installed)

        class _MemoryCredStore:
            def __init__(self) -> None:
                self.tokens: dict[str, str] = {}

            def load_token(self, config_dir: str, source_id: str):
                return self.tokens.get(source_id)

            def save_token(self, config_dir: str, source_id: str, token: str):
                self.tokens[source_id] = token

            def delete_token(self, config_dir: str, source_id: str):
                self.tokens.pop(source_id, None)

        async def main() -> None:
            host = SimpleNamespace(storage=None, settings={}, plugin_manager=None, plugin_service=None)
            svc = MarketplaceService(
                host,
                providers={},
                app_version="2.0.0-custom",
                credential_store=_MemoryCredStore(),
            )
            handler = _TemplateHandler()
            svc.register_handler("template", handler)
            assert "template" in svc.registered_kinds
            assert svc.validate_item_id("template", "tpl_starter") == "tpl_starter"

            try:
                svc.validate_item_id("template", "invalid_name")
            except UserInputError:
                pass
            else:
                raise AssertionError("Expected custom validate_id rejection")

            staged = TMP_DIR / "starter.tpl"
            staged.write_text("hello template", encoding="utf-8")
            result = await svc.install_artifact(
                "template",
                item_id="tpl_starter",
                artifact_path=staged,
                filename="starter.tpl",
            )
            assert result == {"filename": "starter.tpl", "size": 14}
            assert await svc.list_installed_for_kind("template") == {"starter.tpl": "hello template"}

            # Parse and validate a remote-style catalog manifest containing custom kinds.
            catalog_items = svc.parse_catalog_manifest(
                {"templates": [{"id": "tpl_modern", "name": "Modern Template", "version": "1.0.0"}]},
                extra_sections=(("templates", "template"),),
            )
            assert len(catalog_items) == 1
            assert catalog_items[0]["id"] == "tpl_modern"
            assert catalog_items[0]["kind"] == "template"

        asyncio.run(main())
        """,
    )
