"""Manage the bundled llama.cpp server and user-initiated model downloads."""
from __future__ import annotations

import hashlib
import os
import platform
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


def system_ram_gb() -> float:
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / (1024 ** 3)
    except (ValueError, OSError, AttributeError):
        return 0.0


def hardware_status(model_id: str) -> dict:
    info = config.MODEL_CATALOG[model_id]
    ram = system_ram_gb()
    machine = platform.machine().lower()
    minimum = float(info.get("min_ram_gb", info.get("ram_gb", 0)))
    reasons = []
    if minimum and not ram:
        reasons.append("Could not detect installed RAM; refusing to mark this large model as runnable.")
    elif minimum and ram < minimum:
        reasons.append(f"Needs about {minimum:.0f} GB RAM; this Mac has {ram:.1f} GB.")
    if info.get("requires_llama_arch") and not server_binary():
        reasons.append("A compatible llama.cpp server is not installed.")
    if machine not in ("x86_64", "amd64", "arm64", "aarch64"):
        reasons.append(f"Unsupported CPU architecture: {machine}.")
    return {"compatible": not reasons, "ram_gb_detected": round(ram, 1),
            "architecture": machine, "reasons": reasons}


def catalog_status() -> list[dict]:
    items = []
    for key, info in config.MODEL_CATALOG.items():
        item = {"id": key, "installed": model_path(key).is_file(), **info}
        if "min_ram_gb" in info:
            item["hardware"] = hardware_status(key)
            item["installed"] = all((config.models_dir() / f["file"]).is_file() for f in info.get("files", []))
        items.append(item)
    return items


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
            info = config.MODEL_CATALOG.get(model_id, {})
            if info.get("min_ram_gb"):
                status_info = hardware_status(model_id)
                if not status_info["compatible"]:
                    raise LLMError("Muse Glimmer 1.5 is downloaded only on request, but cannot run on this Mac: "
                                   + " ".join(status_info["reasons"]))
                mmproj = config.models_dir() / info["files"][1]["file"]
                if not mmproj.is_file():
                    raise LLMError("Muse Glimmer vision projector is missing. Re-download the model package.")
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
            args = [str(binary), "-m", str(path), "--host", "127.0.0.1", "--port", str(port),
                    "-c", "2048" if info.get("min_ram_gb") else "4096",
                    "-t", str(threads), "--parallel", "1"]
            if info.get("min_ram_gb"):
                args.extend(["--mmproj", str(config.models_dir() / info["files"][1]["file"]), "--jinja"])
            self.proc = subprocess.Popen(
                args,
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


def _download_one(url: str, target: Path, progress, cancel: threading.Event,
                   base_done: int = 0, overall_total: int = 0) -> int:
    partial = target.with_suffix(target.suffix + ".part")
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
        with opener.open(url, timeout=60) as resp, open(partial, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done, last = 0, 0.0
            while chunk := resp.read(1 << 20):
                if cancel.is_set():
                    raise Cancelled()
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if time.time() - last > 0.5:
                    progress(base_done + done, overall_total or base_done + total)
                    last = time.time()
        if total and done != total:
            raise LLMError(f"Incomplete download for {target.name}.")
        if expected and digest.hexdigest() != expected[0]:
            raise LLMError(f"Checksum mismatch for {target.name}; file rejected.")
        partial.replace(target)
        return done
    finally:
        partial.unlink(missing_ok=True)


def delete_model(model_id: str) -> None:
    info = config.MODEL_CATALOG[model_id]
    for item in info.get("files", [{"file": info["file"]}]):
        path = config.models_dir() / item["file"]
        path.unlink(missing_ok=True)
        path.with_suffix(path.suffix + ".part").unlink(missing_ok=True)


def download(model_id: str, progress, cancel: threading.Event) -> Path:
    """Download one model or all files in a multi-file model package."""
    info = config.MODEL_CATALOG[model_id]
    target = model_path(model_id)
    files = info.get("files")
    needed = info["download_gb"] * 1.2e9
    if shutil.disk_usage(config.models_dir()).free < needed:
        raise LLMError(f"Not enough free disk space (about {needed / 1e9:.1f} GB needed).")
    if files:
        downloaded = 0
        # Download the main weights first, then the vision projector. The user explicitly
        # starts this action from Models; no model is loaded automatically.
        for item in files:
            if cancel.is_set():
                raise Cancelled()
            path = config.models_dir() / item["file"]
            if path.is_file():
                downloaded += path.stat().st_size
                continue
            downloaded += _download_one(item["url"], path, progress, cancel, downloaded, int(needed / 1.2))
        progress(int(needed / 1.2), int(needed / 1.2))
        return target
    return target if target.is_file() else _download_one(info["url"], target, progress, cancel)
