"""Standalone security, SSRF, URL, CSS, and AST discovery tests for marketplace."""

import pytest

from bedrock_server_manager.error import UserInputError
from bedrock_server_manager.marketplace.http import ValidatedResolver
from bedrock_server_manager.marketplace.security import (
    compare_versions,
    is_update_available,
    is_version_compatible,
    validate_github_repo,
    validate_remote_url,
)


def test_security_url_repo_and_version_helpers():
    assert validate_github_repo("DMedina559/bsm-plugins") == "DMedina559/bsm-plugins"
    assert (
        validate_github_repo("https://github.com/DMedina559/bsm-plugins.git")
        == "DMedina559/bsm-plugins"
    )
    with pytest.raises(UserInputError):
        validate_github_repo("http://github.com/owner/repo")
    with pytest.raises(UserInputError):
        validate_github_repo("https://user:pass@github.com/owner/repo")
    with pytest.raises(UserInputError):
        validate_github_repo("../etc/passwd")

    for bad_url in (
        "http://api.github.com/repos/a/b",
        "https://localhost/repos/a/b",
        "https://127.0.0.1/repos/a/b",
        "https://10.0.0.1/repos/a/b",
        "https://user:secret@api.github.com/repos/a/b",
        "https://evil.example.com/plugin.zip",
    ):
        with pytest.raises(UserInputError):
            validate_remote_url(bad_url, allowed_hosts={"api.github.com"})

    assert compare_versions("1.2.0", "1.2") == 0
    assert compare_versions("1.2.0", "1.3.0") == -1
    assert compare_versions("2.0.0", "1.9.9") == 1
    assert compare_versions("4.1.2.dev22", "4.1.2a1") == -1
    assert compare_versions("4.1.2.dev22", "4.1.2b1") == -1
    assert compare_versions("4.1.2a1", "4.1.2b1") == -1
    assert compare_versions("4.1.2b1", "4.1.2rc1") == -1
    assert compare_versions("4.1.2rc1", "4.1.2") == -1
    assert compare_versions("4.1.2", "4.1.2.post1") == -1
    assert compare_versions("1.2.0alpha1", "1.2.0a1") == 0
    assert compare_versions("1.2.0a1.dev1", "1.2.0a1") == -1
    assert compare_versions("1.2a1", "1.2.0a1") == 0
    assert compare_versions("1.2.post1", "1.2.1") == -1
    assert compare_versions("1.0-1", "1.0.1") == -1
    assert compare_versions("1!1.0", "2.0") == 1
    assert compare_versions("1.0.0+build1", "1.0.0+build2") == 0
    assert compare_versions("2026.04-hotfix1", "2026.04-hotfix2") == -1
    assert compare_versions("main", "1.0.0") is None
    assert is_version_compatible("4.2.0", "4.1.0") is True
    assert is_version_compatible("4.2.0", "99.0.0") is False
    assert is_update_available("1.0.0", "1.1.0") is True
    assert is_update_available("1.1.0", "1.1.0") is False
    assert (
        is_update_available("1.0.0", "1.0.0", installed_ref="v1", available_ref="v2")
        is True
    )


def test_local_ast_discovery_resolves_plugin_scope_and_module_constants(tmp_path):
    from bedrock_server_manager.marketplace.providers.local import (
        _extract_ast_plugin_metadata,
    )

    plugin_file = tmp_path / "scoped_sample.py"
    plugin_file.write_text(
        '''VERSION = "0.4.2"
AUTHOR = "Scope Tester"

from bedrock_server_manager import PluginBase, PluginScope


class ScopedSample(PluginBase):
    """Uses PluginScope enum and module constants."""

    version = VERSION
    author = AUTHOR
    permissions = [PluginScope.PATH_SERVERS, PluginScope.SERVERS_READ, "players:manage"]
''',
        encoding="utf-8",
    )
    meta = _extract_ast_plugin_metadata(plugin_file)
    assert meta["version"] == "0.4.2"
    assert meta["author"] == "Scope Tester"
    assert meta["permissions"] == ["path:servers", "servers:read", "players:manage"]


def test_hardened_security_ssrf_url_ref_version_and_css_helpers(monkeypatch):
    import socket

    from bedrock_server_manager.marketplace.models import (
        CatalogPluginEntry,
        extract_theme_palette_from_css,
    )
    from bedrock_server_manager.marketplace.security import (
        sanitize_external_url,
        validate_git_ref,
        validate_relative_repo_path,
    )

    # CGNAT / Alibaba metadata, IPv6-mapped IPv4, trailing-dot localhost are blocked.
    for blocked in (
        "https://100.100.100.200/latest/meta-data/",
        "https://100.64.0.1/catalog.json",
        "https://[::ffff:127.0.0.1]/catalog.json",
        "https://[::ffff:169.254.169.254]/catalog.json",
        "https://localhost./catalog.json",
        "https://printer.local./catalog.json",
    ):
        with pytest.raises(UserInputError):
            validate_remote_url(blocked)

    # Even with allow_insecure_local=True, cloud metadata IPv6 and DNS resolving to link-local are blocked.
    with pytest.raises(UserInputError):
        validate_remote_url("http://[fd00:ec2::254]/latest/", allow_insecure_local=True)

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))
        ],
    )
    with pytest.raises(UserInputError):
        validate_remote_url(
            "http://metadata.lan/catalog.json", allow_insecure_local=True
        )

    # External metadata URL sanitization strips javascript:/data:/file: XSS vectors.
    assert (
        sanitize_external_url("https://example.com/license")
        == "https://example.com/license"
    )
    assert sanitize_external_url("javascript:alert(1)") is None
    assert sanitize_external_url("data:text/html,<script>alert(1)</script>") is None
    assert sanitize_external_url("file:///etc/passwd") is None
    assert sanitize_external_url("https://user:pass@example.com") is None

    entry = CatalogPluginEntry(
        plugin_id="safe_test",
        name="Safe Test",
        version="1.0.0",
        artifact="safe_test.py",
        license_url="javascript:alert(1)",
        homepage="https://example.com",
        repository="data:text/plain,evil",
    )
    assert entry.license_url is None
    assert entry.homepage == "https://example.com"
    assert entry.repository is None

    # Git ref and relative path validation block traversal and query injection.
    assert validate_git_ref("feature/my-branch") == "feature/my-branch"
    assert validate_relative_repo_path("/plugins/sample.py") == "plugins/sample.py"
    for bad_ref in (
        "../main",
        "main?foo=bar",
        "main#frag",
        "v1..v2",
        "-bad",
        "bad.lock",
    ):
        with pytest.raises(UserInputError):
            validate_git_ref(bad_ref)
    for bad_path in ("../../secret.py", "a/../b.py", "a.py?ref=evil", "a.py#frag"):
        with pytest.raises(UserInputError):
            validate_relative_repo_path(bad_path)

    # Non-numeric branch names are incomparable; post releases sort after base release.
    assert compare_versions("main", "beta") is None
    assert is_update_available("main", "beta") is True
    assert compare_versions("1.0.0-alpha.1", "1.0.0") == -1
    assert compare_versions("1.0.0.post1", "1.0.0") == 1

    # CSS comment stripping prevents commented-out rules from polluting palette extraction.
    css_with_comment = (
        '/* :root[data-mode="dark"] { --bsm-page: #000000; --bsm-surface: #111111; } */\n'
        ':root[data-mode="dark"] { --bsm-page: #123456; --bsm-surface: #654321; }\n'
    )
    assert extract_theme_palette_from_css(css_with_comment) == {
        "dark": ["#123456", "#654321"]
    }


async def test_validated_resolver_blocks_rebinding_and_disallowed_hosts():
    """ValidatedResolver rejects restricted IPs and unapproved hosts at connection time."""

    class _FakeDelegate:
        def __init__(self, ips: list[str]) -> None:
            self._ips = ips

        async def resolve(self, host, port=0, family=0):
            return [
                {
                    "hostname": host,
                    "host": ip,
                    "port": port,
                    "family": family,
                    "proto": 0,
                    "flags": 0,
                }
                for ip in self._ips
            ]

        async def close(self) -> None:
            pass

    # Rebound to loopback -> rejected in standard mode.
    rebound_resolver = ValidatedResolver(delegate=_FakeDelegate(["127.0.0.1"]))
    with pytest.raises(UserInputError):
        await rebound_resolver.resolve("evil.example.com", 443)

    # Cloud metadata IP -> rejected even when allow_insecure_local=True.
    metadata_resolver = ValidatedResolver(
        allow_insecure_local=True, delegate=_FakeDelegate(["169.254.169.254"])
    )
    with pytest.raises(UserInputError):
        await metadata_resolver.resolve("metadata.local", 80)

    # Disallowed hostname -> rejected before connecting.
    host_restricted = ValidatedResolver(
        allowed_hosts={"api.github.com"},
        delegate=_FakeDelegate(["93.184.216.34"]),
    )
    with pytest.raises(UserInputError):
        await host_restricted.resolve("evil.example.com", 443)

    # Allowed host resolving to public IP -> permitted.
    resolved = await host_restricted.resolve("api.github.com", 443)
    assert len(resolved) == 1
    assert resolved[0]["host"] == "93.184.216.34"
