import json
import threading

import pytest

from brain import Brain
from llm_client import LLMClient, LLMError


class JsonResponse:
    status = 200

    def __init__(self, payload):
        self.payload = json.dumps(payload).encode()

    def getheader(self, name, default=""):
        return "application/json"

    def read(self, limit=-1):
        return self.payload[:limit]


class FakeConnection:
    def __init__(self, response):
        self.response = response
        self.closed = False

    def close(self):
        self.closed = True


def test_openai_compatible_json_non_stream_response(monkeypatch):
    client = LLMClient("https://gateway.example/v1/", "test-model", "secret")
    response = JsonResponse({"choices": [{"message": {"content": "ready"}}]})
    connection = FakeConnection(response)
    monkeypatch.setattr(client, "_request", lambda *args: (connection, response))
    assert client._stream({"model": "test-model", "messages": [], "stream": True}, None) == "ready"
    assert connection.closed


def test_gateway_base_path_is_joined_without_double_slash(monkeypatch):
    import llm_client

    captured = {}
    class StubHTTP:
        def __init__(self, *args, **kwargs):
            pass
        def request(self, method, path, body, headers):
            captured.update(method=method, path=path, headers=headers)
        def getresponse(self):
            return JsonResponse({"data": []})

    monkeypatch.setattr(llm_client.http.client, "HTTPSConnection", StubHTTP)
    client = LLMClient("https://gateway.example/custom/v1/", "m", "key")
    client._request("GET", "/models", None)
    assert captured["path"] == "/custom/v1/models"
    assert captured["headers"]["Authorization"] == "Bearer key"


def test_provider_test_still_checks_chat_if_models_catalog_missing(monkeypatch):
    class FakeClient:
        model = "gateway/model"
        def list_models(self):
            raise LLMError("HTTP 404: no /models endpoint")
        def complete(self, *args, **kwargs):
            return "ready"

    brain = Brain.__new__(Brain)
    monkeypatch.setattr(brain, "_client", lambda provider: (FakeClient(), "Custom gateway"))
    result = brain.test_provider({"kind": "custom"})
    assert result["reply"] == "ready"
    assert result["model_listed"] is None
    assert "404" in result["catalog_note"]


def test_test_all_skips_bundled_local_and_reports_missing_keys(monkeypatch):
    brain = Brain.__new__(Brain)
    calls = []
    def fake_test(provider):
        calls.append(provider["kind"])
        return {"label": provider["kind"], "reply": "ready", "model_listed": True}
    monkeypatch.setattr(brain, "test_provider", fake_test)
    result = brain.test_providers([
        {"kind": "local"},
        {"kind": "gemini", "_missing_key": True},
        {"kind": "custom"},
    ])
    assert calls == ["custom"]
    assert [item["status"] for item in result] == ["failed", "ok"]
