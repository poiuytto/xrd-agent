import urllib.error
import json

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


def test_qwen_client_uses_qwen36_request_options(monkeypatch):
    requests = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps({"choices": [{"message": {"content": "{}"}}]}).encode()

    def fake_urlopen(request, timeout):
        requests.append((json.loads(request.data), timeout))
        return Response()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    QwenClient().complete(prompt="state", schema={"type": "object", "required": []})
    body, timeout = requests[0]
    assert body["model"] == "Qwen3.6-27B"
    assert body["max_tokens"] == 1024
    assert body["temperature"] == 0.7
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert timeout == 300.0
