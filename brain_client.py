"""App-side handle for the brain subprocess: starts it, routes messages, restarts after a crash."""
from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import config


def brain_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--brain"]
    return [sys.executable, str(Path(__file__).with_name("main.py")), "--brain"]


class BrainClient:
    def __init__(self, on_event, on_call):
        """on_event(msg) and on_call(name, args)->dict are invoked on background threads."""
        self.on_event, self.on_call = on_event, on_call
        self.proc: subprocess.Popen | None = None
        self.callbacks: dict[int, object] = {}
        self.ids = itertools.count(1)
        self.lock = threading.Lock()
        self.closing = False

    def start(self) -> None:
        log = open(config.data_dir() / "brain.log", "ab")
        self.proc = subprocess.Popen(brain_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log)
        log.close()
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def _write(self, message: dict) -> bool:
        with self.lock:
            try:
                self.proc.stdin.write((json.dumps(message) + "\n").encode())
                self.proc.stdin.flush()
                return True
            except (OSError, ValueError, AttributeError):
                return False

    def request(self, method: str, params: dict | None = None, callback=None) -> None:
        """callback(ok, result_or_error)"""
        if not self.proc or self.proc.poll() is not None:
            self.start()
        rid = next(self.ids)
        if callback:
            self.callbacks[rid] = callback
        if not self._write({"type": "request", "id": rid, "method": method, "params": params or {}}):
            self.callbacks.pop(rid, None)
            if callback:
                callback(False, "The brain process is not responding.")

    def _answer(self, cid: int, name: str, args: dict) -> None:
        try:
            value = self.on_call(name, args)
        except Exception as exc:
            value = {"ok": False, "error": str(exc), "message": str(exc), "approved": False}
        self._write({"type": "result", "cid": cid, "value": value})

    def _read(self, proc: subprocess.Popen) -> None:
        for line in iter(proc.stdout.readline, b""):
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            kind = msg.get("type")
            if kind == "call":
                threading.Thread(target=self._answer, args=(msg["cid"], msg["name"], msg.get("args") or {}),
                                 daemon=True).start()
            elif kind == "response":
                callback = self.callbacks.pop(msg.get("id"), None)
                if callback:
                    callback(msg.get("ok", False), msg.get("result") if msg.get("ok") else msg.get("error"))
            elif kind == "event":
                self.on_event(msg)
        if not self.closing:
            pending, self.callbacks = list(self.callbacks.values()), {}
            for callback in pending:
                callback(False, "The brain process stopped unexpectedly. It will restart on your next request.")
            self.on_event({"type": "event", "name": "crashed"})

    def close(self) -> None:
        self.closing = True
        if not self.proc or self.proc.poll() is not None:
            return
        self._write({"type": "request", "id": 0, "method": "shutdown"})
        try:
            self.proc.stdin.close()
            self.proc.wait(8)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.terminate()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                os.kill(self.proc.pid, 9)
