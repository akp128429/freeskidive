"""One adapter for every backend: bundled llama.cpp, Ollama and OpenAI-compatible APIs.

Standard library only. Streaming is always used so that STOP can interrupt a request.
"""
from __future__ import annotations

import http.client
import json
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit

try:
    import certifi
    _SSL = ssl.create_default_context(cafile=certifi.where())
except ImportError:  # pragma: no cover
    _SSL = ssl.create_default_context()


class LLMError(Exception):
    pass


class Cancelled(Exception):
    pass


LOOPBACK = ("127.0.0.1", "localhost", "::1")


class LLMClient:
    def __init__(self, base_url: str, model: str, api_key: str = "", vision: bool = False,
                 timeout: float = 300.0, cancel: threading.Event | None = None):
        if not base_url:
            raise LLMError("No API base URL is configured. Open Models and set one.")
        parts = urlsplit(base_url.rstrip("/"))
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise LLMError(f"Invalid base URL: {base_url}")
        if parts.scheme == "http" and api_key and parts.hostname not in LOOPBACK:
            raise LLMError("Refusing to send an API key over unencrypted http. Use https.")
        self.parts, self.model, self.api_key = parts, model, api_key
        self.vision, self.timeout = vision, timeout
        self.cancel = cancel or threading.Event()
        self._conn: http.client.HTTPConnection | None = None

    @property
    def is_local(self) -> bool:
        return self.parts.hostname in LOOPBACK

    def abort(self) -> None:
        conn = self._conn
        if conn and conn.sock:
            try:
                conn.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _request(self, method: str, path: str, body: dict | None):
        if self.parts.scheme == "https":
            conn = http.client.HTTPSConnection(self.parts.hostname, self.parts.port, timeout=self.timeout, context=_SSL)
        else:
            conn = http.client.HTTPConnection(self.parts.hostname, self.parts.port, timeout=self.timeout)
        self._conn = conn
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        # Base URL is an API prefix; preserve its path and normalize the join.
        api_path = self.parts.path.rstrip("/") + "/" + path.lstrip("/")
        conn.request(method, api_path or "/", json.dumps(body) if body is not None else None, headers)
        return conn, conn.getresponse()

    def list_models(self) -> list[str]:
        try:
            conn, resp = self._request("GET", "/models", None)
            data = resp.read(2_000_000)
            conn.close()
        except (OSError, http.client.HTTPException) as exc:
            raise LLMError(f"Cannot reach {self.parts.hostname}: {exc}") from exc
        if resp.status >= 400:
            raise LLMError(f"HTTP {resp.status}: {data[:300].decode('utf-8', 'replace')}")
        try:
            return [m.get("id", "") for m in json.loads(data).get("data", [])]
        except (ValueError, AttributeError) as exc:
            raise LLMError("The endpoint did not return an OpenAI-style model list.") from exc

    def complete(self, messages: list[dict], on_token=None, json_schema: dict | None = None,
                 max_tokens: int = 700, temperature: float = 0.1) -> str:
        body = {"model": self.model, "messages": messages, "stream": True,
                "temperature": temperature, "max_tokens": max_tokens}
        if json_schema:
            # llama.cpp enforces a schema; hosted APIs get the more widely supported json_object.
            body["response_format"] = ({"type": "json_schema", "json_schema": {"name": "action", "schema": json_schema}}
                                       if self.is_local else {"type": "json_object"})
        delay = 2.0
        for attempt in range(4):
            if self.cancel.is_set():
                raise Cancelled()
            try:
                return self._stream(body, on_token)
            except _Retry as exc:
                if "response_format" in body and exc.status == 400:
                    body.pop("response_format")
                    continue
                if attempt == 3:
                    raise LLMError(str(exc)) from exc
                if self.cancel.wait(delay):
                    raise Cancelled()
                delay *= 2
        raise LLMError("The model request failed after retries.")

    def _stream(self, body: dict, on_token) -> str:
        output: list[str] = []
        try:
            conn, resp = self._request("POST", "/chat/completions", body)
            if resp.status >= 400:
                detail = resp.read(2000).decode("utf-8", "replace")
                conn.close()
                if resp.status in (429, 500, 502, 503) or (resp.status == 400 and "response_format" in body):
                    raise _Retry(f"HTTP {resp.status}: {detail[:300]}", resp.status)
                raise LLMError(f"HTTP {resp.status}: {detail[:300]}")
            content_type = resp.getheader("Content-Type", "").lower()
            if "application/json" in content_type and "text/event-stream" not in content_type:
                # Some compatible gateways ignore stream=true and return a normal JSON completion.
                data = resp.read(2_000_000)
                try:
                    payload = json.loads(data)
                    if payload.get("error"):
                        raise LLMError(f"Provider error: {json.dumps(payload['error'])[:300]}")
                    content = payload["choices"][0]["message"].get("content", "")
                    if isinstance(content, list):
                        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
                    if content:
                        output.append(str(content))
                        if on_token:
                            on_token(str(content))
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    raise LLMError("The gateway returned neither a valid SSE stream nor an OpenAI-style chat completion.") from exc
            else:
                while True:
                    if self.cancel.is_set():
                        raise Cancelled()
                    line = resp.readline()
                    if not line:
                        break
                    line = line.strip()
                    if not line or line.startswith(b":") or not line.startswith(b"data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == b"[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except ValueError:
                        continue
                    if chunk.get("error"):
                        raise LLMError(f"Provider error: {json.dumps(chunk['error'])[:300]}")
                    for choice in chunk.get("choices", []):
                        delta = choice.get("delta") or {}
                        token = delta.get("content")
                        if token is None and choice.get("message"):
                            token = choice["message"].get("content")
                        if isinstance(token, list):
                            token = "".join(part.get("text", "") for part in token if isinstance(part, dict))
                        if token:
                            output.append(str(token))
                            if on_token:
                                on_token(str(token))
            conn.close()
        except (OSError, http.client.HTTPException) as exc:
            if self.cancel.is_set():
                raise Cancelled() from exc
            if output:
                raise LLMError(f"The response stream was interrupted: {exc}") from exc
            raise _Retry(f"Cannot reach {self.parts.hostname}: {exc}", 0) from exc
        finally:
            self._conn = None
        if self.cancel.is_set():
            raise Cancelled()
        text = "".join(output)
        if not text.strip():
            raise LLMError("The model returned an empty response.")
        return text


class _Retry(Exception):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def retry_sleep(seconds: float) -> None:  # kept separate for tests
    time.sleep(seconds)
