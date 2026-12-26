"""Unit tests for browser_origin proxy trust and host validation."""

from types import SimpleNamespace

import pytest
from starlette.datastructures import URL

from bedrock_server_manager.web.security.origin import browser_origin


def _conn(url: str, *, trusted_proxy: bool = False, forwarded_host: str | None = None):
    headers = {"x-forwarded-host": forwarded_host} if forwarded_host is not None else {}
    return SimpleNamespace(
        url=URL(url),
        headers=headers,
        scope={"bsm.trusted_proxy": trusted_proxy},
    )


@pytest.mark.parametrize(
    ("url", "trusted", "forwarded", "expected"),
    [
        ("http://127.0.0.1:11325/api", False, None, "http://127.0.0.1:11325"),
        ("ws://127.0.0.1:11325/ws", False, None, "http://127.0.0.1:11325"),
        ("wss://bsm.example/ws", False, None, "https://bsm.example"),
        (
            "https://internal/api",
            True,
            "public.example:8443",
            "https://public.example:8443",
        ),
        ("https://internal/api", True, "[::1]:8443", "https://[::1]:8443"),
        # Untrusted proxy must ignore X-Forwarded-Host
        (
            "http://internal:11325/api",
            False,
            "spoofed.example",
            "http://internal:11325",
        ),
        # Invalid forwarded hosts must be ignored even from trusted proxy
        ("https://internal/api", True, "bad host", "https://internal"),
        ("https://internal/api", True, "evil.example/path", "https://internal"),
        ("https://internal/api", True, "evil.example:0", "https://internal"),
        ("https://internal/api", True, "evil.example:70000", "https://internal"),
    ],
)
def test_browser_origin(url, trusted, forwarded, expected):
    assert (
        browser_origin(_conn(url, trusted_proxy=trusted, forwarded_host=forwarded))
        == expected
    )
