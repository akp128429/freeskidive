#!/usr/bin/env python3
"""End-to-end brain test with a REAL model. No mocks.

Usage: smoke_test.py --model path/to/model.gguf -- <command that starts the brain>
Packaged app:  smoke_test.py --model m.gguf -- dist/Freefall.app/Contents/MacOS/Freefall --brain
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

PROMPT = "Calculate 25 multiplied by 16 and explain the result."


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = [c for c in args.command if c != "--"]
    env = {**os.environ, "FREEFALL_HOME": tempfile.mkdtemp()}
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
    watchdog = threading.Timer(600, proc.kill)
    watchdog.start()

    def send(obj):
        proc.stdin.write((json.dumps(obj) + "\n").encode())
        proc.stdin.flush()

    def until(predicate):
        for line in iter(proc.stdout.readline, b""):
            msg = json.loads(line)
            if predicate(msg):
                return msg
        raise SystemExit("FAIL: the brain closed the connection")

    try:
        until(lambda m: m.get("name") == "ready")
        send({"type": "request", "id": 1, "method": "ping"})
        ping = until(lambda m: m.get("id") == 1)
        assert ping["ok"] and ping["result"]["status"] == "ok", ping
        assert ping["result"]["llama"], "FAIL: llama-server is not bundled"
        print("PASS handshake", ping["result"])

        started = time.time()
        send({"type": "request", "id": 2, "method": "run", "params": {
            "text": PROMPT, "mode": "auto", "provider": {"kind": "local", "model": os.path.abspath(args.model)}}})
        reply = until(lambda m: m.get("type") == "response" and m.get("id") == 2)
        assert reply["ok"], f"FAIL: {reply['error']}"
        answer = reply["result"]["answer"]
        print(f"Answer ({time.time() - started:.1f}s): {answer}")
        assert "400" in answer.replace(",", ""), "FAIL: expected 400 in the answer"
        print("PASS real inference returned 400")

        send({"type": "request", "id": 3, "method": "conversations.messages",
              "params": {"id": reply["result"]["conversation_id"]}})
        history = until(lambda m: m.get("id") == 3)
        assert [m["role"] for m in history["result"]] == ["user", "assistant"], history
        print("PASS history persisted")

        send({"type": "request", "id": 4, "method": "shutdown"})
        until(lambda m: m.get("id") == 4)
        assert proc.wait(30) == 0, f"FAIL: exit code {proc.returncode}"
        print("PASS clean shutdown")
        return 0
    finally:
        watchdog.cancel()
        if proc.poll() is None:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
