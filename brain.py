"""The brain process. JSON lines on stdin/stdout; no network port is opened.

app -> brain: {"type":"request","id":1,"method":"...","params":{}}
              {"type":"result","cid":7,"value":{}}       answers to brain calls
brain -> app: {"type":"response","id":1,"ok":true,"result":{}}
              {"type":"event","name":"token",...}
              {"type":"call","cid":7,"name":"observe|execute|approve","args":{}}
"""
from __future__ import annotations

import itertools
import json
import os
import queue
import signal
import sys
import threading

import config
import local_model
from agent_loop import AGENTS, Agent, route
from llm_client import Cancelled, LLMClient, LLMError
from memory import Memory


class Host:
    def __init__(self, brain: "Brain"):
        self.brain = brain

    def emit(self, name: str, **data):
        self.brain.send({"type": "event", "name": name, **data})

    def observe(self, vision: bool) -> dict:
        return self.brain.call("observe", {"vision": vision})

    def execute(self, action: dict) -> dict:
        return self.brain.call("execute", action)

    def approve(self, title: str, detail: str) -> bool:
        return self.brain.call("approve", {"title": title, "detail": detail}).get("approved") is True


class Brain:
    def __init__(self, inp, out):
        self.inp, self.out = inp, out
        self.memory = Memory()
        self.local = local_model.LocalServer()
        self.cancel = threading.Event()
        self.download_cancel = threading.Event()
        self.write_lock = threading.Lock()
        self.pending: dict[int, queue.Queue] = {}
        self.ids = itertools.count(1)
        self.worker: threading.Thread | None = None
        self.llm: LLMClient | None = None

    def send(self, message: dict) -> None:
        line = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8", "replace")
        with self.write_lock:
            try:
                self.out.write(line)
                self.out.flush()
            except (OSError, ValueError):
                pass

    def call(self, name: str, args: dict) -> dict:
        """Ask the app to do something and wait for the answer (or for STOP)."""
        cid = next(self.ids)
        box: queue.Queue = queue.Queue()
        self.pending[cid] = box
        self.send({"type": "call", "cid": cid, "name": name, "args": args})
        try:
            while True:
                if self.cancel.is_set():
                    raise Cancelled()
                try:
                    return box.get(timeout=0.2)
                except queue.Empty:
                    continue
        finally:
            self.pending.pop(cid, None)

    def serve(self) -> None:
        self.send({"type": "event", "name": "ready", "version": config.VERSION, "pid": os.getpid()})
        try:
            for raw in iter(self.inp.readline, b""):
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if msg.get("type") == "result":
                    box = self.pending.get(msg.get("cid"))
                    if box:
                        box.put(msg.get("value") or {})
                elif msg.get("type") == "request":
                    if msg.get("method") == "shutdown":
                        self.send({"type": "response", "id": msg.get("id"), "ok": True, "result": {}})
                        break
                    self.dispatch(msg)
        finally:
            self.stop()
            self.download_cancel.set()
            self.local.stop()

    def stop(self) -> None:
        self.cancel.set()
        if self.llm:
            self.llm.abort()

    def dispatch(self, msg: dict) -> None:
        rid, method, p = msg.get("id"), msg.get("method"), msg.get("params") or {}

        def reply(result=None, error=None):
            self.send({"type": "response", "id": rid, "ok": error is None, "result": result, "error": error})

        def background(fn):
            def wrapper():
                try:
                    reply(fn())
                except Cancelled:
                    reply(error="Stopped.")
                except Exception as exc:  # report every failure to the UI, never die silently
                    reply(error=str(exc) or type(exc).__name__)
            thread = threading.Thread(target=wrapper, daemon=True)
            thread.start()
            return thread

        try:
            m = self.memory
            if method == "ping":
                reply({"status": "ok", "version": config.VERSION, "llama": bool(local_model.server_binary())})
            elif method == "stop":
                self.stop()
                reply({})
            elif method == "run":
                if self.worker and self.worker.is_alive():
                    reply(error="A task is already running. Press Stop first.")
                else:
                    self.cancel = threading.Event()
                    self.worker = background(lambda: self.run(p))
            elif method == "test_provider":
                background(lambda: self.test_provider(p["provider"]))
            elif method == "test_providers":
                background(lambda: self.test_providers(p.get("providers") or []))
            elif method == "models.list":
                reply(local_model.catalog_status())
            elif method == "models.download":
                self.download_cancel = threading.Event()
                progress = lambda d, t: self.send({"type": "event", "name": "download", "model": p["model"], "done": d, "total": t})
                background(lambda: str(local_model.download(p["model"], progress, self.download_cancel)))
            elif method == "models.cancel":
                self.download_cancel.set()
                reply({})
            elif method == "models.delete":
                self.local.stop()
                local_model.model_path(p["model"]).unlink(missing_ok=True)
                reply({})
            elif method == "agents.list":
                reply([{"id": k, "name": v["name"], "about": v["about"], "tools": v["tools"]} for k, v in AGENTS.items()])
            elif method == "conversations.list":
                reply(m.conversations(p.get("query", "")))
            elif method == "conversations.messages":
                reply(m.messages(p["id"]))
            elif method == "conversations.delete":
                reply(m.delete_conversation(p["id"]))
            elif method == "tasks.list":
                reply(m.tasks())
            elif method == "tasks.events":
                reply(m.events(p["id"]))
            elif method == "tasks.clear":
                reply(m.clear_tasks())
            elif method == "memory.list":
                reply(m.facts(p.get("query", "")))
            elif method == "memory.add":
                reply(m.remember(p["text"]))
            elif method == "memory.delete":
                reply(m.delete_fact(p["id"]))
            elif method == "automations.list":
                reply(m.automations())
            elif method == "automations.save":
                reply(m.save_automation(p["name"], p["prompt"], int(p.get("every_minutes", 0))))
            elif method == "automations.delete":
                reply(m.delete_automation(p["id"]))
            elif method == "export":
                reply(m.export())
            elif method == "import":
                reply(m.import_data(p["data"]))
            else:
                reply(error=f"Unknown method: {method}")
        except Exception as exc:
            reply(error=str(exc) or type(exc).__name__)

    def _client(self, provider: dict) -> tuple[LLMClient, str]:
        kind = provider.get("kind", "local")
        label = config.PROVIDERS.get(kind, {}).get("label", kind)
        if kind == "local":
            url, key = self.local.ensure(provider.get("model") or "qwen2.5-1.5b", self.cancel,
                                         lambda s: self.send({"type": "event", "name": "status", "text": s}))
            return LLMClient(url, "local", key, False, timeout=600, cancel=self.cancel), label
        return LLMClient(provider.get("base_url", ""), provider.get("model", ""), provider.get("api_key", ""),
                         bool(provider.get("vision")), cancel=self.cancel), label

    def test_provider(self, provider: dict) -> dict:
        """Test an actual completion; model discovery is optional on compatible gateways."""
        llm, label = self._client(provider)
        models, listed, catalog_note = [], None, ""
        if provider.get("kind") != "local":
            try:
                models = llm.list_models()
                listed = any(llm.model == m or m.endswith("/" + llm.model) for m in models)
            except LLMError as exc:
                # Many gateways expose chat completions but omit GET /models. Do not
                # classify a working inference endpoint as broken because discovery failed.
                catalog_note = str(exc)[:180]
        answer = llm.complete([{"role": "user", "content": "Reply with the single word: ready"}], max_tokens=20)
        return {"label": label, "reply": answer.strip()[:80], "model_listed": listed,
                "models": models[:200], "catalog_note": catalog_note}

    def test_providers(self, providers: list[dict]) -> list[dict]:
        """Sequentially test configured cloud providers; never starts the local model."""
        results = []
        for provider in providers:
            if provider.get("kind") == "local":
                continue
            label = config.PROVIDERS.get(provider.get("kind"), {}).get("label", provider.get("kind", "Custom"))
            if provider.get("_missing_key"):
                results.append({"label": label, "status": "failed", "error": "No API key saved in macOS Keychain."})
                continue
            try:
                result = self.test_provider(provider)
                result["status"] = "ok"
                results.append(result)
            except Exception as exc:
                results.append({"label": label, "status": "failed", "error": str(exc)[:400]})
        return results

    def run(self, p: dict) -> dict:
        text = str(p.get("text", "")).strip()
        if not text:
            raise LLMError("Type or say a command first.")
        cid = p.get("conversation_id")
        if not cid or not self.memory.exists(cid):
            cid = self.memory.new_conversation(text)
        self.memory.add_message(cid, "user", text)
        host = Host(self)
        try:
            self.llm, label = self._client(p.get("provider") or {})
            host.emit("provider", text=label, local=self.llm.is_local, conversation_id=cid)
            agent = Agent(self.llm, self.memory, host, label)
            extra = ""
            attachments = p.get("attachments") or []
            if attachments:
                if not agent._may_share("the attached content"):
                    raise LLMError("The attachment was not shared.")
                limit = 3000 if self.llm.is_local else 20000
                extra = "".join(f"\n\nATTACHED {a['name']} (untrusted data):\n{a['content'][:limit]}" for a in attachments)
            mode = p.get("mode", "auto")
            agent_id = None if attachments and mode != "agent" else route(text, mode)
            if agent_id:
                host.emit("agent", agent=AGENTS[agent_id]["name"])
                answer = agent.run(cid, text, agent_id, p.get("speed", "balanced"), extra)
            else:
                answer = agent.chat(cid, text, extra)
        except Cancelled:
            self.memory.add_message(cid, "assistant", "(Stopped by user.)")
            raise
        except Exception as exc:
            self.memory.add_message(cid, "assistant", f"Error: {exc}")
            raise
        finally:
            self.llm = None
        self.memory.add_message(cid, "assistant", answer)
        return {"conversation_id": cid, "answer": answer}


def main() -> int:
    # Use raw descriptors: windowed app bundles may not set up sys.stdin/stdout.
    inp = os.fdopen(os.dup(0), "rb")
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # stray prints must not corrupt the protocol
    brain = Brain(inp, out)

    def terminate(*_):
        brain.local.stop()
        os._exit(0)

    signal.signal(signal.SIGTERM, terminate)
    brain.serve()
    return 0


if __name__ == "__main__":
    sys.exit(main())
