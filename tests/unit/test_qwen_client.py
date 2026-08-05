import urllib.error

import pytest

from smartlab_xrd.qwen.client import QwenClient


def test_qwen_connection_error_explains_how_to_recover(monkeypatch):
    def refused(*args, **kwargs):
        raise urllib.error.URLError(ConnectionRefusedError(10061, "connection refused"))

    monkeypatch.setattr("urllib.request.urlopen", refused)
    with pytest.raises(RuntimeError, match="Qwen endpoint unavailable"):
        QwenClient("http://127.0.0.1:8000/v1/chat/completions").complete(
            prompt="state", schema={"type": "object", "required": []}
        )
