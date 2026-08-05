import urllib.error
import json

import pytest

from smartlab_xrd.qwen.client import QwenClient
from smartlab_xrd.qwen.contracts import ACTION_SCHEMA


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


def test_qwen_client_retries_when_first_json_breaks_action_contract(monkeypatch):
    responses = [
        {"choices": [{"message": {"content": '{"action":"click"}'}}]},
        {
            "choices": [
                {
                    "message": {
                        "content": '{"action":"complete","target":"goal","expected_effect":"done","confidence":0.99}'
                    }
                }
            ]
        },
    ]
    requests = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps(responses.pop(0)).encode()

    def fake_urlopen(request, timeout):
        requests.append(json.loads(request.data))
        return Response()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    result = QwenClient().complete(prompt="plan one action", schema=ACTION_SCHEMA)

    assert result["action"] == "complete"
    assert len(requests) == 2
    assert "target" in requests[1]["messages"][0]["content"][0]["text"]


def test_qwen_client_normalizes_safe_action_aliases(monkeypatch):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps({
                "choices": [{"message": {"content": '{"action":"填写","target":"Start","expected_effect":"filled","confidence":0.99}'}}]
            }).encode()

    monkeypatch.setattr("urllib.request.urlopen", lambda request, timeout: Response())

    result = QwenClient().complete(prompt="fill one field", schema=ACTION_SCHEMA)

    assert result["action"] == "type_text"
