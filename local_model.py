"""Manage the bundled llama.cpp server and user-initiated model downloads."""
from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import config
from llm_client import _SSL, Cancelled, LLMError


def server_binary() -> Path | None:
    for candidate in (os.environ.get("FREEFALL_LLAMA_SERVER"), config.resource_path("bin", "llama-server"),
                      shutil.which("llama-server")):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


def model_path(model_id: str) -> Path:
    if model_id in config.MODEL_CATALOG:
        return config.models_dir() / config.MODEL_CATALOG[model_id]["file"]
    custom = Path(model_id).expanduser()
    if custom.suffix == ".gguf":
        return custom
    raise LLMError(f"Unknown local model: {model_id}")


def catalog_status() -> list[dict]:
    return [{"id": k, "installed": model_path(k).is_file(), **v} for k, v in config.MODEL_CATALOG.items()]


class LocalServer:
    """Holds at most one loaded model, which matters on an 8 GB machine."""

    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.loaded: Path | None = None
        self.url = ""
        self.key = ""
        self._lock = threading.Lock()

    def ensure(self, model_id: str, cancel: threading.Event, status=lambda s: None) -> tuple[str, str]:
        with self._lock:
            path = model_path(model_id)
            if self.proc and self.proc.poll() is None and self.loaded == path:
                return self.url, self.key
            self.stop()
            binary = server_binary()
            if not binary:
                raise LLMError("The bundled llama-server binary is missing from this build.")
            if not path.is_file():
                raise LLMError("The local model is not downloaded yet. Open Models and click Download, "
                               "or choose a remote provider.")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            self.key = secrets.token_hex(16)
            threads = max(1, min(4, (os.cpu_count() or 4) // 2))
            log = open(config.data_dir() / "llama-server.log", "wb")
            status(f"Loading {path.name}…")
            self.proc = subprocess.Popen(
                [str(binary), "-m", str(path), "--host", "127.0.0.1", "--port", str(port), "-c", "4096",
                 "-t", str(threads), "--parallel", "1"],
                stdout=log, stderr=log, stdin=subprocess.DEVNULL, env={**os.environ, "LLAMA_API_KEY": self.key})
            log.close()
            deadline = time.time() + 180
            while time.time() < deadline:
                if cancel.is_set():
                    self.stop()
                    raise Cancelled()
                if self.proc.poll() is not None:
                    raise LLMError("The local model server exited during startup. See llama-server.log.")
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as resp:
                        if resp.status == 200:
                            self.url, self.loaded = f"http://127.0.0.1:{port}/v1", path
                            return self.url, self.key
                except (urllib.error.URLError, OSError):
                    pass
                time.sleep(0.3)
            self.stop()
            raise LLMError("Timed out while loading the local model.")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        self.proc, self.loaded = None, None


def download(model_id: str, progress, cancel: threading.Event) -> Path:
    """Download a catalog model and verify it against the SHA-256 published by Hugging Face."""
    info = config.MODEL_CATALOG[model_id]
    target = model_path(model_id)
    partial = target.with_suffix(".part")
    needed = info["download_gb"] * 1.2e9
    if shutil.disk_usage(config.models_dir()).free < needed:
        raise LLMError(f"Not enough free disk space (about {needed / 1e9:.1f} GB needed).")

    expected: list[str] = []

    class Capture(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            etag = (headers.get("X-Linked-Etag") or "").strip('"')
            if len(etag) == 64:
                expected.append(etag)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    opener = urllib.request.build_opener(Capture(), urllib.request.HTTPSHandler(context=_SSL))
    digest = hashlib.sha256()
    try:
        with opener.open(info["url"], timeout=60) as resp, open(partial, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done, last = 0, 0.0
            while chunk := resp.read(1 << 20):
                if cancel.is_set():
                    raise Cancelled()
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if time.time() - last > 0.5:
                    progress(done, total)
                    last = time.time()
        if total and done != total:
            raise LLMError("The download was incomplete. Please try again.")
        if expected and digest.hexdigest() != expected[0]:
            raise LLMError("Checksum mismatch: the downloaded model was rejected.")
        partial.replace(target)
        progress(done, total or done)
        return target
    except (urllib.error.URLError, OSError) as exc:
        raise LLMError(f"Download failed: {exc}") from exc
    finally:
        partial.unlink(missing_ok=True)
