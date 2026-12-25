"""Local SQLite store: conversations, tasks, tool log, approvals, facts, automations."""
from __future__ import annotations

import json
import sqlite3
import threading
import time

import config

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS conversations(id INTEGER PRIMARY KEY, title TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,
  conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role TEXT NOT NULL, content TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY,
  conversation_id INTEGER REFERENCES conversations(id) ON DELETE CASCADE,
  goal TEXT NOT NULL, agent TEXT NOT NULL, provider TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, detail TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS facts(id INTEGER PRIMARY KEY, content TEXT NOT NULL UNIQUE, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS automations(id INTEGER PRIMARY KEY, name TEXT NOT NULL, prompt TEXT NOT NULL,
  every_minutes INTEGER NOT NULL DEFAULT 0);
"""


class Memory:
    def __init__(self, path: str | None = None):
        self.db = sqlite3.connect(path or str(config.data_dir() / "freefall.db"), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self.db.executescript(SCHEMA)

    def _run(self, sql: str, args=()) -> int:
        with self._lock, self.db:
            return self.db.execute(sql, args).lastrowid

    def _all(self, sql: str, args=()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    # conversations
    def new_conversation(self, title: str) -> int:
        return self._run("INSERT INTO conversations(title, created) VALUES(?, ?)", (title[:80] or "New chat", time.time()))

    def conversations(self, query: str = "") -> list[dict]:
        like = f"%{query}%"
        return self._all("SELECT * FROM conversations c WHERE c.title LIKE ? OR EXISTS(SELECT 1 FROM messages m "
                         "WHERE m.conversation_id = c.id AND m.content LIKE ?) ORDER BY id DESC LIMIT 200", (like, like))

    def messages(self, conversation_id: int) -> list[dict]:
        return self._all("SELECT role, content, created FROM messages WHERE conversation_id = ? ORDER BY id", (conversation_id,))

    def add_message(self, conversation_id: int, role: str, content: str) -> None:
        self._run("INSERT INTO messages(conversation_id, role, content, created) VALUES(?,?,?,?)",
                  (conversation_id, role, content, time.time()))

    def exists(self, conversation_id: int) -> bool:
        return bool(self._all("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)))

    def delete_conversation(self, conversation_id: int) -> None:
        self._run("DELETE FROM conversations WHERE id = ?", (conversation_id,))

    # tasks
    def new_task(self, conversation_id: int, goal: str, agent: str, provider: str) -> int:
        return self._run("INSERT INTO tasks(conversation_id, goal, agent, provider, status, created) VALUES(?,?,?,?,?,?)",
                         (conversation_id, goal, agent, provider, "running", time.time()))

    def set_status(self, task_id: int, status: str) -> None:
        self._run("UPDATE tasks SET status = ? WHERE id = ?", (status, task_id))

    def log(self, task_id: int, kind: str, detail) -> None:
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False)
        self._run("INSERT INTO events(task_id, kind, detail, created) VALUES(?,?,?,?)",
                  (task_id, kind, detail[:4000], time.time()))

    def tasks(self) -> list[dict]:
        return self._all("SELECT * FROM tasks ORDER BY id DESC LIMIT 200")

    def events(self, task_id: int) -> list[dict]:
        return self._all("SELECT kind, detail, created FROM events WHERE task_id = ? ORDER BY id", (task_id,))

    def clear_tasks(self) -> None:
        self._run("DELETE FROM tasks")

    # long-term facts
    def remember(self, content: str) -> None:
        if content.strip():
            self._run("INSERT OR IGNORE INTO facts(content, created) VALUES(?, ?)", (content.strip()[:1000], time.time()))

    def facts(self, query: str = "") -> list[dict]:
        return self._all("SELECT * FROM facts WHERE content LIKE ? ORDER BY id DESC LIMIT 200", (f"%{query}%",))

    def relevant_facts(self, text: str, limit: int = 5) -> list[str]:
        words = {w for w in text.lower().split() if len(w) > 3}
        rows = self.facts()
        rows.sort(key=lambda r: -len(words & set(r["content"].lower().split())))
        return [r["content"] for r in rows[:limit]]

    def delete_fact(self, fact_id: int) -> None:
        self._run("DELETE FROM facts WHERE id = ?", (fact_id,))

    # automations
    def automations(self) -> list[dict]:
        return self._all("SELECT * FROM automations ORDER BY id")

    def save_automation(self, name: str, prompt: str, every_minutes: int = 0) -> None:
        self._run("INSERT INTO automations(name, prompt, every_minutes) VALUES(?,?,?)", (name, prompt, max(0, every_minutes)))

    def delete_automation(self, automation_id: int) -> None:
        self._run("DELETE FROM automations WHERE id = ?", (automation_id,))

    # portability (never contains API keys; the database never sees them)
    def export(self) -> dict:
        return {"version": 1,
                "conversations": [{"title": c["title"], "messages": self.messages(c["id"])} for c in self.conversations()],
                "facts": [f["content"] for f in self.facts()],
                "automations": self.automations()}

    def import_data(self, data: dict) -> int:
        if data.get("version") != 1:
            raise ValueError("Unsupported export file.")
        for conv in data.get("conversations", []):
            cid = self.new_conversation(str(conv.get("title", "Imported")))
            for m in conv.get("messages", []):
                if m.get("role") in ("user", "assistant"):
                    self.add_message(cid, m["role"], str(m.get("content", "")))
        for fact in data.get("facts", []):
            self.remember(str(fact))
        for a in data.get("automations", []):
            # schedules are disabled on import so a file cannot make the Mac act on its own
            self.save_automation(str(a.get("name", "Imported")), str(a.get("prompt", "")), 0)
        return len(data.get("conversations", []))
