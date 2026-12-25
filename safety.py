"""Code-enforced risk rules. The model can raise a risk level but never lower it."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

RISKY_LABEL = re.compile(
    r"\b(send|delete|remove|erase|trash|discard|pay|buy|purchase|order|checkout|check out|subscribe|unsubscribe|"
    r"transfer|submit|confirm|post|publish|share|reply|install|uninstall|format|reset|shut ?down|restart|"
    r"log ?out|sign ?out|empty|move to bin|don.t save|allow|authorize)\b", re.I)

SHELL_APPS = ("terminal", "iterm", "script editor", "warp", "kitty", "alacritty", "hyper")
MESSAGING_APPS = ("mail", "messages", "slack", "discord", "whatsapp", "telegram", "signal", "teams", "outlook", "spark")
SIDE_EFFECTS = {"click", "double_click", "right_click", "type", "hotkey", "open_url", "write_file", "move_file",
                "trash_file", "run_command", "fetch_url", "web_search", "open_app", "remember"}

_ALIASES = {"command": "cmd", "meta": "cmd", "super": "cmd", "control": "ctrl", "option": "alt", "opt": "alt",
            "enter": "return", "backspace": "delete", "esc": "escape"}


def normalize_keys(keys) -> list[str]:
    if isinstance(keys, str):
        keys = keys.split("+")
    return [_ALIASES.get(str(k).strip().lower(), str(k).strip().lower()) for k in (keys or []) if str(k).strip()]


def element_at(elements: list[dict], x, y) -> list[dict]:
    hits = [e for e in elements if e["x"] <= x <= e["x"] + e["w"] and e["y"] <= y <= e["y"] + e["h"]]
    return sorted(hits, key=lambda e: e["w"] * e["h"])[:3]


def assess(action: dict, front_app: str = "", targets: list[dict] | None = None, tainted: bool = False,
           file_exists: bool = False) -> tuple[bool, str]:
    """Return (needs_approval, human readable reason)."""
    kind = action.get("action", "")
    app = (front_app or "").lower()
    in_shell = any(a == app or a in app for a in SHELL_APPS)
    in_messaging = any(app == a or app.endswith(" " + a) for a in MESSAGING_APPS)

    if str(action.get("risk_level", "")).lower() == "high":
        return True, "The model marked this action as high risk."
    if kind == "ask_confirmation":
        return True, "The assistant is asking for confirmation."
    if kind == "run_command":
        return True, "Runs a terminal command."
    if kind == "trash_file":
        return True, "Moves a file or folder to the Trash."
    if kind == "move_file":
        return True, "Moves or renames a file."
    if kind == "write_file" and file_exists:
        return True, "Overwrites an existing file."
    if kind in ("click", "double_click"):
        if targets is not None and not targets:
            return True, "Clicks a spot where no element could be identified."
        for t in targets or []:
            match = RISKY_LABEL.search(t.get("label", ""))
            if match:
                return True, f"Clicks '{t.get('label', '')[:60]}' ({match.group(0).lower()})."
    if kind == "type":
        if in_shell:
            return True, "Types into a command shell."
        if "\n" in str(action.get("text", "")):
            return True, "Types text containing Return, which may submit or send it."
    if kind == "hotkey":
        keys = set(normalize_keys(action.get("keys")))
        if "delete" in keys and "cmd" in keys:
            return True, "Uses a delete shortcut."
        if "cmd" in keys and keys & {"q", "return"}:
            return True, "Quits an app or submits content."
        if "cmd" in keys and "shift" in keys and "d" in keys and in_messaging:
            return True, "Sends a message."
        if "return" in keys and (in_shell or in_messaging):
            return True, "Pressing Return here may send a message or run a command."
        if "return" in keys and any(RISKY_LABEL.search(t.get("label", "")) for t in targets or []):
            return True, "Return may trigger a sensitive button."
    if kind == "open_url":
        if urlsplit(str(action.get("url", ""))).scheme.lower() not in ("http", "https", ""):
            return True, "Opens a non-web URL scheme."
    if tainted and kind in SIDE_EFFECTS:
        return True, "This task has read outside content (web or files), so every action needs your approval."
    return False, ""
