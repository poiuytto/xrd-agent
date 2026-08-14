import urllib.error
import json

import pytest

from smartlab_xrd.qwen.client import QwenClient
from smartlab_xrd.qwen.contracts import ACTION_SCHEMA, normalize_contract_payload, validate_contract


def test_qwen_connection_error_explains_how_to_recover(monkeypatch):
    errors = []

    def refused(*args, **kwargs):
        raise urllib.error.URLError(ConnectionRefusedError(10061, "connection refused"))

    monkeypatch.setattr("urllib.request.urlopen", refused)
    with pytest.raises(RuntimeError, match="Qwen endpoint unavailable"):
        QwenClient("http://127.0.0.1:8000/v1/chat/completions", on_error=errors.append).complete(
            prompt="state", schema={"type": "object", "required": []}, context={"agent": "TestAgent"}
        )
    assert errors[0]["context"] == {"agent": "TestAgent"}
    assert "endpoint unavailable" in errors[0]["error"]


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

    starts, retries, completes = [], [], []
    result = QwenClient(
        on_start=starts.append,
        on_retry=retries.append,
        on_complete=completes.append,
    ).complete(prompt="plan one action", schema=ACTION_SCHEMA, context={"agent": "UIPlannerAgent"})

    assert result["action"] == "complete"
    assert len(requests) == 2
    assert "target" in requests[1]["messages"][0]["content"][0]["text"]
    assert [item["attempt"] for item in starts] == [1, 2]
    assert retries[0]["next_attempt"] == 2
    assert completes[0]["context"] == {"agent": "UIPlannerAgent"}


def test_qwen_client_retries_a_connection_reset(monkeypatch):
    calls = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps({"choices": [{"message": {"content": "{}"}}]}).encode()

    def fake_urlopen(request, timeout):
        calls.append(timeout)
        if len(calls) == 1:
            raise ConnectionResetError(10054, "connection reset by peer")
        return Response()

    retries = []
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    result = QwenClient(on_retry=retries.append).complete(prompt="state", schema={"type": "object", "required": []})

    assert result == {}
    assert len(calls) == 2
    assert "connection reset" in retries[0]["error"]


def test_qwen_client_rejects_punctuation_inside_hotkey_keys(monkeypatch):
    responses = [
        {
            "choices": [{
                "message": {
                    "content": '{"action":"hotkey","target":"window_switcher","keys":["win",","] ,"expected_effect":"switch window","confidence":0.95}'
                }
            }]
        },
        {
            "choices": [{
                "message": {
                    "content": '{"action":"hotkey","target":"window_switcher","keys":["win","tab"],"expected_effect":"switch window","confidence":0.95}'
                }
            }]
        },
    ]

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps(responses.pop(0)).encode()

    monkeypatch.setattr("urllib.request.urlopen", lambda request, timeout: Response())
    result = QwenClient().complete(prompt="switch window", schema=ACTION_SCHEMA)

    assert result["keys"] == ["win", "tab"]


def test_qwen_client_reports_contract_error_after_retry(monkeypatch):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps({"choices": [{"message": {"content": '{"action":"click"}'}}]}).encode()

    errors = []
    monkeypatch.setattr("urllib.request.urlopen", lambda request, timeout: Response())
    with pytest.raises(Exception, match="failed contract after retry"):
        QwenClient(on_error=errors.append).complete(
            prompt="plan", schema=ACTION_SCHEMA, context={"agent": "UIPlannerAgent"}
        )
    assert len(errors) == 1
    assert errors[0]["context"] == {"agent": "UIPlannerAgent"}


def test_qwen_client_normalizes_safe_action_aliases(monkeypatch):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps({
                "choices": [{"message": {"content": '{"action":"填写","target":"Start","text":"5","expected_effect":"filled","confidence":0.99}'}}]
            }).encode()

    monkeypatch.setattr("urllib.request.urlopen", lambda request, timeout: Response())

    result = QwenClient().complete(prompt="fill one field", schema=ACTION_SCHEMA)

    assert result["action"] == "type_text"


def test_qwen_client_can_send_before_and_after_images(monkeypatch, tmp_path):
    (tmp_path / "before.png").write_bytes(b"before")
    (tmp_path / "after.png").write_bytes(b"after")

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps({"choices": [{"message": {"content": '{"ok":true}'}}]}).encode()

    requests = []
    starts = []
    monkeypatch.setattr("urllib.request.urlopen", lambda request, timeout: (requests.append(json.loads(request.data)) or Response()))
    QwenClient(on_start=starts.append).complete(
        prompt="compare",
        images=[tmp_path / "before.png", tmp_path / "after.png"],
        schema={"type": "object", "required": ["ok"], "properties": {"ok": {"type": "boolean"}}},
    )
    assert len(requests[0]["messages"][0]["content"]) == 3
    assert starts[0]["image"] is None
    assert starts[0]["images"] == [str(tmp_path / "before.png"), str(tmp_path / "after.png")]


def test_qwen_contract_rejects_points_without_explicit_coordinate_space():
    result = normalize_contract_payload({"point": {"x": 0.2, "y": 0.4}}, ACTION_SCHEMA)
    assert "space" not in result["point"]
    with pytest.raises(Exception, match="frame_norm"):
        validate_contract({**result, "action": "click", "target": "Run", "expected_effect": "clicked", "confidence": 0.99}, ACTION_SCHEMA)

    pixel_like = normalize_contract_payload({"point": {"x": 200, "y": 400}}, ACTION_SCHEMA)
    assert "space" not in pixel_like["point"]
