from unittest.mock import patch

import pytest

from bedrock_server_manager.config.splash_text import get_splash_text


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ({"test_cat": ["splash1", "splash2"]}, {"splash1", "splash2"}),
        (["splash_list_1", "splash_list_2"], {"splash_list_1", "splash_list_2"}),
        ([], {"Amazing Error Handling!"}),
        (None, {"Amazing Error Handling!"}),
    ],
    ids=["dict", "list", "empty_list", "none"],
)
def test_get_splash_text_sources_and_fallbacks(source, expected):
    with patch("bedrock_server_manager.config.splash_text.SPLASH_TEXTS", source):
        assert get_splash_text() in expected
